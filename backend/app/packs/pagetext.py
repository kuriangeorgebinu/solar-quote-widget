"""Words with their positions, from a PDF's text layer or, for a scanned page, from OCR.

PVsyst sets two or three columns side by side, and the order of the text inside the file does not
follow the page. Positions do, so everything downstream works on lines rebuilt from coordinates.
"""
from __future__ import annotations

import csv
import io
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

MAX_PAGES = 100
MAX_OCR_PAGES = 15
OCR_DPI = 220
MIN_WORDS = 12          # fewer than this and the page is treated as a picture


@dataclass(frozen=True)
class Word:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float

    @property
    def mid(self) -> float:
        return (self.top + self.bottom) / 2


@dataclass
class Page:
    number: int
    method: Literal["text_layer", "ocr"]
    lines: list[list[Word]] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(" ".join(w.text for w in line) for line in self.lines)


def to_lines(words: list[Word], tolerance: float = 2.6) -> list[list[Word]]:
    lines: list[list[Word]] = []
    for word in sorted(words, key=lambda w: (w.mid, w.x0)):
        if lines and abs(lines[-1][0].mid - word.mid) <= tolerance:
            lines[-1].append(word)
        else:
            lines.append([word])
    return [sorted(line, key=lambda w: w.x0) for line in lines]


def ocr(image: bytes, scale: float) -> list[Word]:
    """Local Tesseract. The document never leaves the server."""
    out = subprocess.run(["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "11", "tsv"], input=image,
                         capture_output=True, timeout=60, check=True).stdout.decode("utf-8", "replace")
    words = []
    for row in csv.DictReader(io.StringIO(out), delimiter="\t", quoting=csv.QUOTE_NONE):
        text = (row.get("text") or "").strip()
        if text and float(row["conf"]) >= 60:
            x, y, w, h = (int(row[k]) * scale for k in ("left", "top", "width", "height"))
            words.append(Word(text, x, x + w, y, y + h))
    return words


def read_pdf(path: Path) -> tuple[list[Page], list[str]]:
    import pdfplumber
    pages, notes, scanned = [], [], 0
    with pdfplumber.open(path) as pdf:
        if len(pdf.pages) > MAX_PAGES:
            notes.append(f"Only the first {MAX_PAGES} of {len(pdf.pages)} pages were read.")
        for number, page in enumerate(pdf.pages[:MAX_PAGES], start=1):
            found = [Word(w["text"], w["x0"], w["x1"], w["top"], w["bottom"])
                     for w in page.extract_words(x_tolerance=1.5, y_tolerance=2, keep_blank_chars=False)]
            if len(found) >= MIN_WORDS:
                pages.append(Page(number, "text_layer", to_lines(found)))
            elif page.images:
                scanned += 1
                if scanned > MAX_OCR_PAGES:
                    continue
                buffer = io.BytesIO()
                page.to_image(resolution=OCR_DPI).original.convert("L").save(buffer, "PNG")
                pages.append(Page(number, "ocr", to_lines(ocr(buffer.getvalue(), 72 / OCR_DPI), 4)))
            else:
                pages.append(Page(number, "text_layer", to_lines(found)))
            page.close()
    if scanned:
        notes.append(f"{scanned} scanned page(s) were read by OCR. A person must confirm anything found only there.")
    if scanned > MAX_OCR_PAGES:
        notes.append(f"Only the first {MAX_OCR_PAGES} scanned pages were read.")
    return pages, notes


def read_image(path: Path) -> list[Page]:
    from PIL import Image
    with Image.open(path) as image:
        buffer = io.BytesIO()
        image.convert("L").save(buffer, "PNG")
        scale = 612 / image.width
    return [Page(1, "ocr", to_lines(ocr(buffer.getvalue(), scale), 4))]
