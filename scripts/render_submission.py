import html
import json
import os
from pathlib import Path

from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase.pdfmetrics import registerFont
from reportlab.pdfbase.ttfonts import TTFont, shapeStr
from reportlab.pdfgen import canvas
from reportlab.platypus import Flowable, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


ROOT = Path(__file__).resolve().parents[1]
INK = colors.HexColor("#133149")
MUTED = colors.HexColor("#446074")
TEAL = colors.HexColor("#117E74")
PALE = colors.HexColor("#E9F5F3")
LINE = colors.HexColor("#D3E2E7")
OUT = ROOT / "submission"
TEAM_PREFIX = "Team members: "
TEAM_FONT = "TeamArabic"
STYLES = {
    "title": ParagraphStyle("Title", fontName="Helvetica-Bold", fontSize=25, leading=31,
                            textColor=INK, spaceAfter=22),
    "section": ParagraphStyle("Section", fontName="Helvetica-Bold", fontSize=13, leading=18,
                              textColor=TEAL, spaceBefore=8, spaceAfter=7),
    "body": ParagraphStyle("Body", fontName="Helvetica", fontSize=11, leading=16,
                           textColor=INK, alignment=TA_LEFT, spaceAfter=10),
    "cell": ParagraphStyle("Cell", fontName="Helvetica", fontSize=9, leading=12, textColor=INK),
    "head": ParagraphStyle("Head", fontName="Helvetica-Bold", fontSize=9, leading=12, textColor=colors.white),
}


def register_team_font():
    for path in (
        os.environ.get("AID_ARABIC_FONT"),
        Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts/arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
    ):
        if path and Path(path).is_file():
            font = TTFont(TEAM_FONT, str(path))
            if not font.shapable:
                raise RuntimeError("Install reportlab[shaping] to render Arabic names")
            registerFont(font)
            return
    raise FileNotFoundError("Set AID_ARABIC_FONT to a TrueType font that supports Arabic")


class TeamNames(Flowable):
    def __init__(self, names, width, size):
        super().__init__()
        self.names = names
        self.width = width
        self.size = size
        self.height = size + 5
        self.spaceAfter = 10

    def draw(self):
        self.canv.setFillColor(INK)
        self.canv.setFont(TEAM_FONT, self.size)
        for index, name in enumerate(self.names):
            actual_text = name.encode("utf-16-be").hex()
            self.canv.addLiteral(f"/Span << /ActualText <FEFF{actual_text}> >> BDC")
            self.canv.drawString(self.width * index / len(self.names), 4, shapeStr(name, TEAM_FONT, self.size))
            self.canv.addLiteral("EMC")


def diagram():
    drawing = Drawing(480, 295)
    boxes = {
        "Points A/B": (4, 214, 99, 46, "CLI + SQLite"),
        "nginx": (116, 214, 82, 46, "REST gateway"),
        "Registry": (224, 255, 98, 34, "Family lookup"),
        "Distribution": (224, 206, 98, 34, "Two replicas"),
        "Report API": (224, 155, 98, 34, "Read projections"),
        "Redis": (356, 255, 120, 34, "Versioned cache"),
        "PostgreSQL": (356, 179, 120, 57, "Shared data + outbox"),
        "Relay": (355, 73, 121, 42, "Confirm publication"),
        "RabbitMQ": (195, 73, 118, 42, "Durable event queue"),
        "Report worker": (19, 73, 131, 42, "Deduplicate and apply"),
    }

    def arrow(points):
        for start, end in zip(points, points[1:]):
            drawing.add(Line(*start, *end, strokeColor=MUTED, strokeWidth=1.2))
        (x1, y1), (x, y) = points[-2:]
        if x == x1:
            sign = 1 if y < y1 else -1
            tip = [x, y, x-3, y+7*sign, x+3, y+7*sign]
        else:
            sign = 1 if x < x1 else -1
            tip = [x, y, x+7*sign, y-3, x+7*sign, y+3]
        drawing.add(Polygon(tip, fillColor=MUTED, strokeColor=None))

    for link in (
        [(103, 237), (116, 237)],
        [(198, 246), (211, 246), (211, 272), (224, 272)],
        [(198, 237), (211, 237), (211, 223), (224, 223)],
        [(198, 226), (207, 226), (207, 172), (224, 172)],
        [(322, 272), (356, 272)],
        [(322, 258), (339, 258), (339, 229), (356, 229)],
        [(322, 223), (356, 223)],
        [(322, 172), (337, 172), (337, 194), (356, 194)],
        [(417, 179), (417, 115)],
        [(355, 94), (313, 94)],
        [(195, 94), (150, 94)],
        [(85, 73), (85, 44), (461, 44), (461, 179)],
    ):
        arrow(link)
    for title, (x, y, width, height, subtitle) in boxes.items():
        drawing.add(Rect(x, y, width, height, rx=5, ry=5, fillColor=PALE, strokeColor=LINE))
        drawing.add(String(x+8, y+height-14, title, fontName="Helvetica-Bold", fontSize=10, fillColor=INK))
        drawing.add(String(x+8, y+7, subtitle, fontSize=7.8, fillColor=MUTED))
    drawing.add(String(104, 29, "Solid paths show the normal prototype deployment.", fontSize=8, fillColor=MUTED))
    drawing.add(String(104, 15, "E2 routes Distribution database traffic through Toxiproxy.", fontSize=8, fillColor=MUTED))
    return drawing


def chart(summary):
    drawing = Drawing(480, 176)
    top = max(summary[code]["p95_ms"] or 0 for code in ("E1", "E2", "E3"))
    ceiling = max(500, ((int(top) + 499) // 500) * 500)
    drawing.add(String(0, 155, "Attempt latency in milliseconds", fontName="Helvetica-Bold",
                       fontSize=11, fillColor=INK))
    drawing.add(String(0, 133, "p50", fontName="Helvetica-Bold", fontSize=9, fillColor=TEAL))
    drawing.add(String(38, 133, "p95", fontName="Helvetica-Bold", fontSize=9, fillColor=INK))
    for index, code in enumerate(("E1", "E2", "E3")):
        x = 95 + index * 124
        drawing.add(String(x+4, 9, code, fontName="Helvetica-Bold", fontSize=10, fillColor=INK))
        for offset, field, color in ((0, "p50_ms", TEAL), (37, "p95_ms", INK)):
            value = summary[code][field] or 0
            height = 92 * value / ceiling
            drawing.add(Rect(x+offset, 31, 31, height, fillColor=color, strokeColor=None))
            drawing.add(String(x+offset-1, 36+height, str(round(value)), fontSize=7.5, fillColor=INK))
    drawing.add(Line(78, 31, 445, 31, strokeColor=LINE))
    return drawing


def styled_table(rows, widths):
    contents = [
        [Paragraph(html.escape(str(cell)), STYLES["head" if index == 0 else "cell"]) for cell in row]
        for index, row in enumerate(rows)
    ]
    result = Table(contents, colWidths=widths, hAlign="LEFT", repeatRows=1)
    result.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), INK),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [PALE, colors.white]),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("LINEBELOW", (0, 0), (-1, -1), 0.35, LINE),
    ]))
    return result


def paragraph(text, style="body"):
    text = text.replace("خطة مشروع توزيع المساعدات", "Aid Distribution Project Plan (Arabic)")
    return Paragraph(html.escape(text), STYLES[style])


def evidence(summary, baseline):
    rows = [["Experiment", "Attempts", "p50 ms", "p95 ms", "Errors", "Timeouts", "Retries"]]
    for key, label in (("E1", "E1 Normal"), ("E2", "E2 Delay"), ("E3", "E3 After stop")):
        values = summary[key]
        rows.append([label, values["attempts"], values["p50_ms"], values["p95_ms"],
                     values["errors"], values["timeouts"], values["retries"]])
    comparison = summary["E1"]["p95_ms"]
    target = "met" if comparison < 500 else "missed"
    first = summary["E3"]["first_success_after_stop_ms"]
    e4 = summary["E4"]
    e5 = summary["E5"]
    details = [
        styled_table(rows, [108, 60, 60, 60, 54, 60, 50]),
        Spacer(1, 10),
        paragraph(
            f"With connection pooling and nginx keep-alive, E1 {target} the 500 ms p95 objective at {comparison} ms. "
            f"The earlier unpooled run measured {baseline['E1']['p95_ms']} ms. "
            f"The pooled run seeded {summary['seeded_families']:,} families to reserve unique IDs "
            "at the higher throughput. Both runs used 50 clients and 120 seconds of baseline load."
        ),
        paragraph(
            f"E3 first observed a successful request {first} ms after initiating the stop. "
            f"E4 replay returned HTTP {e4['retry_status']} in {e4['replay_ms']} ms after the dropped reply. "
            f"E5 synchronized A in {e5['sync_a_ms']} ms and returned a conflict to B in {e5['sync_b_ms']} ms."
        ),
    ]
    if planning := summary.get("planning"):
        details.append(paragraph(
            f"The separate planning-load test paced 10 new requests per second for {planning['duration_s']} s. "
            f"Its p95 was {planning['p95_ms']} ms with {planning['errors']} errors across "
            f"{planning['attempts']} attempts."
        ))
    return details


def render_document(source, output, summary, baseline, *, cover=False):
    data = (ROOT / source).read_text(encoding="utf-8")
    pages = data.strip().split("\n---\n")
    names = next(line[len(TEAM_PREFIX):].split(" | ") for line in pages[0].splitlines() if line.startswith(TEAM_PREFIX))
    document = SimpleDocTemplate(
        str(output), pagesize=A4, leftMargin=48, rightMargin=48,
        topMargin=62, bottomMargin=49, title=pages[0].splitlines()[0].lstrip("# "),
        author="; ".join(names),
    )
    story = []
    for index, page in enumerate(pages):
        lines = page.strip().splitlines()
        for line_index, line in enumerate(lines):
            if not line or line.startswith("|"):
                continue
            if line_index == 0 and cover and index == 0:
                story.append(Spacer(1, 130))
            if line.startswith("# "):
                story.append(paragraph(line[2:], "title"))
            elif line.startswith("## "):
                story.append(paragraph(line[3:], "section"))
            elif line.startswith(TEAM_PREFIX):
                story.append(TeamNames(names, 360, 11))
            elif line == "[[ARCHITECTURE]]":
                story.append(diagram())
            elif line == "[[RESULTS]]":
                story.extend(evidence(summary, baseline))
            elif line == "[[CHART]]":
                story.append(chart(summary))
            else:
                story.append(paragraph(("• " + line[2:]) if line.startswith("- ") else line))
        table = [line for line in lines if line.startswith("|") and not line.startswith("|---")]
        if table:
            rows = [line.strip("|").split("|") for line in table]
            story.insert(len(story) - 2, styled_table(rows, [122, 205, 155]))
            story.insert(len(story) - 2, Spacer(1, 10))
        if index < len(pages) - 1:
            story.append(PageBreak())

    def footer(pdf, doc):
        pdf.setStrokeColor(LINE)
        pdf.line(54, 43, A4[0] - 54, 43)
        pdf.setFont("Helvetica", 8)
        pdf.setFillColor(MUTED)
        pdf.drawString(54, 29, "aid-distribution")
        page_number = doc.page - 1 if cover else doc.page
        if page_number:
            pdf.drawRightString(A4[0] - 54, 29, str(page_number))

    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return names


def presentation(summary, names):
    out = canvas.Canvas(str(OUT / "Presentation.pdf"), pagesize=(960, 540))
    out.setTitle("aid-distribution")
    out.setAuthor("; ".join(names))
    def heading(section, title):
        out.setFillColor(colors.white)
        out.rect(0, 0, 960, 540, fill=1, stroke=0)
        out.setFont("Helvetica-Bold", 14)
        out.setFillColor(TEAL)
        out.drawString(55, 480, section)
        out.setFont("Helvetica-Bold", 38)
        out.setFillColor(INK)
        out.drawString(55, 424, title)
        out.setFont("Helvetica", 11)
        out.setFillColor(MUTED)
        out.drawString(55, 25, "aid-distribution")
    def lines(items, team_names=()):
        style = ParagraphStyle("slide", fontName="Helvetica", fontSize=22,
                               leading=30, textColor=INK)
        y = 360
        for item in items:
            block = Paragraph(html.escape(item), style)
            _width, height = block.wrap(830, 800)
            block.drawOn(out, 58, y-height)
            y -= height + 21
        if team_names:
            TeamNames(team_names, 540, 20).drawOn(out, 58, y - 30)
            y -= 30
        if y < 43:
            raise ValueError("Slide body overflow")
        out.showPage()

    heading("MEMBER 1", "Can an aid point keep working offline?")
    lines(["Two points, one round and a synthetic family registry.",
           "Point workers need a durable local record when the link is down.",
           "The center needs one accepted handout per family and distribution round."], names)
    heading("MEMBER 1", "The system and its state")
    from reportlab.graphics import renderPDF
    graphic = diagram()
    out.saveState()
    out.translate(157, 28)
    out.scale(1.28, 1.28)
    renderPDF.draw(graphic, out, 0, 0)
    out.restoreState()
    out.showPage()
    heading("MEMBER 2", "Acceptance and replay")
    lines(["A PostgreSQL uniqueness constraint chooses the single accepted handout.",
           "The same UUID and payload returns the existing receipt, including across replicas.",
           "A committed handout and its outbox event are saved in the same transaction."])
    heading("MEMBER 2", "Reporting can catch up later")
    lines(["The relay marks an event published after RabbitMQ confirms it.",
           "The worker applies a unique event ID and acknowledges delivery after commit.",
           "An offline conflict appears in the report without deducting stock a second time."])
    heading("MEMBER 3", "Live demo / break the link")
    lines(["Refresh A and B, then disconnect the point clients.",
           "Record the same synthetic family at both points and show the local pending records.",
           "Reconnect. Sync A and B. Show one central row and a local conflict at B."])
    heading("MEMBER 3", "Measured normal load and faults")
    lines([
        f"E1 normal load   p50 {summary['E1']['p50_ms']} ms / p95 {summary['E1']['p95_ms']} ms",
        f"E2 injected delay   {summary['E2']['errors']} errors / {summary['E2']['attempts']} attempts",
        f"E3 replica stopped   p95 {summary['E3']['p95_ms']} ms in the fault interval",
        "E4 and E5 each left one accepted PostgreSQL row. Measurements used native Windows processes.",
    ])
    heading("ALL MEMBERS", "What the prototype leaves to operators")
    lines(["A local pending record can still conflict across disconnected sites.",
           "One PostgreSQL instance remains the central availability boundary.",
           "Production would require authentication, encrypted transport and tested device recovery."])
    out.save()


def main():
    OUT.mkdir(exist_ok=True)
    register_team_font()
    summary = json.loads((ROOT / "experiments/results/summary.json").read_text(encoding="utf-8"))
    baseline = json.loads((ROOT / "experiments/results/baseline-before-pool.json").read_text(encoding="utf-8"))
    planning_path = ROOT / "experiments/results/planning.json"
    if planning_path.is_file():
        summary["planning"] = json.loads(planning_path.read_text(encoding="utf-8"))
    render_document("docs/report.md", OUT / "Technical_Report.pdf", summary, baseline, cover=True)
    names = render_document("docs/proposal.md", OUT / "Project_Proposal.pdf", summary, baseline)
    presentation(summary, names)


if __name__ == "__main__":
    main()
