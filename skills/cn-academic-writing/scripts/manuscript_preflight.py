#!/usr/bin/env python3
"""Deterministic manuscript preflight and before/after invariant diff checker.

Zero external dependencies (Python 3.9+ stdlib only).

Three-state verdict protocol (backward-compatible extension):
- verdict = "FAIL"            (legacy status="ANOMALY", exit 1): deterministic conflict on
                               reliably aligned numbers, units, stats, citations, Zotero
                               fields, opposite directional polarity, or Copy-mode boundary.
- verdict = "REVIEW_REQUIRED" (legacy status="ANOMALY", exit 1): explicit mechanical
                               abstention on subject/entity/scope shifts, within-sentence
                               quantity order swaps, negation-scope shifts, causal/modal cue
                               changes, quantifier/uniqueness article risks, substantive
                               sentence splits/merges, or Zotero display mismatches.
- verdict = "PASS_MECHANICAL" (legacy status="PASS", exit 0): executed mechanical checks
                               found no anomaly. Does NOT certify full semantic equivalence
                               or all 8 propositional invariants without human/source review.
"""

from __future__ import annotations

import argparse
import difflib
import io
import json
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

EXIT_OK = 0
EXIT_ANOMALY = 1
EXIT_USAGE_OR_IO = 2
EXIT_MIXED_DIR_REJECTED = 3

MECHANICAL_SCOPE_NOTE = (
    "PASS_MECHANICAL confirms only that executed deterministic checks found no anomaly; "
    "it does NOT certify full semantic equivalence, all 8 propositional invariants, or "
    "primary-source accuracy without independent human/Layer-B verification."
)

MANUSCRIPT_EXTENSIONS: frozenset[str] = frozenset(
    {".md", ".docx", ".tex", ".txt", ".rtf"}
)
NON_MANUSCRIPT_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".py",
        ".js",
        ".ts",
        ".mjs",
        ".cjs",
        ".sh",
        ".ps1",
        ".bat",
        ".cmd",
        ".r",
        ".ipynb",
        ".csv",
        ".tsv",
        ".xlsx",
        ".xls",
        ".json",
        ".yaml",
        ".yml",
        ".pdf",
        ".bib",
        ".ris",
        ".csl",
    }
)

# Filename classification regexes mirrored 1:1 from workspace_scanner.py so both scripts
# agree 100% on pure vs. mixed directories.
GOVERNANCE_EXACT_NAMES: frozenset[str] = frozenset(
    {
        "agents.md",
        "writing_rules.md",
        "style_guide.md",
        "author_guidelines.md",
        "guidelines.md",
        "glossary.md",
        "terminology.md",
    }
)

GOVERNANCE_STRICT_RE = re.compile(
    r"(?:^|[_\-\s])("
    r"agents|style[_\-\s]?guide|author[_\-\s]?guidelines?|writing[_\-\s]?rules?"
    r"|glossary|terminology|rubric"
    r")(?:$|[_\-\s\.])"
    r"|(?:写作规范|写作规则|投稿指南|术语表|执行手册|排版标准|格式标准)",
    re.IGNORECASE,
)

NON_MANUSCRIPT_STRICT_RE = re.compile(
    r"(?:^|[_\-\s])("
    r"readme|license|changelog|contributing|security|skill|outline|framework"
    r"|meeting|minutes|transcript|voice|prompt|checklist|todo|handover|scratch"
    r"|template|digest|evidence[_\-\s]?digest"
    r"|excerpts?|reading[_\-\s]?notes?|lab[_\-\s]?(?:notebook|notes?)"
    r"|experiment[_\-\s]?logs?|lit(?:erature)?[_\-\s]?notes?|issue[_\-\s]?list|progress"
    r")(?:$|[_\-\s\.])"
    r"|(?:论文大纲|写作大纲|写作框架|论文框架|综述框架|研究框架|章节框架|内容框架|逻辑框架|提纲|论文骨架|骨架|实施方案"
    r"|会议记录|会议纪要|语音记录|语音转写|实验记录|试验记录|原始记录"
    r"|文献摘录|文献笔记|文献梳理|资料摘录|读书笔记|阅读笔记|摘要汇编|模板"
    r"|进展记录|修改进展|修改记录|问题清单|审稿记录|提示词|检查清单|审核清单"
    r"|工作日志|交接文档|项目规划|实验规划|研究计划|待办|草图)",
    re.IGNORECASE,
)

MANUSCRIPT_HINT_RE = re.compile(
    r"(?:^|[_\-\s])("
    r"manuscript|paper|draft|chapter|chap|sec(?:tion)?|review|article|thesis"
    r"|dissertation|supplement|preprint|introduction|methods|results|discussion"
    r")(?:$|[_\-\s\.\d])"
    r"|(?:正文|初稿|终稿|修改稿|返修稿|手稿|论文|综述|章节|摘要)",
    re.IGNORECASE,
)

GOVERNANCE_NAME_RE = re.compile(
    r"(?:^|[_\-\s])("
    r"rules?|guidelines?|handbook|protocol"
    r")(?:$|[_\-\s\.])"
    r"|(?:规范|规则|术语|手册|指南)",
    re.IGNORECASE,
)

NON_MANUSCRIPT_NAME_RE = re.compile(
    r"(?:^|[_\-\s])("
    r"notes?|log|plan|roadmap"
    r")(?:$|[_\-\s\.])"
    r"|(?:大纲|笔记|摘录|记录|会议|语音|清单|日志|交接|规划|计划)",
    re.IGNORECASE,
)

# Length-preserving Unicode hyphen/minus and non-breaking space normalization
UNICODE_TRANSLATION = str.maketrans(
    {
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
        "\uff0d": "-",
        "\u00a0": " ",
        "\u202f": " ",
        "\u2009": " ",
    }
)

SUPERSCRIPT_MAP = str.maketrans(
    {
        "⁰": "0",
        "¹": "1",
        "²": "2",
        "³": "3",
        "⁴": "4",
        "⁵": "5",
        "⁶": "6",
        "⁷": "7",
        "⁸": "8",
        "⁹": "9",
        "⁻": "-",
        "⁺": "+",
    }
)

# Imaging acronyms and non-metabolomics MSI domain terms that must NOT be misread
# as Metabolomics Standards Initiative (MSI) confidence levels
NON_METABOLOMICS_MSI_RE = re.compile(
    r"\b(?:MALDI-TOF-MSI|MALDI-MSI|AP-SMALDI-MSI|DESI-MSI|LA-ICP-MSI|TOF-SIMS-MSI|SIMS-MSI"
    r"|MSI-(?:H|L|high|low|stable|unstable|positive|negative|status)"
    r"|Sentinel-2\s+MSI)\b"
    r"|(?:mass\s+spectrometry\s+imaging|microsatellite\s+instability"
    r"|multispectral\s+instrument|message\s+signaled\s+interrupts?"
    r"|medium-scale\s+integration)\s*\(\s*MSI\s*\)",
    re.IGNORECASE,
)

# Ambiguous single-digit Level mentions (must not match Level 10)
AMBIGUOUS_LEVEL_RE = re.compile(r"\b(?:MSI\s+)?Level\s*[1-4](?![0-9])\b")

# Unambiguous OCR-corrupted unit tokens (strictly case-sensitive; excludes valid SI 'lm' = lumens!)
# Uses (?![A-Za-z0-9_]) instead of \b so tight Chinese suffixes (e.g. '5 lM后') still match.
OCR_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9_])(\d+(?:,\d{3})*(?:\.\d+)?)\s*("
    r"lmol(?:\s*[·\s]?\s*m(?:\^-?2|⁻?²|-?2)\s*[·\s]?\s*s(?:\^-?1|⁻?¹|-?1))?"
    r"|lL|lM|lg"
    r")(?![A-Za-z0-9_])"
)

# Corrupted / missing-minus-sign or non-standard irradiance/flux compound units (strictly case-sensitive!)
UNALIGNED_COMPOUND_UNIT_RE = re.compile(
    r"(?<![A-Za-z0-9_])(\d+(?:,\d{3})*(?:\.\d+)?)\s*("
    r"(?:μ|µ|u|m)?mol(?:\s+photons)?\s*[·\s]\s*(?:"
    r"m(?:\^2|²|2)\s*[·\s]?\s*s(?:\^-?1|⁻?¹|-?1)(?![A-Za-z0-9_])"
    r"|m(?:\^-2|⁻²|-2)\s*[·\s]?\s*s(?:\^1|¹|1)(?![A-Za-z0-9_])"
    r"|cm(?:\^-?2|⁻?²)\s*[·\s]?\s*min(?:\^-?1|⁻?¹)(?![A-Za-z0-9_])"
    r"|m(?:\^-?2|⁻?²)\s*[·\s]?\s*(?:h|min)(?:\^-?1|⁻?¹)(?![A-Za-z0-9_])"
    r")"
    r"|W/m(?:\^?2|²)/sec(?![A-Za-z0-9_])"
    r")"
)

# Figure/table/panel references masked before single-letter 'd' (day) unit extraction
# so 'Fig. 1 d' or 'Table 2 A' is never misread as a physical duration/unit.
FIGURE_PANEL_REF_RE = re.compile(
    r"\b(?:Fig|Figs|Figure|Figures|Panel|Panels|Table|Tab|Scheme|Plate|Eq|Eqs|Equation)\.?\s*"
    r"S?\d+(?:\.\d+)?(?:\s*[A-Za-z])?(?![A-Za-z0-9_])"
)

_EXP_PAT = r"(?:[⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+|\^[+-]?\d+)"
_INT_OR_DEC_PAT = r"-?(?:\d{1,3}(?:,\d{3})+|\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:\.\d+)?"
_NUM_PAT = (
    rf"(?:-?10{_EXP_PAT}"
    rf"|{_INT_OR_DEC_PAT}(?:\s*(?:×|x|\*)\s*10\^?(?:[+-]?\d+|[⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)|[eE][+-]?\d+)?)"
)
_UNIT_PREFIXED_PAT = (
    r"(?:μ|µ|u|m)?mol(?:\s+photons)?(?:\s*[·\s]\s*m(?:\^-2|⁻²|-2)\s*[·\s]?\s*s(?:\^-1|⁻¹|-1)|/m(?:\^?2|²)/s|/\(m(?:\^?2|²)\s*[·\s\*]\s*s\))"
    r"|(?:μ|µ|u|m|n|p|k)?(?:g|mol)(?:\s*[·\s]\s*(?:g|kg|L|mL)(?:\^-1|⁻¹|-1)|/(?:g|kg|L|mL))(?:\s+(?:FW|DW))?"
    r"|(?:μ|µ|u|m|n|p)M(?![A-Za-z0-9_])"
    r"|(?:μ|µ|u|m|n|p)L(?![A-Za-z0-9_])"
    r"|(?:μ|µ|u|m|n|p|k)mol(?![A-Za-z0-9_])"
    r"|(?:μ|µ|u|m|n|p|k)g(?![A-Za-z0-9_])"
    r"|(?:μ|µ|u|m|n|k|c)m(?![A-Za-z0-9_])"
    r"|°C(?![A-Za-z])"
    r"|%"
    r"|(?:Pa|kPa|MPa|h\^-1|h⁻¹|s\^-1|s⁻¹|min\^-1|min⁻¹|W\s*m\^-2|W\s*m⁻²|kJ\s*m\^-2|kJ\s*m⁻²"
    r"|mW|kW|mJ|kJ|mV|kV|mA|μA|µA|kA|Hz|kHz|MHz|GHz|Gy|Da|kDa|MDa|ppm|ppb|bp|kb|Mb|Gb|rpm|bar|mbar|atm|ms"
    r"|days?|weeks?|wks?|months?|years?|yrs?|hours?|hrs?|hr|minutes?|mins?|min|seconds?|secs?|sec"
    r"|-?fold"
    r"|(?:(?:biological|technical|independent)\s+)?(?:replicates?|samples?|patients?|participants?|subjects?|cohorts?|trials?|plots?|sites?)"
    r")(?![A-Za-z0-9_])"
    r"|W/m(?:\^?2|²)(?!/[A-Za-z])"
    r"|(?:小时|分钟|秒|天|周|个月|年|倍"
    r"|次(?:生物学重复|技术重复|独立重复|重复)?"
    r"|个(?:生物学重复|技术重复|独立重复|重复|样品|样本|处理|群体|位点)"
    r"|株|例|只|组)"
)
_UNIT_SINGLE_PAT = r"(?:mol|M|L|g|m|h|s|d|K|W|J|V)(?![A-Za-z0-9_\^⁻⁺⁰¹²³⁴⁵⁶⁷⁸⁹/])"

# Range physical quantities (strictly case-sensitive!), catching leading bounds in
# trailing-unit ranges such as '10-20 min', '0.6-600 μM', '50 ± 5 μM', '10 to 20 min', '5～10%'.
RANGE_QUANTITY_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(?P<comp>>=|<=|>|<|≥|≤)?"
    r"\s*"
    rf"(?P<num1>{_NUM_PAT})"
    r"\s*(?P<sep>-|~|～|±|\bto\b)\s*"
    rf"(?P<num2>{_NUM_PAT})"
    r"(?:"
    rf"\s*(?P<unit_prefixed>{_UNIT_PREFIXED_PAT})"
    rf"|\s+(?P<unit_single>{_UNIT_SINGLE_PAT})"
    r")"
)

# Standard single physical quantities (strictly case-sensitive!)
# Single-letter units require preceding whitespace so "Fig. 1d", "Fig. 1A", "Table 2B" never match.
# Trailing (?![A-Za-z0-9_]) ensures tight CJK units like "处理 5 μM后" match accurately.
QUANTITY_RE = re.compile(
    r"(?<![A-Za-z0-9_])"
    r"(?P<comp>>=|<=|>|<|≥|≤)?"
    r"\s*"
    rf"(?P<num>{_NUM_PAT})"
    r"(?:"
    rf"\s*(?P<unit_prefixed>{_UNIT_PREFIXED_PAT})"
    rf"|\s+(?P<unit_single>{_UNIT_SINGLE_PAT})"
    r")"
)

# Standalone comparator + number tokens (e.g., ">= 2,500 articles" or ">= 2 500 篇")
COMPARATOR_NUM_RE = re.compile(
    rf"(?<![A-Za-z0-9_])(?P<comp>>=|<=|>|<|≥|≤)\s*(?P<num>{_NUM_PAT})"
)

# Standalone statistical / sample-size claims & unitless ± ranges (normalized symmetrically)
# Scientific-notation P-values MUST precede plain decimals so 'P = 0.5e-3' is never truncated to 'P = 0.5'.
STAT_CLAIM_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:"
    r"[nN]\s*=\s*(?:\d{1,3}(?:,\d{3})+|\d{1,3}(?:[ \u00a0]\d{3})+|\d+)"
    r"|[pP]\s*[<>=≤≥]\s*(?:\d+(?:\.\d+)?(?:[eE][+-]?\d+|\s*(?:×|x|\*)\s*10\^?(?:[+-]?\d+|[⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+))|10(?:[⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+|\^[+-]?\d+)|0?\.\d+)"
    r"|(?:AUROC|AUC)\s*(?:of\s*)?\d+\.\d+"
    r"|\d+\.\d+\s*(?:SD|SE|SEM|IQR)(?![A-Za-z0-9_])"
    r"|\d+(?:\.\d+)?%\s*CI(?![A-Za-z0-9_])"
    r"|(?:[rR]|R\^?2|R²|OR|HR|RR)\s*=\s*-?\d+(?:\.\d+)?"
    r"|\d+(?:\.\d+)?-year(?![A-Za-z0-9_])"
    r"|-?(?:\d{1,3}(?:,\d{3})+|\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:\.\d+)?\s*±\s*(?:\d{1,3}(?:,\d{3})+|\d{1,3}(?:[ \u00a0]\d{3})+|\d+)(?:\.\d+)?"
    r")"
)

# Standalone decimal values (preserves leading minus sign to catch sign flips like -2.5 -> 2.5
# while avoiding treating range separators like 0.6-0.8 as negative second bounds).
DECIMAL_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9_\.])(?:(?<!\d)-)?\d+\.\d+(?![A-Za-z0-9_\.])"
)

# Citation patterns: LaTeX \cite[...]{k1,k2}, Pandoc [@k1; @k2], bare {k1,k2},
# numeric bracket citations [1] / [1, 2] / [2-4] / ［1］, and EN/ZH narrative + parenthetical author-year.
CITE_KEY_TOKEN_STR = r"[A-Za-z][A-Za-z0-9_:\-]{1,40}"
CITE_KEY_TOKEN_RE = re.compile(rf"^{CITE_KEY_TOKEN_STR}$")
CITE_LATEX_RE = re.compile(
    r"\\(?:no)?(?:foot|text|paren|auto|full|super|smart)?cite[a-z]*\*?"
    r"((?:\s*\[[^\]]*\])*)\s*\{([^}]+)\}"
)
LATEX_MULTIARG_MACRO_RE = re.compile(
    r"\\(?:d?t?frac|binom|textcolor|colorbox|overset|underset|stackrel|href|"
    r"multicolumn|multirow|setcounter|addtocounter|(?:re)?newcommand|"
    r"DeclareMathOperator)\*?(?:\s*\[[^\]]*\])*(?:\s*\{[^{}]*\}){2,3}"
)
LATEX_MACRO_BRACE_RE = re.compile(r"\\[A-Za-z@]+\*?(?:\s*\[[^\]]*\])*\s*\{[^{}]*\}")
CITE_PANDOC_RE = re.compile(rf"\[@({CITE_KEY_TOKEN_STR})\]")
CITE_PANDOC_BLOCK_RE = re.compile(
    rf"\[([^\[\]]*(?:(?<=\[)|[\s;\-])@{CITE_KEY_TOKEN_STR}[^\[\]]*)\]"
)
CITE_PANDOC_KEY_RE = re.compile(
    rf"(?:(?<=^)|(?<=[\s;(\[,]))(-?)@({CITE_KEY_TOKEN_STR})"
)
CITE_BRACE_RE = re.compile(
    rf"\{{(\s*{CITE_KEY_TOKEN_STR}(?:\s*[,，;；]\s*{CITE_KEY_TOKEN_STR})*\s*)\}}"
)
MALFORMED_BRACE_CITE_RE = re.compile(
    rf"\{{(\s*{CITE_KEY_TOKEN_STR}\s*[,，;；][^{{}}]{{0,120}})\}}"
)
INLINE_CODE_SPAN_RE = re.compile(r"`[^`\n]+`")
APPROX_NUM_SPAN_RE = re.compile(
    rf"(?<![A-Za-z0-9_])"
    rf"({_NUM_PAT})"
    r"(?:\s*(?:亿|万|千|百))?"
    rf"(?:\s*(?:[～~\u2013\u2014\-]|至)\s*({_NUM_PAT})(?:\s*(?:亿|万|千|百))?)?"
    r"(?![0-9_])(?!\.\d)"
)
APPROX_PREFIX_RE = re.compile(
    r"(?:(?<![制契合条节预签邀违履])(?:大约|约莫|约有|约达|约占|约为|约|将近|近乎|近)"
    r"|[~≈]"
    r"|(?i:\b(?:approximately|approx\.?|roughly|about|around|nearly|circa|ca\.?)))\s*$"
)
APPROX_SUFFIX_RE = re.compile(
    r"^(?:\s*(?:亿|万|千|百|个|项|篇|例|倍|年|月|日|天|d|h|min|s|%|[a-zA-Zμµ]+)?){0,2}\s*(?:左右|上下|余)"
)
APPROX_NON_MEASUREMENT_PREFIX_RE = re.compile(
    r"(?:第|(?i:\b(?:fig\.?|figure|table|section|sec\.?|chapter|ch\.?|p\.|pp\.|eq\.?|panel)))\s*$"
)
CITE_NUMERIC_RE = re.compile(
    r"(?<!\\)[\[\uff3b](\d{1,4}(?:\s*[-,，]\s*\d{1,4})*)[\]\uff3d](?!\s*[\(:])"
)
CITE_AUTHOR_YEAR_EN_NARR_RE = re.compile(
    r"\b(?P<a1>[A-Z][A-Za-z\-]{1,30})"
    r"(?:(?P<etal>\s+et\s+al\.)|\s+(?:and|&)\s+(?P<a2>[A-Z][A-Za-z\-]{1,30}))?"
    r"\s*\(\s*(?P<year>(?:19|20)\d{2}[a-z]?)(?:\s*[,:]\s*(?P<loc>[^()]{1,40}))?\s*\)"
)
CITE_AUTHOR_YEAR_ZH_NARR_RE = re.compile(
    r"(?P<a1>[\u4e00-\u9fff]{2,4}|[A-Z][A-Za-z\-]{1,30})"
    r"(?:(?P<etal>\s*等)|\s*(?:和|与)\s*(?P<a2>[\u4e00-\u9fff]{2,4}|[A-Z][A-Za-z\-]{1,30}))?"
    r"\s*[（(]\s*(?P<year>(?:19|20)\d{2}[a-z]?)(?:\s*[,，:：]\s*(?P<loc>[^()（）]{1,40}))?\s*[）)]"
)
CITE_PAREN_BLOCK_RE = re.compile(r"[（(]([^()（）]{4,260})[）)]")
CITE_AUTHOR_YEAR_EN_ITEM_RE = re.compile(
    r"\b(?P<a1>[A-Z][A-Za-z\-]{1,30})"
    r"(?:(?P<etal>\s+et\s+al\.)|\s+(?:and|&)\s+(?P<a2>[A-Z][A-Za-z\-]{1,30}))?"
    r"\s*,\s*(?P<year>(?:19|20)\d{2}[a-z]?)\b"
)
CITE_AUTHOR_YEAR_ZH_ITEM_RE = re.compile(
    r"(?P<a1>[\u4e00-\u9fff]{2,4})"
    r"(?:(?P<etal>\s*等)|\s*(?:和|与|、)\s*(?P<a2>[\u4e00-\u9fff]{2,4}))?"
    r"\s*[,，]\s*(?P<year>(?:19|20)\d{2}[a-z]?)"
)
_EN_CITE_STOPWORDS: frozenset[str] = frozenset(
    {
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
        "table",
        "figure",
        "fig",
        "section",
        "chapter",
        "since",
        "until",
        "from",
        "during",
        "between",
        "in",
        "by",
        "copyright",
        "version",
        "see",
        "circa",
        "approx",
        "model",
        "data",
        "study",
        "trial",
        "phase",
        "series",
    }
)
_ZH_CITE_STOPWORDS: frozenset[str] = frozenset(
    {
        "报道",
        "研究",
        "结果",
        "显示",
        "表明",
        "数据",
        "统计",
        "年度",
        "截至",
        "年间",
        "标准",
        "指南",
        "文献",
        "论文",
        "版本",
        "摘要",
        "发表",
        "发布",
        "修订",
        "更新",
    }
)

# Tightened meta-quote detector (catches leftover audit instructions / forbidden-alias notes)
META_QUOTE_CUE_RE = re.compile(
    r"(?:\b(?:forbidden\s+alias|do\s+not\s+use\s+the\s+term|banned\s+term|rule\s+check\s+example)\b"
    r"|禁用别名|禁例引述|禁止使用术语|规则示例)",
    re.IGNORECASE,
)

# Negation tokens (English + Chinese), guarding "not only" / "不仅/不但/非但" separately
NOT_ONLY_RE = re.compile(r"\bnot\s+only\b|不仅|不但|非但", re.IGNORECASE)
NEGATION_RE = re.compile(
    r"\b(?:no|not|without|lacks?|lacking|never|neither|nor|none|nothing"
    r"|cannot|can't|won't|wouldn't|shouldn't|couldn't|don't|doesn't|didn't"
    r"|isn't|aren't|wasn't|weren't|hasn't|haven't|hadn't"
    r"|absent|unable|unlikely|fail(?:s|ed)?\s+to)\b"
    r"|并未|并不|并非|并无|尚未|尚无|毫无|仍未|暂未|均未|均不|绝未|绝不|绝非|而非|没有"
    r"|不显著|不影响|不抑制|不促进|不提高|不升高|不降低|不增加|不减少|不改变|不存在|不具有|不一致|不适用|不支持|不含|不依赖|不可|不能|不会|不是"
    r"|不调节|不诱导|不引发|不引起|不导致|不触发|不改善|不产生|不发生|不形成|不呈现|不表达|不积累|不受|不再|不足以|不致|不相关|不关联|不伴随|不完全"
    r"|没能|没见|没发现|没改变|没影响|没提高|没升高|没降低|没增加|没减少|没促进|没抑制|没变化|没出现|没调节|没诱导|没引发|没改善"
    r"|(?<!不)(?:无关|无关联|无显著|无差异|无明显|无变化|无活性|无影响|无作用|无效果|无法|无助于)"
    r"|缺乏|缺失"
    r"|未(?![来央时免])",
    re.IGNORECASE,
)

# Unified directional polarity patterns (catches cross-family flips like increased -> inhibited)
POSITIVE_DIR_RE = re.compile(
    r"\b(?:increas(?:e|ed|es|ing)|ris(?:e|en|es|ing)|elevat(?:e|ed|es|ing)"
    r"|higher|greater|more\s+than"
    r"|upregulat(?:e|ed|es|ing)|activat(?:e|ed|es|ing)|promot(?:e|ed|es|ing)"
    r"|enhanc(?:e|ed|es|ing)|boost(?:ed|s|ing)?|stimulat(?:e|ed|es|ing))\b"
    r"|上升|增加|升高|提高|增长|提升|加剧|高于|多于|上调|激活|促进|增强",
    re.IGNORECASE,
)
NEGATIVE_DIR_RE = re.compile(
    r"\b(?:decreas(?:e|ed|es|ing)|declin(?:e|ed|es|ing)|reduc(?:e|ed|es|ing)|drop(?:ped|s|ping)?"
    r"|lower(?:ed|s|ing)?|less\s+than|fewer"
    r"|downregulat(?:e|ed|es|ing)|inhibit(?:s|ed|ing)?|repress(?:es|ed|ing)?"
    r"|suppress(?:es|ed|ing)?|diminish(?:ed|es|ing)?|attenuat(?:e|ed|es|ing))\b"
    r"|下降|减少|降低|减弱|削弱|缩减|缓解|低于|少于|下调|抑制|阻遏",
    re.IGNORECASE,
)

# Layer-A explicit abstention cues (ALWAYS route to REVIEW_REQUIRED, never hard FAIL)
CORRELATIONAL_CUE_RE = re.compile(
    r"\b(?:associated\s+with|correlat(?:e|es|ed|ing)\s+with|linked\s+(?:to|with)|relat(?:e|es|ed)\s+to|co-occur(?:s|red|ring)?\s+with)\b"
    r"|相关|关联|伴随|有关(?![研文报部资人方问内规标])",
    re.IGNORECASE,
)
CAUSAL_CUE_RE = re.compile(
    r"\b(?:caus(?:e|es|ed|ing)|drove|driv(?:e|es|en|ing)|induc(?:e|es|ed|ing)"
    r"|trigger(?:s|ed|ing)?|determin(?:e|es|ed|ing)|mediat(?:e|es|ed|ing)"
    r"|govern(?:s|ed|ing)?|regulat(?:e|es|ed|ing)|result(?:s|ed|ing)?\s+in|led\s+to|lead(?:s|ing)?\s+to)\b"
    r"|导致|引起|驱动|决定|诱导|引发|致使|造成|诱发|触发",
    re.IGNORECASE,
)

HEDGE_CUE_RE = re.compile(
    r"(?:\bmay\b(?!\s+\d))"
    r"|\b(?:might|could|would|suggest(?:s|ed|ing)?|indicat(?:e|es|ed|ing)|appear(?:s|ed|ing)?\s+to"
    r"|seem(?:s|ed|ing)?\s+to|likely|unlikely|possibly|potentially|probably"
    r"|tend(?:s|ed|ing)?\s+to|consistent\s+with|putative|preliminary)\b"
    r"|可能|提示|倾向于|或许|初步|推测|似乎",
    re.IGNORECASE,
)
BOOSTER_CUE_RE = re.compile(
    r"\b(?:prov(?:e|es|ed|en|ing)|establish(?:es|ed|ing)?|confirm(?:s|ed|ing)?"
    r"|demonstrat(?:e|es|ed|ing)|conclusively|definitively|definitely"
    r"|undoubtedly|certainly|always|never)\b"
    r"|证实|证明|确定|明确证实|必然",
    re.IGNORECASE,
)

# High-risk quantifier & uniqueness determiner shifts (Wall R2-02)
QUANTIFIER_RISK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("a_few", re.compile(r"\ba\s+few\b", re.IGNORECASE)),
    ("bare_few", re.compile(r"(?<!\ba\s)(?<!\bthe\s)\bfew\b", re.IGNORECASE)),
    ("a_little", re.compile(r"\ba\s+little\b", re.IGNORECASE)),
    ("bare_little", re.compile(r"(?<!\ba\s)(?<!\bthe\s)\blittle\b", re.IGNORECASE)),
    (
        "only",
        re.compile(r"(?<!\bnot\s)\bonly\b|(?<!不)仅|只(?:有|在|见)", re.IGNORECASE),
    ),
    ("all_every", re.compile(r"\b(?:all|every)\b|所有|全部", re.IGNORECASE)),
    ("most", re.compile(r"\bmost\b|大多数|多数", re.IGNORECASE)),
    ("some_several", re.compile(r"\b(?:some|several)\b|部分|若干", re.IGNORECASE)),
)

UNIQUENESS_ARTICLE_RE = re.compile(
    r"\b(?P<art>a|an|one|the)\s+"
    r"(?:(?:[a-z][a-z0-9\-]{1,22})\s+){0,2}?"
    r"(?P<target>"
    r"(?:primary|main|sole|only|key|major|dominant|principal|causal|rate-limiting|first)"
    r"(?:\s+[a-z][a-z\-]{2,20})?"
    r"|(?:endpoint|mechanism|driver|pathway|cause|regulator|determinant)"
    r")\b",
    re.IGNORECASE,
)

# Scientific entity / experimental-group / subject / scope anchors for subject-swap &
# organism/condition-substitution detection (routes to REVIEW_REQUIRED).
ENTITY_GROUP_RE = re.compile(
    r"\b(?:Group|Cohort|Arm|Treatment|Site|Line|Cluster|Strain|Sample)\s+[A-Z0-9][A-Za-z0-9\-]*\b"
    r"|(?<![A-Za-z0-9_])(?:[A-Z]\s*组|[甲乙丙丁]\s*组)"
    r"|(?<![\u4e00-\u9fff])[甲乙丙丁](?![基醇醛酸烷状壳胺酯烯酰醚酮二]|氨酸)"
    r"(?=组|类|型|方|项|样|株|系|可能|确定|显著|升高|降低|增加|减少|上升|下降|[,，、；\s]|$)"
)
# Maps lowercase term -> (ontological_category, canonical_label) so cross-category
# modifier fronting ("root biomass in Arabidopsis" -> "In Arabidopsis, root biomass")
# never false-triggers while substitutions and same-category peer swaps are caught.
ENTITY_BIOLOGY_MAP: dict[str, tuple[str, str]] = {
    "mouse": ("organism", "mouse"),
    "mice": ("organism", "mouse"),
    "rat": ("organism", "rat"),
    "rats": ("organism", "rat"),
    "human": ("organism", "human"),
    "humans": ("organism", "human"),
    "patient": ("organism", "patient"),
    "patients": ("organism", "patient"),
    "participant": ("organism", "participant"),
    "participants": ("organism", "participant"),
    "adult": ("stage_sex", "adult"),
    "adults": ("stage_sex", "adult"),
    "juvenile": ("stage_sex", "juvenile"),
    "juveniles": ("stage_sex", "juvenile"),
    "infant": ("stage_sex", "infant"),
    "infants": ("stage_sex", "infant"),
    "child": ("stage_sex", "child"),
    "children": ("stage_sex", "child"),
    "male": ("stage_sex", "male"),
    "males": ("stage_sex", "male"),
    "female": ("stage_sex", "female"),
    "females": ("stage_sex", "female"),
    "seedling": ("stage_sex", "seedling"),
    "seedlings": ("stage_sex", "seedling"),
    "root": ("tissue", "root"),
    "roots": ("tissue", "root"),
    "leaf": ("tissue", "leaf"),
    "leaves": ("tissue", "leaf"),
    "shoot": ("tissue", "shoot"),
    "shoots": ("tissue", "shoot"),
    "stem": ("tissue", "stem"),
    "stems": ("tissue", "stem"),
    "liver": ("tissue", "liver"),
    "brain": ("tissue", "brain"),
    "kidney": ("tissue", "kidney"),
    "heart": ("tissue", "heart"),
    "lung": ("tissue", "lung"),
    "blood": ("tissue", "blood"),
    "serum": ("tissue", "serum"),
    "plasma": ("tissue", "plasma"),
    "wt": ("arm", "wild-type"),
    "wild-type": ("arm", "wild-type"),
    "wildtype": ("arm", "wild-type"),
    "mutant": ("arm", "mutant"),
    "mutants": ("arm", "mutant"),
    "knockout": ("arm", "knockout"),
    "mock": ("arm", "mock"),
    "placebo": ("arm", "placebo"),
    "untreated": ("arm", "untreated"),
    "control": ("arm", "control"),
    "controls": ("arm", "control"),
    "in vivo": ("setting", "in vivo"),
    "in vitro": ("setting", "in vitro"),
    "ex vivo": ("setting", "ex vivo"),
    "in silico": ("setting", "in silico"),
    "arabidopsis": ("organism", "arabidopsis"),
    "drosophila": ("organism", "drosophila"),
    "zebrafish": ("organism", "zebrafish"),
    "yeast": ("organism", "yeast"),
    "bryophyte": ("organism", "bryophyte"),
    "bryophytes": ("organism", "bryophyte"),
    "moss": ("organism", "moss"),
    "mosses": ("organism", "moss"),
    "liverwort": ("organism", "liverwort"),
    "liverworts": ("organism", "liverwort"),
    "marchantia": ("organism", "marchantia"),
    "physcomitrium": ("organism", "physcomitrium"),
    "小鼠": ("organism", "zh:小鼠"),
    "大鼠": ("organism", "zh:大鼠"),
    "人类": ("organism", "zh:人类"),
    "患者": ("organism", "zh:患者"),
    "受试者": ("organism", "zh:受试者"),
    "成年": ("stage_sex", "zh:成年"),
    "幼苗": ("stage_sex", "zh:幼苗"),
    "野生型": ("arm", "zh:野生型"),
    "突变体": ("arm", "zh:突变体"),
    "对照组": ("arm", "zh:对照组"),
    "空白对照": ("arm", "zh:空白对照"),
    "体内": ("setting", "zh:体内"),
    "体外": ("setting", "zh:体外"),
    "拟南芥": ("organism", "zh:拟南芥"),
    "苔藓": ("organism", "zh:苔藓"),
    "小立碗藓": ("organism", "zh:小立碗藓"),
    "地钱": ("organism", "zh:地钱"),
}
_EN_BIO_TERMS = sorted(
    (k for k in ENTITY_BIOLOGY_MAP if k.isascii()), key=len, reverse=True
)
_ZH_BIO_TERMS = sorted(
    (k for k in ENTITY_BIOLOGY_MAP if not k.isascii()), key=len, reverse=True
)
ENTITY_BIOLOGY_RE = re.compile(
    r"\b(?:"
    + "|".join(re.escape(k) for k in _EN_BIO_TERMS)
    + r")\b|(?:"
    + "|".join(re.escape(k) for k in _ZH_BIO_TERMS)
    + r")",
    re.IGNORECASE,
)

# Technical gene/protein/reagent/single-letter identifiers for parallel-subject swap checks
_TECH_ID_STOP: frozenset[str] = frozenset(
    {
        "IN",
        "ON",
        "AT",
        "BY",
        "TO",
        "OF",
        "OR",
        "AND",
        "THE",
        "FOR",
        "AS",
        "AN",
        "WE",
        "IT",
        "IS",
        "BE",
        "NO",
        "NOT",
        "IF",
        "VS",
        "SD",
        "SE",
        "SEM",
        "IQR",
        "CI",
        "HR",
        "RR",
        "AUC",
        "AUROC",
        "MSI",
        "FW",
        "DW",
        "PH",
        "UV",
        "WT",
        "KO",
        "OE",
        "DNA",
        "RNA",
        "MRNA",
        "CDNA",
        "PCR",
        "QPCR",
        "HPLC",
        "GC",
        "MS",
        "LC",
        "NMR",
        "ELISA",
        "ANOVA",
        "USA",
        "UK",
        "EU",
        "NIH",
        "NSF",
        "WHO",
        "FIG",
        "TAB",
        "EQ",
        "REF",
        "VOL",
        "II",
        "III",
        "IV",
        "VI",
    }
)
_TECH_ID_RE = re.compile(
    r"(?<![A-Za-z0-9_\-])(?:"
    r"[A-Z][A-Za-z0-9\-]*\d[A-Za-z0-9\-]*"
    r"|[A-Z]{2,5}(?![a-z])"
    r"|[A-Z](?=\s+(?:accumulated|received|showed|had|exhibited|increased|decreased"
    r"|was|were|is|are|reached|yielded|produced|contained|expressed|displayed"
    r"|maintained|retained|lost|gained|may|might|definitely|significantly))"
    r")(?![A-Za-z0-9_])"
)
_DIGIT_TECH_ID_RE = re.compile(
    r"(?<![A-Za-z0-9_\-])[A-Z][A-Za-z0-9\-]*\d[A-Za-z0-9\-]*(?![A-Za-z0-9_])"
)

# Clause splitter for per-clause polarity/negation/causal/modality/quantifier checks.
# Stage 1 splits on strong punctuation/contrast delimiters (protecting thousands commas
# like 2,500 while splitting year/number commas like "In 2020, ...", and preserving
# negative contrast cues like "without", "而非", "而不是" inside the second clause).
# Stage 2 selectively splits bare "and" only when coordinating predicates/clauses rather
# than simple noun phrases ("Biomass and yield", "root and shoot biomass").
_EN_STRONG_CLAUSE_CONJ = (
    r"\b(?:whereas|while|but|although|though|however|rather\s+than|instead\s+of|as\s+opposed\s+to)\b"
    r"|(?<!not\s)\byet\b"
)
_EN_AFTER_PUNCT_CONJ = rf"(?:{_EN_STRONG_CLAUSE_CONJ}|\band\b)"
_ZH_AFTER_PUNCT_CONJ = (
    r"并且|而且|但是|然而|反而|不过|而是|同时|从而|进而"
    r"|(?<![暂尚苟姑况权聊])且"
    r"|(?<![并非岂何无不])但(?![凡愿书])"
    r"|(?<![然从进因继转反时偶故俄幸既随言])而(?![已言非后外今立喻]|不是)"
    r"|(?<![合兼一归吞火双稠邻间对顺反相])并(?![不未非无列行发存集入排重举称联肩蒂驾网购线用服置合流管生指殖苯环吞轨进])"
    r"|(?<![冷退忘推失了抛拒除省免销删去消回难])却(?![步之])"
)
_ZH_STANDALONE_CONJ = (
    r"并且|而且|但是|然而|而是|从而"
    r"|(?<![暂尚苟姑况权聊])且"
    r"|(?<![并非岂何无不])但(?![凡愿书])"
    r"|(?<![然从进因继转反时偶故俄幸既随言])而(?![已言非后外今立喻]|不是)"
    r"|(?<![合兼一归吞火双稠邻间对顺反相])并(?![不未非无列行发存集入排重举称联肩蒂驾网购线用服置合流管生指殖苯环吞轨进])"
    r"|(?<![冷退忘推失了抛拒除省免销删去消回难])却(?![步之])"
)
CLAUSE_SPLIT_RE = re.compile(
    rf"\s*(?:"
    rf"(?:(?<!\d),|,(?!\d)|;|，|；)(?:\s*(?:{_EN_AFTER_PUNCT_CONJ}|{_ZH_AFTER_PUNCT_CONJ}))*"
    rf"|(?:{_EN_STRONG_CLAUSE_CONJ}|{_ZH_STANDALONE_CONJ})"
    rf")\s*"
    r"|(?<=[\u4e00-\u9fff0-9A-Za-z%])\s*(?=而非|而不是)",
    re.IGNORECASE,
)
_BARE_AND_RE = re.compile(r"\s+\band\b\s+", re.IGNORECASE)
_CONTRAST_WITHOUT_RE = re.compile(r"(?<=\S)\s+(?=\bwithout\b)", re.IGNORECASE)
_EN_CLAUSE_PREDICATE_RE = re.compile(
    r"\b(?:was|were|is|are|has|have|had|did|does|do|can|could|will|would|should|must"
    r"|alter(?:s|ed)?|chang(?:e[ds]?)|affect(?:s|ed)?|modif(?:y|ies|ied)|improv(?:e[ds]?)"
    r"|cut|cuts|curb(?:s|ed)?|show(?:s|ed|n)?|exhibit(?:s|ed)?|display(?:s|ed)?"
    r"|produc(?:e[ds]?)|generat(?:e[ds]?)|remain(?:s|ed)?|differ(?:s|ed)?|respond(?:s|ed)?"
    r"|grow(?:s)?|grew|surviv(?:e[ds]?)|accumulat(?:e[ds]?)|receiv(?:e[ds]?)|occur(?:s|red)?"
    r"|express(?:es|ed)?|contain(?:s|ed)?|reach(?:es|ed)?|yield(?:s|ed)|maintain(?:s|ed)?"
    r"|prevent(?:s|ed)?|block(?:s|ed)?|restor(?:e[ds]?)|rescu(?:e[ds]?)|impair(?:s|ed)?"
    r"|abolish(?:es|ed)?|revers(?:e[ds]?)|accelerat(?:e[ds]?)|amplif(?:y|ies|ied))\b",
    re.IGNORECASE,
)
_ZH_NEG_PREFIX_STRIP_RE = re.compile(
    r"并未|并不|并非|并无|尚未|尚无|毫无|仍未|暂未|均未|均不|绝未|绝不|绝非|而非|没有"
    r"|不仅|不但|非但|缺乏|缺失|无法|未(?![来央时免])|不|无|没"
)
_EN_SHINGLE_STOP: frozenset[str] = frozenset(
    {
        "the",
        "an",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "by",
        "with",
        "from",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "do",
        "does",
        "did",
        "has",
        "have",
        "had",
        "this",
        "that",
        "these",
        "those",
        "its",
        "their",
        "our",
        "we",
        "it",
        "and",
    }
)
_ZH_SHINGLE_STOP: frozenset[str] = frozenset(
    {
        "的",
        "了",
        "地",
        "得",
        "在",
        "于",
        "与",
        "和",
        "及",
        "为",
        "被",
        "将",
        "把",
        "对",
        "向",
        "从",
        "由",
        "其",
        "该",
        "此",
        "这",
        "那",
    }
)

# Contextual promotional / empty evaluative word hints (checked sentence/clause-by-clause on diffs only)
PROMOTIONAL_WORDS_RE = re.compile(
    r"\b(?:pivotal|transformative|groundbreaking|seamlessly|robustly|underscore[ds]?|tapestry|delve[ds]?|testament|revolutionary|unprecedented)\b",
    re.IGNORECASE,
)

QUOTED_SPAN_RE = re.compile(r'"[^"]*"|“[^”]*”')

# Abbreviations that should not trigger English sentence splitting
ABBREV_END_RE = re.compile(
    r"(?:\b(?:Fig|Figs|Tab|Table|Eq|Eqs|Ref|Refs|Dr|Mr|Ms|Mrs|Prof|St|No|Vol|vs|al|cf|ca|approx|sp|spp|p|pp)"
    r"|\b(?:e\.g|i\.e)"
    r"|\b[A-Z])\.$"
)

# RTF destination groups whose contents are metadata/formatting rather than manuscript prose
RTF_SKIP_DESTINATIONS: frozenset[str] = frozenset(
    {
        "fonttbl",
        "colortbl",
        "stylesheet",
        "info",
        "pict",
        "object",
        "header",
        "footer",
        "headerl",
        "headerr",
        "headerf",
        "footerl",
        "footerr",
        "footerf",
        "listtable",
        "listoverridetable",
        "revtbl",
        "rsidtbl",
        "generator",
        "datastore",
        "themedata",
        "colorschememapping",
        "latentstyles",
        "mmathPr",
        "xmlnstbl",
    }
)


@dataclass(frozen=True)
class CitationGroup:
    start: int
    end: int
    kind: str  # latex | pandoc | brace | numeric | author_year_en | author_year_zh | author_year_paren
    raw: str
    items: tuple[
        tuple[str, str], ...
    ]  # ((canonical_key, normalized_item_locator), ...)
    group_locator: str = ""


@dataclass(frozen=True)
class Finding:
    code: str
    severity: str  # "FAIL" or "REVIEW_REQUIRED"
    file: str
    line: int
    detail: str
    snippet: str = ""


@dataclass(frozen=True)
class ZoteroCitationField:
    part: str
    index: int
    citation_id: str
    item_keys: tuple[str, ...]
    plain_citation: str
    display_text: str
    valid_json: bool
    parse_error: str = ""


@dataclass(frozen=True)
class DocxZoteroReport:
    citations: tuple[ZoteroCitationField, ...]
    bibl_count: int
    corruptions: tuple[str, ...]
    zotero_pref_detected: bool = False


def _configure_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")


def compute_verdict(findings: list[Finding]) -> tuple[str, str]:
    """Return (verdict, legacy_status) from findings list."""
    if any(f.severity == "FAIL" for f in findings):
        return "FAIL", "ANOMALY"
    if any(f.severity == "REVIEW_REQUIRED" for f in findings):
        return "REVIEW_REQUIRED", "ANOMALY"
    return "PASS_MECHANICAL", "PASS"


def normalize_unicode(text: str) -> str:
    """Normalize Unicode dashes/minuses and non-breaking spaces without losing line structure."""
    return text.translate(UNICODE_TRANSLATION)


def canonicalize_unit(raw_unit: str) -> str:
    """Normalize equivalent syntactic spellings of a physical unit while preserving scale & sign."""
    u = raw_unit.strip()
    u = u.replace("µ", "μ")
    u = re.sub(
        r"\bu(?=mol(?![A-Za-z0-9_])|M(?![A-Za-z0-9_])|L(?![A-Za-z0-9_])|g(?![A-Za-z0-9_])|m(?![A-Za-z0-9_]))",
        "μ",
        u,
    )
    u = re.sub(r"\s+photons\s+", " ", u)

    def _sup_repl(match: re.Match[str]) -> str:
        converted = match.group(0).translate(SUPERSCRIPT_MAP)
        return "^" + converted

    u = re.sub(r"[⁻⁺⁰¹²³⁴⁵⁶⁷⁸⁹]+", _sup_repl, u)
    u = re.sub(r"/\(m\^?2\s*[·\s\*]\s*s\)", " m^-2 s^-1", u)
    u = re.sub(r"/m\^?2/s(?![A-Za-z0-9_])", " m^-2 s^-1", u)
    u = re.sub(r"/m\^?2(?![A-Za-z0-9_])", " m^-2", u)
    u = re.sub(r"/(g|kg|L|mL)(?![A-Za-z0-9_])", r" \1^-1", u)
    u = u.replace("·", " ")
    u = re.sub(r"\bm-2(?![A-Za-z0-9_])", "m^-2", u)
    u = re.sub(r"\bs-1(?![A-Za-z0-9_])", "s^-1", u)
    u = re.sub(r"\s+", " ", u).strip()
    # Canonicalize equivalent spelled-out duration/fold spellings without altering scale
    _unit_aliases = {
        "day": "d",
        "days": "d",
        "hour": "h",
        "hours": "h",
        "hr": "h",
        "hrs": "h",
        "minute": "min",
        "minutes": "min",
        "mins": "min",
        "second": "s",
        "seconds": "s",
        "sec": "s",
        "secs": "s",
        "week": "wk",
        "weeks": "wk",
        "wks": "wk",
        "month": "month",
        "months": "month",
        "year": "yr",
        "years": "yr",
        "yrs": "yr",
        "-fold": "fold",
        "fold": "fold",
    }
    if u in _unit_aliases:
        return _unit_aliases[u]
    # Normalize plural '-s' on English experimental count nouns so ESL grammar fixes
    # ("3 sample" -> "3 samples") pass while value/qualifier changes ("3 biological" -> "3 technical") fail.
    u = re.sub(
        r"\b(replicate|sample|patient|participant|subject|cohort|trial|plot|site)s\b$",
        r"\1",
        u,
    )
    return u


def canonicalize_number(raw_num: str) -> str:
    """Normalize thousand separators (comma/space), standalone powers, and multiplication sign."""
    n = raw_num.replace(",", "").replace("\u00a0", " ").strip()
    while re.search(r"(\d) (\d{3})(?!\d)", n):
        n = re.sub(r"(\d) (\d{3})(?!\d)", r"\1\2", n)
    n = re.sub(r"\s*(?:×|x|\*)\s*10\^?", "e", n)
    m_pow = re.fullmatch(
        r"(-?)10(?:\^([+-]?\d+)|([⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+))",
        n,
    )
    if m_pow:
        sign = m_pow.group(1)
        exp = (m_pow.group(2) or m_pow.group(3) or "").translate(SUPERSCRIPT_MAP)
        return f"{sign}1e{exp}"
    n = n.translate(SUPERSCRIPT_MAP)
    return n


def canonicalize_stat_claim(raw_stat: str) -> str:
    """Normalize whitespace, case, commas/space thousands, powers, and comparator variants in statistical claims."""
    s = raw_stat.replace("\u00a0", " ").strip()
    s = s.replace("≤", "<=").replace("≥", ">=").replace("²", "^2")
    while re.search(r"(\d)[, ](\d{3})(?!\d)", s):
        s = re.sub(r"(\d)[, ](\d{3})(?!\d)", r"\1\2", s)
    s = re.sub(r"\s*(?:×|x|\*)\s*10\^?", "e", s)
    s = re.sub(
        r"(?<![0-9])10(?:\^([+-]?\d+)|([⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+))",
        lambda m: "1e" + (m.group(1) or m.group(2) or "").translate(SUPERSCRIPT_MAP),
        s,
    )
    s = s.translate(SUPERSCRIPT_MAP)
    s = re.sub(r"\s*([<>=±]+)\s*", r"\1", s)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s


def _coalesce_styled_spans(spans: list[tuple[str, str]]) -> str:
    """Merge consecutive runs sharing superscript/subscript formatting cleanly."""
    merged: list[tuple[str, str]] = []
    for mode, text in spans:
        if not text:
            continue
        if merged and merged[-1][0] == mode:
            merged[-1] = (mode, merged[-1][1] + text)
        else:
            merged.append((mode, text))

    out: list[str] = []
    for mode, text in merged:
        if mode in ("superscript", "subscript"):
            prefix = "^" if mode == "superscript" else "_"
            stripped = text.strip()
            if not stripped:
                out.append(text)
            else:
                lead = text[: len(text) - len(text.lstrip())]
                trail = text[len(text.rstrip()) :]
                out.append(f"{lead}{prefix}{stripped}{trail}")
        else:
            out.append(text)
    return "".join(out)


def _render_omml(elem: ET.Element, m_ns: str) -> str:
    """Render Office Math Markup Language (m:oMath) subtrees into auditable plain text."""
    tag = elem.tag
    if tag == f"{m_ns}t":
        return elem.text or ""
    if tag == f"{m_ns}sSup":
        base = "".join(_render_omml(c, m_ns) for c in elem.findall(f"{m_ns}e"))
        sup = "".join(_render_omml(c, m_ns) for c in elem.findall(f"{m_ns}sup")).strip()
        return f"{base}^{sup}" if sup else base
    if tag == f"{m_ns}sSub":
        base = "".join(_render_omml(c, m_ns) for c in elem.findall(f"{m_ns}e"))
        sub = "".join(_render_omml(c, m_ns) for c in elem.findall(f"{m_ns}sub")).strip()
        return f"{base}_{sub}" if sub else base
    if tag == f"{m_ns}sSubSup":
        base = "".join(_render_omml(c, m_ns) for c in elem.findall(f"{m_ns}e"))
        sub = "".join(_render_omml(c, m_ns) for c in elem.findall(f"{m_ns}sub")).strip()
        sup = "".join(_render_omml(c, m_ns) for c in elem.findall(f"{m_ns}sup")).strip()
        return f"{base}_{sub}^{sup}"
    if tag == f"{m_ns}f":
        num = "".join(_render_omml(c, m_ns) for c in elem.findall(f"{m_ns}num")).strip()
        den = "".join(_render_omml(c, m_ns) for c in elem.findall(f"{m_ns}den")).strip()
        return f"{num}/{den}" if den else num
    return "".join(_render_omml(child, m_ns) for child in elem)


def _extract_docx_paragraph(
    para: ET.Element, w_ns: str, m_ns: str, mc_ns: str
) -> list[str]:
    """Extract a <w:p> element's text plus any deduplicated nested textbox paragraphs."""
    spans: list[tuple[str, str]] = []
    nested_paragraphs: list[str] = []
    skip_tags = {
        f"{w_ns}del",
        f"{w_ns}moveFrom",
        f"{w_ns}delText",
        f"{w_ns}instrText",
        f"{mc_ns}Fallback",
    }

    def _walk_inline(node: ET.Element) -> None:
        tag = node.tag
        if tag in skip_tags:
            return
        if tag == f"{w_ns}txbxContent":
            for child in node:
                if child.tag == f"{w_ns}p":
                    nested_paragraphs.extend(
                        _extract_docx_paragraph(child, w_ns, m_ns, mc_ns)
                    )
                else:
                    _collect_paragraphs(child, nested_paragraphs, w_ns, m_ns, mc_ns)
            return
        if tag in (f"{m_ns}oMath", f"{m_ns}oMathPara"):
            math_text = _render_omml(node, m_ns)
            if math_text:
                spans.append(("", math_text))
            return
        if tag == f"{w_ns}r":
            rpr = node.find(f"{w_ns}rPr")
            vert_val = ""
            if rpr is not None:
                vert = rpr.find(f"{w_ns}vertAlign")
                if vert is not None:
                    vert_val = vert.attrib.get(f"{w_ns}val", "")

            run_parts: list[str] = []
            for child in node:
                ctag = child.tag
                if ctag in skip_tags:
                    continue
                if ctag == f"{w_ns}t" and child.text:
                    run_parts.append(child.text)
                elif ctag == f"{w_ns}tab":
                    run_parts.append(" ")
                elif ctag == f"{w_ns}br":
                    run_parts.append("\n")
                elif ctag in (
                    f"{w_ns}drawing",
                    f"{w_ns}pict",
                    f"{mc_ns}AlternateContent",
                ):
                    _walk_inline(child)
            run_text = "".join(run_parts)
            if run_text:
                mode = vert_val if vert_val in ("superscript", "subscript") else ""
                spans.append((mode, run_text))
            return
        for child in node:
            _walk_inline(child)

    for child in para:
        _walk_inline(child)

    result = [_coalesce_styled_spans(spans)]
    result.extend(nested_paragraphs)
    return result


def _collect_paragraphs(
    node: ET.Element,
    out: list[str],
    w_ns: str,
    m_ns: str,
    mc_ns: str,
) -> None:
    """Walk WordprocessingML XML collecting paragraphs once without duplicating textboxes."""
    skip_tags = {
        f"{w_ns}del",
        f"{w_ns}moveFrom",
        f"{mc_ns}Fallback",
    }
    if node.tag in skip_tags:
        return
    if node.tag in (f"{w_ns}footnote", f"{w_ns}endnote"):
        note_type = node.attrib.get(f"{w_ns}type", "")
        if note_type in ("separator", "continuationSeparator", "continuationNotice"):
            return
    if node.tag == f"{w_ns}p":
        out.extend(_extract_docx_paragraph(node, w_ns, m_ns, mc_ns))
        return
    for child in node:
        _collect_paragraphs(child, out, w_ns, m_ns, mc_ns)


def read_docx_with_scripts(path: Path) -> str:
    """Extract body, footnotes, endnotes, and OMML math from .docx with script fidelity."""
    w_ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    m_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
    mc_ns = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"

    paragraphs: list[str] = []
    with zipfile.ZipFile(path, "r") as zf:
        names = set(zf.namelist())
        if "word/document.xml" not in names:
            raise ValueError(f"Invalid .docx (missing word/document.xml): {path}")

        parts_to_read = ["word/document.xml"]
        for extra in ("word/footnotes.xml", "word/endnotes.xml"):
            if extra in names:
                parts_to_read.append(extra)

        for part_name in parts_to_read:
            root = ET.fromstring(zf.read(part_name))
            _collect_paragraphs(root, paragraphs, w_ns, m_ns, mc_ns)

    return "\n".join(paragraphs)


def _canonical_zotero_item_key(item: dict[str, Any]) -> str:
    """Derive a stable canonical identity key for one Zotero citationItem entry."""
    uris = item.get("uris")
    if isinstance(uris, list) and uris:
        norm_uris = sorted(str(u).strip() for u in uris if str(u).strip())
        if norm_uris:
            return "uri:" + "|".join(norm_uris)
    raw_item_data = item.get("itemData")
    item_data: dict[str, Any] = raw_item_data if isinstance(raw_item_data, dict) else {}
    if item_data.get("DOI"):
        return "doi:" + str(item_data["DOI"]).strip().lower()
    if item.get("id") is not None:
        return f"id:{item['id']}"
    if item_data.get("id") is not None:
        return f"id:{item_data['id']}"
    if item_data.get("title"):
        return "title:" + re.sub(r"\s+", " ", str(item_data["title"])).strip().lower()
    return "unknown_item"


_ZOTERO_ITEM_RE = re.compile(r"\bADDIN\s+ZOTERO_ITEM\b")
_ZOTERO_BIBL_RE = re.compile(r"\bADDIN\s+ZOTERO_BIBL\b")
_ZOTERO_TEMP_RE = re.compile(r"\bADDIN\s+ZOTERO_TEMP\b")
_ZOTERO_CSL_PREFIX_RE = re.compile(r"\bADDIN\s+ZOTERO_ITEM\s+CSL_CITATION\s*\{")


def _parse_zotero_item_field(
    part: str, idx: int, instr: str, display_text: str
) -> ZoteroCitationField:
    m = _ZOTERO_CSL_PREFIX_RE.search(instr)
    if not m:
        return ZoteroCitationField(
            part=part,
            index=idx,
            citation_id="",
            item_keys=(),
            plain_citation="",
            display_text=display_text,
            valid_json=False,
            parse_error="Missing CSL_CITATION JSON payload in ADDIN ZOTERO_ITEM.",
        )
    json_start = m.end() - 1
    try:
        data, _ = json.JSONDecoder().raw_decode(instr, json_start)
    except json.JSONDecodeError as exc:
        return ZoteroCitationField(
            part=part,
            index=idx,
            citation_id="",
            item_keys=(),
            plain_citation="",
            display_text=display_text,
            valid_json=False,
            parse_error=f"Malformed Zotero CSL_CITATION JSON: {exc}",
        )
    if not isinstance(data, dict):
        return ZoteroCitationField(
            part=part,
            index=idx,
            citation_id="",
            item_keys=(),
            plain_citation="",
            display_text=display_text,
            valid_json=False,
            parse_error="Zotero CSL_CITATION JSON root is not an object.",
        )
    citation_id = str(data.get("citationID") or "")
    props = data.get("properties") if isinstance(data.get("properties"), dict) else {}
    plain_cit = str(props.get("plainCitation") or "")
    raw_items = data.get("citationItems")
    if not isinstance(raw_items, list) or not raw_items:
        return ZoteroCitationField(
            part=part,
            index=idx,
            citation_id=citation_id,
            item_keys=(),
            plain_citation=plain_cit,
            display_text=display_text,
            valid_json=False,
            parse_error="Zotero CSL_CITATION has empty or missing citationItems.",
        )
    keys = tuple(
        _canonical_zotero_item_key(it) for it in raw_items if isinstance(it, dict)
    )
    return ZoteroCitationField(
        part=part,
        index=idx,
        citation_id=citation_id,
        item_keys=keys,
        plain_citation=plain_cit,
        display_text=display_text,
        valid_json=True,
    )


def _scan_docx_part_zotero(
    part_name: str,
    root: ET.Element,
    w_ns: str,
    skip_tags: set[str],
    citations: list[ZoteroCitationField],
    corruptions: list[str],
) -> int:
    """Walk one WordprocessingML part extracting Zotero citation/bibliography fields."""
    # Each stack frame: [instr_parts, disp_parts, in_disp, has_sep, start_cell_id]
    stack: list[list[Any]] = []
    bibl_count = 0

    def _collect_visible_text(el: ET.Element, out: list[str]) -> None:
        if el.tag in skip_tags:
            return
        if el.tag == f"{w_ns}t" and el.text:
            out.append(el.text)
            return
        for ch in el:
            _collect_visible_text(ch, out)

    def _record_field(
        instr_raw: str,
        disp_raw: str,
        has_sep: bool,
        start_cell: int | None = None,
        end_cell: int | None = None,
    ) -> None:
        nonlocal bibl_count
        instr = instr_raw.strip()
        disp = normalize_unicode(disp_raw).strip()
        is_zotero_item = bool(_ZOTERO_ITEM_RE.search(instr))
        is_zotero_bibl = bool(_ZOTERO_BIBL_RE.search(instr))
        is_zotero_temp = bool(_ZOTERO_TEMP_RE.search(instr))

        if (
            is_zotero_item or is_zotero_bibl or is_zotero_temp
        ) and start_cell != end_cell:
            corruptions.append(
                f"{part_name}: Zotero field crosses <w:tc> table cell boundary (violates ECMA-376)."
            )

        if is_zotero_item:
            if not has_sep:
                corruptions.append(
                    f"{part_name}: ZOTERO_ITEM field missing <w:fldChar w:fldCharType='separate'/>."
                )
            citations.append(
                _parse_zotero_item_field(part_name, len(citations) + 1, instr, disp)
            )
        elif is_zotero_bibl:
            bibl_count += 1
            if not has_sep:
                corruptions.append(
                    f"{part_name}: ZOTERO_BIBL field missing separate marker."
                )
        elif is_zotero_temp:
            corruptions.append(
                f"{part_name}: Unresolved ADDIN ZOTERO_TEMP placeholder field found (display='{disp[:40]}')."
            )

    def _walk(node: ET.Element, cell_id: int | None) -> None:
        tag = node.tag
        if tag in skip_tags:
            return
        cur_cell = id(node) if tag == f"{w_ns}tc" else cell_id
        if tag == f"{w_ns}fldSimple":
            instr_attr = node.attrib.get(f"{w_ns}instr", "")
            disp_parts: list[str] = []
            _collect_visible_text(node, disp_parts)
            _record_field(
                instr_attr,
                "".join(disp_parts),
                has_sep=True,
                start_cell=cur_cell,
                end_cell=cur_cell,
            )
            return
        if tag == f"{w_ns}fldChar":
            ftype = node.attrib.get(f"{w_ns}fldCharType", "")
            if ftype == "begin":
                stack.append([[], [], False, False, cur_cell])
            elif ftype == "separate":
                if stack:
                    stack[-1][2] = True
                    stack[-1][3] = True
                else:
                    corruptions.append(
                        f"{part_name}: Stray <w:fldChar w:fldCharType='separate'/> outside field."
                    )
            elif ftype == "end":
                if stack:
                    instr_parts, disp_parts, _, has_sep, start_cell = stack.pop()
                    _record_field(
                        "".join(instr_parts),
                        "".join(disp_parts),
                        has_sep,
                        start_cell=start_cell,
                        end_cell=cur_cell,
                    )
                else:
                    corruptions.append(
                        f"{part_name}: Stray <w:fldChar w:fldCharType='end'/> without matching begin."
                    )
            return
        if tag == f"{w_ns}instrText" and node.text:
            if stack and not stack[-1][2]:
                stack[-1][0].append(node.text)
            return
        if tag == f"{w_ns}t" and node.text:
            if stack and stack[-1][2]:
                stack[-1][1].append(node.text)
            return
        for child in node:
            _walk(child, cur_cell)

    _walk(root, None)

    for unclosed in stack:
        instr_str = "".join(unclosed[0]).strip()
        if "ZOTERO" in instr_str:
            corruptions.append(
                f"{part_name}: Unclosed Zotero field (missing <w:fldChar w:fldCharType='end'/>): {instr_str[:80]}"
            )
    return bibl_count


def extract_docx_zotero_fields(path: Path) -> DocxZoteroReport:
    """Inspect Word complex/simple fields for Zotero citation & bibliography integrity."""
    w_ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    mc_ns = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
    skip_tags = {f"{w_ns}del", f"{w_ns}moveFrom", f"{mc_ns}Fallback"}

    citations: list[ZoteroCitationField] = []
    corruptions: list[str] = []
    bibl_count = 0
    zotero_pref_detected = False

    with zipfile.ZipFile(path, "r") as zf:
        names = set(zf.namelist())
        parts = [
            p
            for p in ("word/document.xml", "word/footnotes.xml", "word/endnotes.xml")
            if p in names
        ]
        for part_name in parts:
            root = ET.fromstring(zf.read(part_name))
            bibl_count += _scan_docx_part_zotero(
                part_name, root, w_ns, skip_tags, citations, corruptions
            )
        if "docProps/custom.xml" in names:
            try:
                custom_root = ET.fromstring(zf.read("docProps/custom.xml"))
                for prop in custom_root:
                    pname = prop.attrib.get("name", "")
                    if pname.upper().startswith("ZOTERO_PREF"):
                        zotero_pref_detected = True
                        break
            except ET.ParseError:
                pass

    return DocxZoteroReport(
        citations=tuple(citations),
        bibl_count=bibl_count,
        corruptions=tuple(corruptions),
        zotero_pref_detected=zotero_pref_detected,
    )


def read_rtf_with_scripts(path: Path) -> str:
    """Extract plain text from .rtf preserving \\super/\\sub scripts and Unicode escapes."""
    raw = path.read_text(encoding="latin-1", errors="replace")
    n = len(raw)
    i = 0
    stack: list[tuple[bool, str, int]] = [(False, "", 1)]
    skip = False
    vert_mode = ""
    uc_skip = 1
    skip_chars = 0
    spans: list[tuple[str, str]] = []

    while i < n:
        ch = raw[i]
        if ch == "{":
            stack.append((skip, vert_mode, uc_skip))
            i += 1
            continue
        if ch == "}":
            if len(stack) > 1:
                skip, vert_mode, uc_skip = stack.pop()
            i += 1
            continue
        if ch in ("\r", "\n"):
            i += 1
            continue

        if ch == "\\":
            i += 1
            if i >= n:
                break
            nxt = raw[i]
            if nxt == "*":
                skip = True
                i += 1
                continue
            if nxt in ("\\", "{", "}"):
                if not skip:
                    if skip_chars > 0:
                        skip_chars -= 1
                    else:
                        spans.append((vert_mode, nxt))
                i += 1
                continue
            if nxt == "~":
                if not skip:
                    spans.append((vert_mode, " "))
                i += 1
                continue
            if nxt == "_":
                if not skip:
                    spans.append((vert_mode, "-"))
                i += 1
                continue
            if nxt == "-":
                i += 1
                continue
            if nxt == "'":
                hex_part = raw[i + 1 : i + 3]
                if len(hex_part) == 2 and all(
                    c in "0123456789abcdefABCDEF" for c in hex_part
                ):
                    if not skip:
                        if skip_chars > 0:
                            skip_chars -= 1
                        else:
                            byte_val = bytes([int(hex_part, 16)])
                            spans.append(
                                (vert_mode, byte_val.decode("cp1252", errors="replace"))
                            )
                    i += 3
                else:
                    i += 1
                continue
            if nxt in ("\r", "\n"):
                if not skip:
                    spans.append(("", "\n"))
                i += 1
                continue

            if nxt.isalpha():
                w_start = i
                while i < n and raw[i].isalpha():
                    i += 1
                word = raw[w_start:i]
                p_start = i
                if i < n and raw[i] == "-":
                    i += 1
                while i < n and raw[i].isdigit():
                    i += 1
                param_str = raw[p_start:i]
                if i < n and raw[i] == " ":
                    i += 1

                if word in RTF_SKIP_DESTINATIONS:
                    skip = True
                elif word == "uc" and param_str.lstrip("-").isdigit():
                    uc_skip = max(0, int(param_str))
                elif word == "u" and param_str.lstrip("-").isdigit():
                    codepoint = int(param_str)
                    if codepoint < 0:
                        codepoint += 65536
                    if not skip and 0 <= codepoint <= 0x10FFFF:
                        spans.append((vert_mode, chr(codepoint)))
                    skip_chars = uc_skip
                elif word == "super":
                    vert_mode = "superscript"
                elif word == "sub":
                    vert_mode = "subscript"
                elif word in ("nosupersub", "plain"):
                    vert_mode = ""
                elif word in ("par", "line") and not skip:
                    spans.append(("", "\n"))
                elif word == "tab" and not skip:
                    spans.append(("", " "))
                continue

            i += 1
            continue

        if not skip:
            if skip_chars > 0:
                skip_chars -= 1
            else:
                spans.append((vert_mode, ch))
        i += 1

    return _coalesce_styled_spans(spans)


def read_manuscript_text(path: Path) -> str:
    """Read text from .md, .txt, .tex, .rtf, or .docx."""
    if not path.is_file():
        raise FileNotFoundError(f"Manuscript file not found: {path}")
    ext = path.suffix.lower()
    if ext == ".docx":
        raw = read_docx_with_scripts(path)
    elif ext == ".rtf":
        raw = read_rtf_with_scripts(path)
    else:
        raw = path.read_text(encoding="utf-8-sig", errors="replace")
    return normalize_unicode(raw)


def _is_manuscript_filename(path: Path) -> bool:
    """Return True iff path would be classified as manuscript_candidate by workspace_scanner."""
    name_lower = path.name.lower()
    stem_lower = path.stem.lower()
    if name_lower in GOVERNANCE_EXACT_NAMES:
        return False
    if GOVERNANCE_STRICT_RE.search(stem_lower) or GOVERNANCE_STRICT_RE.search(
        name_lower
    ):
        return False
    if NON_MANUSCRIPT_STRICT_RE.search(stem_lower) or NON_MANUSCRIPT_STRICT_RE.search(
        name_lower
    ):
        return False
    if MANUSCRIPT_HINT_RE.search(stem_lower) or MANUSCRIPT_HINT_RE.search(name_lower):
        return True
    if GOVERNANCE_NAME_RE.search(stem_lower) or GOVERNANCE_NAME_RE.search(name_lower):
        return False
    return not (
        NON_MANUSCRIPT_NAME_RE.search(stem_lower)
        or NON_MANUSCRIPT_NAME_RE.search(name_lower)
    )


def check_pure_manuscript_dir(directory: Path) -> tuple[bool, list[Path], list[str]]:
    """Verify a directory is purely manuscripts (no outlines/notes/scripts/rules/data)."""
    if not directory.exists() or not directory.is_dir():
        raise FileNotFoundError(f"Directory does not exist: {directory}")

    manuscripts: list[Path] = []
    contaminants: list[str] = []

    for entry in sorted(directory.iterdir()):
        if entry.name.startswith("."):
            continue
        if entry.is_symlink():
            contaminants.append(f"symlink:{entry.name}")
            continue
        if entry.is_dir():
            contaminants.append(f"subdir:{entry.name}/")
            continue

        ext = entry.suffix.lower()
        if ext in NON_MANUSCRIPT_EXTENSIONS:
            contaminants.append(entry.name)
        elif ext in MANUSCRIPT_EXTENSIONS:
            if _is_manuscript_filename(entry):
                manuscripts.append(entry)
            else:
                contaminants.append(entry.name)
        else:
            contaminants.append(entry.name)

    is_pure = bool(manuscripts) and not contaminants
    return is_pure, manuscripts, contaminants


def parse_manuscript_list(list_path: Path) -> list[Path]:
    """Read explicit manuscript paths from a newline-delimited list file, deduplicated."""
    if not list_path.is_file():
        raise FileNotFoundError(f"Manuscript list not found: {list_path}")
    base_dir = list_path.parent
    seen: set[Path] = set()
    paths: list[Path] = []

    for raw_line in list_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if len(line) >= 2 and line[0] == line[-1] and line[0] in ("'", '"'):
            line = line[1:-1].strip()
        candidate = Path(line)
        if not candidate.is_absolute():
            rel_to_list = (base_dir / candidate).resolve()
            candidate = rel_to_list if rel_to_list.exists() else candidate.resolve()
        else:
            candidate = candidate.resolve()
        if candidate not in seen:
            seen.add(candidate)
            paths.append(candidate)
    return paths


def _extract_quantities_in_line(line: str) -> list[tuple[str, str, str]]:
    masked_line = UNALIGNED_COMPOUND_UNIT_RE.sub(
        lambda m: " " * (m.end() - m.start()), line
    )
    masked_line = OCR_UNIT_RE.sub(lambda m: " " * (m.end() - m.start()), masked_line)
    masked_line = FIGURE_PANEL_REF_RE.sub(
        lambda m: " " * (m.end() - m.start()), masked_line
    )
    positioned: list[tuple[int, str, str, str]] = []

    def _consume_range(match: re.Match[str]) -> str:
        comp = (match.group("comp") or "").replace("≥", ">=").replace("≤", "<=")
        n1 = canonicalize_number(match.group("num1"))
        n2 = canonicalize_number(match.group("num2"))
        raw_sep = match.group("sep").strip().lower()
        sep = "±" if raw_sep == "±" else "-"
        raw_unit = match.group("unit_prefixed") or match.group("unit_single") or ""
        unit = canonicalize_unit(raw_unit)
        positioned.append((match.start(), comp, f"{n1}{sep}{n2}", unit))
        return " " * (match.end() - match.start())

    masked_line = RANGE_QUANTITY_RE.sub(_consume_range, masked_line)

    for match in QUANTITY_RE.finditer(masked_line):
        comp = (match.group("comp") or "").replace("≥", ">=").replace("≤", "<=")
        num = canonicalize_number(match.group("num"))
        raw_unit = match.group("unit_prefixed") or match.group("unit_single") or ""
        unit = canonicalize_unit(raw_unit)
        # Skip 4-digit calendar years like "2020 年" so narrative->citation rewrites don't false-alarm
        if (
            unit == "年"
            and len(num) == 4
            and num.isdigit()
            and num.startswith(("19", "20"))
        ):
            continue
        positioned.append((match.start(), comp, num, unit))

    positioned.sort(key=lambda item: item[0])
    return [(comp, num_s, unit_s) for _, comp, num_s, unit_s in positioned]


def extract_quantities(text: str) -> list[tuple[int, str, str, str]]:
    """Return ordered list of (line_no, comparator, canonical_number_or_range, canonical_unit)."""
    results: list[tuple[int, str, str, str]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for comp, num_s, unit_s in _extract_quantities_in_line(line):
            results.append((line_no, comp, num_s, unit_s))
    return results


def extract_comparator_numbers(text: str) -> list[tuple[str, str]]:
    """Extract canonical (comparator, number) pairs including unitless thresholds like '>= 2,500'."""
    out: list[tuple[str, str]] = []
    for match in COMPARATOR_NUM_RE.finditer(text):
        comp = match.group("comp").replace("≥", ">=").replace("≤", "<=")
        num = canonicalize_number(match.group("num"))
        out.append((comp, num))
    return out


def extract_stat_claims(text: str) -> list[str]:
    """Extract canonicalized statistical and sample-size claims."""
    return [canonicalize_stat_claim(m.group(0)) for m in STAT_CLAIM_RE.finditer(text)]


def _expand_numeric_cite_group(group_text: str) -> list[str]:
    tokens: list[str] = []
    for part in re.split(r"[,，]", group_text):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            bounds = [b.strip() for b in part.split("-", 1)]
            if (
                len(bounds) == 2
                and bounds[0].isdigit()
                and bounds[1].isdigit()
                and 0 <= int(bounds[1]) - int(bounds[0]) <= 50
            ):
                for num in range(int(bounds[0]), int(bounds[1]) + 1):
                    tokens.append(f"num:{num}")
                continue
        tokens.append(f"num:{part}")
    return tokens


def _format_author_year_key(
    a1: str, a2: str | None, etal: str | None, year: str
) -> str:
    a1_norm = a1.strip().lower()
    if etal:
        author_sig = f"{a1_norm}_etal"
    elif a2:
        author_sig = f"{a1_norm}&{a2.strip().lower()}"
    else:
        author_sig = a1_norm
    return f"ay:{author_sig}:{year.strip().lower()}"


def _normalize_cite_locator(raw: str) -> str:
    return re.sub(r"\s+", " ", raw.strip())


def extract_citation_groups_with_diagnostics(
    text: str,
) -> tuple[list[CitationGroup], list[str]]:
    """Extract ordered structured citation groups plus any unparsable group snippets."""
    groups: list[CitationGroup] = []
    malformed: list[str] = []

    def _consume_latex_cite(match: re.Match[str]) -> str:
        group_loc = _normalize_cite_locator(match.group(1) or "")
        raw_parts = [p.strip() for p in match.group(2).split(",")]
        if not raw_parts or any(
            not p or not CITE_KEY_TOKEN_RE.match(p) for p in raw_parts
        ):
            malformed.append(match.group(0))
            return " " * (match.end() - match.start())
        items = tuple((p, "") for p in raw_parts)
        groups.append(
            CitationGroup(
                start=match.start(),
                end=match.end(),
                kind="latex",
                raw=match.group(0),
                items=items,
                group_locator=group_loc,
            )
        )
        return " " * (match.end() - match.start())

    masked = CITE_LATEX_RE.sub(_consume_latex_cite, text)

    for _ in range(6):
        new_masked = LATEX_MULTIARG_MACRO_RE.sub(
            lambda m: " " * (m.end() - m.start()), masked
        )
        new_masked = LATEX_MACRO_BRACE_RE.sub(
            lambda m: " " * (m.end() - m.start()), new_masked
        )
        if new_masked == masked:
            break
        masked = new_masked

    def _consume_pandoc_block(match: re.Match[str]) -> str:
        inner = match.group(1)
        items_list: list[tuple[str, str]] = []
        block_bad = False
        for seg in re.split(r"[;；]", inner):
            seg_clean = seg.strip()
            if not seg_clean:
                block_bad = True
                continue
            key_matches = list(CITE_PANDOC_KEY_RE.finditer(seg_clean))
            if len(key_matches) != 1:
                block_bad = True
                continue
            km = key_matches[0]
            suppress_flag = km.group(1)
            key = km.group(2)
            loc_raw = (seg_clean[: km.start()] + " " + seg_clean[km.end() :]).strip()
            loc_norm = _normalize_cite_locator(
                f"{suppress_flag} {loc_raw}".strip() if suppress_flag else loc_raw
            )
            items_list.append((key, loc_norm))
        if block_bad or not items_list:
            malformed.append(match.group(0))
            return " " * (match.end() - match.start())
        groups.append(
            CitationGroup(
                start=match.start(),
                end=match.end(),
                kind="pandoc",
                raw=match.group(0),
                items=tuple(items_list),
            )
        )
        return " " * (match.end() - match.start())

    masked = CITE_PANDOC_BLOCK_RE.sub(_consume_pandoc_block, masked)

    def _consume_brace(match: re.Match[str]) -> str:
        inner = match.group(1)
        items = tuple(
            (tok.strip(), "") for tok in re.split(r"[,，;；]", inner) if tok.strip()
        )
        if items:
            groups.append(
                CitationGroup(
                    start=match.start(),
                    end=match.end(),
                    kind="brace",
                    raw=match.group(0),
                    items=items,
                )
            )
        return " " * (match.end() - match.start())

    masked = CITE_BRACE_RE.sub(_consume_brace, masked)

    # Detect malformed brace citation candidates outside inline code spans
    masked_no_code = INLINE_CODE_SPAN_RE.sub(
        lambda m: " " * (m.end() - m.start()), masked
    )
    for bad_m in MALFORMED_BRACE_CITE_RE.finditer(masked_no_code):
        malformed.append(bad_m.group(0))

    def _consume_numeric(match: re.Match[str]) -> str:
        keys = _expand_numeric_cite_group(match.group(1))
        if keys:
            groups.append(
                CitationGroup(
                    start=match.start(),
                    end=match.end(),
                    kind="numeric",
                    raw=match.group(0),
                    items=tuple((k, "") for k in keys),
                )
            )
        return " " * (match.end() - match.start())

    masked = CITE_NUMERIC_RE.sub(_consume_numeric, masked)

    def _consume_ay_en_narr(match: re.Match[str]) -> str:
        a1 = match.group("a1")
        if a1.lower() in _EN_CITE_STOPWORDS:
            return match.group(0)
        key = _format_author_year_key(
            a1, match.group("a2"), match.group("etal"), match.group("year")
        )
        loc = _normalize_cite_locator(match.group("loc") or "")
        groups.append(
            CitationGroup(
                start=match.start(),
                end=match.end(),
                kind="author_year_en",
                raw=match.group(0),
                items=((key, loc),),
            )
        )
        return " " * (match.end() - match.start())

    masked = CITE_AUTHOR_YEAR_EN_NARR_RE.sub(_consume_ay_en_narr, masked)

    def _consume_ay_zh_narr(match: re.Match[str]) -> str:
        a1 = match.group("a1")
        if a1.lower() in _EN_CITE_STOPWORDS or a1 in _ZH_CITE_STOPWORDS:
            return match.group(0)
        key = _format_author_year_key(
            a1, match.group("a2"), match.group("etal"), match.group("year")
        )
        loc = _normalize_cite_locator(match.group("loc") or "")
        groups.append(
            CitationGroup(
                start=match.start(),
                end=match.end(),
                kind="author_year_zh",
                raw=match.group(0),
                items=((key, loc),),
            )
        )
        return " " * (match.end() - match.start())

    masked = CITE_AUTHOR_YEAR_ZH_NARR_RE.sub(_consume_ay_zh_narr, masked)

    # Parenthetical EN & ZH citations: "(Smith & Jones, 2020, p. 5; Lee et al., 2021)" and "（张三等，2020，第 5 页；李四，2021）"
    for pmatch in CITE_PAREN_BLOCK_RE.finditer(masked):
        inner = pmatch.group(1)
        paren_items: list[tuple[str, str]] = []
        for segment in re.split(r"[;；]", inner):
            en_matches = [
                im
                for im in CITE_AUTHOR_YEAR_EN_ITEM_RE.finditer(segment)
                if im.group("a1").lower() not in _EN_CITE_STOPWORDS
            ]
            if en_matches:
                for idx, im in enumerate(en_matches):
                    key = _format_author_year_key(
                        im.group("a1"),
                        im.group("a2"),
                        im.group("etal"),
                        im.group("year"),
                    )
                    pre = segment[: im.start()].strip(" ,，:：") if idx == 0 else ""
                    nxt = (
                        en_matches[idx + 1].start()
                        if idx + 1 < len(en_matches)
                        else len(segment)
                    )
                    suf = segment[im.end() : nxt].strip(" ,，:：")
                    loc = _normalize_cite_locator(f"{pre} {suf}".strip())
                    paren_items.append((key, loc))
                continue
            zh_matches = [
                im
                for im in CITE_AUTHOR_YEAR_ZH_ITEM_RE.finditer(segment)
                if im.group("a1") not in _ZH_CITE_STOPWORDS
            ]
            for idx, im in enumerate(zh_matches):
                key = _format_author_year_key(
                    im.group("a1"),
                    im.group("a2"),
                    im.group("etal"),
                    im.group("year"),
                )
                pre = segment[: im.start()].strip(" ,，:：") if idx == 0 else ""
                nxt = (
                    zh_matches[idx + 1].start()
                    if idx + 1 < len(zh_matches)
                    else len(segment)
                )
                suf = segment[im.end() : nxt].strip(" ,，:：")
                loc = _normalize_cite_locator(f"{pre} {suf}".strip())
                paren_items.append((key, loc))
        if paren_items:
            groups.append(
                CitationGroup(
                    start=pmatch.start(),
                    end=pmatch.end(),
                    kind="author_year_paren",
                    raw=pmatch.group(0),
                    items=tuple(paren_items),
                )
            )

    groups.sort(key=lambda g: (g.start, g.end))
    return groups, malformed


def extract_citation_groups(text: str) -> list[CitationGroup]:
    """Extract ordered structured citation groups across all supported citation syntaxes."""
    groups, _ = extract_citation_groups_with_diagnostics(text)
    return groups


def citation_count_summary(groups: list[CitationGroup]) -> dict[str, int]:
    """Return explicit group, key-occurrence, and unique-key citation counts."""
    keys = [key for g in groups for key, _ in g.items]
    return {
        "groups": len(groups),
        "key_occurrences": len(keys),
        "unique_keys": len(set(keys)),
    }


def extract_citations(text: str) -> list[str]:
    """Extract citation keys in occurrence order from LaTeX, Pandoc, brace, numeric [n], and author-year."""
    return [key for g in extract_citation_groups(text) for key, _ in g.items]


def _extract_entities(text: str) -> list[tuple[str, str]]:
    """Extract ordered (category, canonical_label) scientific entity/group/scope anchors."""
    positioned: list[tuple[int, str, str]] = []

    def _consume_group(match: re.Match[str]) -> str:
        tok = re.sub(r"\s+", " ", match.group(0)).strip().lower()
        positioned.append((match.start(), "grp", f"grp:{tok}"))
        return " " * (match.end() - match.start())

    masked = ENTITY_GROUP_RE.sub(_consume_group, text)
    for match in ENTITY_BIOLOGY_RE.finditer(masked):
        raw = match.group(0).lower()
        cat, canon = ENTITY_BIOLOGY_MAP.get(raw, ("bio", raw))
        positioned.append((match.start(), cat, f"bio:{canon}"))

    positioned.sort(key=lambda item: item[0])
    return [(cat, tok) for _, cat, tok in positioned]


def _extract_tech_identifiers(text: str) -> tuple[list[str], list[str]]:
    """Extract ordered technical/single-letter subject IDs and digit-bearing gene/reagent IDs."""
    masked = FIGURE_PANEL_REF_RE.sub(" ", text)
    all_ids: list[str] = []
    for m in _TECH_ID_RE.finditer(masked):
        tok = m.group(0)
        if tok.upper() in _TECH_ID_STOP:
            continue
        all_ids.append(tok)
    digit_ids = [
        m.group(0)
        for m in _DIGIT_TECH_ID_RE.finditer(masked)
        if m.group(0).upper() not in _TECH_ID_STOP
    ]
    return all_ids, digit_ids


def _mask_citations_for_clause_split(text: str) -> str:
    """Neutralize internal punctuation/conjunctions inside citations with identical span length."""

    def _neutralize_seps(chunk: str) -> str:
        chunk = (
            chunk.replace(",", " ")
            .replace("，", " ")
            .replace(";", " ")
            .replace("；", " ")
            .replace(".", " ")
            .replace("!", " ")
            .replace("?", " ")
            .replace("。", " ")
            .replace("！", " ")
            .replace("？", " ")
        )
        return re.sub(r"\band\b", "   ", chunk, flags=re.IGNORECASE)

    out = CITE_LATEX_RE.sub(lambda m: _neutralize_seps(m.group(0)), text)
    out = CITE_PANDOC_BLOCK_RE.sub(lambda m: _neutralize_seps(m.group(0)), out)
    out = CITE_BRACE_RE.sub(lambda m: _neutralize_seps(m.group(0)), out)
    out = CITE_NUMERIC_RE.sub(lambda m: _neutralize_seps(m.group(0)), out)

    def _mask_en_narr(m: re.Match[str]) -> str:
        if m.group("a1").lower() in _EN_CITE_STOPWORDS:
            return m.group(0)
        return _neutralize_seps(m.group(0))

    out = CITE_AUTHOR_YEAR_EN_NARR_RE.sub(_mask_en_narr, out)

    def _mask_zh_narr(m: re.Match[str]) -> str:
        a1 = m.group("a1")
        if a1.lower() in _EN_CITE_STOPWORDS or a1 in _ZH_CITE_STOPWORDS:
            return m.group(0)
        return _neutralize_seps(m.group(0))

    out = CITE_AUTHOR_YEAR_ZH_NARR_RE.sub(_mask_zh_narr, out)

    def _mask_paren_cite(m: re.Match[str]) -> str:
        inner = m.group(1)
        if (
            CITE_AUTHOR_YEAR_EN_ITEM_RE.search(inner)
            or CITE_AUTHOR_YEAR_ZH_ITEM_RE.search(inner)
            or (len(inner) <= 80 and not _chunk_has_any_cue(inner))
        ):
            return _neutralize_seps(m.group(0))
        return m.group(0)

    return CITE_PAREN_BLOCK_RE.sub(_mask_paren_cite, out)


def _split_clauses_raw(text: str) -> list[str]:
    """Split text into raw clause slices (including bare clause-level 'and') using masked citation boundaries."""
    if not text.strip():
        return []
    masked = _mask_citations_for_clause_split(text)
    raw_stage1: list[tuple[int, int]] = []
    pos = 0
    for m in CLAUSE_SPLIT_RE.finditer(masked):
        if m.start() > pos and text[pos : m.start()].strip():
            raw_stage1.append((pos, m.start()))
        pos = m.end()
    if pos < len(text) and text[pos:].strip():
        raw_stage1.append((pos, len(text)))
    if not raw_stage1:
        return [text.strip()]

    slices: list[str] = []
    for s_start, s_end in raw_stage1:
        sub_masked = masked[s_start:s_end]
        sub_raw = text[s_start:s_end]
        and_matches = list(_BARE_AND_RE.finditer(sub_masked))
        if not and_matches:
            seg = sub_raw.strip()
            if seg:
                slices.append(seg)
            continue
        cur = 0
        for idx, am in enumerate(and_matches):
            left_m = sub_masked[cur : am.start()].strip()
            nxt_end = (
                and_matches[idx + 1].start()
                if idx + 1 < len(and_matches)
                else len(sub_masked)
            )
            right_win = sub_masked[am.end() : nxt_end].strip()
            right_rest = sub_masked[am.end() :].strip()
            left_has_verb = bool(
                re.search(
                    r"\b(?:is|are|was|were|be|been|have|has|had|do|does|did|can|could|may|might|will|would|shall|should|"
                    r"increased|decreased|reduced|elevated|promoted|inhibited|suppressed|induced|activated|regulated|caused|"
                    r"drove|led|resulted|associated|correlated|showed|exhibited|remained|rose|fell|grew|declined|failed|"
                    r"lacked|accumulated|expressed|bound|interacted|prevented|protected|enhanced|diminished|improved|impaired)\b",
                    left_m,
                    re.IGNORECASE,
                )
            )
            right_has_verb = bool(
                re.search(
                    r"\b(?:is|are|was|were|be|been|have|has|had|do|does|did|can|could|may|might|will|would|shall|should|"
                    r"increased|decreased|reduced|elevated|promoted|inhibited|suppressed|induced|activated|regulated|caused|"
                    r"drove|led|resulted|associated|correlated|showed|exhibited|remained|rose|fell|grew|declined|failed|"
                    r"lacked|accumulated|expressed|bound|interacted|prevented|protected|enhanced|diminished|improved|impaired)\b",
                    right_win,
                    re.IGNORECASE,
                )
            )
            if (
                left_m
                and right_rest
                and (
                    (_chunk_has_any_cue(left_m) and _chunk_has_any_cue(right_win))
                    or (left_has_verb and right_has_verb)
                )
            ):
                seg = sub_raw[cur : am.start()].strip()
                if seg:
                    slices.append(seg)
                cur = am.end()
        tail = sub_raw[cur:].strip()
        if tail:
            slices.append(tail)
    return slices or [text.strip()]


def _extract_approx_numeric_occurrences(
    text: str,
) -> list[tuple[tuple[str, ...], bool]]:
    """Extract ordered (canonical_numeric_sig, has_approx_hedge) occurrences from text."""
    masked = _mask_citations_for_clause_split(text)
    for g in extract_citation_groups(text):
        masked = masked[: g.start] + (" " * (g.end - g.start)) + masked[g.end :]
    masked = INLINE_CODE_SPAN_RE.sub(lambda m: " " * (m.end() - m.start()), masked)

    occs: list[tuple[tuple[str, ...], bool]] = []
    for m in APPROX_NUM_SPAN_RE.finditer(masked):
        prefix_ctx = masked[max(0, m.start() - 24) : m.start()]
        if APPROX_NON_MEASUREMENT_PREFIX_RE.search(prefix_ctx):
            continue
        suffix_ctx = masked[m.end() : min(len(masked), m.end() + 18)]
        n1 = canonicalize_number(m.group(1))
        n2 = canonicalize_number(m.group(2)) if m.group(2) else None
        sig: tuple[str, ...] = (n1, n2) if n2 is not None else (n1,)
        has_approx = bool(
            APPROX_PREFIX_RE.search(prefix_ctx) or APPROX_SUFFIX_RE.search(suffix_ctx)
        )
        occs.append((sig, has_approx))
    return occs


def _extract_approx_numeric_signatures(
    text: str,
) -> dict[tuple[str, ...], Counter[bool]]:
    """Map aligned numeric signatures to Counter of whether an adjacent approx hedge is present."""
    out: dict[tuple[str, ...], Counter[bool]] = {}
    for sig, has_approx in _extract_approx_numeric_occurrences(text):
        out.setdefault(sig, Counter())[has_approx] += 1
    return out


def _extract_malformed_candidate_keys(snippets: list[str]) -> list[str]:
    """Recover plausible citation key tokens from unparsable group snippets to separate syntax errors from key deletion."""
    keys: list[str] = []
    for raw in snippets:
        inner = raw
        if "{" in inner and "}" in inner:
            inner = inner[inner.find("{") + 1 : inner.rfind("}")]
        elif inner.startswith("[") and inner.endswith("]"):
            inner = inner[1:-1]
        for tok in re.split(r"[,，;；\s]+", inner):
            cleaned = tok.lstrip("-@").strip()
            if cleaned and CITE_KEY_TOKEN_RE.match(cleaned):
                keys.append(cleaned)
    return keys


def _compare_citation_group_lists(
    b_groups: list[CitationGroup],
    a_groups: list[CitationGroup],
    b_malformed: list[str],
    a_malformed: list[str],
    *,
    label: str,
    line: int,
    snippet: str,
    drift_code: str,
    findings: list[Finding],
) -> None:
    """Compare structured citation groups: key/group/locator mismatch -> FAIL; pure intra-group reorder or syntax-only malformed -> REVIEW_REQUIRED."""

    def _norm_kind(kind: str) -> str:
        if kind in {"author_year_en", "author_year_zh", "author_year_paren"}:
            return "author_year"
        return kind

    b_exact = [(_norm_kind(g.kind), g.group_locator, g.items) for g in b_groups]
    a_exact = [(_norm_kind(g.kind), g.group_locator, g.items) for g in a_groups]

    if b_malformed or a_malformed:
        findings.append(
            Finding(
                code="UNPARSABLE_CITATION_GROUP",
                severity="REVIEW_REQUIRED",
                file=label,
                line=line,
                detail=(
                    f"Unparsable multi-key citation syntax detected "
                    f"(before={b_malformed}; after={a_malformed}); verify attribution manually."
                ),
                snippet=snippet,
            )
        )
        # If both sides have identical malformed snippets, still compare the well-formed groups normally
        # so locator/key drift in parsed groups (e.g. [@k1, p. 5] -> [@k1, p. 8]) is never masked!
        if b_malformed != a_malformed:
            b_all = [
                key for g in b_groups for key, _ in g.items
            ] + _extract_malformed_candidate_keys(b_malformed)
            a_all = [
                key for g in a_groups for key, _ in g.items
            ] + _extract_malformed_candidate_keys(a_malformed)
            b_by_keys = Counter(tuple(sorted(k for k, _ in g.items)) for g in b_groups)
            a_by_keys = Counter(tuple(sorted(k for k, _ in g.items)) for g in a_groups)
            shared_keys = set(b_by_keys) & set(a_by_keys)
            parsed_locator_drift = any(
                Counter(
                    (_norm_kind(g.kind), g.group_locator, g.items)
                    for g in b_groups
                    if tuple(sorted(k for k, _ in g.items)) == sk
                )
                != Counter(
                    (_norm_kind(g.kind), g.group_locator, g.items)
                    for g in a_groups
                    if tuple(sorted(k for k, _ in g.items)) == sk
                )
                for sk in shared_keys
            )
            if Counter(b_all) == Counter(a_all) and not parsed_locator_drift:
                return

    if b_exact == a_exact:
        return

    pure_intra_reorder = (
        len(b_groups) == len(a_groups)
        and len(b_groups) > 0
        and all(
            _norm_kind(bg.kind) == _norm_kind(ag.kind)
            and _norm_kind(bg.kind)
            in {"brace", "latex", "pandoc", "author_year", "numeric"}
            and bg.group_locator == ag.group_locator
            and Counter(bg.items) == Counter(ag.items)
            for bg, ag in zip(b_groups, a_groups)
        )
    )
    if pure_intra_reorder:
        reordered = [
            (
                [k for k, _ in bg.items],
                [k for k, _ in ag.items],
            )
            for bg, ag in zip(b_groups, a_groups)
            if bg.items != ag.items
        ]
        findings.append(
            Finding(
                code="CITATION_GROUP_ORDER_SHIFT",
                severity="REVIEW_REQUIRED",
                file=label,
                line=line,
                detail=(
                    f"Intra-group citation key order changed with identical key set and locators: "
                    f"{reordered}; verify ordering contract."
                ),
                snippet=snippet,
            )
        )
        return

    b_flat = [key for g in b_groups for key, _ in g.items]
    a_flat = [key for g in a_groups for key, _ in g.items]
    findings.append(
        Finding(
            code=drift_code,
            severity="FAIL",
            file=label,
            line=line,
            detail=(
                f"Citation attribution, key set, locator, or group sequence changed. "
                f"Before={b_flat} (groups={len(b_groups)}); After={a_flat} (groups={len(a_groups)})."
            ),
            snippet=snippet,
        )
    )


def _chunk_has_any_cue(chunk: str) -> bool:
    if (
        NEGATION_RE.search(chunk)
        or POSITIVE_DIR_RE.search(chunk)
        or NEGATIVE_DIR_RE.search(chunk)
        or CORRELATIONAL_CUE_RE.search(chunk)
        or CAUSAL_CUE_RE.search(chunk)
        or HEDGE_CUE_RE.search(chunk)
        or BOOSTER_CUE_RE.search(chunk)
    ):
        return True
    return any(pat.search(chunk) for _, pat in QUANTIFIER_RISK_PATTERNS)


def _split_clause_level_bare_and(chunk: str) -> list[str]:
    """Split bare 'and' only when both halves look like clauses/predicates, not NPs."""
    matches = list(_BARE_AND_RE.finditer(chunk))
    if not matches:
        return [chunk]
    parts: list[str] = []
    start = 0
    for idx, m in enumerate(matches):
        left = chunk[start : m.start()].strip()
        next_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(chunk)
        right_window = chunk[m.end() : next_end].strip()
        right_rest = chunk[m.end() :].strip()
        left_words = re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff]", left)
        right_words = re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff]", right_rest)
        if len(left_words) < 2 or len(right_words) < 2:
            continue
        left_cue = _chunk_has_any_cue(left)
        right_cue = _chunk_has_any_cue(right_window) or _chunk_has_any_cue(right_rest)
        left_pred = left_cue or bool(_EN_CLAUSE_PREDICATE_RE.search(left))
        right_pred = right_cue or bool(_EN_CLAUSE_PREDICATE_RE.search(right_window))
        if (left_cue and right_cue) or (
            (left_cue or right_cue) and left_pred and right_pred
        ):
            parts.append(left)
            start = m.end()
    tail = chunk[start:].strip()
    if tail:
        parts.append(tail)
    return parts or [chunk]


def _chunk_has_non_neg_cue(chunk: str) -> bool:
    return bool(
        POSITIVE_DIR_RE.search(chunk)
        or NEGATIVE_DIR_RE.search(chunk)
        or CORRELATIONAL_CUE_RE.search(chunk)
        or CAUSAL_CUE_RE.search(chunk)
        or HEDGE_CUE_RE.search(chunk)
        or BOOSTER_CUE_RE.search(chunk)
    )


def _split_contrast_without(chunk: str) -> list[str]:
    """Split before 'without' only when both halves carry polarity/causal/modal cues.

    This splits contrast swaps like 'increased biomass without reducing mortality'
    while keeping negated modifiers like 'altered growth without affecting yield'
    attached to their host clause.
    """
    parts: list[str] = []
    start = 0
    for m in _CONTRAST_WITHOUT_RE.finditer(chunk):
        left = chunk[start : m.start()].strip()
        right = chunk[m.end() :].strip()
        if (
            left
            and right
            and _chunk_has_non_neg_cue(left)
            and _chunk_has_non_neg_cue(right)
        ):
            parts.append(left)
            start = m.end()
    tail = chunk[start:].strip()
    if tail:
        parts.append(tail)
    return parts or [chunk]


def _split_clauses(text: str) -> list[str]:
    if not text.strip():
        return []
    masked = _mask_citations_for_clause_split(text)
    stage1 = [c.strip() for c in CLAUSE_SPLIT_RE.split(masked) if c and c.strip()]
    clauses: list[str] = []
    for chunk in stage1:
        for sub in _split_contrast_without(chunk):
            clauses.extend(_split_clause_level_bare_and(sub))
    return clauses or [masked.strip()]


def _clause_negation_signature(clauses: list[str]) -> list[tuple[int, int]]:
    return [
        (
            len(NEGATION_RE.findall(NOT_ONLY_RE.sub(" ", c))),
            len(NOT_ONLY_RE.findall(c)),
        )
        for c in clauses
    ]


def _clause_polarity_signature(clauses: list[str]) -> list[tuple[int, int]]:
    return [
        (len(POSITIVE_DIR_RE.findall(c)), len(NEGATIVE_DIR_RE.findall(c)))
        for c in clauses
    ]


def _clause_causal_signature(clauses: list[str]) -> list[tuple[int, int]]:
    return [
        (len(CORRELATIONAL_CUE_RE.findall(c)), len(CAUSAL_CUE_RE.findall(c)))
        for c in clauses
    ]


def _clause_modality_signature(clauses: list[str]) -> list[tuple[int, int]]:
    return [
        (len(HEDGE_CUE_RE.findall(c)), len(BOOSTER_CUE_RE.findall(c))) for c in clauses
    ]


def _clause_quantifier_signature(
    clauses: list[str],
) -> list[tuple[tuple[str, int], ...]]:
    sigs: list[tuple[tuple[str, int], ...]] = []
    for c in clauses:
        items: list[tuple[str, int]] = []
        for name, pat in QUANTIFIER_RISK_PATTERNS:
            cnt = len(pat.findall(c))
            if cnt:
                items.append((name, cnt))
        sigs.append(tuple(items))
    return sigs


def _clause_content_shingles(clause: str, dimension: str) -> set[str]:
    """Build proposition-content shingles after stripping cue tokens for a given dimension."""
    clean = clause
    if dimension == "negation":
        clean = NOT_ONLY_RE.sub(" ", clean)
        clean = _ZH_NEG_PREFIX_STRIP_RE.sub("", clean)
        clean = NEGATION_RE.sub(" ", clean)
    elif dimension == "polarity":
        clean = POSITIVE_DIR_RE.sub(" ", clean)
        clean = NEGATIVE_DIR_RE.sub(" ", clean)
    elif dimension == "causal":
        clean = CORRELATIONAL_CUE_RE.sub(" ", clean)
        clean = CAUSAL_CUE_RE.sub(" ", clean)
    elif dimension == "modality":
        clean = HEDGE_CUE_RE.sub(" ", clean)
        clean = BOOSTER_CUE_RE.sub(" ", clean)
    elif dimension == "quantifier":
        for _, pat in QUANTIFIER_RISK_PATTERNS:
            clean = pat.sub(" ", clean)

    shingles: set[str] = set()
    en_tokens = re.findall(r"[A-Za-z0-9]+", clean)
    for idx, tok in enumerate(en_tokens):
        low = tok.lower()
        if low == "a":
            # Keep identifier "A" (e.g., "Treatment A", "A may increase") while skipping
            # indefinite article "a" / sentence-initial "A <lowercase-noun>".
            is_sentence_art = (
                idx == 0
                and tok == "A"
                and idx + 1 < len(en_tokens)
                and en_tokens[idx + 1].islower()
                and not _EN_CLAUSE_PREDICATE_RE.fullmatch(en_tokens[idx + 1])
            )
            if tok == "a" or is_sentence_art:
                continue
            shingles.add("id:a")
            continue
        if low in _EN_SHINGLE_STOP:
            continue
        if len(low) == 1 and tok.isupper():
            shingles.add(f"id:{low}")
            continue
        if len(low) >= 4:
            shingles.add(low[:4])
        shingles.add(low)

    for run in re.findall(r"[\u4e00-\u9fff]+", clean):
        chars = [ch for ch in run if ch not in _ZH_SHINGLE_STOP]
        for ch in chars:
            shingles.add(ch)
        for i in range(len(chars) - 1):
            shingles.add(chars[i] + chars[i + 1])
    return shingles


def _clause_subject_head(clause: str) -> str:
    """Extract a lightweight leading subject/topic key for unique-head clause alignment."""
    stripped = clause.strip()
    if not stripped:
        return ""
    if "\u4e00" <= stripped[0] <= "\u9fff":
        cjk_head = re.match(r"[\u4e00-\u9fff]{2,}", stripped)
        if cjk_head and len(cjk_head.group(0)) >= 4:
            return cjk_head.group(0)[:3]
        return ""
    words = re.findall(r"[A-Za-z0-9]+", stripped)
    if len(words) >= 3:
        w0 = words[0].lower()
        w1 = words[1].lower()
        if (
            w0 in ("the", "this", "that", "these", "those", "a", "an")
            and len(words) >= 4
        ):
            return f"{words[1].lower()} {words[2].lower()}"
        return f"{w0} {w1}"
    return ""


def _jaccard(s1: set[str], s2: set[str]) -> float:
    union = s1 | s2
    return len(s1 & s2) / len(union) if union else 0.0


def _has_clause_cue_shift(
    b_clauses: list[str],
    b_sig: list[Any],
    a_clauses: list[str],
    a_sig: list[Any],
    *,
    dimension: str,
    zero_sig: Any = (0, 0),
    polarity_opposite_only: bool = False,
) -> bool:
    """Detect per-clause cue swaps without false-alarming on moved (0,0) modifiers.

    1. Multi-cue active-sequence check: when >= 2 clauses carry non-zero cues on both
       sides, any change in the active-cue sequence (ignoring moved empty modifiers)
       flags a swap.
    2. Unique leading-subject head alignment: catches full-predicate swaps across
       distinct parallel subjects (e.g. '处理甲并无明显变化，而处理乙变化显著' swapped).
    3. Symmetric content-aligned clause check: aligns each active clause to its best
       content match across revisions and flags when a cue migrated onto a different
       proposition (even across single-cue negation/causal/quantifier swaps or when a
       fronted modifier changes clause count).
    """
    b_active = [sig for sig in b_sig if sig != zero_sig]
    a_active = [sig for sig in a_sig if sig != zero_sig]
    if (
        not polarity_opposite_only
        and len(b_active) == len(a_active) >= 2
        and b_active != a_active
    ):
        return True

    if len(b_clauses) < 2 or len(a_clauses) < 2:
        return False
    if len(set(b_sig)) < 2 and len(set(a_sig)) < 2:
        return False

    def _is_conflict(s1: Any, s2: Any) -> bool:
        if s1 == s2:
            return False
        if polarity_opposite_only:
            p1, n1 = s1
            p2, n2 = s2
            return (p1 > p2 and n2 > n1) or (n1 > n2 and p2 > p1)
        return True

    b_heads = [_clause_subject_head(c) for c in b_clauses]
    a_heads = [_clause_subject_head(c) for c in a_clauses]
    b_head_counts = Counter(h for h in b_heads if h)
    a_head_counts = Counter(h for h in a_heads if h)
    a_unique_head_sig = {
        h: sig for h, sig in zip(a_heads, a_sig) if h and a_head_counts[h] == 1
    }
    head_b_active_conflict = False
    head_a_active_conflict = False
    for bh, bsig in zip(b_heads, b_sig):
        if bh and b_head_counts[bh] == 1 and bh in a_unique_head_sig:
            asig = a_unique_head_sig[bh]
            if _is_conflict(bsig, asig):
                if bsig != zero_sig and asig != zero_sig:
                    return True
                if bsig != zero_sig:
                    head_b_active_conflict = True
                if asig != zero_sig:
                    head_a_active_conflict = True
    if head_b_active_conflict and head_a_active_conflict:
        return True

    b_items = [
        (_clause_content_shingles(c, dimension), sig)
        for c, sig in zip(b_clauses, b_sig)
    ]
    a_items = [
        (_clause_content_shingles(c, dimension), sig)
        for c, sig in zip(a_clauses, a_sig)
    ]

    def _direction_mismatched(
        src_items: list[tuple[set[str], Any]], dst_items: list[tuple[set[str], Any]]
    ) -> bool:
        for src_sh, src_sig in src_items:
            if src_sig == zero_sig or not src_sh:
                continue
            same_scores = [
                _jaccard(src_sh, dst_sh)
                for dst_sh, dst_sig in dst_items
                if dst_sig == src_sig and dst_sh
            ]
            diff_scores = [
                _jaccard(src_sh, dst_sh)
                for dst_sh, dst_sig in dst_items
                if _is_conflict(src_sig, dst_sig) and dst_sh
            ]
            if not diff_scores:
                continue
            best_same = max(same_scores, default=0.0)
            best_diff = max(diff_scores)
            if (best_diff >= 0.35 and best_diff > best_same + 0.15) or (
                best_diff >= 0.75 and best_diff > best_same + 0.05
            ):
                return True
        return False

    return _direction_mismatched(b_items, a_items) and _direction_mismatched(
        a_items, b_items
    )


def _quantifier_article_signature(
    text: str,
) -> tuple[Counter[str], dict[str, tuple[int, int]]]:
    q_counts: Counter[str] = Counter()
    for name, pat in QUANTIFIER_RISK_PATTERNS:
        cnt = len(pat.findall(text))
        if cnt:
            q_counts[name] = cnt

    # Track (indef_count, def_count) per uniqueness target so modifier insertion
    # ("the mechanism of heat" -> "the heat-tolerance mechanism") does not false-alarm,
    # while true indef<->def flips ("a primary endpoint" -> "the primary endpoint") trigger.
    u_counts: dict[str, list[int]] = {}
    for m in UNIQUENESS_ARTICLE_RE.finditer(text):
        art = m.group("art").lower()
        target = re.sub(r"\s+", " ", m.group("target").lower()).strip()
        bucket = u_counts.setdefault(target, [0, 0])
        if art in ("a", "an", "one"):
            bucket[0] += 1
        else:
            bucket[1] += 1
    return q_counts, {k: (v[0], v[1]) for k, v in u_counts.items()}


def _normalize_boundary_tokens(text: str) -> list[str]:
    """Normalize punctuation and lightweight sentence-join conjunctions to detect pure splits."""
    clean = normalize_unicode(text).lower()
    clean = re.sub(r"\b(?:and|but|so)\b", " ", clean)
    return re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]", clean)


def _split_text_units(text: str, *, include_semicolons: bool) -> list[tuple[int, str]]:
    """Split text into (line_no, unit) pairs after masking citation-internal punctuation."""
    units: list[tuple[int, str]] = []
    zh_boundary_re = (
        re.compile(r"(?<=[。！？；])\s*")
        if include_semicolons
        else re.compile(r"(?<=[。！？])\s*")
    )
    en_boundary_re = (
        re.compile(r"(?<=[.!?;])\s+")
        if include_semicolons
        else re.compile(r"(?<=[.!?])\s+")
    )
    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        masked_line = _mask_citations_for_clause_split(line)
        zh_spans: list[tuple[int, int]] = []
        pos = 0
        for m in zh_boundary_re.finditer(masked_line):
            if m.start() > pos:
                zh_spans.append((pos, m.start()))
            pos = m.end()
        if pos < len(line):
            zh_spans.append((pos, len(line)))

        for s_start, s_end in zh_spans:
            orig_part = line[s_start:s_end].strip()
            if not orig_part:
                continue
            # Compute trimmed slice offsets so masked_part aligns 1:1 with orig_part
            lead_ws = len(line[s_start:s_end]) - len(line[s_start:s_end].lstrip())
            p_start = s_start + lead_ws
            p_end = p_start + len(orig_part)
            masked_part = masked_line[p_start:p_end]

            en_spans: list[tuple[int, int]] = []
            epos = 0
            for m in en_boundary_re.finditer(masked_part):
                if m.start() > epos:
                    en_spans.append((epos, m.start()))
                epos = m.end()
            if epos < len(orig_part):
                en_spans.append((epos, len(orig_part)))

            buf_start: int | None = None
            buf_end: int = 0
            for t_start, t_end in en_spans:
                if buf_start is None:
                    buf_start = t_start
                    buf_end = t_end
                elif ABBREV_END_RE.search(masked_part[buf_start:buf_end]):
                    buf_end = t_end
                else:
                    piece = orig_part[buf_start:buf_end].strip()
                    if piece:
                        units.append((line_no, piece))
                    buf_start = t_start
                    buf_end = t_end
            if buf_start is not None:
                piece = orig_part[buf_start:buf_end].strip()
                if piece:
                    units.append((line_no, piece))
    return units


def _split_natural_sentences(text: str) -> list[tuple[int, str]]:
    """Split text strictly on natural sentence terminators (。！？ / .!?), excluding semicolons."""
    return _split_text_units(text, include_semicolons=False)


def _split_sentences(text: str) -> list[tuple[int, str]]:
    """Split text into semicolon-aware alignment segments without breaking citations or decimals."""
    return _split_text_units(text, include_semicolons=True)


def audit_manuscript(path: Path) -> dict[str, Any]:
    """Run mechanical preflight checks on a single manuscript file."""
    text = read_manuscript_text(path)
    findings: list[Finding] = []
    file_label = path.name

    for line_no, line in enumerate(text.splitlines(), start=1):
        for match in OCR_UNIT_RE.finditer(line):
            findings.append(
                Finding(
                    code="OCR_UNIT_SUSPECT",
                    severity="FAIL",
                    file=file_label,
                    line=line_no,
                    detail=f"Suspected OCR-corrupted unit token: '{match.group(0)}'",
                    snippet=line.strip()[:140],
                )
            )

        for match in UNALIGNED_COMPOUND_UNIT_RE.finditer(line):
            findings.append(
                Finding(
                    code="UNIT_UNALIGNED",
                    severity="FAIL",
                    file=file_label,
                    line=line_no,
                    detail=f"Unaligned or malformed compound unit: '{match.group(0)}'",
                    snippet=line.strip()[:140],
                )
            )

        if META_QUOTE_CUE_RE.search(line):
            findings.append(
                Finding(
                    code="META_QUOTE_REVIEW",
                    severity="REVIEW_REQUIRED",
                    file=file_label,
                    line=line_no,
                    detail="Possible meta-commentary or rule-quote text left inside manuscript prose.",
                    snippet=line.strip()[:140],
                )
            )

        masked_line = NON_METABOLOMICS_MSI_RE.sub("MSI_MASKED", line)
        if re.search(r"\bMSI\b", masked_line) and not AMBIGUOUS_LEVEL_RE.search(
            masked_line
        ):
            findings.append(
                Finding(
                    code="AMBIGUOUS_MSI_QUALIFIER",
                    severity="REVIEW_REQUIRED",
                    file=file_label,
                    line=line_no,
                    detail="Standalone 'MSI' mention without confidence level (1-4) or imaging/domain qualifier.",
                    snippet=line.strip()[:140],
                )
            )

    quantities = extract_quantities(text)
    citation_groups, malformed_cites = extract_citation_groups_with_diagnostics(text)
    cite_counts = citation_count_summary(citation_groups)
    citations = [key for g in citation_groups for key, _ in g.items]
    nat_sentences = _split_natural_sentences(text)
    clause_segments = _split_sentences(text)
    if malformed_cites:
        findings.append(
            Finding(
                code="UNPARSABLE_CITATION_GROUP",
                severity="REVIEW_REQUIRED",
                file=file_label,
                line=0,
                detail=f"Unparsable multi-key citation syntax detected: {malformed_cites}.",
                snippet=malformed_cites[0][:140],
            )
        )

    irradiance_scales = {u.split()[0] for _, _, _, u in quantities if "m^-2 s^-1" in u}
    if "mmol" in irradiance_scales and "μmol" in irradiance_scales:
        findings.append(
            Finding(
                code="UNIT_MISMATCH",
                severity="FAIL",
                file=file_label,
                line=0,
                detail="Both 'mmol m^-2 s^-1' and 'μmol m^-2 s^-1' appear in the same manuscript; verify for OCR μ->m drift.",
                snippet="",
            )
        )

    zotero_fields_detected = 0
    zotero_bibl_detected = 0
    zotero_pref_detected = False
    if path.suffix.lower() == ".docx":
        zrep = extract_docx_zotero_fields(path)
        zotero_fields_detected = len(zrep.citations)
        zotero_bibl_detected = zrep.bibl_count
        zotero_pref_detected = zrep.zotero_pref_detected
        if (
            zotero_pref_detected
            and zotero_fields_detected == 0
            and zotero_bibl_detected == 0
            and len(citations) > 0
        ):
            findings.append(
                Finding(
                    code="ZOTERO_PREF_WITHOUT_FIELDS",
                    severity="REVIEW_REQUIRED",
                    file=file_label,
                    line=0,
                    detail=(
                        "Zotero metadata (ZOTERO_PREF) exists in docProps/custom.xml alongside "
                        "body citations, but 0 live Zotero OOXML citation/bibliography fields remain; "
                        "Zotero fields may have been unlinked or stripped (e.g., by WPS/Word Save-As)."
                    ),
                )
            )
        for corr in zrep.corruptions:
            findings.append(
                Finding(
                    code="ZOTERO_FIELD_CORRUPTED",
                    severity="FAIL",
                    file=file_label,
                    line=0,
                    detail=corr,
                )
            )
        for zf_item in zrep.citations:
            if not zf_item.valid_json:
                findings.append(
                    Finding(
                        code="ZOTERO_FIELD_CORRUPTED",
                        severity="FAIL",
                        file=file_label,
                        line=0,
                        detail=f"Zotero citation #{zf_item.index} ({zf_item.part}): {zf_item.parse_error}",
                    )
                )
            elif not zf_item.display_text:
                findings.append(
                    Finding(
                        code="ZOTERO_FIELD_CORRUPTED",
                        severity="FAIL",
                        file=file_label,
                        line=0,
                        detail=f"Zotero citation #{zf_item.index} (id={zf_item.citation_id}) has empty visible display text.",
                    )
                )
            elif zf_item.plain_citation:
                norm_plain = re.sub(
                    r"\s+", " ", normalize_unicode(zf_item.plain_citation)
                ).strip()
                norm_disp = re.sub(r"\s+", " ", zf_item.display_text).strip()
                if norm_plain and norm_plain != norm_disp:
                    findings.append(
                        Finding(
                            code="ZOTERO_DISPLAY_MISMATCH",
                            severity="REVIEW_REQUIRED",
                            file=file_label,
                            line=0,
                            detail=(
                                f"Zotero citation #{zf_item.index} display text '{norm_disp}' "
                                f"differs from stored plainCitation '{norm_plain}'."
                            ),
                        )
                    )

    verdict, legacy_status = compute_verdict(findings)
    return {
        "file": str(path),
        "verdict": verdict,
        "status": legacy_status,
        "mechanical_scope_note": MECHANICAL_SCOPE_NOTE,
        "quantities_detected": len(quantities),
        "citations_detected": cite_counts["key_occurrences"],
        "citation_groups_detected": cite_counts["groups"],
        "citation_key_occurrences_detected": cite_counts["key_occurrences"],
        "citation_unique_keys_detected": cite_counts["unique_keys"],
        "natural_sentences_detected": len(nat_sentences),
        "clause_segments_detected": len(clause_segments),
        "zotero_fields_detected": zotero_fields_detected,
        "zotero_bibl_detected": zotero_bibl_detected,
        "zotero_pref_detected": zotero_pref_detected,
        "findings": [asdict(f) for f in findings],
        "uncovered_manual_checks": [
            "Unitless prose ratios without attached SI/chemical units",
            "Character-threshold long-sentence alerts and stylistic/AI-flavor phrasing",
            "Reader comprehension, missing experimental methods/subjects/comparators, unexplained constructs, and table column orthogonality (run ColdRead / Naive-Reader gate)",
            "Deep semantic entailment, experimental validity, and unstated causal leaps",
            "Visual figure-panel verification and primary-source full-text concordance",
        ],
    }


def _strip_quotes(text: str) -> str:
    return QUOTED_SPAN_RE.sub(" ", text)


def _check_pair_invariants(
    b_text: str,
    a_text: str,
    a_line: int,
    label: str,
    after_name: str,
    findings: list[Finding],
    *,
    is_aligned_pair: bool = True,
) -> None:
    """Check aligned sentence/chunk invariants, cleanly separating FAIL vs REVIEW_REQUIRED."""
    # 1. Per-aligned-sentence quantity & citation binding (catches cross-sentence swaps)
    if is_aligned_pair and b_text and a_text:
        b_q_seq = [(c, n, u) for _, c, n, u in extract_quantities(b_text)]
        a_q_seq = [(c, n, u) for _, c, n, u in extract_quantities(a_text)]
        if Counter(b_q_seq) != Counter(a_q_seq):
            findings.append(
                Finding(
                    code="INVARIANT_SENTENCE_QUANTITY_DRIFT",
                    severity="FAIL",
                    file=label,
                    line=a_line,
                    detail=f"Per-sentence quantity binding changed: before={b_q_seq}; after={a_q_seq}.",
                    snippet=a_text[:140],
                )
            )
        elif len(b_q_seq) >= 2 and b_q_seq != a_q_seq:
            findings.append(
                Finding(
                    code="QUANTITY_ORDER_OR_BINDING_SHIFT",
                    severity="REVIEW_REQUIRED",
                    file=label,
                    line=a_line,
                    detail=(
                        f"Order of multiple quantities inside sentence changed "
                        f"(possible value swap between groups): before={b_q_seq}; after={a_q_seq}."
                    ),
                    snippet=a_text[:140],
                )
            )

        b_c_groups, b_c_bad = extract_citation_groups_with_diagnostics(b_text)
        a_c_groups, a_c_bad = extract_citation_groups_with_diagnostics(a_text)
        before_count = len(findings)
        _compare_citation_group_lists(
            b_c_groups,
            a_c_groups,
            b_c_bad,
            a_c_bad,
            label=label,
            line=a_line,
            snippet=a_text[:140],
            drift_code="INVARIANT_SENTENCE_CITATION_DRIFT",
            findings=findings,
        )
        has_hard_cite_fail = any(f.severity == "FAIL" for f in findings[before_count:])
        # Always check content-aligned cross-clause citation attribution unless already hard-failed
        # (intra-group reorder REVIEW_REQUIRED must NEVER short-circuit cross-clause attribution checks).
        if not has_hard_cite_fail and (b_c_groups or a_c_groups):
            b_raw_cl = _split_clauses_raw(b_text)
            a_raw_cl = _split_clauses_raw(a_text)
            if len(b_raw_cl) >= 2 and len(a_raw_cl) >= 2:
                b_cl_cites = [Counter(extract_citations(c)) for c in b_raw_cl]
                a_cl_cites = [Counter(extract_citations(c)) for c in a_raw_cl]

                def _strip_cites_for_shingles(clause: str) -> str:
                    out = clause
                    for cg in reversed(extract_citation_groups(clause)):
                        out = out[: cg.start] + " " + out[cg.end :]
                    return out

                b_clean_cl = [_strip_cites_for_shingles(c) for c in b_raw_cl]
                a_clean_cl = [_strip_cites_for_shingles(c) for c in a_raw_cl]
                b_shingles = [
                    _clause_content_shingles(c, "negation") for c in b_clean_cl
                ]
                a_shingles = [
                    _clause_content_shingles(c, "negation") for c in a_clean_cl
                ]

                def _cl_sim(bi: int, ai: int) -> float:
                    if b_clean_cl[bi].strip() == a_clean_cl[ai].strip():
                        return 1.0
                    return _jaccard(b_shingles[bi], a_shingles[ai])

                clause_jump_detected = False
                if len(b_raw_cl) == len(a_raw_cl):
                    # Strict 1-to-1 greedy alignment on citation-stripped clauses (tie-break by position)
                    n_cl = len(b_raw_cl)
                    pairs = sorted(
                        (
                            (
                                _cl_sim(bi, ai),
                                1 if bi == ai else 0,
                                -abs(bi - ai),
                                bi,
                                ai,
                            )
                            for bi in range(n_cl)
                            for ai in range(n_cl)
                        ),
                        reverse=True,
                    )
                    used_b: set[int] = set()
                    used_a: set[int] = set()
                    mapping: dict[int, tuple[int, float]] = {}
                    for sim, _, _, bi, ai in pairs:
                        if bi in used_b or ai in used_a:
                            continue
                        used_b.add(bi)
                        used_a.add(ai)
                        mapping[bi] = (ai, sim)
                    for bi, (ai, sim) in mapping.items():
                        if (
                            (b_cl_cites[bi] or a_cl_cites[ai])
                            and sim >= 0.35
                            and b_cl_cites[bi] != a_cl_cites[ai]
                        ):
                            clause_jump_detected = True
                            break
                elif len(a_raw_cl) > len(b_raw_cl):
                    # Clause split: each after-clause belongs strictly to its SINGLE primary before-clause
                    agg_a_by_b: dict[int, Counter[str]] = {
                        bi: Counter() for bi in range(len(b_raw_cl))
                    }
                    owner_best_sim: dict[int, float] = {
                        bi: 0.0 for bi in range(len(b_raw_cl))
                    }
                    for ai in range(len(a_raw_cl)):
                        best_bi = max(
                            range(len(b_raw_cl)),
                            key=lambda bi: (
                                _cl_sim(bi, ai),
                                -abs(
                                    bi / max(1, len(b_raw_cl))
                                    - ai / max(1, len(a_raw_cl))
                                ),
                            ),
                        )
                        sim = _cl_sim(best_bi, ai)
                        if sim >= 0.25:
                            agg_a_by_b[best_bi].update(a_cl_cites[ai])
                            owner_best_sim[best_bi] = max(owner_best_sim[best_bi], sim)
                    for bi, b_cnt in enumerate(b_cl_cites):
                        if (
                            (b_cnt or agg_a_by_b[bi])
                            and owner_best_sim[bi] >= 0.35
                            and agg_a_by_b[bi] != b_cnt
                        ):
                            clause_jump_detected = True
                            break
                else:
                    # Clause merge: each before-clause belongs strictly to its single primary after-clause
                    agg_b_by_a: dict[int, Counter[str]] = {
                        ai: Counter() for ai in range(len(a_raw_cl))
                    }
                    owner_best_sim_a: dict[int, float] = {
                        ai: 0.0 for ai in range(len(a_raw_cl))
                    }
                    for bi in range(len(b_raw_cl)):
                        best_ai = max(
                            range(len(a_raw_cl)),
                            key=lambda ai: (
                                _cl_sim(bi, ai),
                                -abs(
                                    bi / max(1, len(b_raw_cl))
                                    - ai / max(1, len(a_raw_cl))
                                ),
                            ),
                        )
                        sim = _cl_sim(bi, best_ai)
                        if sim >= 0.25:
                            agg_b_by_a[best_ai].update(b_cl_cites[bi])
                            owner_best_sim_a[best_ai] = max(
                                owner_best_sim_a[best_ai], sim
                            )
                    for ai, a_cnt in enumerate(a_cl_cites):
                        if (
                            (a_cnt or agg_b_by_a[ai])
                            and owner_best_sim_a[ai] >= 0.35
                            and agg_b_by_a[ai] != a_cnt
                        ):
                            clause_jump_detected = True
                            break

                if clause_jump_detected:
                    findings.append(
                        Finding(
                            code="INVARIANT_SENTENCE_CITATION_DRIFT",
                            severity="FAIL",
                            file=label,
                            line=a_line,
                            detail=(
                                f"Citation attribution shifted across content-aligned clauses within sentence: "
                                f"before={[dict(c) for c in b_cl_cites]}; after={[dict(c) for c in a_cl_cites]}."
                            ),
                            snippet=a_text[:140],
                        )
                    )

    # 1b. Approximate numeric qualifier lock ('约' / '~' / 'approximately' / 'ca.') on aligned numbers
    # Checks both multiset count changes AND per-clause / per-occurrence swap on identical repeated numbers.
    if b_text and a_text:
        b_approx = _extract_approx_numeric_signatures(b_text)
        a_approx = _extract_approx_numeric_signatures(a_text)
        approx_shifts: list[str] = []
        for sig in sorted(set(b_approx) & set(a_approx)):
            if (
                sum(b_approx[sig].values()) == sum(a_approx[sig].values())
                and b_approx[sig] != a_approx[sig]
            ):
                approx_shifts.append(
                    f"{'–'.join(sig)} (approx {dict(b_approx[sig])}->{dict(a_approx[sig])})"
                )
        if not approx_shifts:
            # Check clause-aligned binding for repeated equal numbers (e.g., 甲组约37%, 乙组37% -> 甲组37%, 乙组约37%)
            b_raw_cl_a = _split_clauses_raw(b_text)
            a_raw_cl_a = _split_clauses_raw(a_text)
            if len(b_raw_cl_a) == len(a_raw_cl_a) and len(b_raw_cl_a) >= 2:
                b_cl_sh = [_clause_content_shingles(c, "negation") for c in b_raw_cl_a]
                a_cl_sh = [_clause_content_shingles(c, "negation") for c in a_raw_cl_a]
                n_cl = len(b_raw_cl_a)
                cl_pairs = sorted(
                    (
                        (
                            _jaccard(b_cl_sh[bi], a_cl_sh[ai]),
                            1 if bi == ai else 0,
                            -abs(bi - ai),
                            bi,
                            ai,
                        )
                        for bi in range(n_cl)
                        for ai in range(n_cl)
                    ),
                    reverse=True,
                )
                u_b: set[int] = set()
                u_a: set[int] = set()
                for sim, _, _, bi, ai in cl_pairs:
                    if bi in u_b or ai in u_a:
                        continue
                    u_b.add(bi)
                    u_a.add(ai)
                    if sim < 0.35:
                        continue
                    b_ca = _extract_approx_numeric_signatures(b_raw_cl_a[bi])
                    a_ca = _extract_approx_numeric_signatures(a_raw_cl_a[ai])
                    clause_hit = False
                    for sig in sorted(set(b_ca) & set(a_ca)):
                        if (
                            sum(b_ca[sig].values()) == sum(a_ca[sig].values())
                            and b_ca[sig] != a_ca[sig]
                        ):
                            approx_shifts.append(
                                f"{'–'.join(sig)} (clause {bi + 1}->{ai + 1}: {dict(b_ca[sig])}->{dict(a_ca[sig])})"
                            )
                            clause_hit = True
                    if not clause_hit:
                        b_co: dict[tuple[str, ...], list[bool]] = {}
                        a_co: dict[tuple[str, ...], list[bool]] = {}
                        for sig, flag in _extract_approx_numeric_occurrences(
                            b_raw_cl_a[bi]
                        ):
                            b_co.setdefault(sig, []).append(flag)
                        for sig, flag in _extract_approx_numeric_occurrences(
                            a_raw_cl_a[ai]
                        ):
                            a_co.setdefault(sig, []).append(flag)
                        for sig in sorted(set(b_co) & set(a_co)):
                            if (
                                len(b_co[sig]) == len(a_co[sig])
                                and len(b_co[sig]) >= 2
                                and b_co[sig] != a_co[sig]
                            ):
                                approx_shifts.append(
                                    f"{'–'.join(sig)} (in-clause order {b_co[sig]}->{a_co[sig]})"
                                )
            else:
                b_occ = _extract_approx_numeric_occurrences(b_text)
                a_occ = _extract_approx_numeric_occurrences(a_text)
                b_seq_by_sig: dict[tuple[str, ...], list[bool]] = {}
                a_seq_by_sig: dict[tuple[str, ...], list[bool]] = {}
                for sig, flag in b_occ:
                    b_seq_by_sig.setdefault(sig, []).append(flag)
                for sig, flag in a_occ:
                    a_seq_by_sig.setdefault(sig, []).append(flag)
                for sig in sorted(set(b_seq_by_sig) & set(a_seq_by_sig)):
                    if (
                        len(b_seq_by_sig[sig]) == len(a_seq_by_sig[sig])
                        and len(b_seq_by_sig[sig]) >= 2
                        and b_seq_by_sig[sig] != a_seq_by_sig[sig]
                    ):
                        approx_shifts.append(
                            f"{'–'.join(sig)} (order {b_seq_by_sig[sig]}->{a_seq_by_sig[sig]})"
                        )
        if approx_shifts:
            findings.append(
                Finding(
                    code="APPROX_NUMERIC_QUALIFIER_SHIFT",
                    severity="REVIEW_REQUIRED",
                    file=label,
                    line=a_line,
                    detail=(
                        f"Approximate numeric qualifier ('约'/'~'/'approximately') inserted, removed, or swapped "
                        f"next to aligned number(s): {', '.join(approx_shifts)}; verify numerical precision."
                    ),
                    snippet=a_text[:140],
                )
            )

    b_clauses = _split_clauses(b_text)
    a_clauses = _split_clauses(a_text)

    # 2. Negation-scope check (per-clause aware; routes to REVIEW_REQUIRED for scope verification)
    b_neg_sig = _clause_negation_signature(b_clauses)
    a_neg_sig = _clause_negation_signature(a_clauses)
    b_neg = sum(n for n, _ in b_neg_sig)
    a_neg = sum(n for n, _ in a_neg_sig)
    b_not_only = sum(no for _, no in b_neg_sig)
    a_not_only = sum(no for _, no in a_neg_sig)
    neg_per_clause_shifted = bool(b_text and a_text) and _has_clause_cue_shift(
        b_clauses, b_neg_sig, a_clauses, a_neg_sig, dimension="negation"
    )
    if b_neg != a_neg or b_not_only != a_not_only or neg_per_clause_shifted:
        findings.append(
            Finding(
                code="INVARIANT_NEGATION_DRIFT",
                severity="REVIEW_REQUIRED",
                file=label,
                line=a_line,
                detail=(
                    f"Negation structure changed: negations {b_neg}->{a_neg}, "
                    f"'not only' {b_not_only}->{a_not_only} "
                    f"(per-clause (neg,not_only): {b_neg_sig} -> {a_neg_sig}); "
                    f"verify negation scope."
                ),
                snippet=a_text[:140],
            )
        )

    # 3. Unified Direction / Polarity Lock (explicit opposite polarity flip -> FAIL;
    #    per-clause polarity swap/shift with unchanged totals or content-aligned flip -> REVIEW_REQUIRED)
    b_pol_sig = _clause_polarity_signature(b_clauses)
    a_pol_sig = _clause_polarity_signature(a_clauses)
    b_pos = sum(p for p, _ in b_pol_sig)
    b_neg_dir = sum(n for _, n in b_pol_sig)
    a_pos = sum(p for p, _ in a_pol_sig)
    a_neg_dir = sum(n for _, n in a_pol_sig)
    if (b_pos > a_pos and a_neg_dir > b_neg_dir) or (
        b_neg_dir > a_neg_dir and a_pos > b_pos
    ):
        findings.append(
            Finding(
                code="INVARIANT_DIRECTION_DRIFT",
                severity="FAIL",
                file=label,
                line=a_line,
                detail=(
                    f"Opposite directional polarity shift: "
                    f"positive {b_pos}->{a_pos}, negative {b_neg_dir}->{a_neg_dir}."
                ),
                snippet=a_text[:140],
            )
        )
    elif b_text and a_text:
        b_pol_pres = [(int(p > 0), int(n > 0)) for p, n in b_pol_sig]
        a_pol_pres = [(int(p > 0), int(n > 0)) for p, n in a_pol_sig]
        same_pres_totals = sum(p for p, _ in b_pol_pres) == sum(
            p for p, _ in a_pol_pres
        ) and sum(n for _, n in b_pol_pres) == sum(n for _, n in a_pol_pres)
        if _has_clause_cue_shift(
            b_clauses,
            b_pol_pres,
            a_clauses,
            a_pol_pres,
            dimension="polarity",
            polarity_opposite_only=not same_pres_totals,
        ):
            findings.append(
                Finding(
                    code="INVARIANT_DIRECTION_DRIFT",
                    severity="REVIEW_REQUIRED",
                    file=label,
                    line=a_line,
                    detail=(
                        f"Per-clause directional polarity distribution changed "
                        f"(per-clause (pos,neg): {b_pol_sig} -> {a_pol_sig}); "
                        f"verify polarity did not invert across clauses."
                    ),
                    snippet=a_text[:140],
                )
            )

    # 4. Subject / Organism / Experimental-Group / Technical-ID / Scope Shift -> REVIEW_REQUIRED
    if b_text and a_text:
        b_ent_pairs = _extract_entities(b_text)
        a_ent_pairs = _extract_entities(a_text)
        b_ent_labels = [lbl for _, lbl in b_ent_pairs]
        a_ent_labels = [lbl for _, lbl in a_ent_pairs]
        b_q_cnt = len(extract_quantities(b_text))
        b_c_cnt = len(extract_citations(b_text))
        has_multi_bind = b_q_cnt >= 2 or b_c_cnt >= 2

        if Counter(b_ent_labels) != Counter(a_ent_labels):
            findings.append(
                Finding(
                    code="SUBJECT_OR_SCOPE_SHIFT",
                    severity="REVIEW_REQUIRED",
                    file=label,
                    line=a_line,
                    detail=(
                        f"Scientific subject/species/group/scope anchor changed: "
                        f"before={b_ent_labels}; after={a_ent_labels}."
                    ),
                    snippet=a_text[:140],
                )
            )
        else:
            # Order swap check: (a) explicit parallel groups ('Group A'/'Group B', '甲'/'乙'),
            # (b) same-category biological peers under multi-value/citation binding (avoiding
            # false positives on cross-category modifier fronting like 'moss leaves').
            b_grps = [lbl for cat, lbl in b_ent_pairs if cat == "grp"]
            a_grps = [lbl for cat, lbl in a_ent_pairs if cat == "grp"]
            peer_swapped = False
            if len(set(b_grps)) >= 2 and b_grps != a_grps:
                peer_swapped = True
            elif has_multi_bind:
                cats = {cat for cat, _ in b_ent_pairs if cat != "grp"}
                for cat in cats:
                    b_cat = [lbl for c, lbl in b_ent_pairs if c == cat]
                    a_cat = [lbl for c, lbl in a_ent_pairs if c == cat]
                    if len(set(b_cat)) >= 2 and b_cat != a_cat:
                        peer_swapped = True
                        break
            if peer_swapped:
                findings.append(
                    Finding(
                        code="SUBJECT_OR_SCOPE_SHIFT",
                        severity="REVIEW_REQUIRED",
                        file=label,
                        line=a_line,
                        detail=(
                            f"Order of parallel subjects/groups changed (verify value/claim binding): "
                            f"before={b_ent_labels}; after={a_ent_labels}."
                        ),
                        snippet=a_text[:140],
                    )
                )
            else:
                b_tech, b_dig = _extract_tech_identifiers(b_text)
                a_tech, a_dig = _extract_tech_identifiers(a_text)
                if Counter(b_dig) != Counter(a_dig):
                    findings.append(
                        Finding(
                            code="SUBJECT_OR_SCOPE_SHIFT",
                            severity="REVIEW_REQUIRED",
                            file=label,
                            line=a_line,
                            detail=(
                                f"Technical gene/protein/reagent identifier changed: "
                                f"before={b_dig}; after={a_dig}."
                            ),
                            snippet=a_text[:140],
                        )
                    )
                elif (
                    has_multi_bind
                    and len(set(b_tech)) >= 2
                    and Counter(b_tech) == Counter(a_tech)
                    and b_tech != a_tech
                ):
                    findings.append(
                        Finding(
                            code="SUBJECT_OR_SCOPE_SHIFT",
                            severity="REVIEW_REQUIRED",
                            file=label,
                            line=a_line,
                            detail=(
                                f"Order of parallel technical identifiers changed under multi-quantity/citation binding: "
                                f"before={b_tech}; after={a_tech}."
                            ),
                            snippet=a_text[:140],
                        )
                    )

    # 5. Causal vs. Correlational Cue Shift (per-clause aware!) -> REVIEW_REQUIRED
    if b_text and a_text:
        b_caus_sig = _clause_causal_signature(b_clauses)
        a_caus_sig = _clause_causal_signature(a_clauses)
        b_corr = sum(c for c, _ in b_caus_sig)
        a_corr = sum(c for c, _ in a_caus_sig)
        b_caus = sum(ca for _, ca in b_caus_sig)
        a_caus = sum(ca for _, ca in a_caus_sig)
        if (
            b_corr != a_corr
            or b_caus != a_caus
            or _has_clause_cue_shift(
                b_clauses, b_caus_sig, a_clauses, a_caus_sig, dimension="causal"
            )
        ):
            findings.append(
                Finding(
                    code="CAUSAL_STRENGTH_SHIFT",
                    severity="REVIEW_REQUIRED",
                    file=label,
                    line=a_line,
                    detail=(
                        f"Causal/correlational lexical cue changed "
                        f"(correlational {b_corr}->{a_corr}, causal {b_caus}->{a_caus}; "
                        f"per-clause (corr,caus): {b_caus_sig} -> {a_caus_sig}); "
                        f"verify negation scope and actual claim strength."
                    ),
                    snippet=a_text[:140],
                )
            )

    # 6. Modality / Epistemic Certainty Cue Shift (per-clause aware!) -> REVIEW_REQUIRED
    if b_text and a_text:
        b_mod_sig = _clause_modality_signature(b_clauses)
        a_mod_sig = _clause_modality_signature(a_clauses)
        b_tot_h = sum(h for h, _ in b_mod_sig)
        a_tot_h = sum(h for h, _ in a_mod_sig)
        b_tot_b = sum(b for _, b in b_mod_sig)
        a_tot_b = sum(b for _, b in a_mod_sig)
        sig_changed = (
            (b_tot_h != a_tot_h)
            or (b_tot_b != a_tot_b)
            or _has_clause_cue_shift(
                b_clauses, b_mod_sig, a_clauses, a_mod_sig, dimension="modality"
            )
        )
        if sig_changed:
            findings.append(
                Finding(
                    code="MODALITY_CERTAINTY_SHIFT",
                    severity="REVIEW_REQUIRED",
                    file=label,
                    line=a_line,
                    detail=(
                        f"Epistemic modality/certainty cue distribution changed "
                        f"(per-clause (hedge,booster): {b_mod_sig} -> {a_mod_sig})."
                    ),
                    snippet=a_text[:140],
                )
            )

    # 7. Quantifier / Uniqueness-Article Semantic-Risk Gate (Wall R2-02, per-clause aware) -> REVIEW_REQUIRED
    if b_text and a_text:
        b_q, b_u = _quantifier_article_signature(b_text)
        a_q, a_u = _quantifier_article_signature(a_text)
        b_q_sig = _clause_quantifier_signature(b_clauses)
        a_q_sig = _clause_quantifier_signature(a_clauses)
        q_clause_shifted = _has_clause_cue_shift(
            b_clauses,
            b_q_sig,
            a_clauses,
            a_q_sig,
            dimension="quantifier",
            zero_sig=(),
        )
        u_flips: dict[str, str] = {}
        for target in sorted(set(b_u) & set(a_u)):
            b_ind, b_def = b_u[target]
            a_ind, a_def = a_u[target]
            if (b_ind > a_ind and a_def > b_def) or (b_def > a_def and a_ind > b_ind):
                u_flips[target] = (
                    f"(indef:{b_ind}->def:{a_def}; def:{b_def}->indef:{a_ind})"
                )
        if b_q != a_q or q_clause_shifted or u_flips:
            parts: list[str] = []
            if b_q != a_q:
                parts.append(f"quantifiers {dict(b_q)}->{dict(a_q)}")
            elif q_clause_shifted:
                parts.append(f"per-clause quantifiers {b_q_sig}->{a_q_sig}")
            if u_flips:
                parts.append(f"uniqueness-determiner flips {u_flips}")
            findings.append(
                Finding(
                    code="QUANTIFIER_OR_ARTICLE_RISK",
                    severity="REVIEW_REQUIRED",
                    file=label,
                    line=a_line,
                    detail=(
                        f"High-risk quantifier or uniqueness-article shift ({'; '.join(parts)}); "
                        f"exit mechanical batching and verify scientific meaning."
                    ),
                    snippet=a_text[:140],
                )
            )

    # 8. Sentence/clause-level promotional word insertions (exempting direct quotes)
    b_clean = _strip_quotes(b_text)
    a_clean = _strip_quotes(a_text)
    b_words = Counter(
        m.group(0).lower() for m in PROMOTIONAL_WORDS_RE.finditer(b_clean)
    )
    a_words = Counter(
        m.group(0).lower() for m in PROMOTIONAL_WORDS_RE.finditer(a_clean)
    )
    inserted = sorted(w for w, cnt in a_words.items() if cnt > b_words[w])
    if inserted:
        findings.append(
            Finding(
                code="UNREQUESTED_EVALUATIVE_WORD",
                severity="REVIEW_REQUIRED",
                file=after_name,
                line=a_line,
                detail=f"Unrequested promotional/evaluative word(s) added on line {a_line}: {inserted}",
                snippet=a_text[:140],
            )
        )


def _compare_docx_zotero(
    before_path: Path, after_path: Path, label: str, findings: list[Finding]
) -> dict[str, int]:
    """Compare DOCX Zotero OOXML citation & bibliography fields across revisions."""
    if before_path.suffix.lower() != ".docx" or after_path.suffix.lower() != ".docx":
        return {"before_zotero_fields": 0, "after_zotero_fields": 0}

    b_rep = extract_docx_zotero_fields(before_path)
    a_rep = extract_docx_zotero_fields(after_path)

    for corr in a_rep.corruptions:
        findings.append(
            Finding(
                code="ZOTERO_FIELD_CORRUPTED",
                severity="FAIL",
                file=label,
                line=0,
                detail=corr,
            )
        )

    b_keys = [c.item_keys for c in b_rep.citations]
    a_keys = [c.item_keys for c in a_rep.citations]

    if len(b_rep.citations) > 0 and len(a_rep.citations) < len(b_rep.citations):
        findings.append(
            Finding(
                code="ZOTERO_FIELD_STRIPPED",
                severity="FAIL",
                file=label,
                line=0,
                detail=(
                    f"Zotero OOXML citation field count dropped ({len(b_rep.citations)} -> {len(a_rep.citations)}); "
                    f"citation field codes may have been unlinked or stripped into plain text."
                ),
            )
        )
        # Also surface item-ID drift if remaining citations were altered to different items
        if a_keys and not set(a_keys).issubset(set(b_keys)):
            findings.append(
                Finding(
                    code="ZOTERO_ITEM_ID_DRIFT",
                    severity="FAIL",
                    file=label,
                    line=0,
                    detail=f"Remaining Zotero citation item identities also changed. Before={b_keys}; After={a_keys}",
                )
            )
    elif b_keys != a_keys:
        findings.append(
            Finding(
                code="ZOTERO_ITEM_ID_DRIFT",
                severity="FAIL",
                file=label,
                line=0,
                detail=f"Zotero citation item identities/order changed. Before={b_keys}; After={a_keys}",
            )
        )
    else:
        for bc, ac in zip(b_rep.citations, a_rep.citations):
            if bc.display_text != ac.display_text:
                findings.append(
                    Finding(
                        code="ZOTERO_DISPLAY_TEXT_CHANGED",
                        severity="REVIEW_REQUIRED",
                        file=label,
                        line=0,
                        detail=(
                            f"Zotero citation #{ac.index} item ID unchanged, but display text changed: "
                            f"'{bc.display_text}' -> '{ac.display_text}'."
                        ),
                    )
                )

    if b_rep.bibl_count > 0 and a_rep.bibl_count < b_rep.bibl_count:
        findings.append(
            Finding(
                code="ZOTERO_BIBL_DRIFT",
                severity="FAIL",
                file=label,
                line=0,
                detail=f"ADDIN ZOTERO_BIBL field count dropped ({b_rep.bibl_count} -> {a_rep.bibl_count}).",
            )
        )

    return {
        "before_zotero_fields": len(b_rep.citations),
        "after_zotero_fields": len(a_rep.citations),
    }


def compare_revisions(
    before_path: Path, after_path: Path, *, mode: str = "polish"
) -> dict[str, Any]:
    """Compare before vs. after drafts for propositional invariant & Zotero field drift."""
    before_text = read_manuscript_text(before_path)
    after_text = read_manuscript_text(after_path)
    findings: list[Finding] = []
    label = f"{before_path.name} -> {after_path.name}"

    # 1. Quantity, Range, Unit & Comparator Lock (document-level normalized multiset)
    b_quants = Counter((c, n, u) for _, c, n, u in extract_quantities(before_text))
    a_quants = Counter((c, n, u) for _, c, n, u in extract_quantities(after_text))
    b_comps = Counter(extract_comparator_numbers(before_text))
    a_comps = Counter(extract_comparator_numbers(after_text))

    if b_quants != a_quants or b_comps != a_comps:
        details: list[str] = []
        if b_quants != a_quants:
            removed_q = list((b_quants - a_quants).elements())
            added_q = list((a_quants - b_quants).elements())
            details.append(f"quantities Removed={removed_q}; Added={added_q}")
        if b_comps != a_comps:
            removed_c = list((b_comps - a_comps).elements())
            added_c = list((a_comps - b_comps).elements())
            details.append(f"comparators Removed={removed_c}; Added={added_c}")
        findings.append(
            Finding(
                code="INVARIANT_QUANTITY_DRIFT",
                severity="FAIL",
                file=label,
                line=0,
                detail=f"Quantity/range/unit/comparator mismatch ({'; '.join(details)}).",
            )
        )

    # 2. Symmetric Statistical / Sample-Size Claim & Standalone Decimal Lock
    # Normalized so 'n = 8' == 'n=8', while deleting OR adding 'n = 8' is caught.
    b_stats = Counter(extract_stat_claims(before_text))
    a_stats = Counter(extract_stat_claims(after_text))
    removed_stats = sorted((b_stats - a_stats).elements())
    added_stats = sorted((a_stats - b_stats).elements())

    def _strip_quants_and_stats(t: str) -> str:
        t = RANGE_QUANTITY_RE.sub(" ", t)
        t = QUANTITY_RE.sub(" ", t)
        t = STAT_CLAIM_RE.sub(" ", t)
        return t

    b_decimals = Counter(DECIMAL_NUM_RE.findall(_strip_quants_and_stats(before_text)))
    a_decimals = Counter(DECIMAL_NUM_RE.findall(_strip_quants_and_stats(after_text)))
    removed_decimals = sorted((b_decimals - a_decimals).elements())
    added_decimals = sorted((a_decimals - b_decimals).elements())

    if removed_stats or added_stats or removed_decimals or added_decimals:
        parts: list[str] = []
        if removed_stats:
            parts.append(f"removed_stats={removed_stats}")
        if added_stats:
            parts.append(f"added_stats={added_stats}")
        if removed_decimals:
            parts.append(f"removed_decimals={removed_decimals}")
        if added_decimals:
            parts.append(f"added_decimals={added_decimals}")
        code = (
            "INVARIANT_UNGROUNDED_STAT_ADDED"
            if (added_stats or added_decimals)
            and not (removed_stats or removed_decimals)
            else "INVARIANT_STAT_DRIFT"
        )
        findings.append(
            Finding(
                code=code,
                severity="FAIL",
                file=label,
                line=0,
                detail=f"Statistical/numeric claims changed ({', '.join(parts)}).",
            )
        )

    # 3. Document-Level Citation-group, Key-set, Locator & Order Lock (LaTeX, Pandoc, brace, [n], author-year)
    b_cite_groups, b_cite_bad = extract_citation_groups_with_diagnostics(before_text)
    a_cite_groups, a_cite_bad = extract_citation_groups_with_diagnostics(after_text)
    b_cite_counts = citation_count_summary(b_cite_groups)
    a_cite_counts = citation_count_summary(a_cite_groups)
    _compare_citation_group_lists(
        b_cite_groups,
        a_cite_groups,
        b_cite_bad,
        a_cite_bad,
        label=label,
        line=0,
        snippet="",
        drift_code="INVARIANT_CITATION_DRIFT",
        findings=findings,
    )

    # 4. DOCX Zotero OOXML Field Integrity Comparison
    zotero_summary = _compare_docx_zotero(before_path, after_path, label, findings)

    # 5. Natural Sentence vs. Semicolon Segment Tracking & Copy-Mode Natural Boundary Lock
    before_nat_sents = _split_natural_sentences(before_text)
    after_nat_sents = _split_natural_sentences(after_text)
    before_sents = _split_sentences(before_text)
    after_sents = _split_sentences(after_text)
    if mode == "copy":
        if len(before_nat_sents) != len(after_nat_sents):
            findings.append(
                Finding(
                    code="COPY_SENTENCE_BOUNDARY_EXCEEDED",
                    severity="FAIL",
                    file=label,
                    line=after_nat_sents[0][0] if after_nat_sents else 0,
                    detail=(
                        f"Copy-mode authorization exceeded: natural sentence count changed "
                        f"({len(before_nat_sents)} -> {len(after_nat_sents)}, excluding semicolons); "
                        f"Copy mode locks natural sentence boundaries."
                    ),
                    snippet=after_nat_sents[0][1][:140] if after_nat_sents else "",
                )
            )
        else:
            nat_matcher = difflib.SequenceMatcher(
                None,
                [s for _, s in before_nat_sents],
                [s for _, s in after_nat_sents],
            )
            for n_tag, ni1, ni2, nj1, nj2 in nat_matcher.get_opcodes():
                if n_tag == "equal":
                    continue
                if n_tag in {"insert", "delete"} or (ni2 - ni1) != (nj2 - nj1):
                    first_ln = (
                        after_nat_sents[nj1][0]
                        if nj1 < len(after_nat_sents)
                        else (
                            before_nat_sents[ni1][0]
                            if ni1 < len(before_nat_sents)
                            else 0
                        )
                    )
                    snip = (
                        after_nat_sents[nj1][1][:140]
                        if nj1 < len(after_nat_sents)
                        else (
                            before_nat_sents[ni1][1][:140]
                            if ni1 < len(before_nat_sents)
                            else ""
                        )
                    )
                    findings.append(
                        Finding(
                            code="COPY_SENTENCE_BOUNDARY_EXCEEDED",
                            severity="FAIL",
                            file=label,
                            line=first_ln,
                            detail=(
                                f"Copy-mode authorization exceeded: natural sentence alignment shifted "
                                f"({ni2 - ni1} -> {nj2 - nj1}); Copy mode locks natural sentence boundaries."
                            ),
                            snippet=snip,
                        )
                    )
                elif (ni2 - ni1) >= 1:
                    k_len = ni2 - ni1
                    term_re = re.compile(r"[。！？.!?][\"'”’）)\]\s]*$")
                    term_changed = any(
                        bool(term_re.search(before_nat_sents[ni1 + k][1]))
                        != bool(term_re.search(after_nat_sents[nj1 + k][1]))
                        for k in range(k_len)
                    )
                    if term_changed:
                        findings.append(
                            Finding(
                                code="COPY_SENTENCE_BOUNDARY_EXCEEDED",
                                severity="FAIL",
                                file=label,
                                line=after_nat_sents[nj1][0],
                                detail=(
                                    "Copy-mode authorization exceeded: sentence-terminal punctuation "
                                    "changed across line/sentence boundary."
                                ),
                                snippet=after_nat_sents[nj1][1][:140],
                            )
                        )
                    elif k_len >= 2:
                        lost_list: list[Counter[str]] = []
                        gained_list: list[Counter[str]] = []
                        b_edges: list[set[str]] = []
                        a_edges: list[set[str]] = []
                        for k in range(k_len):
                            b_seq = _normalize_boundary_tokens(
                                before_nat_sents[ni1 + k][1]
                            )
                            a_seq = _normalize_boundary_tokens(
                                after_nat_sents[nj1 + k][1]
                            )
                            bt = Counter(b_seq)
                            at = Counter(a_seq)
                            lost_list.append(bt - at)
                            gained_list.append(at - bt)
                            b_edges.append(set(b_seq[:2] + b_seq[-2:]))
                            a_edges.append(set(a_seq[:2] + a_seq[-2:]))
                        migrated = False
                        for k1 in range(k_len):
                            for k2 in range(k_len):
                                if k1 == k2:
                                    continue
                                shared = lost_list[k1] & gained_list[k2]
                                if sum(shared.values()) >= 2:
                                    migrated = True
                                    break
                                edge_hits = [
                                    tok
                                    for tok in shared
                                    if tok not in {"a", "an", "the"}
                                    and (len(tok) >= 2 or "\u4e00" <= tok <= "\u9fff")
                                    and (tok in b_edges[k1] and tok in a_edges[k2])
                                ]
                                if edge_hits:
                                    migrated = True
                                    break
                            if migrated:
                                break
                        if migrated:
                            findings.append(
                                Finding(
                                    code="COPY_SENTENCE_BOUNDARY_EXCEEDED",
                                    severity="FAIL",
                                    file=label,
                                    line=after_nat_sents[nj1][0],
                                    detail=(
                                        "Copy-mode authorization exceeded: clause/token content migrated across "
                                        "natural sentence boundaries despite identical sentence count."
                                    ),
                                    snippet=after_nat_sents[nj1][1][:140],
                                )
                            )
    matcher = difflib.SequenceMatcher(
        None,
        [s for _, s in before_sents],
        [s for _, s in after_sents],
    )
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        b_chunk = before_sents[i1:i2]
        a_chunk = after_sents[j1:j2]

        if tag == "replace" and len(b_chunk) == len(a_chunk):
            for (_, b_s), (a_ln, a_s) in zip(b_chunk, a_chunk):
                _check_pair_invariants(
                    b_s,
                    a_s,
                    a_ln,
                    label,
                    after_path.name,
                    findings,
                    is_aligned_pair=True,
                )
        elif tag == "insert":
            for a_ln, a_s in a_chunk:
                _check_pair_invariants(
                    "",
                    a_s,
                    a_ln,
                    label,
                    after_path.name,
                    findings,
                    is_aligned_pair=False,
                )
        else:
            b_joined = " ".join(s for _, s in b_chunk)
            a_joined = " ".join(s for _, s in a_chunk)
            first_line = a_chunk[0][0] if a_chunk else (b_chunk[0][0] if b_chunk else 0)
            if tag == "delete" and mode != "copy":
                findings.append(
                    Finding(
                        code="SENTENCE_BOUNDARY_CHANGED",
                        severity="REVIEW_REQUIRED",
                        file=label,
                        line=first_line,
                        detail=(
                            f"Whole sentence(s) deleted ({len(b_chunk)} -> 0); "
                            f"verify no scientific finding or qualifier was silently dropped."
                        ),
                        snippet=b_joined[:140],
                    )
                )
            elif tag == "replace" and len(b_chunk) != len(a_chunk) and mode != "copy":
                # Pure punctuation/conjunction split/merge with identical token content
                # should NOT trigger false-positive review fatigue in polish mode.
                pure_split = _normalize_boundary_tokens(
                    b_joined
                ) == _normalize_boundary_tokens(a_joined)
                if not pure_split:
                    findings.append(
                        Finding(
                            code="SENTENCE_BOUNDARY_CHANGED",
                            severity="REVIEW_REQUIRED",
                            file=label,
                            line=first_line,
                            detail=(
                                f"Substantive sentence split/merge ({len(b_chunk)} -> {len(a_chunk)} sentences); "
                                f"verify clause-level subject/citation/number attribution."
                            ),
                            snippet=a_joined[:140],
                        )
                    )
            _check_pair_invariants(
                b_joined,
                a_joined,
                first_line,
                label,
                after_path.name,
                findings,
                is_aligned_pair=False,
            )

    # 6. Run single-file preflight on after_path to catch newly introduced unit/Zotero corruptions
    after_audit = audit_manuscript(after_path)
    existing_keys = {(f.code, f.line, f.detail) for f in findings}
    for item in after_audit["findings"]:
        cand = Finding(**item)
        key = (cand.code, cand.line, cand.detail)
        if key not in existing_keys:
            findings.append(cand)
            existing_keys.add(key)

    verdict, legacy_status = compute_verdict(findings)
    return {
        "mode": "compare",
        "compare_policy": mode,
        "before": str(before_path),
        "after": str(after_path),
        "verdict": verdict,
        "status": legacy_status,
        "mechanical_scope_note": MECHANICAL_SCOPE_NOTE,
        "before_natural_sentences": len(before_nat_sents),
        "after_natural_sentences": len(after_nat_sents),
        "before_clause_segments": len(before_sents),
        "after_clause_segments": len(after_sents),
        "before_citation_counts": b_cite_counts,
        "after_citation_counts": a_cite_counts,
        **zotero_summary,
        "findings": [asdict(f) for f in findings],
        "uncovered_manual_checks": list(after_audit["uncovered_manual_checks"]),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Deterministic manuscript preflight & before/after invariant diff checker."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--files",
        nargs="+",
        help="Explicit manuscript file path(s) (.md, .docx, .tex, .txt, .rtf).",
    )
    mode.add_argument(
        "--manuscript-list",
        help="Path to text file listing one manuscript path per line.",
    )
    mode.add_argument(
        "--dir",
        dest="directory",
        help="Directory to audit (requires --pure-manuscript-dir and zero mixed artifacts).",
    )
    mode.add_argument(
        "--compare",
        nargs=2,
        metavar=("BEFORE", "AFTER"),
        help="Compare BEFORE vs. AFTER manuscript drafts for propositional invariant drift.",
    )
    parser.add_argument(
        "--mode",
        choices=("polish", "copy"),
        default="polish",
        help="Compare policy: 'copy' enforces strict sentence-boundary lock; 'polish' allows clean punctuation splits (default: polish).",
    )
    parser.add_argument(
        "--pure-manuscript-dir",
        action="store_true",
        help="Explicit author confirmation that --dir contains only clean manuscript files.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="Emit structured JSON output.",
    )
    return parser


def _emit(payload: dict[str, Any], json_output: bool) -> None:
    if json_output:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return
    verdict = payload.get("verdict") or payload.get("status", "UNKNOWN")
    status = payload.get("status", "UNKNOWN")
    print(f"Verdict: {verdict} (legacy status: {status})")
    if payload.get("mechanical_scope_note"):
        print(f"Scope: {payload['mechanical_scope_note']}")
    if payload.get("error"):
        print(f"Detail: {payload['error']}")
    if payload.get("mode") == "compare":
        bc = payload.get("before_citation_counts") or {}
        ac = payload.get("after_citation_counts") or {}
        print(
            "Counts: "
            f"citations=groups:{bc.get('groups', 0)}/keys:{bc.get('key_occurrences', 0)}/unique:{bc.get('unique_keys', 0)}"
            f" -> groups:{ac.get('groups', 0)}/keys:{ac.get('key_occurrences', 0)}/unique:{ac.get('unique_keys', 0)}; "
            f"sentences=nat:{payload.get('before_natural_sentences', 0)}/seg:{payload.get('before_clause_segments', 0)}"
            f" -> nat:{payload.get('after_natural_sentences', 0)}/seg:{payload.get('after_clause_segments', 0)}"
        )
        findings = payload.get("findings", [])
        if not findings:
            print("No mechanical invariant drift detected.")
        for f in findings:
            print(
                f"  [{f['severity']}][{f['code']}] ({f['file']}:{f['line']}) {f['detail']}"
            )
        return
    for res in payload.get("results", []):
        print(
            f"- {res['file']}: {res['verdict']} "
            f"(quantities={res['quantities_detected']}, "
            f"citations=groups:{res.get('citation_groups_detected', 0)}/"
            f"keys:{res['citations_detected']}/"
            f"unique:{res.get('citation_unique_keys_detected', 0)}, "
            f"sentences=nat:{res.get('natural_sentences_detected', 0)}/"
            f"seg:{res.get('clause_segments_detected', 0)}, "
            f"zotero_fields={res.get('zotero_fields_detected', 0)}, findings={len(res['findings'])})"
        )
        for f in res["findings"]:
            print(f"    [{f['severity']}][{f['code']}] line {f['line']}: {f['detail']}")


def main(argv: list[str] | None = None) -> int:
    _configure_utf8()
    parser = build_parser()
    args = parser.parse_args(argv)
    io_errors = (
        FileNotFoundError,
        PermissionError,
        OSError,
        ValueError,
        zipfile.BadZipFile,
        ET.ParseError,
    )

    if args.compare:
        before_p, after_p = (
            Path(args.compare[0]).expanduser().resolve(),
            Path(args.compare[1]).expanduser().resolve(),
        )
        try:
            payload = compare_revisions(before_p, after_p, mode=args.mode)
        except io_errors as exc:
            _emit(
                {"verdict": "ERROR", "status": "ERROR", "error": str(exc)},
                args.json_output,
            )
            return EXIT_USAGE_OR_IO
        _emit(payload, args.json_output)
        return EXIT_ANOMALY if payload["verdict"] != "PASS_MECHANICAL" else EXIT_OK

    targets: list[Path] = []
    if args.directory:
        dir_path = Path(args.directory).expanduser().resolve()
        if not args.pure_manuscript_dir:
            _emit(
                {
                    "verdict": "MIXED_DIR_REJECTED",
                    "status": "MIXED_DIR_REJECTED",
                    "error": (
                        "Directory audit rejected without explicit --pure-manuscript-dir confirmation. "
                        "Pass --files, --manuscript-list, or confirm a pure manuscript directory."
                    ),
                    "directory": str(dir_path),
                },
                args.json_output,
            )
            return EXIT_MIXED_DIR_REJECTED
        try:
            is_pure, manuscripts, contaminants = check_pure_manuscript_dir(dir_path)
        except io_errors as exc:
            _emit(
                {"verdict": "ERROR", "status": "ERROR", "error": str(exc)},
                args.json_output,
            )
            return EXIT_USAGE_OR_IO
        if not is_pure:
            _emit(
                {
                    "verdict": "MIXED_DIR_REJECTED",
                    "status": "MIXED_DIR_REJECTED",
                    "error": (
                        "Directory contains non-manuscript artifacts or no manuscript files; "
                        "refusing to silently batch-scan."
                    ),
                    "directory": str(dir_path),
                    "contaminants": contaminants,
                },
                args.json_output,
            )
            return EXIT_MIXED_DIR_REJECTED
        targets = manuscripts
    elif args.manuscript_list:
        try:
            targets = parse_manuscript_list(
                Path(args.manuscript_list).expanduser().resolve()
            )
        except io_errors as exc:
            _emit(
                {"verdict": "ERROR", "status": "ERROR", "error": str(exc)},
                args.json_output,
            )
            return EXIT_USAGE_OR_IO
        if not targets:
            _emit(
                {
                    "verdict": "ERROR",
                    "status": "ERROR",
                    "error": "Manuscript list is empty.",
                },
                args.json_output,
            )
            return EXIT_USAGE_OR_IO
    else:
        seen: set[Path] = set()
        for raw_p in args.files:
            cleaned = raw_p.strip()
            if (
                len(cleaned) >= 2
                and cleaned[0] == cleaned[-1]
                and cleaned[0] in ("'", '"')
            ):
                cleaned = cleaned[1:-1].strip()
            p = Path(cleaned).expanduser().resolve()
            if p.is_dir():
                _emit(
                    {
                        "verdict": "MIXED_DIR_REJECTED",
                        "status": "MIXED_DIR_REJECTED",
                        "error": f"Directory passed to --files is rejected: {p}. Use explicit files or --dir --pure-manuscript-dir.",
                    },
                    args.json_output,
                )
                return EXIT_MIXED_DIR_REJECTED
            if p not in seen:
                seen.add(p)
                targets.append(p)

    results: list[dict[str, Any]] = []
    any_fail = False
    any_review = False
    for target in targets:
        try:
            res = audit_manuscript(target)
        except io_errors as exc:
            _emit(
                {"verdict": "ERROR", "status": "ERROR", "error": str(exc)},
                args.json_output,
            )
            return EXIT_USAGE_OR_IO
        if res["verdict"] == "FAIL":
            any_fail = True
        elif res["verdict"] == "REVIEW_REQUIRED":
            any_review = True
        results.append(res)

    if any_fail:
        overall_verdict, overall_status = "FAIL", "ANOMALY"
    elif any_review:
        overall_verdict, overall_status = "REVIEW_REQUIRED", "ANOMALY"
    else:
        overall_verdict, overall_status = "PASS_MECHANICAL", "PASS"

    _emit(
        {
            "verdict": overall_verdict,
            "status": overall_status,
            "mechanical_scope_note": MECHANICAL_SCOPE_NOTE,
            "results": results,
        },
        args.json_output,
    )
    return EXIT_ANOMALY if overall_verdict != "PASS_MECHANICAL" else EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
