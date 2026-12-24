# Repository Agent Instructions

This repository distributes a portable, vendor-neutral Agent Skill (`skills/cn-academic-writing/`) for Chinese STEM/biomedical/CS academic writing, anti-AI-flavor copyediting, current GB standards reconciliation, and optional offline BYOB (Bring Your Own Books) SQLite FTS5 citation verification.

## Structure

- `skills/cn-academic-writing/SKILL.md`: Main skill specification (concise progressive-disclosure router).
- `skills/cn-academic-writing/references/gb_standards_diff.md`: Public old-vs-current GB standards quick-reference sheet (bundled).
- `skills/cn-academic-writing/references/README.md`: Explains local generation of `*_index.md` files (never committed).
- `skills/cn-academic-writing/scripts/query_books.py`: Zero-dependency Python 3.10+ SQLite FTS5 citation lookup CLI.
- `tools/make_notebook.py` & `tools/colab_ocr_cn_books.ipynb`: BYOB Colab VLM OCR generator and notebook (user supplies their own legally obtained PDFs).
- `tools/build_db.py`: Local SQLite FTS5 database and Layer-2 index generator.
- `scripts/privacy_audit.py`: Privacy, secret, copyrighted-asset, and repository-hygiene scanner.
- `tests/test_skill_pipeline.py`: Automated verification suite.
- `install.ps1` / `install.sh`: Cross-platform skill installers (preserving local `data/` and `*_index.md` on upgrade by default).

## Contributor Hygiene

1. **Privacy & copyright first**: Never commit personal paths, usernames, email addresses, phone numbers, Drive IDs, catalog numbers, PDFs, OCR `.jsonl`/`.zip` dumps, `books.db`, or book-derived `*_index.md` files. Run `python3 scripts/privacy_audit.py` before every commit.
2. **Verify before committing**: Run `python3 -m unittest discover -s tests -v` (and `ruff` / `ty` if installed) after editing any script.
3. **Vendor-neutral conventions**: Keep instructions vendor-neutral using standard `AGENTS.md` and `SKILL.md`.
4. **Licensing**: This project is licensed under **MITNC-1.0** (`LICENSE`), not standard OSI MIT. Preserve `LICENSE` notices and never add bare `"MIT"` SPDX fields in package manifests.
