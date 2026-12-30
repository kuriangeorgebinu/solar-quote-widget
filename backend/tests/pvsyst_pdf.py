"""Draws PDFs laid out like PVsyst 7 and 8 reports. MADE-UP DATA, NOT REAL REPORTS.

Labels, units and the two-column layout follow published reports. As in those, the order of the
text in the file does not follow the page: all labels are written first, then all values.
"""
import io
import random

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

LEFT, LEFT_VALUE, RIGHT, RIGHT_VALUE = 40, 190, 310, 460
HOME = {
    "version": "7.4.8", "kwp": "8.80", "modules": "20", "wp": "440", "make": "Example Solar", "model": "EX-440-BLK",
    "inv_make": "Sample Power", "inv_model": "SP-7.6-H", "inv_count": "1", "kwac": "7.60", "energy": ("9.86", "MWh/year"),
    "specific": "1120", "pr": "82.10", "tilts": [("27", "0")], "p50": ("9.86", "MWh"), "p90": ("9.31", "MWh"),
}


class Sheet:
    def __init__(self, scramble=True):
        self.buffer = io.BytesIO()
        self.c = canvas.Canvas(self.buffer, pagesize=A4)
        self.words, self.scramble = [], scramble

    def put(self, x, y, text, size=9):
        self.words.append((x, y, text, size))

    def row(self, y, left=None, right=None):
        for (label, value), x, xv in ((left or ("", ""), LEFT, LEFT_VALUE), (right or ("", ""), RIGHT, RIGHT_VALUE)):
            self.put(x, y, label)
            for i, part in enumerate(value.split("|")):
                self.put(xv + i * 45, y, part)

    def page(self):
        words = [w for w in self.words if w[2]]
        if self.scramble:
            random.Random(7).shuffle(words)
        for x, y, text, size in words:
            self.c.setFont("Helvetica", size)
            self.c.drawString(x, A4[1] - y, text)
        self.words = []
        self.c.showPage()

    def done(self):
        self.c.save()
        return self.buffer.getvalue()


def report(battery=None, extra_module=None, watermark="", variant2=False, scramble=True, **changes):
    d = HOME | changes
    v8 = d["version"].startswith("8")
    s = Sheet(scramble)

    def head(code="VC0"):
        s.put(LEFT, 30, f"PVsyst V{d['version']}")
        s.put(LEFT, 42, f"{code}, Simulation date: 05/12/26 10:54")
        s.put(RIGHT, 30, "Project: Made-up test home")
        if watermark:
            s.put(LEFT, 800, watermark)

    s.put(200, 100, f"Version {d['version']}", 12)
    s.put(180, 140, "PVsyst - Simulation report", 16)
    s.put(200, 170, "Grid-Connected System", 12)
    s.put(190, 200, "Project: Made-up test home", 11)
    s.put(190, 220, "Variant: Test variant", 11)
    s.put(190, 240, f"System power: {d['kwp']} kWp", 11)
    s.put(190, 260, "Nowhere - Canada", 11)
    if watermark:
        s.put(LEFT, 800, watermark)
    s.page()

    head()
    s.put(250, 70, "System summary", 11)
    s.row(90, ("Grid-Connected System", ""), ("No 3D scene defined, no shadings", ""))
    s.row(104, ("PV Field Orientation", ""), ("User's needs", ""))
    s.row(116, ("Fixed plane", ""), ("Unlimited load (grid)", ""))
    word = "Tilt/Azimuth" if len(d["tilts"]) == 1 else "Tilts/Azimuths"
    for i, (tilt, azimuth) in enumerate(d["tilts"]):
        s.row(128 + 11 * i, (word if i == 0 else "", f"{tilt} / {azimuth} °"))
    s.put(250, 170, "System information", 11)
    if battery:
        s.put(LEFT, 185, "PV Array")
        s.put(220, 185, "Inverters")
        s.put(400, 185, "Battery pack")
        for y, cells in ((198, (("Nb. of modules", f"{d['modules']}| units"), ("Nb. of units", f"{d['inv_count']}| units"),
                               ("Nb. of units", f"{battery['count']}| units"))),
                         (210, (("Pnom total", f"{d['kwp']}| kWp"), ("Pnom total", f"{d['kwac']}| kWac"), ("Voltage", "51| V")))):
            for x, (label, value) in zip((LEFT, 220, 400), cells, strict=True):
                s.put(x, y, label)
                for i, part in enumerate(value.split("|")):
                    s.put(x + 85 + 32 * i, y, part)
    else:
        s.row(185, ("PV Array", ""), ("Inverters", ""))
        s.row(198, ("Nb. of modules", f"{d['modules']}|units"), ("Nb. of units", f"{d['inv_count']}|units"))
        s.row(210, ("Pnom total", f"{d['kwp']}|kWp"), ("Total power" if v8 else "Pnom total", f"{d['kwac']}|kWac"))
        s.row(222, right=("Pnom ratio", "1.158"))
    s.put(250, 245, "Results summary", 11)
    energy, unit = d["energy"]
    if v8:
        s.row(258, ("Simulation step", "Hourly"))
    x = LEFT
    for text in ("Produced Energy", f"{energy} {unit}", "Specific production", f"{d['specific']} kWh/kWp/year", "Perf. Ratio PR", f"{d['pr']} %"):
        s.put(x, 270, text, 8)
        x += 92
    s.page()

    head()
    s.put(230, 70, "PV Array Characteristics", 11)
    s.row(90, ("PV module", ""), ("Inverter", ""))
    s.row(102, ("Manufacturer", d["make"]), ("Manufacturer", d["inv_make"]))
    s.row(114, ("Model", d["model"]), ("Model", d["inv_model"]))
    s.row(126, ("(Original PVsyst database)", ""), ("(Original PVsyst database)", ""))
    s.row(138, ("Unit Nom. Power", f"{d['wp']}|Wp"), ("Unit Nom. Power", f"{d['kwac']}|kWac"))
    s.row(150, ("Number of PV modules", f"{d['modules']}|units"), ("Number of inverters", "2 * MPPT 50% 1| units"))
    s.row(162, ("Nominal (STC)", f"{d['kwp']}|kWp"), ("Total power", f"{d['kwac']}|kWac"))
    s.row(174, ("At operating cond. (50°C)", ""), ("Operating voltage", "90-560|V"))
    s.row(186, ("Pmpp", "8.05|kWp"), ("Pnom ratio (DC:AC)", "1.16"))
    if extra_module:
        s.row(210, ("PV module", ""), ("Inverter", ""))
        s.row(222, ("Manufacturer", d["make"]), ("Manufacturer", d["inv_make"]))
        s.row(234, ("Model", extra_module), ("Model", d["inv_model"]))
    if battery:
        s.put(LEFT, 260, "Battery")
        s.row(272, ("Manufacturer", battery["make"]))
        s.row(284, ("Model", battery["model"]))
        if battery.get("kwh"):
            s.row(296, ("Stored energy", f"{battery['kwh']}|kWh"))
    s.page()

    head("VC1" if variant2 else "VC0")
    s.put(260, 70, "Main results", 11)
    s.row(90, ("System Production", ""))
    s.row(102, ("Produced Energy", f"{variant2 or energy} {unit}"), ("Specific production", f"{d['specific']} kWh/kWp/year"))
    s.row(114, right=("Performance Ratio PR", f"{d['pr']} %"))
    s.page()

    if d["p50"]:
        head()
        s.put(230, 70, "P50 - P90 evaluation", 11)
        s.row(90, ("Year-to-year variability", "0.5 %"), ("Variability", "0.43|MWh"))
        s.row(102, right=("P50", "|".join(d["p50"])))
        s.row(114, right=("P90", "|".join(d["p90"])))
        s.page()
    return s.done()


def scanned(pdf, noise=False):
    """The same report as pictures of its pages, like a printout put through a scanner."""
    import pypdfium2
    from PIL import ImageFilter
    out = io.BytesIO()
    images = [p.render(scale=200 / 72).to_pil().convert("L") for p in pypdfium2.PdfDocument(pdf)]
    if noise:
        images = [i.rotate(0.3, fillcolor=255).filter(ImageFilter.GaussianBlur(0.6)) for i in images]
    images[0].save(out, "PDF", save_all=True, append_images=images[1:], resolution=200)
    return out.getvalue()


def text_pdf(*lines):
    s = Sheet(False)
    for i, line in enumerate(lines):
        s.put(LEFT, 60 + 14 * i, line)
    s.page()
    return s.done()
