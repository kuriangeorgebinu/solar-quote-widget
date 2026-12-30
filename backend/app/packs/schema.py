"""The Design Pack: one agreed shape for everything read from an installer's documents.

Every value says where it came from and how sure we are. A value we did not find is recorded as
missing. Nothing here estimates, averages or fills a gap.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "1.0"
Method = Literal["text_layer", "ocr", "spreadsheet", "human"]
Status = Literal[
    "found",        # read from a trusted source, no disagreement
    "confirmed",    # a named person entered or accepted it
    "unconfirmed",  # only a weak source has it (a drawing or a scan): not usable until a person confirms
    "conflict",     # sources disagree, or the document lists several: a person must choose
    "missing",
]
USABLE = ("found", "confirmed")

# name -> (kind, unit, label)
FIELDS: dict[str, tuple[Literal["number", "integer", "text", "pairs"], str | None, str]] = {
    "system_kwp": ("number", "kWp", "System size (DC)"),
    "module_count": ("integer", None, "Number of modules"),
    "module_make": ("text", None, "Module make"),
    "module_model": ("text", None, "Module model"),
    "module_wp": ("number", "Wp", "Module rating"),
    "inverter_make": ("text", None, "Inverter make"),
    "inverter_model": ("text", None, "Inverter model"),
    "inverter_count": ("integer", None, "Number of inverters"),
    "inverter_kwac": ("number", "kWac", "Inverter power (AC)"),
    "annual_yield_kwh": ("number", "kWh/year", "Yearly production"),
    "specific_yield": ("number", "kWh/kWp/year", "Specific production"),
    "performance_ratio": ("number", "%", "Performance ratio"),
    "p50_kwh": ("number", "kWh/year", "P50 production"),
    "p90_kwh": ("number", "kWh/year", "P90 production"),
    # Azimuth as PVsyst prints it: 0 is south, west is positive.
    "tilt_azimuth": ("pairs", "° tilt / ° from south", "Tilt / azimuth"),
    "battery_make": ("text", None, "Battery make"),
    "battery_model": ("text", None, "Battery model"),
    "battery_count": ("integer", None, "Number of battery units"),
    "battery_kwh": ("number", "kWh", "Battery energy"),
}


class Source(BaseModel):
    file_id: str
    file_name: str
    document: str                  # what kind of document it is
    method: Method
    page: int | None = None
    cell: str | None = None
    text: str = ""                 # the words we read, so a person can check them


class Reading(BaseModel):
    """One value seen in one place."""
    field: str
    value: Any
    tolerance: str = "0"           # half of the last printed digit, in the field's unit
    confidence: float
    source: Source


class FieldState(BaseModel):
    model_config = ConfigDict(validate_assignment=True)
    status: Status = "missing"
    value: Any = None
    unit: str | None = None
    label: str = ""
    confidence: float | None = None
    sources: list[Source] = Field(default_factory=list)
    candidates: list[Any] = Field(default_factory=list)
    note: str | None = None

    @property
    def usable(self) -> bool:
        return self.status in USABLE


class LineItem(BaseModel):
    code: str | None = None
    description: str
    quantity: str | None = None    # None is recorded as missing, never read as zero or one
    unit: str | None = None
    confidence: float
    source: Source


class Check(BaseModel):
    code: str
    ok: bool
    blocks: bool                   # a failed blocking check stops approval
    message: str


class DesignPack(BaseModel):
    schema_version: str = SCHEMA_VERSION
    fields: dict[str, FieldState]
    line_items: list[LineItem] = Field(default_factory=list)
    checks: list[Check] = Field(default_factory=list)

    def get(self, name: str) -> Any | None:
        """The value, only if it is safe to use."""
        state = self.fields[name]
        return state.value if state.usable else None

    def number(self, name: str) -> Decimal | None:
        value = self.get(name)
        return None if value is None else Decimal(str(value))


def empty_pack() -> DesignPack:
    return DesignPack(fields={n: FieldState(unit=u, label=label) for n, (_, u, label) in FIELDS.items()})


def clean_value(name: str, value: Any) -> Any:
    """Check a value a person typed. Raises ValueError with a message they can act on."""
    kind = FIELDS[name][0]
    if kind == "text":
        text = " ".join(str(value).split())
        if not 1 <= len(text) <= 120:
            raise ValueError("enter 1 to 120 characters")
        return text
    if kind == "pairs":
        try:
            pairs = [[str(Decimal(str(a))), str(Decimal(str(b)))] for a, b in value]
        except (TypeError, ValueError, InvalidOperation) as exc:
            raise ValueError("enter a list of [tilt, azimuth] pairs") from exc
        if not pairs or not all(0 <= Decimal(a) <= 90 and -180 <= Decimal(b) <= 180 for a, b in pairs):
            raise ValueError("tilt must be 0 to 90 and azimuth -180 to 180")
        return pairs
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("enter a number") from exc
    if not number.is_finite() or number <= 0 or number > Decimal("1e9"):
        raise ValueError("enter a number above zero")
    if kind == "integer":
        if number != number.to_integral_value():
            raise ValueError("enter a whole number")
        return int(number)
    return format(number.normalize(), "f")
