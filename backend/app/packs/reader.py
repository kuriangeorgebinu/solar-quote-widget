"""Reads one uploaded file and prints JSON. Always run as a separate process (see `run`).

Uploaded files are untrusted. A crafted PDF can crash a parser or make it run forever, so parsing
happens in a child process with CPU, memory and time limits and without any of our secrets.
"""
from __future__ import annotations

import json
import os
import resource
import subprocess
import sys
from pathlib import Path
from typing import Any

TIMEOUT = 180
BACKEND = Path(__file__).resolve().parent.parent.parent


class ReadFailed(Exception):
    pass


def read(path: Path, media: str) -> dict[str, Any]:
    from app.packs import pagetext, pvsyst, spreadsheet
    from app.packs.classify import classify
    if media == "xlsx":
        items, text, notes = spreadsheet.read(path)
        kind = classify(text + (" quantity" if items else ""))
        return {"classification": kind.model_dump(), "readings": [], "items": items, "notes": notes}
    if media == "pdf":
        pages, notes = pagetext.read_pdf(path)
    else:
        pages, notes = pagetext.read_image(path), ["This is a picture. A person must confirm anything found only here."]
    kind = classify("\n".join(p.text for p in pages))
    readings: list[dict[str, Any]] = []
    if kind.kind == "pvsyst_report":
        found, more = pvsyst.parse(pages)
        notes += more
        readings = [{"field": f.field, "value": f.value if isinstance(f.value, (int, str, list)) else format(f.value, "f"),
                     "tolerance": format(f.tolerance, "f"), "page": f.page, "method": f.method, "text": f.text} for f in found]
    elif kind.kind == "single_line_diagram":
        notes.append("Drawings are filed but not read yet. Nothing in the design comes from this file.")
    return {"classification": kind.model_dump(), "readings": readings, "items": [], "notes": notes}


def _limits() -> None:
    resource.setrlimit(resource.RLIMIT_CPU, (TIMEOUT, TIMEOUT))
    resource.setrlimit(resource.RLIMIT_AS, (1536 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_FSIZE, (64 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def run(path: Path, media: str) -> dict[str, Any]:
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8", "OMP_THREAD_LIMIT": "1", "PYTHONPATH": str(BACKEND)}
    try:
        done = subprocess.run([sys.executable, "-m", "app.packs.reader", str(path), media], env=env, cwd=BACKEND, capture_output=True,
                              timeout=TIMEOUT, preexec_fn=_limits, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ReadFailed("the file took too long to read") from exc
    if done.returncode != 0:
        raise ReadFailed("the file could not be read")
    return json.loads(done.stdout)


if __name__ == "__main__":
    json.dump(read(Path(sys.argv[1]), sys.argv[2]), sys.stdout)
