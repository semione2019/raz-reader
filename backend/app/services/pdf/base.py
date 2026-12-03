from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol


PageRole = Literal["cover", "content", "ignored"]


@dataclass
class ParsedPage:
    page_number: int
    page_type: PageRole
    image_full_rel: str
    image_thumb_rel: str
    extracted_text: str
    extract_method: Literal["pdf-native", "rapidocr", "qwen-vl"]
    word_boxes: list[dict] = field(default_factory=list)


class PDFParser(Protocol):
    def parse_pdf(
        self,
        pdf_path: Path,
        out_pages_dir: Path,
        book_title_hint: str = "",
        use_cloud_ocr: bool = False,
    ) -> list[ParsedPage]:
        ...
