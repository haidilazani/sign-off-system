"""Make two made-up sample PDFs so the answers can be tried at once.   python -m guidelines_bot.make_samples

Every figure is Illustrative. Printed page numbers (cover, i, then 1, 2 ...) deliberately differ from
the page's position in the file, which is what the answers cite.
"""
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab.lib.utils import simpleSplit

from .config import docs_dir

PRINTED = ["", "i", "1", "2", "3", "4", "5", "6", "7", "8"]
# A page is a heading followed by paragraphs (str) and table rows (tuple).
SAMPLES = {
    "sample-footing-guide": [
        ["Illustrative Shallow Footing Guide", "A made-up document for testing software. It is not "
         "engineering guidance and no figure in it may be used for design or construction."],
        ["Contents", "Scope. Concrete cover. Reinforcement spacing. Materials. Excavation and inspection. "
         "Curing. Record keeping."],
        ["1 Scope", "This guide covers shallow pad and strip footings for single storey structures. "
         "Piled foundations and retaining walls are outside its scope."],
        ["2 Concrete cover", "Cover protects the reinforcement from corrosion. Use Table 1.",
         "Table 1: minimum concrete cover", ("Exposure condition", "Minimum cover"),
         ("Cast directly against soil", "75 mm"), ("Formed face exposed to weather", "50 mm"),
         ("Internal dry face", "25 mm")],
        ["3 Reinforcement", "The maximum bar spacing in a footing mat is 300 mm centre to centre. "
         "The minimum bar diameter is 12 mm. Lap splices are at least 40 bar diameters long."],
        ["4 Materials", "Footing concrete has a characteristic strength of at least 25 MPa at 28 days. "
         "Maximum aggregate size is 20 mm. Target slump at delivery is 100 mm."],
        ["5 Excavation and inspection", "An excavation is inspected by the site supervisor before any "
         "concrete is placed. Loose material and standing water are removed first. A blinding layer of "
         "50 mm is placed on soft ground."],
        ["6 Curing and records", "Concrete is kept moist for at least 7 days after casting. Inspection "
         "records are kept for 5 years."],
    ],
    "sample-pump-manual": [
        ["Illustrative Centrifugal Pump Manual", "A made-up manual for a pump that does not exist. "
         "It is for testing software only."],
        ["Contents", "Safety. Performance data. Installation. Maintenance. Troubleshooting. Storage."],
        ["1 Safety", "Isolate the electrical supply and lock it off before servicing the pump. Wear gloves "
         "and eye protection when handling seals."],
        ["2 Performance data", "Table 1: rated values for model DP-100", ("Quantity", "Value"),
         ("Rated flow", "45 L/s"), ("Rated head", "32 m"), ("Motor power", "22 kW"),
         ("Rotational speed", "1450 rpm")],
        ["3 Installation", "Mount the baseplate level on a concrete plinth. Shaft alignment must be within "
         "0.05 mm. Tighten the anchor bolts to 80 Nm."],
        ["4 Maintenance", "Lubricate the bearings every 2000 operating hours using grease type EP2. "
         "Replace the mechanical seal every 8000 operating hours. Check vibration monthly."],
        ["5 Troubleshooting", "If the pump cavitates, check the suction pressure and clean the inlet "
         "strainer. If the motor overloads, confirm that the discharge valve position matches the duty point."],
        ["6 Storage", "A spare pump is stored indoors and its shaft is turned by hand once a month."],
    ],
}


def draw(path, pages) -> None:
    c = canvas.Canvas(str(path), pagesize=A4, invariant=True)
    for index, (heading, *body) in enumerate(pages):
        c.setFont("Helvetica-Oblique", 8)
        c.drawString(50, 810, "ILLUSTRATIVE SAMPLE - made-up content")
        c.setFont("Helvetica-Bold", 14)
        c.drawString(50, 770, heading)
        c.setFont("Helvetica", 11)
        y = 740
        for item in body:
            if isinstance(item, tuple):
                c.rect(50, y - 6, 420, 20)
                c.line(300, y - 6, 300, y + 14)
                c.drawString(56, y, item[0])
                c.drawString(306, y, item[1])
                y -= 20
                continue
            for line in simpleSplit(item, "Helvetica", 11, 480):
                c.drawString(50, y, line)
                y -= 15
            y -= 12
        c.drawCentredString(A4[0] / 2, 30, PRINTED[index])
        c.showPage()
    c.save()


def make(folder=None) -> list:
    folder = folder or docs_dir()
    folder.mkdir(parents=True, exist_ok=True)
    paths = [folder / f"{name}.pdf" for name in SAMPLES]
    for path, pages in zip(paths, SAMPLES.values()):
        draw(path, pages)
    return paths


if __name__ == "__main__":
    for made in make():
        print(f"made {made}")
