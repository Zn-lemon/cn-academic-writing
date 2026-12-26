"""Generate a portable, resumable BYOB Colab GPU OCR notebook for Chinese writing reference PDFs.

Copyright (c) 2026 Zn-lemon — Licensed under MITNC-1.0 (see repository LICENSE).
Users must supply their own legally obtained PDF copies in Google Drive.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def _lines(source: str) -> list[str]:
    stripped = source.strip("\n")
    lines = stripped.splitlines(keepends=True)
    return lines


def _md_cell(cell_id: str, source: str) -> dict[str, Any]:
    return {
        "cell_type": "markdown",
        "id": cell_id,
        "metadata": {},
        "source": _lines(source),
    }


def _code_cell(cell_id: str, source: str) -> dict[str, Any]:
    return {
        "cell_type": "code",
        "execution_count": None,
        "id": cell_id,
        "metadata": {},
        "outputs": [],
        "source": _lines(source),
    }


CELL_1_CHECK_MOUNT = r"""
# Cell 1: Verify GPU runtime (without importing torch yet!), mount Google Drive, and locate user-supplied PDFs
import os
import subprocess
from pathlib import Path

print("=== Checking GPU ===")
gpu_info = subprocess.run(
    ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
    capture_output=True,
    text=True,
    check=False,
)
assert gpu_info.returncode == 0 and gpu_info.stdout.strip(), (
    "No CUDA GPU detected! Switch Runtime -> Change runtime type -> A100 / G4 / L4 GPU and rerun.\n"
    f"nvidia-smi stderr: {gpu_info.stderr.strip()}"
)
first_gpu_line = gpu_info.stdout.strip().splitlines()[0]
gpu_parts = [p.strip() for p in first_gpu_line.split(",")]
GPU_NAME = gpu_parts[0]
GPU_MEM_GB = round(float(gpu_parts[1]) / 1024.0, 1)
print(f"Active GPU: {GPU_NAME} ({GPU_MEM_GB} GB VRAM)")

from typing import TypedDict

from google.colab import drive  # type: ignore[import-not-found]  # ty: ignore[import-not-found]

drive.mount("/content/drive", force_remount=False)

# Put your own legally obtained PDFs inside this Google Drive folder.
DRIVE_DIR = Path(
    os.environ.get("OCR_DRIVE_DIR", "/content/drive/MyDrive/cn_academic_writing_ocr")
)
OUT_DIR = DRIVE_DIR / "ocr_out"
OUT_DIR.mkdir(parents=True, exist_ok=True)
assert DRIVE_DIR.exists(), (
    f"Missing Drive folder: {DRIVE_DIR} — please create it and upload your PDFs."
)

TARGET_BOOK_IDS = ["yubing818", "biaozhun18", "yufaxiuci", "babai"]
QA_PROBE_FILE = "sample_qa_awq.json"
PROGRESS_FILE = "progress.json"
WORKER_TAG = "all"


class BookSpec(TypedDict):
    book_id: str
    title: str
    exact: str
    keywords: list[str]


# Match PDFs flexibly by generic ASCII filename or Chinese title keywords (works with any edition)
BOOK_SPECS: list[BookSpec] = [
    {
        "book_id": "yubing818",
        "title": "科技书刊语病剖析：修辞818例",
        "exact": "yubing818.pdf",
        "keywords": ["yubing818", "语病剖析", "修辞818"],
    },
    {
        "book_id": "biaozhun18",
        "title": "科技书刊标准化18讲",
        "exact": "biaozhun18.pdf",
        "keywords": ["biaozhun18", "标准化18讲", "标准化 18 讲"],
    },
    {
        "book_id": "yufaxiuci",
        "title": "语法修辞讲话",
        "exact": "yufaxiuci.pdf",
        "keywords": ["yufaxiuci", "语法修辞讲话"],
    },
    {
        "book_id": "babai",
        "title": "现代汉语八百词（增订本）",
        "exact": "babai.pdf",
        "keywords": ["babai", "八百词"],
    },
]

drive_pdfs = sorted(DRIVE_DIR.glob("*.pdf"))
print(f"Found {len(drive_pdfs)} PDF(s) in {DRIVE_DIR}:")
for p in drive_pdfs:
    print(f"  - {p.name} ({p.stat().st_size / (1024**2):.2f} MB)")

BOOK_PATHS: dict[str, Path] = {}
ACTIVE_SPECS: list[BookSpec] = []
for spec in BOOK_SPECS:
    if spec["book_id"] not in TARGET_BOOK_IDS:
        continue
    exact_path = DRIVE_DIR / spec["exact"]
    matched = (
        [exact_path]
        if exact_path.exists()
        else [
            p
            for p in drive_pdfs
            if any(k.lower() in p.name.lower() for k in spec["keywords"])
        ]
    )
    if matched:
        BOOK_PATHS[spec["book_id"]] = matched[0]
        ACTIVE_SPECS.append(spec)
    else:
        print(f"  [SKIP] No PDF matched for '{spec['book_id']}' ({spec['title']}).")

assert ACTIVE_SPECS, (
    f"No matching PDFs found in {DRIVE_DIR}. "
    "Upload at least one PDF named yubing818.pdf, biaozhun18.pdf, yufaxiuci.pdf, or babai.pdf."
)
print(f"\nWorker [{WORKER_TAG}] verified {len(ACTIVE_SPECS)} PDF(s):")
for spec in ACTIVE_SPECS:
    bid = spec["book_id"]
    print(f"  [{bid}] -> {BOOK_PATHS[bid].name}")
"""

CELL_2_INSTALL = r"""
# Cell 2: Fast dependency install (avoids compiling flash-attn from source)
import importlib.util
import subprocess
import sys


def pip_install(args: list[str], allow_fail: bool = False) -> bool:
    cmd = [sys.executable, "-m", "pip", "install", "-q", *args]
    print("Running:", " ".join(cmd))
    res = subprocess.run(cmd, check=False)
    if res.returncode != 0 and not allow_fail:
        raise RuntimeError(f"pip failed with exit code {res.returncode}: {args}")
    return res.returncode == 0


pip_install(["-U", "pymupdf", "pillow", "qwen-vl-utils", "tqdm"])

USE_VLLM = False
if importlib.util.find_spec("vllm") is not None:
    try:
        import vllm  # type: ignore[import-not-found]  # ty: ignore[import-not-found]

        USE_VLLM = True
        print(f"Existing vLLM found: {vllm.__version__}")
    except (ImportError, OSError, RuntimeError) as exc:
        print(f"Existing vLLM import failed ({exc}); will try Transformers fallback.")
else:
    ok = pip_install(["--only-binary=:all:", "vllm>=0.7.3,<0.12.0"], allow_fail=True)
    if not ok:
        ok = pip_install(["--prefer-binary", "vllm"], allow_fail=True)
    if ok:
        try:
            import vllm  # type: ignore[import-not-found]  # ty: ignore[import-not-found]

            USE_VLLM = True
            print(f"vLLM installed cleanly: {vllm.__version__}")
        except (ImportError, OSError, RuntimeError) as exc:
            print(
                f"vLLM import failed after install ({exc}); falling back to Transformers + SDPA."
            )

# Import torch/transformers/pymupdf AFTER pip install to prevent stale in-memory torch conflicts
import pymupdf  # type: ignore[import-not-found]
import torch  # type: ignore[import-not-found]  # ty: ignore[import-not-found]
import transformers  # type: ignore[import-not-found]  # ty: ignore[import-not-found]

assert torch.cuda.is_available(), (
    "torch.cuda.is_available() returned False after install!"
)
print(
    f"pymupdf={pymupdf.__version__}, transformers={transformers.__version__}, torch={torch.__version__}, USE_VLLM={USE_VLLM}"
)
"""

CELL_3_PROMPTS = r"""
# Cell 3: Model selection and book-specific high-fidelity OCR prompts
MODEL_ID = "Qwen/Qwen2.5-VL-7B-Instruct-AWQ"
FALLBACK_MODEL_ID = "Qwen/Qwen2.5-VL-7B-Instruct"
RENDER_DPI = 200
MAX_IMAGE_SIDE = 1280
MAX_NEW_TOKENS = 2400

SYSTEM_PROMPT = (
    "你是高精度的中文学术图书扫描件 OCR 转录引擎。"
    "严格按原书排版逐字输出纯文本（标题与层级保持清晰），不要添加任何开场白、解释、总结或代码围栏。"
)

PROMPTS = {
    "biaozhun18": (
        "请逐字转录这页《科技书刊标准化18讲》的印刷文字。\n"
        "【关键要求】\n"
        "1. 彻底忽略页面上所有手写内容：包括手写下划线、删除线、圆圈、箭头、手写旁注、天头地脚铅笔/钢笔字。\n"
        "2. 仅转录原始印刷正文、节标题（如 2.2.1）、公式、表格（可用 Markdown 表格）、国家标准编号（如 GB 9999—88、ISO 3297—1975）、正斜体/上下标（能表示则保留）以及页眉/页脚的印刷页码。\n"
        "3. 被手写线穿过或划掉的印刷字仍须按原印刷字忠实辨认还原；禁止用自己的知识改写或替换旧国标号。\n"
        "4. 直接输出转录结果，不要解释。"
    ),
    "babai": (
        "请逐字转录这页《现代汉语八百词（增订本）》的印刷内容。\n"
        "【关键要求】\n"
        "1. 忠实保留词条标题、词性标注、义项编号（如 1.、(1)）、拼音与声调、方括号/圆括号标注。\n"
        "2. 务必尽量保留原书特殊语言学符号：轻声点（·）、重音符（'）、下标（如 趋₁、趋₂）、例句分隔竖线（|）以及波浪线（～）。\n"
        "3. 严格按原句转录，不要删减、改写、合并例句；保留页脚印刷页码。\n"
        "4. 直接输出转录结果，不要解释。"
    ),
    "yubing818": (
        "请逐字转录这页《科技书刊语病剖析：修辞818例》的印刷内容。\n"
        "【关键要求】\n"
        "1. 绝不要自动纠错！原书病句示例中的错别字、错误标点、搭配不当、语序错误或缺失成分必须一字不差地原样转录。\n"
        "2. 完整保留章节标题、例句编号、“原句/改句”“误/正”“×/√”等标识以及作者的评析文字。\n"
        "3. 保留页眉/页脚的印刷页码；表格用 Markdown 表格。\n"
        "4. 直接输出转录结果，不要解释。"
    ),
    "yufaxiuci": (
        "请逐字转录这页《语法修辞讲话》的印刷内容。\n"
        "【关键要求】\n"
        "1. 绝不要自动纠错！原书病句例证中的错字、错标点或语病必须一字不差地原样转录。\n"
        "2. 忠实保留讲次与小节标题、例句序号、括号注释以及改例对照（如有删除线/着重号可用说明性符号或保持原样，不擅自删字）。\n"
        "3. 保留页眉/页脚的印刷页码；忽略可能的涂改污点。\n"
        "4. 直接输出转录结果，不要解释。"
    ),
}

print("Configured model:", MODEL_ID)
print("Books queued:", [s["book_id"] for s in ACTIVE_SPECS])
"""

CELL_4_OCR_LOOP = r"""
# Cell 4: Load Qwen2.5-VL-7B-Instruct-AWQ and run resumable batched OCR with per-batch Drive FUSE sync
import json
import os
import re
import time
from pathlib import Path
from typing import Any, TypedDict

import numpy as np  # type: ignore[import-not-found]  # ty: ignore[import-not-found]
import pymupdf  # type: ignore[import-not-found]
from PIL import Image  # type: ignore[import-not-found]  # ty: ignore[import-not-found]
from transformers import AutoProcessor  # type: ignore[import-not-found]  # ty: ignore[import-not-found]


class BookProgress(TypedDict):
    title: str
    done: int
    total: int
    flagged: int


def render_page(
    doc: Any,
    page_index: int,
    dpi: int = RENDER_DPI,
    max_side: int = MAX_IMAGE_SIDE,
) -> Any:
    page = doc.load_page(page_index)
    zoom = dpi / 72.0
    mat = pymupdf.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=mat, colorspace=pymupdf.csRGB, alpha=False)
    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    w, h = img.size
    longest = max(w, h)
    if longest > max_side:
        scale = max_side / float(longest)
        img = img.resize(
            (max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS
        )
    return img


def is_blank_image(img: Any, std_thresh: float = 3.0) -> bool:
    arr = np.asarray(img.convert("L"), dtype=np.float32)
    return float(arr.std()) < std_thresh


_REPEAT_RE = re.compile(r"(.{20,}?)\1{8,}", re.DOTALL)


def is_degenerate_output(text: str, max_chars_trigger: int = 3500) -> bool:
    if not text:
        return False
    if _REPEAT_RE.search(text):
        return True
    if len(text) >= max_chars_trigger:
        tail = text[-600:]
        if len(set(tail)) <= 12:
            return True
    return False


def strip_wrapping_fence(text: str) -> str:
    t = text.strip()
    if t.startswith("```") and t.endswith("```"):
        lines = t.splitlines()
        if len(lines) >= 3:
            return "\n".join(lines[1:-1]).strip()
    return t


def load_done_pages(jsonl_path: Path) -> set[int]:
    done: set[int] = set()
    if not jsonl_path.exists():
        return done
    with jsonl_path.open("r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
                if isinstance(rec.get("pdf_page"), int):
                    done.add(rec["pdf_page"])
            except json.JSONDecodeError:
                continue
    return done


def atomic_write_json(path: Path, payload: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def write_progress(state: dict) -> None:
    atomic_write_json(OUT_DIR / PROGRESS_FILE, state)


def append_records_sync(jsonl_path: Path, records: list[dict]) -> None:
    # Append records and immediately close+fsync so Google Drive FUSE syncs every batch.
    if not records:
        return
    with jsonl_path.open("a", encoding="utf-8") as fout:
        for rec in records:
            fout.write(json.dumps(rec, ensure_ascii=False) + "\n")
        fout.flush()
        os.fsync(fout.fileno())


BOOK_PAGE_COUNTS: dict[str, int] = {}
TOTAL_ALL_PAGES = 0
for spec in ACTIVE_SPECS:
    bid = spec["book_id"]
    with pymupdf.open(str(BOOK_PATHS[bid])) as d:
        BOOK_PAGE_COUNTS[bid] = len(d)
        TOTAL_ALL_PAGES += len(d)
print("Total PDF pages queued:", TOTAL_ALL_PAGES, BOOK_PAGE_COUNTS)

ACTIVE_MODEL_ID = MODEL_ID
ENGINE = "transformers"
llm: Any = None
model: Any = None
BATCH_SIZE = 6 if GPU_MEM_GB >= 35 else 3

if USE_VLLM:
    from vllm import LLM  # type: ignore[import-not-found]  # ty: ignore[import-not-found]

    # Primary: AWQ 4-bit (dtype="auto" is mandatory for AWQ kernels)
    vllm_candidates = [
        (MODEL_ID, "auto", 48 if GPU_MEM_GB >= 35 else 32),
        (FALLBACK_MODEL_ID, "bfloat16", 16 if GPU_MEM_GB >= 35 else 8),
    ]
    for cand_model, cand_dtype, cand_batch in vllm_candidates:
        try:
            max_model_len = 6144
            print(
                f"Initializing vLLM engine: model={cand_model}, dtype={cand_dtype}, max_model_len={max_model_len}..."
            )
            llm = LLM(
                model=cand_model,
                dtype=cand_dtype,
                max_model_len=max_model_len,
                gpu_memory_utilization=0.90,
                limit_mm_per_prompt={"image": 1},
                trust_remote_code=True,
            )
            ACTIVE_MODEL_ID = cand_model
            ENGINE = "vllm"
            BATCH_SIZE = cand_batch
            print(
                f"vLLM ready! ACTIVE_MODEL_ID={ACTIVE_MODEL_ID}, BATCH_SIZE={BATCH_SIZE}"
            )
            break
        except (ImportError, OSError, RuntimeError, ValueError) as exc:
            print(f"vLLM init failed for {cand_model} ({exc}).")
            llm = None
            torch.cuda.empty_cache()

processor = AutoProcessor.from_pretrained(ACTIVE_MODEL_ID, trust_remote_code=True)

if ENGINE != "vllm":
    from transformers import (  # type: ignore[import-not-found]  # ty: ignore[import-not-found]
        Qwen2_5_VLForConditionalGeneration,
    )

    ACTIVE_MODEL_ID = FALLBACK_MODEL_ID
    processor = AutoProcessor.from_pretrained(ACTIVE_MODEL_ID, trust_remote_code=True)
    print(f"Initializing Transformers + SDPA fallback ({ACTIVE_MODEL_ID})...")
    model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
        ACTIVE_MODEL_ID,
        torch_dtype=torch.bfloat16,
        attn_implementation="sdpa",
        device_map="auto",
    )
    model.eval()
    processor.tokenizer.padding_side = "left"
    BATCH_SIZE = 6 if GPU_MEM_GB >= 35 else 3
    print(
        f"Transformers ready! ACTIVE_MODEL_ID={ACTIVE_MODEL_ID}, BATCH_SIZE={BATCH_SIZE}"
    )


def build_prompt_text(user_prompt: str) -> str:
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": [
                {"type": "image"},
                {"type": "text", "text": user_prompt},
            ],
        },
    ]
    return processor.apply_chat_template(
        messages, tokenize=False, add_generation_prompt=True
    )


def infer_mixed_batch(
    images: list[Any], prompt_texts: list[str], rep_penalty: float = 1.05
) -> list[str]:
    if not images:
        return []
    if ENGINE == "vllm":
        from vllm import SamplingParams  # type: ignore[import-not-found]  # ty: ignore[import-not-found]

        assert llm is not None

        sampling = SamplingParams(
            temperature=0.0,
            repetition_penalty=rep_penalty,
            max_tokens=MAX_NEW_TOKENS,
        )
        requests = [
            {"prompt": pt, "multi_modal_data": {"image": img}}
            for img, pt in zip(images, prompt_texts)
        ]
        outputs = llm.generate(requests, sampling_params=sampling, use_tqdm=False)
        return [strip_wrapping_fence(out.outputs[0].text) for out in outputs]

    inputs = processor(
        text=prompt_texts,
        images=images,
        padding=True,
        return_tensors="pt",
    ).to(model.device)
    with torch.inference_mode():
        generated = model.generate(
            **inputs,
            max_new_tokens=MAX_NEW_TOKENS,
            do_sample=False,
            repetition_penalty=rep_penalty,
        )
    trimmed = [
        out_ids[len(in_ids) :]
        for in_ids, out_ids in zip(inputs["input_ids"], generated)
    ]
    decoded = processor.batch_decode(
        trimmed, skip_special_tokens=True, clean_up_tokenization_spaces=False
    )
    return [strip_wrapping_fence(t) for t in decoded]


def infer_batch(
    images: list[Any], prompt_text: str, rep_penalty: float = 1.05
) -> list[str]:
    return infer_mixed_batch(
        images, [prompt_text] * len(images), rep_penalty=rep_penalty
    )


# === Immediate micro-QA probe (samples up to 1 body page per queued book) ===
probe_imgs: list[Any] = []
probe_prompts: list[str] = []
probe_meta: list[tuple[str, int]] = []
for spec in ACTIVE_SPECS:
    bid = spec["book_id"]
    target_p = min(50, max(1, BOOK_PAGE_COUNTS[bid] // 2))
    with pymupdf.open(str(BOOK_PATHS[bid])) as doc:
        img = render_page(doc, target_p - 1)
    probe_imgs.append(img)
    probe_prompts.append(build_prompt_text(PROMPTS[bid]))
    probe_meta.append((bid, target_p))

print(f"\n=== Running {len(probe_meta)}-page micro-QA probe with {ACTIVE_MODEL_ID} ===")
t_probe = time.time()
probe_texts = infer_mixed_batch(probe_imgs, probe_prompts, rep_penalty=1.05)
probe_elapsed = round(time.time() - t_probe, 2)

probe_samples: dict[str, dict[str, Any]] = {}
probe_payload: dict[str, Any] = {
    "model": ACTIVE_MODEL_ID,
    "engine": ENGINE,
    "gpu": GPU_NAME,
    "gpu_mem_gb": GPU_MEM_GB,
    "batch_size": BATCH_SIZE,
    "max_image_side": MAX_IMAGE_SIDE,
    "probe_elapsed_sec": probe_elapsed,
    "samples": probe_samples,
    "created_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
}
for (bid, pnum), txt in zip(probe_meta, probe_texts):
    probe_samples[bid] = {"pdf_page": pnum, "text": txt}
    jsonl_path = OUT_DIR / f"{bid}.jsonl"
    existing = load_done_pages(jsonl_path)
    if pnum not in existing:
        append_records_sync(
            jsonl_path,
            [
                {
                    "book_id": bid,
                    "pdf_page": pnum,
                    "text": txt,
                    "chars": len(txt),
                    "blank": False,
                    "flagged": is_degenerate_output(txt),
                }
            ],
        )

atomic_write_json(OUT_DIR / QA_PROBE_FILE, probe_payload)
print(f"Micro-QA probe complete in {probe_elapsed}s -> {OUT_DIR / QA_PROBE_FILE}")

# === Main resumable OCR loop ===
run_start = time.time()
session_pages_done = 0
per_book_progress: dict[str, BookProgress] = {}

for spec in ACTIVE_SPECS:
    bid = spec["book_id"]
    total = BOOK_PAGE_COUNTS[bid]
    jsonl_path = OUT_DIR / f"{bid}.jsonl"
    done_pages = load_done_pages(jsonl_path)
    per_book_progress[bid] = {
        "title": spec["title"],
        "done": len(done_pages),
        "total": total,
        "flagged": 0,
    }

for spec in ACTIVE_SPECS:
    bid = spec["book_id"]
    pdf_path = BOOK_PATHS[bid]
    total = BOOK_PAGE_COUNTS[bid]
    jsonl_path = OUT_DIR / f"{bid}.jsonl"
    done_pages = load_done_pages(jsonl_path)
    todo_pages = [p for p in range(1, total + 1) if p not in done_pages]

    if not todo_pages:
        print(f"[{bid}] Already complete ({len(done_pages)}/{total}). Skipping.")
        continue

    print(f"\n=== [{bid}] {spec['title']} | remaining: {len(todo_pages)}/{total} ===")
    prompt_text = build_prompt_text(PROMPTS[bid])
    num_batches = (len(todo_pages) + BATCH_SIZE - 1) // BATCH_SIZE

    with pymupdf.open(str(pdf_path)) as doc:
        for b_idx in range(num_batches):
            batch_pages = todo_pages[b_idx * BATCH_SIZE : (b_idx + 1) * BATCH_SIZE]
            records_by_page = {}
            ocr_pages = []
            ocr_imgs = []

            for pnum in batch_pages:
                img = render_page(doc, pnum - 1)
                if is_blank_image(img):
                    records_by_page[pnum] = {
                        "book_id": bid,
                        "pdf_page": pnum,
                        "text": "",
                        "chars": 0,
                        "blank": True,
                        "flagged": False,
                    }
                else:
                    ocr_pages.append(pnum)
                    ocr_imgs.append(img)

            if ocr_imgs:
                texts = infer_batch(ocr_imgs, prompt_text, rep_penalty=1.05)
                for pnum, img, txt in zip(ocr_pages, ocr_imgs, texts):
                    flagged = False
                    if is_degenerate_output(txt):
                        retry_txt = infer_batch([img], prompt_text, rep_penalty=1.15)[0]
                        if not is_degenerate_output(retry_txt):
                            txt = retry_txt
                        else:
                            flagged = True
                            per_book_progress[bid]["flagged"] += 1
                    records_by_page[pnum] = {
                        "book_id": bid,
                        "pdf_page": pnum,
                        "text": txt,
                        "chars": len(txt),
                        "blank": False,
                        "flagged": flagged,
                    }

            batch_records = [records_by_page[pnum] for pnum in batch_pages]
            append_records_sync(jsonl_path, batch_records)
            for pnum in batch_pages:
                done_pages.add(pnum)

            session_pages_done += len(batch_pages)
            per_book_progress[bid]["done"] = len(done_pages)
            elapsed = max(0.001, time.time() - run_start)
            total_done = sum(v["done"] for v in per_book_progress.values())
            rate = session_pages_done / elapsed
            remaining_all = max(0, TOTAL_ALL_PAGES - total_done)
            eta_min = (remaining_all / rate / 60.0) if rate > 0 else None

            write_progress(
                {
                    "status": "running",
                    "engine": ENGINE,
                    "model": ACTIVE_MODEL_ID,
                    "gpu": GPU_NAME,
                    "gpu_mem_gb": GPU_MEM_GB,
                    "batch_size": BATCH_SIZE,
                    "max_image_side": MAX_IMAGE_SIDE,
                    "current_book": bid,
                    "total_done": total_done,
                    "total_pages": TOTAL_ALL_PAGES,
                    "elapsed_sec": round(elapsed, 1),
                    "pages_per_sec": round(rate, 3),
                    "eta_min": round(eta_min, 1) if eta_min is not None else None,
                    "books": per_book_progress,
                    "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                }
            )

            print(
                f"[{bid}] Batch {b_idx + 1}/{num_batches} | "
                f"book {len(done_pages)}/{total} | "
                f"overall {total_done}/{TOTAL_ALL_PAGES} | "
                f"{rate:.2f} p/s | ETA {eta_min:.1f} min"
            )

print("\nAll OCR loops finished! Proceeding to QA & packaging cell.")
"""

CELL_5_QA_BUNDLE_DISCONNECT = r"""
# Cell 5: Generate QA report, bundle zip, write DONE.json, flush Drive, and disconnect runtime
import zipfile

qa_books: dict[str, dict[str, Any]] = {}
qa: dict[str, Any] = {
    "model": ACTIVE_MODEL_ID,
    "engine": ENGINE,
    "gpu": GPU_NAME,
    "total_expected": TOTAL_ALL_PAGES,
    "total_unique_pages": 0,
    "books": qa_books,
    "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
}

manifest_books: list[dict[str, Any]] = []
manifest: dict[str, Any] = {"books": manifest_books}
all_complete = True
clean_paths: dict[str, Path] = {}

for spec in ACTIVE_SPECS:
    bid = spec["book_id"]
    expected = BOOK_PAGE_COUNTS[bid]
    jsonl_path = OUT_DIR / f"{bid}.jsonl"
    by_page: dict[int, dict[str, Any]] = {}
    if jsonl_path.exists():
        with jsonl_path.open("r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                    p = rec.get("pdf_page")
                    if isinstance(p, int):
                        by_page[p] = rec
                except json.JSONDecodeError:
                    continue

    sorted_pages = sorted(by_page.keys())
    tmp_clean = OUT_DIR / f"{bid}.jsonl.tmp"
    with tmp_clean.open("w", encoding="utf-8") as f:
        for p in sorted_pages:
            f.write(json.dumps(by_page[p], ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_clean, jsonl_path)
    clean_paths[bid] = jsonl_path

    missing_pages = [p for p in range(1, expected + 1) if p not in by_page]
    blank_pages = [p for p, r in sorted(by_page.items()) if r.get("blank")]
    flagged_pages = [p for p, r in sorted(by_page.items()) if r.get("flagged")]
    non_blank_chars = [
        int(r.get("chars", 0)) for r in by_page.values() if not r.get("blank")
    ]
    avg_chars = round(sum(non_blank_chars) / max(1, len(non_blank_chars)), 1)

    if missing_pages:
        all_complete = False

    qa["total_unique_pages"] += len(by_page)
    qa_books[bid] = {
        "title": spec["title"],
        "source_pdf": BOOK_PATHS[bid].name,
        "expected_pages": expected,
        "done_pages": len(by_page),
        "missing_count": len(missing_pages),
        "missing_pages_sample": missing_pages[:30],
        "blank_count": len(blank_pages),
        "blank_pages": blank_pages[:50],
        "flagged_count": len(flagged_pages),
        "flagged_pages": flagged_pages[:50],
        "avg_chars_per_nonblank_page": avg_chars,
    }
    manifest_books.append(
        {
            "book_id": bid,
            "title": spec["title"],
            "source_pdf": BOOK_PATHS[bid].name,
            "jsonl_file": f"{bid}.jsonl",
            "total_pages": expected,
            "done_pages": len(by_page),
        }
    )

qa_path = OUT_DIR / "qa_report.json"
atomic_write_json(qa_path, qa)

manifest_path = OUT_DIR / "manifest.json"
atomic_write_json(manifest_path, manifest)

zip_path = OUT_DIR / "cn_books_ocr.zip"
with zipfile.ZipFile(
    zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
) as zf:
    for bid, path in clean_paths.items():
        zf.write(path, arcname=f"{bid}.jsonl")
    zf.write(manifest_path, arcname="manifest.json")
    zf.write(qa_path, arcname="qa_report.json")

zip_size_mb = round(zip_path.stat().st_size / (1024**2), 2)
done_status = "ok" if all_complete else "partial"

done_payload = {
    "status": done_status,
    "engine": ENGINE,
    "gpu": GPU_NAME,
    "total_unique_pages": qa["total_unique_pages"],
    "total_expected": TOTAL_ALL_PAGES,
    "zip_file": zip_path.name,
    "zip_size_mb": zip_size_mb,
    "completed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
}
atomic_write_json(OUT_DIR / "DONE.json", done_payload)

progress_final = {
    "status": done_status,
    "engine": ENGINE,
    "gpu": GPU_NAME,
    "total_done": qa["total_unique_pages"],
    "total_pages": TOTAL_ALL_PAGES,
    "zip_size_mb": zip_size_mb,
    "books": {
        bid: {
            "done": info["done_pages"],
            "total": info["expected_pages"],
            "flagged": info["flagged_count"],
        }
        for bid, info in qa_books.items()
    },
    "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
}
atomic_write_json(OUT_DIR / PROGRESS_FILE, progress_final)

print("=== QA SUMMARY ===")
print(json.dumps(done_payload, ensure_ascii=False, indent=2))
for bid, info in qa_books.items():
    print(
        f"  [{bid}] {info['done_pages']}/{info['expected_pages']} "
        f"| blank={info['blank_count']} | flagged={info['flagged_count']} "
        f"| avg_chars={info['avg_chars_per_nonblank_page']}"
    )

print("\nFlushing Drive filesystem and waiting 25s before releasing GPU runtime...")
_sync_fn = getattr(os, "sync", None)
if callable(_sync_fn):
    _sync_fn()
time.sleep(25)
if callable(_sync_fn):
    _sync_fn()

try:
    from google.colab import runtime  # type: ignore[import-not-found]  # ty: ignore[import-not-found]

    print("Calling runtime.unassign() to avoid idle CU burn.")
    runtime.unassign()
except (ImportError, OSError, RuntimeError) as exc:
    print(
        f"Auto-disconnect skipped ({exc}). Please disconnect runtime manually if needed."
    )
"""


def build_notebook(out_path: Path, book_id: str | None = None) -> None:
    suffix = f"_{book_id}" if book_id else ""
    label = f"单书模式：{book_id}" if book_id else "BYOB 多书断点续传加速版"
    qa_file = f"sample_qa_{book_id}.json" if book_id else "sample_qa_awq.json"
    progress_file = f"progress{suffix}.json"
    done_file = f"DONE{suffix}.json"
    zip_file = f"{book_id}_ocr.zip" if book_id else "cn_books_ocr.zip"
    qa_report_file = f"qa_{book_id}.json" if book_id else "qa_report.json"
    manifest_file = f"manifest_{book_id}.json" if book_id else "manifest.json"

    cell1 = CELL_1_CHECK_MOUNT
    if book_id:
        cell1 = (
            cell1.replace(
                'TARGET_BOOK_IDS = ["yubing818", "biaozhun18", "yufaxiuci", "babai"]',
                f'TARGET_BOOK_IDS = ["{book_id}"]',
            )
            .replace(
                'QA_PROBE_FILE = "sample_qa_awq.json"', f'QA_PROBE_FILE = "{qa_file}"'
            )
            .replace(
                'PROGRESS_FILE = "progress.json"', f'PROGRESS_FILE = "{progress_file}"'
            )
            .replace('WORKER_TAG = "all"', f'WORKER_TAG = "{book_id}"')
        )

    cell5 = (
        CELL_5_QA_BUNDLE_DISCONNECT.replace('"qa_report.json"', f'"{qa_report_file}"')
        .replace('"manifest.json"', f'"{manifest_file}"')
        .replace('"cn_books_ocr.zip"', f'"{zip_file}"')
        .replace('"DONE.json"', f'"{done_file}"')
    )

    nb: dict[str, Any] = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "accelerator": "GPU",
            "colab": {
                "gpuType": "A100",
                "provenance": [],
            },
            "kernelspec": {
                "display_name": "Python 3",
                "language": "python",
                "name": "python3",
            },
            "language_info": {
                "name": "python",
                "version": "3.11",
            },
        },
        "cells": [
            _md_cell(
                "intro",
                f"# 中文学术写作参考书 BYOB OCR（{label}）\n\n"
                "> **版权声明（BYOB）**：本 Notebook 不包含任何受版权保护的图书或文本。请将您本人合法获得的参考书 PDF 上传至 Google Drive 的 `MyDrive/cn_academic_writing_ocr/`（可命名为 `yubing818.pdf`、`biaozhun18.pdf`、`yufaxiuci.pdf`、`babai.pdf`，或保留包含书名关键字的文件名；支持只放部分书）。\n\n"
                "- **模型**: `Qwen/Qwen2.5-VL-7B-Instruct-AWQ`（4-bit，`dtype='auto'`，优先 vLLM 批处理；失败自动回退 bf16 / Transformers + SDPA）\n"
                f"- **输出**: `MyDrive/cn_academic_writing_ocr/ocr_out/`（`{qa_file}` / `{progress_file}` / `{zip_file}` / `{done_file}`，每批关闭并 `fsync` `.jsonl` 确保云盘实时同步）\n"
                "- **防烧 CU**: 完成后自动 `os.sync()` 等待 25 秒确保云盘同步，再调用 `runtime.unassign()` 自动断开 GPU。",
            ),
            _code_cell("cell_1_mount", cell1),
            _code_cell("cell_2_install", CELL_2_INSTALL),
            _code_cell("cell_3_prompts", CELL_3_PROMPTS),
            _code_cell("cell_4_ocr", CELL_4_OCR_LOOP),
            _code_cell("cell_5_qa_done", cell5),
        ],
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(
        json.dumps(nb, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        f"Wrote notebook: {out_path} ({len(nb['cells'])} cells, worker={book_id or 'all'})"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate BYOB Colab OCR notebook.")
    parser.add_argument(
        "--book",
        choices=("babai", "biaozhun18", "yubing818", "yufaxiuci"),
        default=None,
        help="Optional single book ID (default: combined 1-4 book notebook).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output .ipynb path.",
    )
    args = parser.parse_args()
    base_dir = Path(__file__).resolve().parent
    default_name = (
        f"colab_ocr_{args.book}.ipynb" if args.book else "colab_ocr_cn_books.ipynb"
    )
    build_notebook(args.out or (base_dir / default_name), book_id=args.book)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
