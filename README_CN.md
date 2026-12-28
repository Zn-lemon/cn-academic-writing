# `cn-academic-writing` — 中文理工学术写作与责编审校 Agent Skill

[![License: MITNC-1.0](https://img.shields.io/badge/License-MITNC--1.0-orange.svg)](./LICENSE)
[![Agent Skill](https://img.shields.io/badge/Format-Agent%20Skill%20(SKILL.md)-blue.svg)](./skills/cn-academic-writing/SKILL.md)
[![Zero Dependencies](https://img.shields.io/badge/Lookup%20CLI-Python%203.10%2B%20Stdlib-brightgreen.svg)](./skills/cn-academic-writing/scripts/query_books.py)

**[English Documentation (README.md)](./README.md)**

面向**理工 / 生医 / 计算机**领域的便携、供应商中立 **Agent Skill**，适用于中文科研论文、综述、学位论文与基金申请书。核心目标是**去除 AI 味与英文直译腔**、**对齐现行国家标准（GB/T）**、执行**科技期刊责编式三段交付**，并在用户自备合法参考书建库后（**BYOB**）启用本地离线 **SQLite FTS5** 原文书证核查。

> **版权与 BYOB 声明：** 本仓库**不包含任何受版权保护的 PDF、OCR 文本、`books.db` 数据库或书目词条索引文件**。仓库自带规则、现行国标速查表、检索 CLI 以及可复现的 OCR / 建库脚本，安装后即可开箱使用（独立模式）；如需完整书证核查，请使用您本人合法获得的参考书在本地构建索引。

> **开源协议声明（`MITNC-1.0`）：** 本项目采用 **MITNC-1.0**（[`LICENSE`](./LICENSE)）许可：向除 **Anthropic, PBC**（及其关联方、ClaudeBot 等爬虫、训练/评估管线）之外的所有人授予宽松的 MIT 风格使用权。请注意，它**不是** OSI 认证的标准 MIT 协议。

---

## 三层渐进式架构

| 层级 | 文件 | 作用 |
| :--- | :--- | :--- |
| **第 1 层：超轻量路由** | [`skills/cn-academic-writing/SKILL.md`](./skills/cn-academic-writing/SKILL.md) | 触发边界、问题与证据驱动起草流（含轻量润色分流）、去 AI 味/防苟简/学术严谨度七条铁律、防编造查库协议、固定三段式交付模板。 |
| **第 2 层：按需速查手册** | [`references/gb_standards_diff.md`](./skills/cn-academic-writing/references/gb_standards_diff.md) + [`references/docx_zotero_typesetting.md`](./skills/cn-academic-writing/references/docx_zotero_typesetting.md)（自带）+ 本地 `references/*_index.md`（BYOB 生成） | 公共现行国标速查表与按需 Word/WPS/Zotero 排版及删章连锁核查手册随仓附带；四书分册目录/词条索引由用户在本地建库时自动生成。 |
| **第 3 层：离线检索与三态预检** | [`scripts/query_books.py`](./skills/cn-academic-writing/scripts/query_books.py) + [`scripts/manuscript_preflight.py`](./skills/cn-academic-writing/scripts/manuscript_preflight.py) + 本地 `data/books.db`（BYOB 生成） | 纯 Python 标准库 SQLite + 中文二元切词（bigram）FTS5 毫秒级检索，以及零依赖三态（`PASS_MECHANICAL` / `REVIEW_REQUIRED` / `FAIL`）防漂移与 Zotero OOXML 域预检器（覆盖多键组合引文与定位、空格千分位与独立 10 的幂、近似数限定词及 Copy 模式自然句界锁）。 |

### 两种运行模式

1. **独立模式（默认开箱即用，无需建库）**：安装后立刻启用问题与证据驱动起草流、去 AI 味与防苟简七条铁律、现行国标仲裁（`GB/T 7714-2015`、`GB/T 15834-2011`、`GB/T 15835-2011`、`GB 3100~3102`、`GB/T 9999.1/.2-2018`）、确定性三态预检（`manuscript_preflight.py`）以及三段式审校输出；若 `data/books.db` 不存在，**严禁编造任何书名或页码**。
2. **完整四书核查模式（BYOB 本地建库后自动启用）**：对用户自备合法副本建库后，改稿引书前必须先调用 `query_books.py` 核实真实原文：
   - `babai` — 《现代汉语八百词（增订本）》（虚词、搭配、例句辨析）
   - `yubing818` — 《科技书刊语病剖析：修辞818例》（科技论文语病、防苟简及第 9/11/12 章语篇连贯）
   - `yufaxiuci` — 《语法修辞讲话》（基础语法、句子成分与标点总则）
   - `biaozhun18` — 《科技书刊标准化18讲》（综述综合/立论谋篇/引言结论 p.56/58/67–69 及量、单位、数字、图表、著录原理）

---

## 核心铁律与交付格式

- **问题与证据驱动起草、小白冷读关与七条铁律（`v2.5`）**：起草前先执行**输入三层解耦、投稿正文去痕与原刊微差双轨处理**（严禁将本地 AAM/VoR 核验备忘、试写切片备注、`原图 X / 表 X 原值` 及不影响主结论的原刊内部图文勘误对账句渗入投稿态正文，统一退回后台台账），多物种/多体系综述优先采用**“先保守上游、后按物种纵向贯通”**避免横向切碎，正文关键结果前执行**实验技术路线前置（保留核心条件、删去无关操作碎节）**并协同二维结构图，交付前可启用**零上下文小白读者逐句通读关**；配合七条铁律：① 正面严谨不防御（清除审校说教尾句、冗余退让与连续否定收尾，表格同步去防御）；② 按语境清除第一至**第四代科研/审校 AI 腔、空降评审条文与跨学科“假朋友”误译**（如光生物学 *fluence / fluence rate* 须译「辐照度 / 辐射通量率 / 剂量」而严禁译作易与 `high-throughput` 撞车的「高通量 / 低通量」，保留 `pull-down` 等通行英文实验技术名，还原名词化直译并豁免学科本义）；③ 拆解长定语叠罗汉与虚化动词（不设机械句长配额）；④ 严防语句「苟简」、缺主语/缺宾语、电报压缩词与句间断层，要求**跨方向专词首次附白话/俗名点透、易混短缩写附中文明义、段尾扣回主角**，并执行**表格规范五查与正文-表格不复读**；⑤ 严查虚词、逻辑连词与「减少禁用倍数」；⑥ **学术严谨度红线**；⑦ 标题逻辑与整章删改 7 项全文连锁清查。
- **固定三段式改稿交付与四层诚实核验**：
  1. `### 1. 修改后成稿`：干净、可直接复制的定稿；
  2. `### 2. 逐条修改对照表`：语义改动逐条列示、同类纯机械格式项表末合并（仅真实争议且经 `query_books.py` 核实到原文时附 `《书名》· 词条/讲次 · 第 X 页`）；
  3. `### 3. 待你拍板的存疑处与核验状态`：语义歧义、术语统一与论断强度留给作者决策，并逐项分列「机械预检 / 模型自查 / 已实核来源 / 仍待人工确认」四层状态（无真人参与绝不自称「经人工复核」）。

---

## 快速开始

### 1. 安装 Skill

**Windows（PowerShell）：**
```powershell
git clone https://github.com/Zn-lemon/cn-academic-writing.git
cd cn-academic-writing

# 预览安装（不改文件）
.\install.ps1 -Target antigravity -DryRun

# 安装到全局（升级加 -Force；默认保留本地已建好的 data/ 与 *_index.md）
.\install.ps1 -Target antigravity
.\install.ps1 -Target codex
.\install.ps1 -Target workspace -WorkspacePath "D:\Projects\my-repo"
```

**macOS / Linux：**
```bash
git clone https://github.com/Zn-lemon/cn-academic-writing.git
cd cn-academic-writing

./install.sh --target antigravity --dry-run
./install.sh --target antigravity
./install.sh --target codex
./install.sh --target workspace --workspace /path/to/your-repo
```

### 2. 可选：用自备参考书构建离线书库（BYOB）

1. 将您本人合法获得的参考书 PDF 上传至 Google Drive 的 `MyDrive/cn_academic_writing_ocr/`（推荐命名为 `yubing818.pdf`、`biaozhun18.pdf`、`yufaxiuci.pdf`、`babai.pdf`，亦支持含书名关键字的文件名，支持仅上传部分书）。
2. 在 Google Colab GPU 运行时（推荐 A100 / G4 / L4）打开 [`tools/colab_ocr_cn_books.ipynb`](./tools/colab_ocr_cn_books.ipynb) 全部运行。脚本优先采用 `Qwen/Qwen2.5-VL-7B-Instruct-AWQ` + `vLLM`（支持 bf16 与 `Transformers + SDPA` 自动回退），内置分书定制提示词（滤除手写批注、保留轻声点与上下标、病句原文绝不自动纠错）、每批关闭并 `fsync` 保证 Drive FUSE 实时落盘，完成后打包 `cn_books_ocr.zip` 并自动释放 GPU（`runtime.unassign()`）。
3. 将 `cn_books_ocr.zip` 下载到本地，运行建库脚本写入已安装的 Skill 目录：

```bash
# 可选传入 --pdf-dir 以提取 PDF 内置书签目录（如《修辞818例》三级目录）
python3 tools/build_db.py \
  --input /path/to/cn_books_ocr.zip \
  --out-skill ~/.gemini/config/skills/cn-academic-writing \
  --pdf-dir /path/to/your-pdfs
```

> 如需重新生成 Notebook，可运行 `python3 tools/make_notebook.py`（加 `--book babai` 可生成单书版）。

### 3. 本地检索与验证

```bash
python3 skills/cn-academic-writing/scripts/query_books.py stats
python3 skills/cn-academic-writing/scripts/query_books.py entry "关于" --book babai
python3 skills/cn-academic-writing/scripts/query_books.py search "数值范围" --book biaozhun18
python3 skills/cn-academic-writing/scripts/query_books.py page yubing818 50 --span 0
```

---

## 本地测试与隐私审计

```bash
python3 -m unittest discover -s tests -v
python3 scripts/privacy_audit.py
```

`scripts/privacy_audit.py` 会自动拦截个人路径、邮箱、手机号、密钥/令牌、标准 `"MIT"` manifest 声明、禁止的厂商文件，以及 `.pdf` / `.db` / `.sqlite` / `.sqlite3` / `.jsonl` / `.zip` 等受版权保护或本地数据扩展名。

---

## 协议

本项目采用 **MITNC-1.0** 协议发布，详见 [`LICENSE`](./LICENSE)。向除 Anthropic, PBC 之外的所有人授予 MIT 风格许可。第三方工具与模型（`PyMuPDF`、`vLLM`、`Qwen2.5-VL`）及用户自备参考书仍各自受其原始协议与版权约束。
