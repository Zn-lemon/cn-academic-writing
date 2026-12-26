"""Local offline SQLite lookup CLI for the cn-academic-writing skill (stdlib only)."""

from __future__ import annotations

import argparse
import io
import re
import sqlite3
import sys
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "books.db"
_CJK_RUN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_ALNUM_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-/~—]*")


def _configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")


def tokenize_for_fts(text: str) -> str:
    """Emit CJK bigrams (plus unigrams for 1-char runs) and alphanumeric tokens."""
    tokens: list[str] = []
    for run in _CJK_RUN_RE.findall(text):
        if len(run) == 1:
            tokens.append(run)
        else:
            for idx in range(len(run) - 1):
                tokens.append(run[idx : idx + 2])
    for tok in _ALNUM_RE.findall(text):
        cleaned = tok.strip("._-/").lower()
        if cleaned:
            tokens.append(cleaned)
    return " ".join(tokens)


def _fts_query_terms(query: str) -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()
    for run in _CJK_RUN_RE.findall(query):
        if len(run) == 1:
            parts = [run]
        else:
            parts = [run[idx : idx + 2] for idx in range(len(run) - 1)]
        for part in parts:
            if part not in seen:
                seen.add(part)
                terms.append(part)
    for tok in _ALNUM_RE.findall(query):
        cleaned = tok.strip("._-/").lower()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            terms.append(cleaned)
    return terms


def _quote_fts_term(term: str) -> str:
    return '"' + term.replace('"', '""') + '"'


def _extract_snippet(text: str, query: str, context: int) -> str:
    flat = re.sub(r"\s+", " ", text).strip()
    if not flat:
        return ""
    pos = flat.lower().find(query.strip().lower())
    if pos < 0:
        for run in _CJK_RUN_RE.findall(query):
            for idx in range(len(run) - 1):
                cand = flat.find(run[idx : idx + 2])
                if cand >= 0:
                    pos = cand
                    break
            if pos >= 0:
                break
    if pos < 0:
        snippet = flat[: context * 2]
        return snippet + ("…" if len(flat) > context * 2 else "")
    start = max(0, pos - context)
    end = min(len(flat), pos + len(query) + context)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(flat) else ""
    return f"{prefix}{flat[start:end]}{suffix}"


def _fmt_page_label(printed_page: int | None, pdf_page: int) -> str:
    if printed_page is not None and printed_page > 0:
        return f"书内第 {printed_page} 页 (PDF p.{pdf_page})"
    return f"PDF p.{pdf_page}"


def _open_db(db_path: Path) -> sqlite3.Connection:
    if not db_path.exists():
        print(
            f"[INFO] Local SQLite index not found: {db_path}\n"
            "当前为独立模式（完整启用问题与证据驱动起草流、去 AI 味与防苟简七条铁律、现行国标速查、三态确定性预检 scripts/manuscript_preflight.py 与三段式交付）。\n"
            "如需启用完整四书原文核查，请自备合法参考书后按 README 运行 tools/colab_ocr_cn_books.ipynb 与 tools/build_db.py 构建 data/books.db。",
            file=sys.stderr,
        )
        raise SystemExit(2)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    return conn


def cmd_stats(db_path: Path) -> int:
    conn = _open_db(db_path)
    try:
        books = conn.execute(
            "SELECT book_id, title, total_pages, printed_offset, indexed_pages, entries_count "
            "FROM books ORDER BY book_id"
        ).fetchall()
        total_pages = conn.execute("SELECT COUNT(*) FROM pages").fetchone()[0]
        total_entries = conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0]
        print(f"DB: {db_path}")
        print(
            f"Total books: {len(books)} | Total pages: {total_pages} | Total entries: {total_entries}"
        )
        print("-" * 76)
        for row in books:
            offset_str = (
                f"+{row['printed_offset']}"
                if row["printed_offset"] is not None
                else "auto/mixed"
            )
            print(
                f"  {row['book_id']:<12} | {row['title']} | "
                f"pages {row['indexed_pages']}/{row['total_pages']} | "
                f"entries={row['entries_count']} | offset={offset_str}"
            )
        return 0
    finally:
        conn.close()


def cmd_search(
    db_path: Path, query: str, book_id: str | None, limit: int, context: int
) -> int:
    q = query.strip()
    if not q:
        print("[ERROR] Empty search query.", file=sys.stderr)
        return 2
    terms = _fts_query_terms(q)
    if not terms:
        print(f"[ERROR] No searchable tokens in query: {query}", file=sys.stderr)
        return 2

    conn = _open_db(db_path)
    try:
        # Try strict AND first, then relax to OR if zero hits.
        results: list[sqlite3.Row] = []
        for joiner in (" AND ", " OR "):
            fts_expr = joiner.join(_quote_fts_term(t) for t in terms)
            sql = (
                "SELECT p.book_id, b.title, p.pdf_page, p.printed_page, p.text, "
                "bm25(pages_fts) AS rank, "
                "(CASE WHEN instr(lower(p.text), lower(?)) > 0 THEN 0 ELSE 1 END) AS exact_miss "
                "FROM pages_fts "
                "JOIN pages p ON p.id = pages_fts.rowid "
                "JOIN books b ON b.book_id = p.book_id "
                "WHERE pages_fts MATCH ? "
            )
            params: list[object] = [q, fts_expr]
            if book_id:
                sql += "AND p.book_id = ? "
                params.append(book_id)
            sql += "ORDER BY exact_miss ASC, rank ASC LIMIT ?"
            params.append(max(limit * 4, 12))
            results = conn.execute(sql, params).fetchall()
            if results:
                break

        # Final fallback: exact LIKE match (handles single rare symbol/phrase cases).
        if not results:
            sql = (
                "SELECT p.book_id, b.title, p.pdf_page, p.printed_page, p.text, "
                "0.0 AS rank, 0 AS exact_miss "
                "FROM pages p JOIN books b ON b.book_id = p.book_id "
                "WHERE p.text LIKE ? "
            )
            params = [f"%{q}%"]
            if book_id:
                sql += "AND p.book_id = ? "
                params.append(book_id)
            sql += "ORDER BY p.pdf_page ASC LIMIT ?"
            params.append(limit)
            results = conn.execute(sql, params).fetchall()

        if not results:
            print(f"未在本地书库中找到与「{q}」匹配的原文片段。")
            return 0

        shown = results[:limit]
        print(f"检索「{q}」（命中 {len(shown)} 条展示）：")
        for idx, row in enumerate(shown, start=1):
            label = _fmt_page_label(row["printed_page"], row["pdf_page"])
            tag = "精确命中" if row["exact_miss"] == 0 else "词元相关"
            snippet = _extract_snippet(row["text"], q, context)
            print(f"\n[{idx}] 《{row['title']}》[{row['book_id']}] · {label} ({tag})")
            print(f"    {snippet}")
        return 0
    finally:
        conn.close()


def cmd_entry(db_path: Path, headword: str, book_id: str | None, limit: int) -> int:
    hw = headword.strip()
    if not hw:
        print("[ERROR] Empty headword.", file=sys.stderr)
        return 2
    conn = _open_db(db_path)
    try:
        base_sql = (
            "SELECT e.book_id, b.title, e.entry_type, e.headword, e.pdf_page, "
            "e.printed_page, e.level, e.snippet, p.text AS page_text "
            "FROM entries e "
            "JOIN books b ON b.book_id = e.book_id "
            "LEFT JOIN pages p ON p.book_id = e.book_id AND p.pdf_page = e.pdf_page "
            "WHERE (e.headword = ? OR e.headword LIKE ?) "
        )
        params: list[object] = [hw, f"%{hw}%"]
        if book_id:
            base_sql += "AND e.book_id = ? "
            params.append(book_id)
        base_sql += (
            "ORDER BY CASE "
            "WHEN e.headword = ? THEN 0 "
            "WHEN e.headword LIKE ? THEN 1 "
            "ELSE 2 END, e.level ASC, e.pdf_page ASC LIMIT ?"
        )
        params.extend([hw, f"{hw}%", limit])
        rows = conn.execute(base_sql, params).fetchall()

        if not rows:
            print(f"未在词条索引中找到「{hw}」，尝试回退到全文检索：")
            return cmd_search(db_path, hw, book_id, limit=limit, context=280)

        print(f"词条/小节检索「{hw}」（展示 {len(rows)} 条）：")
        for idx, row in enumerate(rows, start=1):
            label = _fmt_page_label(row["printed_page"], row["pdf_page"])
            print(
                f"\n[{idx}] 《{row['title']}》[{row['book_id']}] · "
                f"{row['headword']} ({row['entry_type']}) · {label}"
            )
            page_text = (row["page_text"] or "").strip()
            snippet = (row["snippet"] or "").strip()
            if page_text:
                pos = page_text.find(hw)
                if pos >= 0:
                    start = max(0, pos - 40)
                    excerpt = page_text[start : start + 1100].strip()
                else:
                    excerpt = page_text[:1100].strip()
                print(excerpt)
            elif snippet:
                print(snippet)
            else:
                print("（该页暂无正文文本）")
        return 0
    finally:
        conn.close()


def cmd_page(
    db_path: Path, book_id: str, page_num: int, by_pdf: bool, span: int
) -> int:
    conn = _open_db(db_path)
    try:
        col = "p.pdf_page" if by_pdf else "p.printed_page"
        start_row = conn.execute(
            f"SELECT p.pdf_page, p.printed_page, b.title FROM pages p "
            f"JOIN books b ON b.book_id = p.book_id "
            f"WHERE p.book_id = ? AND {col} = ? LIMIT 1",
            (book_id, page_num),
        ).fetchone()
        if start_row is None:
            kind = "PDF 页码" if by_pdf else "书内页码"
            print(f"未找到 [{book_id}] 的{kind} {page_num}。", file=sys.stderr)
            return 1

        start_pdf = int(start_row["pdf_page"])
        end_pdf = start_pdf + max(0, span)
        rows = conn.execute(
            "SELECT p.pdf_page, p.printed_page, p.text, p.blank, p.flagged, b.title "
            "FROM pages p JOIN books b ON b.book_id = p.book_id "
            "WHERE p.book_id = ? AND p.pdf_page BETWEEN ? AND ? "
            "ORDER BY p.pdf_page ASC",
            (book_id, start_pdf, end_pdf),
        ).fetchall()
        for row in rows:
            label = _fmt_page_label(row["printed_page"], row["pdf_page"])
            flags: list[str] = []
            if row["blank"]:
                flags.append("空白页")
            if row["flagged"]:
                flags.append("OCR存疑")
            flag_str = f" [{'/'.join(flags)}]" if flags else ""
            print(f"=== 《{row['title']}》[{book_id}] · {label}{flag_str} ===")
            print((row["text"] or "").strip() or "（无文字）")
            print()
        return 0
    finally:
        conn.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Query local SQLite index of the 4 Chinese academic writing books."
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DEFAULT_DB,
        help=f"Path to books.db (default: {DEFAULT_DB})",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("stats", help="Show database coverage and book counts.")

    p_search = sub.add_parser("search", help="Full-text search across OCR pages.")
    p_search.add_argument("query", help="Chinese/English keyword or phrase.")
    p_search.add_argument(
        "--book", help="Restrict to book_id (babai/yubing818/yufaxiuci/biaozhun18)."
    )
    p_search.add_argument(
        "--limit", type=int, default=3, help="Max results (default: 3)."
    )
    p_search.add_argument(
        "--context", type=int, default=260, help="Context chars around match."
    )

    p_entry = sub.add_parser("entry", help="Look up headword or section heading.")
    p_entry.add_argument("headword", help="Headword or section keyword.")
    p_entry.add_argument("--book", help="Restrict to book_id.")
    p_entry.add_argument(
        "--limit", type=int, default=3, help="Max results (default: 3)."
    )

    p_page = sub.add_parser(
        "page", help="Read a specific page by printed or PDF number."
    )
    p_page.add_argument(
        "book_id", help="Book ID (babai/yubing818/yufaxiuci/biaozhun18)."
    )
    p_page.add_argument("page_num", type=int, help="Page number.")
    p_page.add_argument(
        "--by-pdf", action="store_true", help="Interpret page_num as PDF page."
    )
    p_page.add_argument(
        "--span", type=int, default=0, help="Additional following pages to include."
    )
    return parser


def main() -> int:
    _configure_utf8()
    args = build_parser().parse_args()
    if args.command == "stats":
        return cmd_stats(args.db)
    if args.command == "search":
        return cmd_search(args.db, args.query, args.book, args.limit, args.context)
    if args.command == "entry":
        return cmd_entry(args.db, args.headword, args.book, args.limit)
    if args.command == "page":
        return cmd_page(args.db, args.book_id, args.page_num, args.by_pdf, args.span)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
