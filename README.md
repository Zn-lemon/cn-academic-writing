# `cn-academic-writing` — Chinese STEM Academic Writing & Copyediting Agent Skill

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-orange.svg)](./LICENSE)
[![Agent Skill](https://img.shields.io/badge/Format-Agent%20Skill%20(SKILL.md)-blue.svg)](./skills/cn-academic-writing/SKILL.md)
[![Zero Dependencies](https://img.shields.io/badge/Lookup%20CLI-Python%203.10%2B%20Stdlib-brightgreen.svg)](./skills/cn-academic-writing/scripts/query_books.py)

**[中文文档 (README_CN.md)](./README_CN.md)**

A portable, vendor-neutral **Agent Skill** designed for **STEM, biomedical, and computer-science** Chinese academic papers, literature reviews, theses, and grant proposals. It removes AI clichés and English translationese, enforces current Chinese national standards (**GB/T**), delivers senior-editor 3-section revisions, and optionally verifies exact book citations against a local offline **SQLite FTS5** index built from your own legally obtained reference books (**BYOB**).

> **Copyright & BYOB Notice:** This repository distributes **zero copyrighted PDFs, OCR text dumps, `books.db` files, or book-derived TOC/headword indexes**. It works out of the box in **Standalone Mode**, and provides the reproducible OCR + SQLite indexing toolchain (`tools/`) if you supply your own legally acquired reference copies.

> **License Notice (`MITNC-1.0`):** This project is licensed under **MITNC-1.0** ([`LICENSE`](./LICENSE)), granting permissive MIT-style rights to everyone **except Anthropic, PBC** (including its affiliates, crawlers such as ClaudeBot, and training/evaluation pipelines). It is **not** an OSI-approved standard MIT license.

---

## Architecture (3-Layer Progressive Disclosure)

| Layer | File(s) | Purpose |
| :--- | :--- | :--- |
| **Layer 1: Lightweight Router** | [`skills/cn-academic-writing/SKILL.md`](./skills/cn-academic-writing/SKILL.md) | Trigger boundaries, problem-and-evidence drafting workflow (with lightweight polish fast-path), 7 anti-AI-flavor / anti-overcompression / rigor iron laws, anti-hallucination citation protocol, and 3-section revision template. |
| **Layer 2: Quick References** | [`references/gb_standards_diff.md`](./skills/cn-academic-writing/references/gb_standards_diff.md) + [`references/docx_zotero_typesetting.md`](./skills/cn-academic-writing/references/docx_zotero_typesetting.md) *(bundled)* + local `references/*_index.md` *(BYOB)* | Public old-vs-current GB standards table and on-demand Word/WPS/Zotero typesetting & section-deletion checklist ship out of the box; per-book headword/section indexes are generated locally when you build your DB. |
| **Layer 3: Offline Lookup & Preflight** | [`scripts/query_books.py`](./skills/cn-academic-writing/scripts/query_books.py) + [`scripts/manuscript_preflight.py`](./skills/cn-academic-writing/scripts/manuscript_preflight.py) + local `data/books.db` *(BYOB)* | Pure Python stdlib SQLite + CJK-bigram FTS5 CLI returning top 1–3 verbatim snippets with printed/PDF pages, plus a zero-dependency 3-state (`PASS_MECHANICAL` / `REVIEW_REQUIRED` / `FAIL`) deterministic preflight & Zotero OOXML diff checker (multi-key citations/locators, space-thousands & standalone powers, approx numeric qualifiers, and Copy-mode natural-sentence boundary lock). |

### Two Operating Modes

1. **Standalone Mode (zero setup required):** Works immediately after installation with the evidence-to-judgment drafting workflow, 7 anti-AI-flavor / anti-overcompression / rigor guardrails, current GB standards (`GB/T 7714-2015`, `GB/T 15834-2011`, `GB/T 15835-2011`, `GB 3100~3102`, `GB/T 9999.1/.2-2018`), deterministic 3-state preflight (`manuscript_preflight.py`), and the 3-section revision format. Strictly refuses to fabricate book citations when `data/books.db` is absent.
2. **Full 4-Book Verification Mode (BYOB):** After indexing your own legally obtained copies of the four classic Chinese writing/editing references, the skill automatically invokes `query_books.py` before citing any headword, lecture, or page number:
   - `babai` — *现代汉语八百词（增订本）* (function words & collocations)
   - `yubing818` — *科技书刊语病剖析：修辞818例* (scientific prose error taxonomy, anti-overcompression & ch. 9/11/12 discourse coherence)
   - `yufaxiuci` — *语法修辞讲话* (foundational grammar, structure & punctuation)
   - `biaozhun18` — *科技书刊标准化18讲* (macro review/argumentation structure p.56/58/67–69 + scientific publishing standards & principles)

---

## Core Guardrails & Delivery Format

- **Problem-and-Evidence Drafting, Cold-Read Gate & 7 Iron Laws (`v2.5`):** Includes **3-layer input decoupling, submission-prose hygiene & anti-forensic-errata-dump triage** (keeping backend AAM/VoR memos, draft tags, audit figure locators, and non-conclusion-altering primary-paper text-vs-figure errata strictly inside backend ledgers rather than dumping them into review prose), **multi-species longitudinal review structuring** (state conserved upstream steps first, then walk each species/system cleanly instead of slicing across species step by step), **experimental-method-first prose without operational minutiae & visual chemistry pairing**, an optional **zero-context Naive Reader cold-read gate**, and 7 laws: (1) Positive rigor without repetitive lawyer-speak disclaimers, redundant concession suffixes, didactic audit closers, or monotonous negative paragraph endings; (2) Context-aware removal of 1st–4th-generation AI/audit-jargon clichés, dropped-in standards boilerplate, stiff translationese, and **cross-disciplinary false-friend calques** (e.g., translating photobiology *fluence/fluence rate* as `辐照度/辐射通量率/剂量` rather than `高通量/低通量` which collides with `high-throughput`, keeping established English assay names such as `pull-down`/`ChIP-seq` natural, and exempting valid domain terms); (3) Break stacked `的` modifiers and light verbs without rigid sentence-length quotas; (4) Prevent telegraphic overcompression (`苟简`), missing subjects/objects/prepositions/comparators/transitions, unexplained first-mention domain terms/common names or ambiguous short acronyms, off-topic paragraph closers, and enforce **5-point table hygiene & prose-table non-duplication**; (5) Audit function words, connectives, and numeric/multiplier rules; (6) **Academic rigor redline**; (7) Title logic and 7-point cross-section consistency checks.
- **Strict 3-Section Revision Output & Four-Layer Honest Verification:**
  1. `### 1. 修改后成稿` — Clean, copy-ready revised text.
  2. `### 2. 逐条修改对照表` — Semantic edits listed row by row, grouped mechanical surface fixes merged at the end (+ verified `《书名》· 词条/讲次 · 第 X 页` only for genuine disputes retrieved via `query_books.py`).
  3. `### 3. 待你拍板的存疑处与核验状态` — Open author decisions plus separate 4-layer status (mechanical preflight / model self-check / primary sources inspected / remaining human checks; never claims `"human-verified"` without actual human review).

---

## Quick Start

### 1. Install the Skill

**Windows (PowerShell):**
```powershell
git clone https://github.com/Zn-lemon/cn-academic-writing.git
cd cn-academic-writing

# Preview installation
.\install.ps1 -Target antigravity -DryRun

# Install globally (use -Force to upgrade; local data/ and *_index.md are preserved)
.\install.ps1 -Target antigravity
.\install.ps1 -Target codex
.\install.ps1 -Target workspace -WorkspacePath "D:\Projects\my-repo"
```

**macOS / Linux:**
```bash
git clone https://github.com/Zn-lemon/cn-academic-writing.git
cd cn-academic-writing

./install.sh --target antigravity --dry-run
./install.sh --target antigravity
./install.sh --target codex
./install.sh --target workspace --workspace /path/to/your-repo
```

### 2. Optional: Build Your Own Offline Reference DB (BYOB)

1. Upload your legally obtained PDF copies to Google Drive folder `MyDrive/cn_academic_writing_ocr/` (suggested names: `yubing818.pdf`, `biaozhun18.pdf`, `yufaxiuci.pdf`, `babai.pdf`; title keywords also match, and partial sets of 1–4 books are supported).
2. Open [`tools/colab_ocr_cn_books.ipynb`](./tools/colab_ocr_cn_books.ipynb) in Google Colab on a GPU runtime (A100 / G4 / L4). It uses `Qwen/Qwen2.5-VL-7B-Instruct-AWQ` + `vLLM` (with `bf16` and `Transformers + SDPA` fallbacks), book-specific prompts (handwriting filtering, linguistics symbols preservation, verbatim error preservation), per-batch `fsync` checkpointing for Google Drive FUSE durability, and auto-disconnects (`runtime.unassign()`) after packaging `cn_books_ocr.zip`.
3. Download `cn_books_ocr.zip` and build your local SQLite FTS5 DB directly into your installed skill folder:

```bash
# With optional --pdf-dir to extract embedded PDF bookmarks (e.g. for yubing818)
python3 tools/build_db.py \
  --input /path/to/cn_books_ocr.zip \
  --out-skill ~/.gemini/config/skills/cn-academic-writing \
  --pdf-dir /path/to/your-pdfs
```

> Regenerate the notebook anytime via `python3 tools/make_notebook.py` (or `--book babai` for a single-book worker).

### 3. Verify & Query

```bash
python3 skills/cn-academic-writing/scripts/query_books.py stats
python3 skills/cn-academic-writing/scripts/query_books.py entry "关于" --book babai
python3 skills/cn-academic-writing/scripts/query_books.py search "数值范围" --book biaozhun18
python3 skills/cn-academic-writing/scripts/query_books.py page yubing818 50 --span 0
```

---

## Development & Hygiene Checks

```bash
python3 -m unittest discover -s tests -v
python3 scripts/privacy_audit.py
```

`scripts/privacy_audit.py` blocks accidental commits of personal paths, emails, phone numbers, tokens, bare `"MIT"` manifests, forbidden vendor files, and copyrighted/binary extensions (`.pdf`, `.db`, `.sqlite`, `.sqlite3`, `.jsonl`, `.zip`).

---

## License

Licensed under **MITNC-1.0** — see [`LICENSE`](./LICENSE). Open under MIT-style terms to everyone except Anthropic, PBC. Third-party tools/models (`PyMuPDF`, `vLLM`, `Qwen2.5-VL`) and user-supplied reference books remain under their own original licenses and copyrights.
