"""Automated verification suite for cn-academic-writing (stdlib unittest)."""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
QUERY_SCRIPT = (
    REPO_ROOT / "skills" / "cn-academic-writing" / "scripts" / "query_books.py"
)
BUILD_SCRIPT = REPO_ROOT / "tools" / "build_db.py"
NOTEBOOK_PATH = REPO_ROOT / "tools" / "colab_ocr_cn_books.ipynb"
AUDIT_SCRIPT = REPO_ROOT / "scripts" / "privacy_audit.py"
INSTALL_PS1 = REPO_ROOT / "install.ps1"


def _run_py(script: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, str(script), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        check=False,
    )


class TestSkillPipeline(unittest.TestCase):
    def test_synthetic_build_and_query_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            ocr_dir = tmp / "ocr"
            out_skill = tmp / "skill"
            ocr_dir.mkdir()

            samples = {
                "babai": [
                    {
                        "book_id": "babai",
                        "pdf_page": 6,
                        "text": "关于 guānyú 〔介〕 1. 提出动作涉及的事物。 | 关于这个问题，我们还要讨论。\n· 1 ·",
                        "chars": 45,
                        "blank": False,
                        "flagged": False,
                    },
                    {
                        "book_id": "babai",
                        "pdf_page": 50,
                        "text": "这么宽你迈·得·过·去吗？ | 趋₁ 趋₂ 4. 没+动+趋。\n· 45 ·",
                        "chars": 35,
                        "blank": False,
                        "flagged": False,
                    },
                ],
                "biaozhun18": [
                    {
                        "book_id": "biaozhun18",
                        "pdf_page": 50,
                        "text": "2.2.1 国际标准刊号\n数值范围一般用浪纹线“～”或一字线“—”连接，如 5%～10%。\n40",
                        "chars": 45,
                        "blank": False,
                        "flagged": False,
                    }
                ],
                "yubing818": [
                    {
                        "book_id": "yubing818",
                        "pdf_page": 50,
                        "text": "第3章 词语不当\n原句：由于使用了新方法，使误差大幅下降。主语残缺。\n37",
                        "chars": 35,
                        "blank": False,
                        "flagged": False,
                    }
                ],
                "yufaxiuci": [
                    {
                        "book_id": "yufaxiuci",
                        "pdf_page": 50,
                        "text": "38 语法修辞讲话\n二 词义\n标点符号是书面语言的重要辅助工具。",
                        "chars": 32,
                        "blank": False,
                        "flagged": False,
                    }
                ],
            }
            for book_id, rows in samples.items():
                (ocr_dir / f"{book_id}.jsonl").write_text(
                    "\n".join(json.dumps(r, ensure_ascii=False) for r in rows),
                    encoding="utf-8",
                )

            res_build = _run_py(
                BUILD_SCRIPT, "--input", str(ocr_dir), "--out-skill", str(out_skill)
            )
            self.assertEqual(res_build.returncode, 0, msg=res_build.stderr)

            db_path = out_skill / "data" / "books.db"
            self.assertTrue(db_path.is_file())
            for expected_idx in (
                "babai_index.md",
                "biaozhun18_index.md",
                "yubing818_index.md",
                "yufaxiuci_index.md",
            ):
                self.assertTrue((out_skill / "references" / expected_idx).is_file())

            res_stats = _run_py(QUERY_SCRIPT, "--db", str(db_path), "stats")
            self.assertEqual(res_stats.returncode, 0, msg=res_stats.stderr)
            self.assertIn("Total books: 4 | Total pages: 5", res_stats.stdout)

            res_entry = _run_py(
                QUERY_SCRIPT, "--db", str(db_path), "entry", "关于", "--book", "babai"
            )
            self.assertEqual(res_entry.returncode, 0, msg=res_entry.stderr)
            self.assertIn("书内第 1 页", res_entry.stdout)

            res_search = _run_py(
                QUERY_SCRIPT,
                "--db",
                str(db_path),
                "search",
                "数值范围",
                "--book",
                "biaozhun18",
            )
            self.assertEqual(res_search.returncode, 0, msg=res_search.stderr)
            self.assertIn("5%～10%", res_search.stdout)
            self.assertIn("书内第 40 页", res_search.stdout)

            res_page = _run_py(
                QUERY_SCRIPT, "--db", str(db_path), "page", "yufaxiuci", "38"
            )
            self.assertEqual(res_page.returncode, 0, msg=res_page.stderr)
            self.assertIn("标点符号", res_page.stdout)

            res_babai = _run_py(
                QUERY_SCRIPT, "--db", str(db_path), "page", "babai", "45"
            )
            self.assertEqual(res_babai.returncode, 0, msg=res_babai.stderr)
            self.assertIn("趋₁", res_babai.stdout)

            res_missing = _run_py(
                QUERY_SCRIPT, "--db", str(tmp / "missing.db"), "stats"
            )
            self.assertEqual(res_missing.returncode, 2)
            self.assertIn("独立模式", res_missing.stderr)
            self.assertIn("七条铁律", res_missing.stderr)
            self.assertIn("manuscript_preflight.py", res_missing.stderr)
            self.assertNotIn("五条铁律", res_missing.stderr)

    def test_notebook_valid_and_ast_clean(self) -> None:
        self.assertTrue(NOTEBOOK_PATH.is_file())
        nb = json.loads(NOTEBOOK_PATH.read_text(encoding="utf-8"))
        self.assertEqual(nb.get("nbformat"), 4)
        self.assertEqual(nb.get("nbformat_minor"), 5)
        code_cells = [c for c in nb.get("cells", []) if c.get("cell_type") == "code"]
        self.assertGreaterEqual(len(code_cells), 5)
        for cell in code_cells:
            ast.parse("".join(cell.get("source", [])))

    def test_privacy_audit_passes_repo_and_catches_violations(self) -> None:
        res_clean = _run_py(AUDIT_SCRIPT, "--root", str(REPO_ROOT), "--json")
        self.assertEqual(
            res_clean.returncode, 0, msg=res_clean.stdout + res_clean.stderr
        )
        payload = json.loads(res_clean.stdout)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["count"], 0)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            (tmp / "books.db").write_bytes(b"sqlite")
            (tmp / "CLAUDE.md").write_text("# forbidden\n", encoding="utf-8")
            (tmp / "leak.txt").write_text(
                "C:\\Us"
                + "ers\\realperson\\secret.txt\n"
                + "contact"
                + "@realcompany.net\n",
                encoding="utf-8",
            )
            res_bad = _run_py(AUDIT_SCRIPT, "--root", str(tmp), "--json")
            self.assertEqual(res_bad.returncode, 1)
            bad_rules = {f["rule"] for f in json.loads(res_bad.stdout)["findings"]}
            self.assertIn("forbidden_asset_extension", bad_rules)
            self.assertIn("forbidden_path", bad_rules)
            self.assertIn("windows_user_path", bad_rules)
            self.assertIn("email_address", bad_rules)

    def test_installer_dry_run(self) -> None:
        if os.name != "nt":
            self.skipTest("PowerShell installer dry-run check runs on Windows.")
        pwsh = shutil.which("powershell.exe") or shutil.which("powershell")
        if not pwsh:
            self.skipTest("powershell.exe not found")
        with tempfile.TemporaryDirectory() as tmpdir:
            dest = Path(tmpdir) / "cn-academic-writing"
            res = subprocess.run(
                [
                    pwsh,
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(INSTALL_PS1),
                    "-Target",
                    "custom",
                    "-CustomPath",
                    str(dest),
                    "-DryRun",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertIn("[DRY-RUN]", res.stdout)
            self.assertFalse(dest.exists())

    def test_preflight_and_on_demand_typesetting_assets(self) -> None:
        skill_dir = REPO_ROOT / "skills" / "cn-academic-writing"
        preflight_script = skill_dir / "scripts" / "manuscript_preflight.py"
        typeset_doc = skill_dir / "references" / "docx_zotero_typesetting.md"
        skill_md = (skill_dir / "SKILL.md").read_text(encoding="utf-8")

        self.assertTrue(preflight_script.is_file())
        self.assertTrue(typeset_doc.is_file())
        self.assertIn("所检摘要未见报道（待核全文）", skill_md)
        self.assertIn("立论与谋篇", skill_md)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            b = tmp / "before.md"
            a_ok = tmp / "after_ok.md"
            a_bad = tmp / "after_bad.md"
            b.write_text("处理 5 μM后样本量 n = 8 [1]。\n", encoding="utf-8")
            a_ok.write_text("处理 5 μM后样本量 n=8 [1]。\n", encoding="utf-8")
            a_bad.write_text("处理 5 mM后样本量 n=8 [1]。\n", encoding="utf-8")

            res_ok = _run_py(preflight_script, "--compare", str(b), str(a_ok), "--json")
            self.assertEqual(res_ok.returncode, 0, msg=res_ok.stdout + res_ok.stderr)
            self.assertEqual(json.loads(res_ok.stdout)["verdict"], "PASS_MECHANICAL")

            res_bad = _run_py(
                preflight_script, "--compare", str(b), str(a_bad), "--json"
            )
            self.assertEqual(res_bad.returncode, 1, msg=res_bad.stdout + res_bad.stderr)
            self.assertEqual(json.loads(res_bad.stdout)["verdict"], "FAIL")

            b_tc = tmp / "two_clause_before.md"
            a_tc_swap = tmp / "two_clause_swap.md"
            a_tc_ok = tmp / "two_clause_ok.md"
            b_tc.write_text(
                "该处理提高了生物量 20%，并降低了死亡率 10%。\n", encoding="utf-8"
            )
            a_tc_swap.write_text(
                "该处理降低了生物量 20%，并提高了死亡率 10%。\n", encoding="utf-8"
            )
            a_tc_ok.write_text(
                "该处理提升了生物量 20%，且降低了死亡率 10%。\n", encoding="utf-8"
            )
            res_tc_swap = _run_py(
                preflight_script, "--compare", str(b_tc), str(a_tc_swap), "--json"
            )
            self.assertEqual(
                res_tc_swap.returncode, 1, msg=res_tc_swap.stdout + res_tc_swap.stderr
            )
            self.assertIn(
                json.loads(res_tc_swap.stdout)["verdict"], {"REVIEW_REQUIRED", "FAIL"}
            )
            res_tc_ok = _run_py(
                preflight_script, "--compare", str(b_tc), str(a_tc_ok), "--json"
            )
            self.assertEqual(
                res_tc_ok.returncode, 0, msg=res_tc_ok.stdout + res_tc_ok.stderr
            )
            self.assertEqual(json.loads(res_tc_ok.stdout)["verdict"], "PASS_MECHANICAL")

            zh_cases = [
                (
                    "neg_swap",
                    "处理甲未调节生长，而处理乙调节了产量。\n",
                    "处理甲调节了生长，而处理乙未调节产量。\n",
                    1,
                    "REVIEW_REQUIRED",
                ),
                (
                    "causal_swap",
                    "因子甲导致叶片褐化，而因子乙与根长缩短相关。\n",
                    "因子甲与叶片褐化相关，而因子乙导致根长缩短。\n",
                    1,
                    "REVIEW_REQUIRED",
                ),
                (
                    "erfei_flip",
                    "该处理提高了生物量 20%，而非降低死亡率 10%。\n",
                    "该处理提高了生物量 20%，并降低死亡率 10%。\n",
                    1,
                    "REVIEW_REQUIRED",
                ),
                (
                    "fronted_benign",
                    "如前所述，该处理提高了生物量 20%。\n",
                    "该处理提高了生物量 20%，如前所述。\n",
                    0,
                    "PASS_MECHANICAL",
                ),
                (
                    "multikey_delete",
                    "信号通路具有保守性 {refA,refB}。\n",
                    "信号通路具有保守性 {refA}。\n",
                    1,
                    "FAIL",
                ),
                (
                    "multikey_reorder",
                    "信号通路具有保守性 {refA,refB}。\n",
                    "信号通路具有保守性 {refB,refA}。\n",
                    1,
                    "REVIEW_REQUIRED",
                ),
                (
                    "approx_swap",
                    "甲组约37%，乙组37%。\n",
                    "甲组37%，乙组约37%。\n",
                    1,
                    "REVIEW_REQUIRED",
                ),
                (
                    "space_thousands_power",
                    "催化效率高约 2 500 倍且加速约 10⁷ 倍。\n",
                    "催化效率高约 3 500 倍且加速约 10⁸ 倍。\n",
                    1,
                    "FAIL",
                ),
                (
                    "cross_clause_cite_jump",
                    "甲组产量提高{refA}，乙组产量提高。\n",
                    "甲组产量提高，乙组产量提高{refA}。\n",
                    1,
                    "FAIL",
                ),
            ]
            for label, before_txt, after_txt, exp_rc, exp_verdict in zh_cases:
                with self.subTest(zh_preflight=label):
                    f_b = tmp / f"{label}_b.md"
                    f_a = tmp / f"{label}_a.md"
                    f_b.write_text(before_txt, encoding="utf-8")
                    f_a.write_text(after_txt, encoding="utf-8")
                    r = _run_py(
                        preflight_script, "--compare", str(f_b), str(f_a), "--json"
                    )
                    self.assertEqual(
                        r.returncode, exp_rc, msg=f"{label}: {r.stdout}{r.stderr}"
                    )
                    self.assertEqual(json.loads(r.stdout)["verdict"], exp_verdict)

            # Equal-count Copy-mode natural sentence boundary migration -> FAIL; comma->semicolon -> PASS
            cm_b = tmp / "copy_mig_b.md"
            cm_a = tmp / "copy_mig_a.md"
            cm_b.write_text("甲升高；乙下降。丙不变。\n", encoding="utf-8")
            cm_a.write_text("甲升高。乙下降；丙不变。\n", encoding="utf-8")
            r_mig = _run_py(
                preflight_script,
                "--compare",
                str(cm_b),
                str(cm_a),
                "--mode",
                "copy",
                "--json",
            )
            self.assertEqual(r_mig.returncode, 1, msg=r_mig.stdout + r_mig.stderr)
            self.assertEqual(json.loads(r_mig.stdout)["verdict"], "FAIL")

            cs_b = tmp / "copy_semi_b.md"
            cs_a = tmp / "copy_semi_a.md"
            cs_b.write_text("甲升高，乙下降。\n", encoding="utf-8")
            cs_a.write_text("甲升高；乙下降。\n", encoding="utf-8")
            r_cs = _run_py(
                preflight_script,
                "--compare",
                str(cs_b),
                str(cs_a),
                "--mode",
                "copy",
                "--json",
            )
            self.assertEqual(r_cs.returncode, 0, msg=r_cs.stdout + r_cs.stderr)
            self.assertEqual(json.loads(r_cs.stdout)["verdict"], "PASS_MECHANICAL")

            # Sanitized 16 groups / 22 key occurrences / 14 unique keys single-file count fixture
            cnt_f = tmp / "counts_16_22_14.md"
            cnt_f.write_text(
                "S1 {k1,k2} {k3}. S2 {k4,k5} {k6}. S3 {k7,k8} {k9}. "
                "S4 {k10,k11} {k12}. S5 {k13,k14} {k1}. S6 {k2,k3} {k4}. "
                "S7 {k5} {k6}. S8 {k7} {k8}.\n",
                encoding="utf-8",
            )
            r_cnt = _run_py(preflight_script, "--files", str(cnt_f), "--json")
            self.assertEqual(r_cnt.returncode, 0, msg=r_cnt.stdout + r_cnt.stderr)
            res0 = json.loads(r_cnt.stdout)["results"][0]
            self.assertEqual(res0["citation_groups_detected"], 16)
            self.assertEqual(res0["citation_key_occurrences_detected"], 22)
            self.assertEqual(res0["citation_unique_keys_detected"], 14)


if __name__ == "__main__":
    unittest.main()
