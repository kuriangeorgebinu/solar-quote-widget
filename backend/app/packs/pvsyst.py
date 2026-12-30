"""Reads a PVsyst simulation report (versions 7 and 8, English) by label and position.

No language model is involved. A label must match exactly, its value must sit beside it in the same
column, and the unit must be one we expect. Otherwise the value is left out and stays missing.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal

from app.packs.pagetext import Page, Word

CONFIDENCE = {"text_layer": 0.97, "ocr": 0.6}
MAX_GAP = 45.0        # points; a wider gap after the value started means another column

ENERGY = {"kwh": Decimal(1), "mwh": Decimal(1000), "gwh": Decimal(1_000_000)}
YEARLY = {f"{unit}/{per}": factor for unit, factor in ENERGY.items() for per in ("year", "yr")}
DC = {"wp": Decimal("0.001"), "kwp": Decimal(1), "mwp": Decimal(1000)}
AC = {"wac": Decimal("0.001"), "kwac": Decimal(1), "mwac": Decimal(1000)}
SPECIFIC = {"kwh/kwp/year": Decimal(1), "kwh/kwp/yr": Decimal(1)}
COUNT = {"units": Decimal(1), "unit": Decimal(1), "modules": Decimal(1)}

LABELS = [tuple(label.split()) for label in (
    "system power", "pnom total", "total power", "pnom ratio", "nb. of modules", "nb. of units", "number of pv modules",
    "number of inverters", "nb. of inverters", "unit nom. power", "manufacturer", "model", "produced energy (p50)", "produced energy (p90)",
    "produced energy", "specific production (p50)", "specific production (p90)", "specific production", "perf. ratio pr",
    "performance ratio pr", "bifacial perf. ratio", "used energy", "solar fraction sf", "tilt/azimuth", "tilts/azimuths", "near shadings",
    "user's needs", "nominal (stc)", "simulation step", "stored energy", "voltage", "capacity", "nominal capacity", "modules",
    "operating voltage", "max. power", "grid power limit", "grid lim. pnom ratio", "variability", "p50", "p75", "p90", "p95", "p99",
    "project:", "variant:", "sheds configuration", "models used", "storage strategy:", "unlimited load (grid)", "electrical effect",
    "transposition", "diffuse", "circumsolar", "fixed plane", "no shadings", "linear shadings")]
LABELS.sort(key=len, reverse=True)

# Column headings that say what the labels below them belong to
HEADINGS = {("pv", "array"): "array", ("inverters",): "inverter", ("battery", "pack"): "battery", ("pv", "module"): "array",
            ("inverter",): "inverter", ("battery",): "battery"}


@dataclass(frozen=True)
class Hit:
    label: tuple[str, ...]
    page: Page
    line: int
    words: list[Word]        # the label itself
    value: list[Word]        # what follows it in the same column
    owner: str | None        # array, inverter or battery


@dataclass(frozen=True)
class Found:
    field: str
    value: object
    tolerance: Decimal
    page: int
    method: str
    text: str


def _plain(word: Word) -> str:
    return word.text.casefold().replace("’", "'")


def _label_at(line: list[Word], i: int) -> tuple[str, ...] | None:
    for label in LABELS:
        if len(line) - i >= len(label) and all(
                _plain(line[i + k]) == part or _plain(line[i + k]).rstrip(":") == part for k, part in enumerate(label)):
            return label
    return None


def _headings(line: list[Word]) -> list[tuple[float, str]]:
    """Only a line made up entirely of headings counts, so 'Inverter' in a sentence is ignored."""
    found, i = [], 0
    while i < len(line):
        two = tuple(_plain(w) for w in line[i:i + 2])
        for size, key in ((2, two), (1, two[:1])):
            if key in HEADINGS and len(key) == size:
                found.append((line[i].x0, HEADINGS[key]))
                i += size
                break
        else:
            return []
    return found


def find_hits(pages: list[Page]) -> list[Hit]:
    hits = []
    for page in pages:
        columns: list[tuple[float, str]] = []
        for n, line in enumerate(page.lines):
            if heads := _headings(line):
                columns = heads
                continue
            i = 0
            while i < len(line):
                label = _label_at(line, i)
                if label is None:
                    i += 1
                    continue
                end = i + len(label)
                value: list[Word] = []
                j = end
                while j < len(line) and _label_at(line, j) is None:
                    if value and line[j].x0 - value[-1].x1 > MAX_GAP:
                        break
                    value.append(line[j])
                    j += 1
                owner = None
                for x, name in columns:
                    if line[i].x0 >= x - 12:
                        owner = name
                hits.append(Hit(label, page, n, line[i:end], value, owner))
                i = max(j, end)
    return hits


def measure(words: list[Word], units: dict[str, Decimal]) -> tuple[Decimal, Decimal] | None:
    """A plain number followed by an expected unit -> value and rounding tolerance in our unit."""
    tokens = [w.text for w in words if w.text not in ("=", ":")]
    text = " ".join(tokens[:2])
    match = re.match(r"^(\d+(?:\.\d+)?)\s*([a-z/]+)$", text.casefold())
    if not match or match.group(2) not in units:
        return None
    number, factor = Decimal(match.group(1)), units[match.group(2)]
    exponent = number.as_tuple().exponent
    assert isinstance(exponent, int)
    return number * factor, Decimal(1).scaleb(exponent) / 2 * factor


def _angles(words: list[Word]) -> list[list[str]]:
    text = " ".join(w.text for w in words).replace("−", "-")
    return [[str(Decimal(a)), str(Decimal(b))] for a, b in re.findall(r"(\d+(?:\.\d+)?)\s*/\s*(-?\d+(?:\.\d+)?)\s*°", text)]


def _more_angles(hit: Hit) -> list[list[str]]:
    """Further roof faces are printed under the first, with no label of their own."""
    if not hit.value:
        return []
    left, found = hit.value[0].x0 - 15, []
    for line in hit.page.lines[hit.line + 1:hit.line + 13]:
        column = [w for w in line if left <= w.x0 <= left + 90]
        pairs = _angles(column)
        if not pairs:
            break
        found += pairs
    return found


NUMBERS: dict[tuple[str, ...], list[tuple[str, dict[str, Decimal], str | None]]] = {
    ("system", "power"): [("system_kwp", DC, None)],
    ("pnom", "total"): [("system_kwp", DC, None), ("inverter_kwac", AC, None)],
    ("total", "power"): [("inverter_kwac", AC, None)],
    ("nb.", "of", "modules"): [("module_count", COUNT, None)],
    ("nb.", "of", "units"): [("inverter_count", COUNT, "inverter"), ("battery_count", COUNT, "battery")],
    ("nb.", "of", "inverters"): [("inverter_count", COUNT, None)],
    ("unit", "nom.", "power"): [("module_wp", {"wp": Decimal(1), "kwp": Decimal(1000)}, None)],
    ("produced", "energy"): [("annual_yield_kwh", YEARLY, None)],
    ("produced", "energy", "(p50)"): [("p50_kwh", YEARLY, None)],
    ("produced", "energy", "(p90)"): [("p90_kwh", YEARLY, None)],
    ("p50",): [("p50_kwh", ENERGY | YEARLY, None)],
    ("p90",): [("p90_kwh", ENERGY | YEARLY, None)],
    ("specific", "production"): [("specific_yield", SPECIFIC, None)],
    ("stored", "energy"): [("battery_kwh", ENERGY, "battery")],
}
TEXTS = {("array", "manufacturer"): "module_make", ("array", "model"): "module_model",
         ("inverter", "manufacturer"): "inverter_make", ("inverter", "model"): "inverter_model",
         ("battery", "manufacturer"): "battery_make", ("battery", "model"): "battery_model"}


def parse(pages: list[Page]) -> tuple[list[Found], list[str]]:
    everything = "\n".join(p.text for p in pages)
    notes: list[str] = []
    version = re.search(r"(?:Version|PVsyst V)\s*(\d+)\.(\d+)", everything)
    if version is None or int(version.group(1)) not in (7, 8):
        seen = f"version {version.group(1)}" if version else "an unknown version"
        notes.append(f"This report is from {seen}. Only PVsyst 7 and 8 in English are supported, so nothing was read from it.")
        return [], notes
    if "simulation report" not in everything.casefold():
        notes.append("This does not look like an English PVsyst report, so nothing was read from it.")
        return [], notes
    if re.search(r"PVsyst\s+(?:DEMO|TRIAL|Evaluation mode)", everything):
        notes.append("Made with a trial or demo copy of PVsyst.")
    if len(set(re.findall(r"\bVC[0-9A-Z]{1,2}\b", everything))) > 1:
        notes.append("The file holds more than one simulation variant.")

    found: list[Found] = []

    def add(field: str, value: object, tolerance: Decimal, hit: Hit) -> None:
        text = " ".join(w.text for w in [*hit.words, *hit.value])
        found.append(Found(field, value, tolerance, hit.page.number, hit.page.method, text[:160]))

    for hit in find_hits(pages):
        for field, units, owner in NUMBERS.get(hit.label, []):
            if owner and hit.owner != owner:
                continue
            if got := measure(hit.value, units):
                value, tolerance = got
                if field.endswith("_count"):
                    if value != value.to_integral_value():
                        notes.append(f"Page {hit.page.number} gives a part count ({value}) for {field}, so it was left out.")
                        continue
                    add(field, int(value), Decimal(0), hit)
                else:
                    add(field, value, tolerance, hit)
        if hit.label in (("perf.", "ratio", "pr"), ("performance", "ratio", "pr")):
            match = re.match(r"^(\d+(?:\.\d+)?)\s*%", " ".join(w.text for w in hit.value))
            if match:
                number = Decimal(match.group(1))
                add("performance_ratio", number, Decimal(1).scaleb(number.as_tuple().exponent) / 2, hit)  # type: ignore[arg-type]
        if hit.label in (("tilt/azimuth",), ("tilts/azimuths",)):
            for pair in _angles(hit.value) + _more_angles(hit):
                add("tilt_azimuth", pair, Decimal(0), hit)
        if hit.owner and len(hit.label) == 1 and (key := (hit.owner, hit.label[0])) in TEXTS and hit.value:
            add(TEXTS[key], " ".join(w.text for w in hit.value), Decimal(0), hit)
    return found, notes
