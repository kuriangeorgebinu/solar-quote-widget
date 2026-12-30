"""The front door for uploads: size, real file type, virus scan, then private storage.

Order matters. The bytes are checked and scanned before anything is stored or parsed, and if the
scanner cannot answer, the file is refused.
"""
from __future__ import annotations

import io
import os
import re
import socket
import struct
import zipfile
from pathlib import Path
from typing import Protocol

MAX_FILE = 25 * 1024 * 1024
MAX_FILES = 10
EXTENSIONS = {"pdf": "pdf", "xlsx": "xlsx", "png": "png", "jpg": "jpeg", "jpeg": "jpeg"}
MAX_PIXELS = 60_000_000
MAX_UNZIPPED = 150 * 1024 * 1024


class Refused(Exception):
    """The person can fix this: wrong type, too big, infected."""


class ScannerDown(Exception):
    """We cannot fix this in the request, so the upload is refused."""


class Scanner(Protocol):
    def scan(self, data: bytes) -> str | None: ...   # the virus name, or None if clean


class ClamScanner:
    """Talks to a local ClamAV daemon. Files are not sent anywhere else."""

    def __init__(self, path: str, timeout: float = 60):
        self.path, self.timeout = path, timeout

    def scan(self, data: bytes) -> str | None:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(self.timeout)
                s.connect(self.path)
                s.sendall(b"zINSTREAM\0")
                for i in range(0, len(data), 65536):
                    chunk = data[i:i + 65536]
                    s.sendall(struct.pack(">I", len(chunk)) + chunk)
                s.sendall(struct.pack(">I", 0))
                answer = b""
                while not answer.endswith(b"\0"):
                    part = s.recv(4096)
                    if not part:
                        break
                    answer += part
        except OSError as exc:
            raise ScannerDown("the virus scanner is not available") from exc
        text = answer.rstrip(b"\0").decode("utf-8", "replace")
        if text == "stream: OK":
            return None
        if match := re.fullmatch(r"stream: (.+) FOUND", text):
            return match.group(1)
        raise ScannerDown("the virus scanner gave no clear answer")   # never read an error as clean


def safe_name(name: str) -> str:
    """For display only. The name is never used as a path."""
    base = re.split(r"[/\\]", name)[-1]
    clean = "".join(c for c in base if c.isprintable()).strip()
    return clean[-120:] or "file"


def check_type(name: str, data: bytes) -> str:
    """The extension and the contents must agree."""
    media = EXTENSIONS.get(name.rsplit(".", 1)[-1].casefold() if "." in name else "")
    if media is None:
        raise Refused("Upload a PDF, an Excel .xlsx file, or a PNG or JPEG image.")
    if not data:
        raise Refused("The file is empty.")
    try:
        ok = {"pdf": _is_pdf, "xlsx": _is_xlsx, "png": _is_image, "jpeg": _is_image}[media](data, media)
    except Refused:
        raise
    except Exception:
        ok = False
    if not ok:
        raise Refused(f"The contents do not match a .{name.rsplit('.', 1)[-1].lower()} file.")
    return media


def _is_pdf(data: bytes, _: str) -> bool:
    return data[:5] == b"%PDF-" and b"%%EOF" in data[-2048:]


def _is_image(data: bytes, media: str) -> bool:
    from PIL import Image
    with Image.open(io.BytesIO(data), formats=[media.upper()]) as image:   # reads the header only
        if image.width * image.height > MAX_PIXELS:
            raise Refused("The image is too large. Use one under 60 megapixels.")
        image.verify()
    return True


def _is_xlsx(data: bytes, _: str) -> bool:
    if data[:4] != b"PK\x03\x04":
        return False
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        entries = z.infolist()
        names = {e.filename.casefold() for e in entries}
        if len(entries) > 3000 or sum(e.file_size for e in entries) > MAX_UNZIPPED:
            raise Refused("The spreadsheet is too large when opened.")
        if any(n.endswith("vbaproject.bin") for n in names):
            raise Refused("Spreadsheets with macros are not accepted. Save it as a plain .xlsx file.")
        return "[content_types].xml" in names and "xl/workbook.xml" in names


class Storage:
    """Private files on the server's own disk, named by us."""

    def __init__(self, root: str):
        self.root = Path(root)

    def path(self, tenant_id: object, file_id: object) -> Path:
        return self.root / str(tenant_id) / str(file_id)

    def save(self, tenant_id: object, file_id: object, data: bytes) -> None:
        path = self.path(tenant_id, file_id)
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)

    def delete(self, tenant_id: object, file_id: object) -> None:
        self.path(tenant_id, file_id).unlink(missing_ok=True)
