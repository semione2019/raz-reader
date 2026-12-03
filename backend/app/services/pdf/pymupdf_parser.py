from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Any

import pymupdf
from PIL import Image

from ...config import settings
from .base import PageRole, ParsedPage

_rapidocr_instance = None


def get_rapidocr():
    global _rapidocr_instance
    if _rapidocr_instance is None:
        from rapidocr import RapidOCR
        _rapidocr_instance = RapidOCR()
    return _rapidocr_instance


WATERMARK_RE = re.compile(
    r"(www\.readinga-z\.com|readinga-z|learning\s*a-?z|all\s+rights\s+reserved|leveled\s+book|"
    r"fountas\s*&\s*pinnell|reading\s+recovery|photo\s+credits|correlation|"
    r"[•·]\s*level\s+[a-z]{1,2}\b)",
    re.IGNORECASE,
)


def is_noise_line(text: str, y_norm: float, page_idx: int) -> bool:
    t = text.strip()
    if not t:
        return True
    if WATERMARK_RE.search(t):
        return True
    # Page numbers at bottom/top margin
    if (y_norm >= 0.89 or y_norm <= 0.06) and re.fullmatch(r"\d{1,3}", t):
        return True
    # Bottom running footer with title + level
    if y_norm >= 0.89 and ("level" in t.lower() or len(t) <= 3):
        return True
    return False


def classify_page(page_idx: int, raw_lines: list[tuple[float, str]]) -> PageRole:
    if page_idx == 0:
        return "cover"
    joined = "\n".join(txt for _, txt in raw_lines)
    low = joined.lower()
    if "photo credits" in low or "fountas & pinnell" in low or "all rights reserved" in low:
        return "ignored"
    if raw_lines and raw_lines[0][0] < 0.16 and raw_lines[0][1].strip().lower() == "glossary":
        return "ignored"
    # Title page (usually page 2: has "written by" / "illustrated by" and no sentence punctuation)
    if page_idx == 1 and ("written by" in low or "illustrated by" in low):
        if not any(p in joined for p in (".", "?", "!")):
            return "ignored"
        # Check if sentence punctuation is only inside "www.readinga-z.com"
        cleaned_no_url = re.sub(r"www\.[a-z0-9.-]+", "", low)
        if not any(p in cleaned_no_url for p in (".", "?", "!")):
            return "ignored"
    return "content"


def _save_webp_variants(pix: pymupdf.Pixmap, out_dir: Path, page_num: int) -> tuple[str, str, int, int]:
    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)

    # Full image <= 1600px longest side
    full_img = img.copy()
    full_img.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
    full_name = f"{page_num:03d}.webp"
    full_img.save(out_dir / full_name, "WEBP", quality=85, method=4)

    # Thumb image <= 400px longest side
    thumb_img = img.copy()
    thumb_img.thumbnail((400, 400), Image.Resampling.LANCZOS)
    thumb_name = f"{page_num:03d}.thumb.webp"
    thumb_img.save(out_dir / thumb_name, "WEBP", quality=80, method=4)

    return f"pages/{full_name}", f"pages/{thumb_name}", full_img.width, full_img.height


def _ocr_with_qwen_vl(png_bytes: bytes) -> str:
    from openai import OpenAI

    client = OpenAI(api_key=settings.bailian_api_key, base_url=settings.bailian_base_url)
    b64 = base64.b64encode(png_bytes).decode("ascii")
    resp = client.chat.completions.create(
        model=settings.bailian_vl_model,
        messages=[
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": "Extract ONLY the main English story sentences from this children's picture book page. Ignore page numbers, watermarks like readinga-z.com, or footer titles. Output plain text only.",
                    },
                    {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
                ],
            }
        ],
        temperature=0.0,
    )
    return (resp.choices[0].message.content or "").strip()


class PyMuPDFParser:
    def parse_pdf(
        self,
        pdf_path: Path,
        out_pages_dir: Path,
        book_title_hint: str = "",
        use_cloud_ocr: bool = False,
    ) -> list[ParsedPage]:
        out_pages_dir.mkdir(parents=True, exist_ok=True)
        doc = pymupdf.open(str(pdf_path))
        results: list[ParsedPage] = []

        for idx, page in enumerate(doc):
            page_num = idx + 1
            # Render at ~2x DPI for high-res WebP, then resize to max 1600px
            pix = page.get_pixmap(dpi=150, alpha=False)
            full_rel, thumb_rel, out_w, out_h = _save_webp_variants(pix, out_pages_dir, page_num)

            native_words = page.get_text("words")
            raw_lines: list[tuple[float, str]] = []
            word_boxes: list[dict[str, Any]] = []

            if native_words:
                extract_method = "pdf-native"
                # Group native words by line_no (item[5]=block, item[6]=line)
                lines_map: dict[tuple[int, int], list[tuple]] = {}
                ph = page.rect.height or 1.0
                pw = page.rect.width or 1.0
                for w in native_words:
                    key = (int(w[5]), int(w[6]))
                    lines_map.setdefault(key, []).append(w)
                for key in sorted(lines_map.keys()):
                    ws = sorted(lines_map[key], key=lambda x: x[0])
                    line_txt = " ".join(x[4] for x in ws)
                    y_center = sum((x[1] + x[3]) / 2.0 for x in ws) / len(ws) / ph
                    raw_lines.append((y_center, line_txt))
                    if not is_noise_line(line_txt, y_center, idx):
                        for x in ws:
                            word_boxes.append(
                                {
                                    "text": x[4],
                                    "bbox": [
                                        round(x[0] / pw * out_w),
                                        round(x[1] / ph * out_h),
                                        round(x[2] / pw * out_w),
                                        round(x[3] / ph * out_h),
                                    ],
                                }
                            )
            else:
                if use_cloud_ocr and settings.bailian_api_key:
                    extract_method = "qwen-vl"
                    txt = _ocr_with_qwen_vl(pix.tobytes("png"))
                    for line in txt.splitlines():
                        if line.strip():
                            raw_lines.append((0.5, line.strip()))
                else:
                    extract_method = "rapidocr"
                    ocr = get_rapidocr()
                    # Disable 180-deg line angle classifier (cls) which can mis-flip normal English story lines upside-down
                    ocr_res = ocr(pix.tobytes("png"), use_cls=False)
                    if ocr_res and ocr_res.txts:
                        for box, txt, _score in zip(ocr_res.boxes, ocr_res.txts, ocr_res.scores):
                            ys = [pt[1] for pt in box]
                            xs = [pt[0] for pt in box]
                            y_center = (min(ys) + max(ys)) / 2.0 / (pix.height or 1)
                            raw_lines.append((y_center, txt.strip()))
                            if not is_noise_line(txt, y_center, idx):
                                word_boxes.append(
                                    {
                                        "text": txt.strip(),
                                        "bbox": [
                                            round(min(xs) / pix.width * out_w),
                                            round(min(ys) / pix.height * out_h),
                                            round(max(xs) / pix.width * out_w),
                                            round(max(ys) / pix.height * out_h),
                                        ],
                                    }
                                )

            page_type = classify_page(idx, raw_lines)
            if page_type == "cover":
                extracted_text = book_title_hint or " ".join(
                    t for _, t in raw_lines if not is_noise_line(t, 0.5, idx) and "written by" not in t.lower()
                )
            elif page_type == "ignored":
                extracted_text = ""
            else:
                kept = [txt for y_norm, txt in raw_lines if not is_noise_line(txt, y_norm, idx)]
                extracted_text = " ".join(kept).strip()
                # Rejoin hyphenated line breaks if any
                extracted_text = re.sub(r"\s+", " ", extracted_text)

            results.append(
                ParsedPage(
                    page_number=page_num,
                    page_type=page_type,
                    image_full_rel=full_rel,
                    image_thumb_rel=thumb_rel,
                    extracted_text=extracted_text,
                    extract_method=extract_method,
                    word_boxes=word_boxes,
                )
            )

        doc.close()
        return results
