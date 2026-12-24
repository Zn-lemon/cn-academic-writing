"""Build local books.db (SQLite + FTS5) and Layer-2 references/*_index.md from BYOB OCR output.

Copyright (c) 2026 Zn-lemon — Licensed under MITNC-1.0 (see repository LICENSE).
This script processes user-supplied OCR JSONL/ZIP files generated from legally obtained books.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import sqlite3
import statistics
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path

try:
    import pymupdf
except ImportError:
    pymupdf = None  # type: ignore[assignment]


@dataclass(frozen=True, slots=True)
class BookMeta:
    title: str
    default_pdf: str
    keywords: tuple[str, ...]
    body_pdf_start: int


BOOK_META: dict[str, BookMeta] = {
    "babai": BookMeta(
        title="现代汉语八百词（增订本）",
        default_pdf="babai.pdf",
        keywords=("babai", "八百词"),
        body_pdf_start=1,
    ),
    "biaozhun18": BookMeta(
        title="科技书刊标准化18讲",
        default_pdf="biaozhun18.pdf",
        keywords=("biaozhun18", "标准化18讲", "标准化 18 讲"),
        body_pdf_start=1,
    ),
    "yubing818": BookMeta(
        title="科技书刊语病剖析：修辞818例",
        default_pdf="yubing818.pdf",
        keywords=("yubing818", "语病剖析", "修辞818"),
        body_pdf_start=1,
    ),
    "yufaxiuci": BookMeta(
        title="语法修辞讲话",
        default_pdf="yufaxiuci.pdf",
        keywords=("yufaxiuci", "语法修辞讲话"),
        body_pdf_start=1,
    ),
}

_CJK_RUN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_ALNUM_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.\-/~—]*")
_PRINTED_PAGE_LINE_RE = re.compile(r"^[·•\-—\s]*(\d{1,4})[·•\-—\s]*$")
_RUNNING_HEADER_LEAD_RE = re.compile(r"^(\d{1,4})\s+[\u4e00-\u9fff]{2,}")
_RUNNING_HEADER_TRAIL_RE = re.compile(
    r"^[\u4e00-\u9fff第附录][\u4e00-\u9fff\s]{1,18}\s(\d{1,4})$"
)

# Entry extractors
_BIAOZHUN_LECTURE_RE = re.compile(
    r"^(第\s*[一二三四五六七八九十百\d]+\s*讲\s*[^\n]{0,45}|附录\s*[A-G]\s+[^\n]{2,45})$"
)
_BIAOZHUN_SEC_RE = re.compile(r"^(\d{1,2}\.\d{1,2}(?:\.\d{1,2})?)\s+([^\n]{2,55})$")
_YUFA_TOC_LECTURE_RE = re.compile(
    r"^(第[一二三四五六七八九十]+讲\s+[^\s…\.]+)[…\.\s]+(\d{1,3})$"
)
_YUFA_TOC_SUB_RE = re.compile(
    r"([一二三四五六七八九十]+)\s+([^()（）\n]{1,35}?)\s*[（(](\d{1,3})[）)]"
)
_YUFA_LECTURE_RE = re.compile(
    r"^(第\s*[一二三四五六七八九十\d]+\s*讲[\s　：:]*[^\n]{0,45})$"
)
_YUFA_SEC_RE = re.compile(
    r"^([一二三四五六七八九十]+、[^\n]{2,40}|[（(][一二三四五六七八九十]+[）)][^\n]{2,40})$"
)
_BABAI_HEADWORD_RE = re.compile(
    r"^(?:\*\*)?([\u4e00-\u9fff]{1,5}(?:[（(][\u4e00-\u9fff]{1,3}[）)])?)(?:\*\*)?"
    r"[\s　]+(?:\[?[a-zāáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜü]+[a-zāáǎàēéěèīíǐìōóǒòūúǔùǖǘǚǜü·'\d\s\-/]*\]?)"
)
_BABAI_TAG_RE = re.compile(
    r"^(?:\*\*)?【?([\u4e00-\u9fff]{1,5})】?(?:\*\*)?[\s　]+(?:〔|\[|\()(动|名|形|副|介|连|助|叹|代|数|量|拟声|前缀|后缀|方位|趋向)"
)

_SKIP_BABAI_HEADWORDS = {
    "例如",
    "比较",
    "注意",
    "附注",
    "参见",
    "说明",
    "动词",
    "名词",
    "形容词",
    "另见",
    "与上面",
    "名词短语",
    "方位短语",
    "数量短语",
    "动词短语",
    "动名词短语",
    "形容词短语",
    "介词短语",
}


@dataclass(slots=True)
class PageRec:
    book_id: str
    pdf_page: int
    text: str
    chars: int
    blank: bool
    flagged: bool
    printed_page: int | None = None


@dataclass(slots=True)
class EntryRec:
    book_id: str
    entry_type: str
    headword: str
    pdf_page: int
    printed_page: int | None
    level: int
    snippet: str


def _configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")


def tokenize_for_fts(text: str) -> str:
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


def load_pages(input_path: Path) -> tuple[dict[str, list[PageRec]], dict[str, int]]:
    books: dict[str, dict[int, PageRec]] = {bid: {} for bid in BOOK_META}
    manifest_totals: dict[str, int] = {}

    def _ingest_lines(book_id: str, lines: list[str]) -> None:
        if book_id not in books:
            return
        for raw in lines:
            raw = raw.strip()
            if not raw:
                continue
            try:
                obj = json.loads(raw)
            except json.JSONDecodeError:
                continue
            pdf_page = obj.get("pdf_page")
            if not isinstance(pdf_page, int) or pdf_page <= 0:
                continue
            text = str(obj.get("text", "") or "")
            books[book_id][pdf_page] = PageRec(
                book_id=book_id,
                pdf_page=pdf_page,
                text=text,
                chars=len(text),
                blank=bool(obj.get("blank", False)),
                flagged=bool(obj.get("flagged", False)),
            )

    def _ingest_manifest(raw_text: str) -> None:
        try:
            data = json.loads(raw_text)
        except json.JSONDecodeError:
            return
        for item in data.get("books", []):
            bid = item.get("book_id")
            tot = item.get("total_pages")
            if isinstance(bid, str) and isinstance(tot, int) and tot > 0:
                manifest_totals[bid] = tot

    if input_path.is_file() and input_path.suffix.lower() == ".zip":
        with zipfile.ZipFile(input_path, "r") as zf:
            for name in zf.namelist():
                base = Path(name).name
                if base.endswith(".jsonl"):
                    bid = base[:-6]
                    data = zf.read(name).decode("utf-8", errors="ignore")
                    _ingest_lines(bid, data.splitlines())
                elif base == "manifest.json":
                    _ingest_manifest(zf.read(name).decode("utf-8", errors="ignore"))
    elif input_path.is_dir():
        manifest_path = input_path / "manifest.json"
        if manifest_path.is_file():
            _ingest_manifest(manifest_path.read_text(encoding="utf-8", errors="ignore"))
        for jsonl in sorted(input_path.glob("*.jsonl")):
            bid = jsonl.stem
            data = jsonl.read_text(encoding="utf-8", errors="ignore")
            _ingest_lines(bid, data.splitlines())
    else:
        raise FileNotFoundError(f"Unsupported OCR input path: {input_path}")

    loaded = {
        bid: [by_p[p] for p in sorted(by_p)] for bid, by_p in books.items() if by_p
    }
    return loaded, manifest_totals


def _detect_printed_page_num(line: str) -> int | None:
    m_plain = _PRINTED_PAGE_LINE_RE.match(line)
    if m_plain:
        return int(m_plain.group(1))
    m_lead = _RUNNING_HEADER_LEAD_RE.match(line)
    if m_lead:
        return int(m_lead.group(1))
    m_trail = _RUNNING_HEADER_TRAIL_RE.match(line)
    if m_trail:
        return int(m_trail.group(1))
    return None


def infer_printed_offset(
    book_id: str, pages: list[PageRec], overrides: dict[str, int]
) -> int | None:
    if book_id in overrides:
        return overrides[book_id]
    if not pages:
        return None

    body_start = BOOK_META[book_id].body_pdf_start
    diffs: list[int] = []
    for p in pages:
        if p.pdf_page < body_start or p.blank or not p.text.strip():
            continue
        lines = [ln.strip() for ln in p.text.splitlines() if ln.strip()]
        candidates = lines[:2] + lines[-2:]
        for cand in candidates:
            printed = _detect_printed_page_num(cand)
            if printed is None or printed <= 0:
                continue
            diff = p.pdf_page - printed
            if 0 <= diff <= 60:
                diffs.append(diff)
                break
    if not diffs:
        return None
    return round(statistics.median(diffs))


def assign_printed_pages(pages: list[PageRec], offset: int | None) -> None:
    for p in pages:
        if offset is not None:
            val = p.pdf_page - offset
            p.printed_page = val if val > 0 else None
        else:
            p.printed_page = None


def _clean_heading(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("**", "").replace("#", "")).strip()


def _find_book_pdf(pdf_dir: Path | None, book_id: str) -> Path | None:
    if pdf_dir is None or not pdf_dir.is_dir():
        return None
    meta = BOOK_META[book_id]
    exact = pdf_dir / meta.default_pdf
    if exact.is_file():
        return exact
    for cand in sorted(pdf_dir.glob("*.pdf")):
        if any(k.lower() in cand.name.lower() for k in meta.keywords):
            return cand
    return None


def extract_yubing_entries(
    pages: list[PageRec], pdf_dir: Path | None, offset: int | None
) -> list[EntryRec]:
    entries: list[EntryRec] = []
    page_map = {p.pdf_page: p for p in pages}
    pdf_path = _find_book_pdf(pdf_dir, "yubing818")

    if pymupdf is not None and pdf_path is not None:
        with pymupdf.open(str(pdf_path)) as doc:
            for item in doc.get_toc():
                if len(item) < 3:
                    continue
                level, raw_title, pdf_page = (
                    int(item[0]),
                    _clean_heading(str(item[1])),
                    int(item[2]),
                )
                if raw_title in {"封面", "书名", "版权", "前言", "目录"}:
                    continue
                p = page_map.get(pdf_page)
                if p is not None:
                    printed = p.printed_page
                    snippet = re.sub(r"\s+", " ", p.text).strip()[:160]
                else:
                    printed = (
                        pdf_page - offset
                        if offset is not None and pdf_page > offset
                        else None
                    )
                    snippet = ""
                entries.append(
                    EntryRec(
                        book_id="yubing818",
                        entry_type="section",
                        headword=raw_title,
                        pdf_page=pdf_page,
                        printed_page=printed,
                        level=level,
                        snippet=snippet,
                    )
                )
    if not entries:
        sec_re = re.compile(
            r"^(?:\\(?:sub)*section\*\{)?(第\s*\d+\s*章\s+[^}\n]{2,40}|\d+\.\d+(?:\.\d+)?\s+[^}\n]{2,45})\}?$"
        )
        for p in pages:
            for raw in p.text.splitlines():
                line = _clean_heading(raw)
                m = sec_re.match(line)
                if m:
                    hw = m.group(1).strip()
                    lvl = 1 if hw.startswith("第") else (3 if hw.count(".") >= 2 else 2)
                    entries.append(
                        EntryRec(
                            book_id="yubing818",
                            entry_type="section",
                            headword=hw,
                            pdf_page=p.pdf_page,
                            printed_page=p.printed_page,
                            level=lvl,
                            snippet=re.sub(r"\s+", " ", p.text).strip()[:140],
                        )
                    )
    return entries


def extract_biaozhun_entries(
    pages: list[PageRec], offset: int | None
) -> list[EntryRec]:
    entries: list[EntryRec] = []
    seen: set[tuple[str, int]] = set()
    body_start = (offset + 1) if offset is not None else 1
    for p in pages:
        if p.pdf_page < body_start:
            continue
        for raw in p.text.splitlines():
            line = _clean_heading(raw)
            if not line or len(line) > 65:
                continue
            m_lec = _BIAOZHUN_LECTURE_RE.match(line)
            if m_lec:
                hw = m_lec.group(1).strip()
                key = (hw, p.pdf_page)
                if key not in seen:
                    seen.add(key)
                    entries.append(
                        EntryRec(
                            book_id="biaozhun18",
                            entry_type="lecture",
                            headword=hw,
                            pdf_page=p.pdf_page,
                            printed_page=p.printed_page,
                            level=1,
                            snippet=re.sub(r"\s+", " ", p.text).strip()[:140],
                        )
                    )
                continue
            m_sec = _BIAOZHUN_SEC_RE.match(line)
            if m_sec:
                num, title = m_sec.group(1), m_sec.group(2).strip()
                if title.endswith(("。", "；", "，")):
                    continue
                hw = f"{num} {title}"
                lvl = 3 if num.count(".") >= 2 else 2
                key = (hw, p.pdf_page)
                if key not in seen:
                    seen.add(key)
                    entries.append(
                        EntryRec(
                            book_id="biaozhun18",
                            entry_type="section",
                            headword=hw,
                            pdf_page=p.pdf_page,
                            printed_page=p.printed_page,
                            level=lvl,
                            snippet=re.sub(r"\s+", " ", p.text).strip()[:140],
                        )
                    )
    return entries


def extract_yufaxiuci_entries(
    pages: list[PageRec], offset: int | None
) -> list[EntryRec]:
    entries: list[EntryRec] = []
    seen: set[tuple[str, int]] = set()
    page_map = {p.pdf_page: p for p in pages}

    if offset is not None:
        toc_pages = [
            p
            for p in pages
            if p.pdf_page <= offset and ("目录" in p.text or "第一讲" in p.text)
        ]
        for tp in toc_pages:
            for raw in tp.text.splitlines():
                line = _clean_heading(raw)
                if not line or line.startswith(("目录", "附", "*")):
                    continue
                m_lec = _YUFA_TOC_LECTURE_RE.match(line)
                if m_lec:
                    title = m_lec.group(1).strip()
                    printed = int(m_lec.group(2))
                    pdf_p = printed + offset
                    body_p = page_map.get(pdf_p)
                    key = (title, pdf_p)
                    if key not in seen:
                        seen.add(key)
                        entries.append(
                            EntryRec(
                                book_id="yufaxiuci",
                                entry_type="lecture",
                                headword=title,
                                pdf_page=pdf_p,
                                printed_page=printed,
                                level=1,
                                snippet=re.sub(r"\s+", " ", body_p.text).strip()[:140]
                                if body_p
                                else "",
                            )
                        )
                    continue
                for m_sub in _YUFA_TOC_SUB_RE.finditer(line):
                    sec_num, sec_title, p_str = (
                        m_sub.group(1),
                        m_sub.group(2).strip(),
                        m_sub.group(3),
                    )
                    printed = int(p_str)
                    pdf_p = printed + offset
                    hw = f"{sec_num} {sec_title}"
                    body_p = page_map.get(pdf_p)
                    key = (hw, pdf_p)
                    if key not in seen:
                        seen.add(key)
                        entries.append(
                            EntryRec(
                                book_id="yufaxiuci",
                                entry_type="section",
                                headword=hw,
                                pdf_page=pdf_p,
                                printed_page=printed,
                                level=2,
                                snippet=re.sub(r"\s+", " ", body_p.text).strip()[:140]
                                if body_p
                                else "",
                            )
                        )
        if entries:
            return entries

    # Fallback: scan body headings while skipping running headers ending in digits.
    for p in pages:
        for raw in p.text.splitlines():
            line = _clean_heading(raw)
            if not line or len(line) > 52 or re.search(r"\s\d{1,3}$", line):
                continue
            m_lec = _YUFA_LECTURE_RE.match(line)
            if m_lec:
                hw = m_lec.group(1).strip()
                key = (hw, p.pdf_page)
                if key not in seen:
                    seen.add(key)
                    entries.append(
                        EntryRec(
                            book_id="yufaxiuci",
                            entry_type="lecture",
                            headword=hw,
                            pdf_page=p.pdf_page,
                            printed_page=p.printed_page,
                            level=1,
                            snippet=re.sub(r"\s+", " ", p.text).strip()[:140],
                        )
                    )
                continue
            m_sec = _YUFA_SEC_RE.match(line)
            if m_sec and not line.endswith(("。", "；", "，", "？", "！")):
                hw = m_sec.group(1).strip()
                lvl = 2 if "、" in hw[:4] else 3
                key = (hw, p.pdf_page)
                if key not in seen:
                    seen.add(key)
                    entries.append(
                        EntryRec(
                            book_id="yufaxiuci",
                            entry_type="section",
                            headword=hw,
                            pdf_page=p.pdf_page,
                            printed_page=p.printed_page,
                            level=lvl,
                            snippet=re.sub(r"\s+", " ", p.text).strip()[:140],
                        )
                    )
    return entries


def extract_babai_entries(pages: list[PageRec], offset: int | None) -> list[EntryRec]:
    entries: list[EntryRec] = []
    seen: set[str] = set()
    body_start = (offset + 1) if offset is not None else 1
    for p in pages:
        if p.pdf_page < body_start:
            continue
        lines = [ln.strip() for ln in p.text.splitlines() if ln.strip()]
        for idx, raw in enumerate(lines):
            if len(raw) < 2 or raw[0] in "0123456789(（[【·—-|。，":
                continue
            cleaned = raw.replace("#", "").strip()
            hw: str | None = None
            m_tag = _BABAI_TAG_RE.match(cleaned)
            if m_tag:
                hw = m_tag.group(1).strip()
            else:
                m_hw = _BABAI_HEADWORD_RE.match(cleaned)
                if m_hw:
                    cand = m_hw.group(1).strip()
                    if cand not in _SKIP_BABAI_HEADWORDS and len(cand) <= 4:
                        hw = cand
            if not hw or hw in seen or hw in _SKIP_BABAI_HEADWORDS:
                continue
            if len(cleaned) > 120:
                continue
            seen.add(hw)
            snippet = " / ".join(lines[idx : idx + 2])[:180]
            entries.append(
                EntryRec(
                    book_id="babai",
                    entry_type="headword",
                    headword=hw,
                    pdf_page=p.pdf_page,
                    printed_page=p.printed_page,
                    level=1,
                    snippet=snippet,
                )
            )
    return entries


def build_sqlite(
    db_path: Path,
    books_pages: dict[str, list[PageRec]],
    manifest_totals: dict[str, int],
    offsets: dict[str, int | None],
    all_entries: dict[str, list[EntryRec]],
) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_db = db_path.with_suffix(".db.tmp")
    if tmp_db.exists():
        tmp_db.unlink()

    conn = sqlite3.connect(str(tmp_db))
    try:
        conn.executescript(
            """
            PRAGMA journal_mode = WAL;
            CREATE TABLE books (
                book_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                total_pages INTEGER NOT NULL,
                indexed_pages INTEGER NOT NULL,
                printed_offset INTEGER,
                entries_count INTEGER NOT NULL
            );
            CREATE TABLE pages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_id TEXT NOT NULL,
                pdf_page INTEGER NOT NULL,
                printed_page INTEGER,
                text TEXT NOT NULL,
                chars INTEGER NOT NULL,
                blank INTEGER NOT NULL,
                flagged INTEGER NOT NULL,
                UNIQUE(book_id, pdf_page)
            );
            CREATE TABLE entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                book_id TEXT NOT NULL,
                entry_type TEXT NOT NULL,
                headword TEXT NOT NULL,
                pdf_page INTEGER NOT NULL,
                printed_page INTEGER,
                level INTEGER NOT NULL,
                snippet TEXT NOT NULL
            );
            CREATE INDEX idx_entries_headword ON entries(headword);
            CREATE INDEX idx_entries_book ON entries(book_id, pdf_page);
            CREATE INDEX idx_pages_printed ON pages(book_id, printed_page);
            CREATE VIRTUAL TABLE pages_fts USING fts5(
                book_id UNINDEXED,
                tokens,
                tokenize='unicode61 remove_diacritics 0'
            );
            """
        )

        for bid, meta in BOOK_META.items():
            pages = books_pages.get(bid, [])
            if not pages:
                continue
            entries = all_entries.get(bid, [])
            total_pages = manifest_totals.get(bid, len(pages))
            conn.execute(
                "INSERT INTO books(book_id, title, total_pages, indexed_pages, printed_offset, entries_count) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (
                    bid,
                    meta.title,
                    total_pages,
                    len(pages),
                    offsets.get(bid),
                    len(entries),
                ),
            )
            for p in pages:
                cur = conn.execute(
                    "INSERT INTO pages(book_id, pdf_page, printed_page, text, chars, blank, flagged) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        p.book_id,
                        p.pdf_page,
                        p.printed_page,
                        p.text,
                        p.chars,
                        int(p.blank),
                        int(p.flagged),
                    ),
                )
                row_id = int(cur.lastrowid or 0)
                if p.text.strip():
                    conn.execute(
                        "INSERT INTO pages_fts(rowid, book_id, tokens) VALUES (?, ?, ?)",
                        (row_id, p.book_id, tokenize_for_fts(p.text)),
                    )
            for e in entries:
                conn.execute(
                    "INSERT INTO entries(book_id, entry_type, headword, pdf_page, printed_page, level, snippet) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        e.book_id,
                        e.entry_type,
                        e.headword,
                        e.pdf_page,
                        e.printed_page,
                        e.level,
                        e.snippet,
                    ),
                )
        conn.commit()
    finally:
        conn.close()

    if db_path.exists():
        db_path.unlink()
    tmp_db.replace(db_path)


def _fmt_ref_page(e: EntryRec) -> str:
    if e.printed_page is not None and e.printed_page > 0:
        return f"p.{e.printed_page} (PDF p.{e.pdf_page})"
    return f"PDF p.{e.pdf_page}"


def write_references(
    ref_dir: Path,
    books_pages: dict[str, list[PageRec]],
    all_entries: dict[str, list[EntryRec]],
    offsets: dict[str, int | None],
) -> None:
    ref_dir.mkdir(parents=True, exist_ok=True)

    if "yubing818" in books_pages:
        lines = [
            "# 《科技书刊语病剖析：修辞818例》目录与页码索引（本地生成）",
            "",
            f"> 页码换算：`书内页码 = PDF页码 - {offsets.get('yubing818')}`（若为 `None` 则以 PDF 页码为准）。",
            "",
        ]
        for e in all_entries.get("yubing818", []):
            indent = "  " * max(0, e.level - 1)
            lines.append(f"{indent}- {e.headword} — {_fmt_ref_page(e)}")
        (ref_dir / "yubing818_index.md").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )

    if "biaozhun18" in books_pages:
        lines = [
            "# 《科技书刊标准化18讲》讲次索引（本地生成）",
            "",
            "> 新旧国标差异请同时参阅 [gb_standards_diff.md](gb_standards_diff.md)，以现行国家标准为准。",
            f"> 页码换算：`书内页码 = PDF页码 - {offsets.get('biaozhun18')}`。",
            "",
        ]
        for e in all_entries.get("biaozhun18", []):
            indent = "  " * max(0, e.level - 1)
            lines.append(f"{indent}- {e.headword} — {_fmt_ref_page(e)}")
        (ref_dir / "biaozhun18_index.md").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )

    if "yufaxiuci" in books_pages:
        lines = [
            "# 《语法修辞讲话》讲次与小节索引（本地生成）",
            "",
            f"> 页码换算：`书内页码 = PDF页码 - {offsets.get('yufaxiuci')}`。",
            "",
        ]
        for e in all_entries.get("yufaxiuci", []):
            indent = "  " * max(0, e.level - 1)
            lines.append(f"{indent}- {e.headword} — {_fmt_ref_page(e)}")
        (ref_dir / "yufaxiuci_index.md").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )

    if "babai" in books_pages:
        lines = [
            "# 《现代汉语八百词（增订本）》词条页码快速索引（本地生成）",
            "",
            f"> 页码换算：`书内页码 = PDF页码 - {offsets.get('babai')}`。",
            "",
        ]
        babai_entries = all_entries.get("babai", [])
        if babai_entries:
            chunk_size = 5
            for idx in range(0, len(babai_entries), chunk_size):
                row = " | ".join(
                    f"**{e.headword}** {_fmt_ref_page(e)}"
                    for e in babai_entries[idx : idx + chunk_size]
                )
                lines.append(f"- {row}")
        else:
            lines.append(
                "- （暂未提取到词条标题；可直接使用 `query_books.py search <词条> --book babai` 检索全文。）"
            )
        (ref_dir / "babai_index.md").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )


def _load_offsets(path: Path | None) -> dict[str, int]:
    if path is None:
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise TypeError("--offsets JSON must be an object mapping book_id to int.")
    parsed: dict[str, int] = {}
    for k, v in raw.items():
        if isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool):
            parsed[k] = v
    return parsed


def build_all(
    input_path: Path,
    out_skill_dir: Path,
    pdf_dir: Path | None,
    offsets_path: Path | None = None,
) -> int:
    books_pages, manifest_totals = load_pages(input_path)
    if not books_pages:
        print(f"[ERROR] No OCR pages found in {input_path}", file=sys.stderr)
        return 1

    overrides = _load_offsets(offsets_path)
    offsets: dict[str, int | None] = {}
    all_entries: dict[str, list[EntryRec]] = {}

    for bid in BOOK_META:
        pages = books_pages.get(bid, [])
        offset = infer_printed_offset(bid, pages, overrides)
        offsets[bid] = offset
        assign_printed_pages(pages, offset)

    if "yubing818" in books_pages:
        all_entries["yubing818"] = extract_yubing_entries(
            books_pages["yubing818"], pdf_dir, offsets["yubing818"]
        )
    if "biaozhun18" in books_pages:
        all_entries["biaozhun18"] = extract_biaozhun_entries(
            books_pages["biaozhun18"], offsets["biaozhun18"]
        )
    if "yufaxiuci" in books_pages:
        all_entries["yufaxiuci"] = extract_yufaxiuci_entries(
            books_pages["yufaxiuci"], offsets["yufaxiuci"]
        )
    if "babai" in books_pages:
        all_entries["babai"] = extract_babai_entries(
            books_pages["babai"], offsets["babai"]
        )

    db_path = out_skill_dir / "data" / "books.db"
    ref_dir = out_skill_dir / "references"
    build_sqlite(db_path, books_pages, manifest_totals, offsets, all_entries)
    write_references(ref_dir, books_pages, all_entries, offsets)

    total_pages = sum(len(v) for v in books_pages.values())
    total_entries = sum(len(v) for v in all_entries.values())
    print(f"Built {db_path} ({db_path.stat().st_size / (1024**2):.2f} MB)")
    print(
        f"Books indexed: {len(books_pages)} | Pages: {total_pages} | Entries: {total_entries}"
    )
    for bid in BOOK_META:
        if bid not in books_pages:
            continue
        p_cnt = len(books_pages[bid])
        e_cnt = len(all_entries.get(bid, []))
        print(
            f"  [{bid}] pages={p_cnt}, entries={e_cnt}, printed_offset={offsets.get(bid)}"
        )
    return 0


def main() -> int:
    _configure_utf8()
    default_skill = (
        Path(__file__).resolve().parent.parent / "skills" / "cn-academic-writing"
    )
    parser = argparse.ArgumentParser(
        description="Build local books.db and references/*_index.md for cn-academic-writing."
    )
    parser.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Path to OCR zip bundle (e.g. cn_books_ocr.zip) or directory with *.jsonl",
    )
    parser.add_argument(
        "--out-skill",
        type=Path,
        default=default_skill,
        help=f"Target skill directory (default: {default_skill})",
    )
    parser.add_argument(
        "--pdf-dir",
        type=Path,
        default=None,
        help="Optional directory holding user-supplied source PDFs (used for PDF bookmark extraction).",
    )
    parser.add_argument(
        "--offsets",
        type=Path,
        default=None,
        help='Optional JSON file mapping book_id to printed-page offset (e.g. {"babai": 5}).',
    )
    args = parser.parse_args()
    return build_all(args.input, args.out_skill, args.pdf_dir, args.offsets)


if __name__ == "__main__":
    raise SystemExit(main())
