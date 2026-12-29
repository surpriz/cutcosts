"""The executive report on one A4 page, drawn with ReportLab (V1-03).

Text is drawn on the canvas as it is: nothing is parsed as markup, no image and
no address is opened. Resource names come from customers and stay plain text.
"""

import unicodedata
from datetime import date
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from app.domain.enums import Severity
from app.domain.report import ReportData
from app.reports.texts import ActionText, ReportText, describe, full_date

FONTS = Path(__file__).resolve().parents[1] / "assets" / "fonts"
REGULAR, SEMI, BOLD = "InstrumentSans-Regular", "InstrumentSans-SemiBold", "InstrumentSans-Bold"

INK, MUTED = HexColor("#09090B"), HexColor("#52525B")
LINE, PANEL = HexColor("#D4D4D8"), HexColor("#F4F4F5")
GREEN, PALE_GREEN = HexColor("#047857"), HexColor("#A7D7C5")
RED, DEMO = HexColor("#B91C1C"), HexColor("#FDE68A")
SEVERITY_COLORS = {
    Severity.CRITICAL: RED,
    Severity.HIGH: HexColor("#C2410C"),
    Severity.MEDIUM: HexColor("#A16207"),
    Severity.LOW: HexColor("#71717A"),
}

WIDTH, HEIGHT = A4
MARGIN = 40.0
RIGHT = WIDTH - MARGIN
INNER = WIDTH - 2 * MARGIN
SAVINGS_X = MARGIN + 222
BOTTOM = 32.0
ELLIPSIS = "…"


class ReportLayoutError(RuntimeError):
    """The report does not fit on its page."""


@lru_cache(maxsize=1)
def _register_fonts() -> None:
    for name in (REGULAR, SEMI, BOLD):
        pdfmetrics.registerFont(TTFont(name, str(FONTS / f"{name}.ttf")))


def _clean(text: str) -> str:
    """One line of visible characters: customers choose the names of resources."""
    return "".join(" " if unicodedata.category(c)[0] == "C" else c for c in text)


def _width(text: str, font: str, size: float) -> float:
    return float(pdfmetrics.stringWidth(text, font, size))


def _cut(text: str, font: str, size: float, width: float) -> str:
    """The text, shortened at its end when it is too wide."""
    if _width(text, font, size) <= width:
        return text
    while text and _width(text + ELLIPSIS, font, size) > width:
        text = text[:-1]
    return text.rstrip() + ELLIPSIS


def _wrap(text: str, font: str, size: float, width: float, max_lines: int) -> list[str]:
    """Lines cut at plain spaces: a non-breaking space keeps a number and its unit."""
    lines = [""]
    for word in text.split(" "):
        longer = f"{lines[-1]} {word}".strip(" ")
        if not lines[-1] or _width(longer, font, size) <= width:
            lines[-1] = longer
        else:
            lines.append(word)
    if len(lines) > max_lines:
        lines = [*lines[: max_lines - 1], " ".join(lines[max_lines - 1 :])]
    return [_cut(line, font, size, width) for line in lines]


class _Page:
    def __init__(self, canvas: Canvas) -> None:
        self.canvas = canvas

    def text(
        self,
        x: float,
        y: float,
        text: str,
        font: str = REGULAR,
        size: float = 9.5,
        color: HexColor = INK,
        align: str = "left",
    ) -> None:
        self.canvas.setFont(font, size)
        self.canvas.setFillColor(color)
        draw = {
            "left": self.canvas.drawString,
            "right": self.canvas.drawRightString,
            "center": self.canvas.drawCentredString,
        }[align]
        draw(x, y, text)

    def paragraph(
        self,
        y: float,
        text: str,
        *,
        x: float = MARGIN,
        width: float = INNER,
        size: float = 9.5,
        color: HexColor = INK,
        leading: float = 1.35,
        max_lines: int = 2,
    ) -> float:
        for line in _wrap(text, REGULAR, size, width, max_lines):
            self.text(x, y, line, REGULAR, size, color)
            y -= size * leading
        return y

    def box(self, x: float, y: float, width: float, height: float, color: HexColor) -> None:
        self.canvas.setFillColor(color)
        self.canvas.rect(x, y, width, height, stroke=0, fill=1)

    def rule(self, y: float, color: HexColor = LINE, thickness: float = 0.7) -> None:
        self.canvas.setStrokeColor(color)
        self.canvas.setLineWidth(thickness)
        self.canvas.line(MARGIN, y, RIGHT, y)


def _header(page: _Page, text: ReportText, data: ReportData, issued: date) -> float:
    if text.demo:
        page.box(0, HEIGHT - 24, WIDTH, 24, DEMO)
        page.text(WIDTH / 2, HEIGHT - 15.5, text.demo, SEMI, align="center")
    y = HEIGHT - 54
    page.text(MARGIN, y, "CutCosts", BOLD, 13)
    prefix = "Établi le " if text.locale == "fr" else "Issued on "
    line = y
    if data.organization:
        name = _cut(_clean(data.organization), SEMI, 9.5, 260)
        page.text(RIGHT, line, name, SEMI, align="right")
        line -= 13
    page.text(
        RIGHT, line, prefix + full_date(issued, text.locale), size=9, color=MUTED, align="right"
    )
    y -= 37
    page.text(MARGIN, y, text.title, BOLD, 25)
    return page.paragraph(y - 23, text.headline, width=INNER - 40, size=12.5, leading=1.38)


def _score(page: _Page, text: ReportText, data: ReportData, top: float) -> float:
    page.text(MARGIN, top, text.score_title, SEMI, 11)
    page.text(MARGIN, top - 49, str(data.score), BOLD, 54)
    x = MARGIN + _width(str(data.score), BOLD, 54) + 6
    page.text(x, top - 49, text.out_of, size=10.5, color=MUTED)
    moved = GREEN if (data.delta or 0) > 0 else RED if (data.delta or 0) < 0 else MUTED
    page.text(MARGIN, top - 70, text.change, SEMI, 10, moved)
    page.text(MARGIN, top - 84, text.reason, size=9, color=MUTED)

    base = top - 158
    width, gap = 25.0, 9.0
    for index, (label, score) in enumerate(text.months):
        left = MARGIN + index * (width + gap)
        last = index == len(text.months) - 1
        font, color = (SEMI, INK) if last else (REGULAR, MUTED)
        center = left + width / 2
        if score is None:
            page.text(center, base + 4, "–", REGULAR, 8.5, MUTED, "center")
        else:
            height = max(score * 0.6, 1.0)
            page.box(left, base, width, height, INK if last else LINE)
            page.text(center, base + height + 4, str(score), font, 8.5, color, "center")
        page.text(center, base - 11, label, font, 8.5, color, "center")
    return base


def _savings(page: _Page, text: ReportText, data: ReportData, top: float) -> None:
    width = RIGHT - SAVINGS_X
    page.text(SAVINGS_X, top, text.savings_title, SEMI, 11)
    page.text(SAVINGS_X, top - 18, text.identified, size=10, color=MUTED)
    y = top - 58
    identified = data.identified
    if identified is None or identified.amount <= 0 or data.saved_total is None:
        page.box(SAVINGS_X, y, width, 26, PANEL)
    else:
        saved = width * float(data.saved_total.amount / identified.amount)
        page.box(SAVINGS_X, y, width, 26, PALE_GREEN)
        page.box(SAVINGS_X, y, saved, 26, GREEN)
    columns = (
        (SAVINGS_X, GREEN, GREEN, text.saved, text.saved_label, text.saved_detail),
        (
            SAVINGS_X + width / 2 + 6,
            PALE_GREEN,
            INK,
            text.possible,
            text.possible_label,
            text.possible_detail,
        ),
    )
    room = width / 2 - 6
    for x, mark, color, amount, label, detail in columns:
        page.box(x, y - 17, 9, 9, mark)
        size = 25.0
        while size > 10 and _width(amount, BOLD, size) > room:
            size -= 1
        page.text(x, y - 43, amount, BOLD, size, color)
        page.text(x, y - 58, label, SEMI)
        page.text(x, y - 72, _cut(detail, REGULAR, 9, room), size=9, color=MUTED)


def _flaws(page: _Page, text: ReportText, y: float) -> float:
    page.rule(y)
    y -= 19
    page.text(MARGIN, y, text.flaws_title, SEMI, 11)
    page.text(RIGHT, y, text.flaws_note, size=9, color=MUTED, align="right")
    y -= 34
    for index, flaw in enumerate(text.flaws):
        x = MARGIN + index * INNER / len(text.flaws)
        count = str(flaw.count)
        size = 28.0 if len(count) < 3 else 18.0
        page.text(x, y, count, BOLD, size, SEVERITY_COLORS[flaw.severity])
        x += _width(count, BOLD, size) + 8
        page.text(x, y + 11, flaw.label, SEMI, 10)
        room = MARGIN + (index + 1) * INNER / len(text.flaws) - x - 4
        page.text(x, y - 1, _cut(flaw.deadline, REGULAR, 8.8, room), size=8.8, color=MUTED)
    return y


def _action(page: _Page, y: float, number: int, action: ActionText) -> float:
    page.rule(y)
    first = y - 20
    x = MARGIN + 24
    page.text(MARGIN, first, str(number), BOLD, 15)
    page.text(x, first, action.title, SEMI, 11)
    page.text(RIGHT, first, action.gain, BOLD, 11.5, GREEN if action.saves_money else RED, "right")
    page.text(RIGHT, first - 14, action.gain_detail, size=9, color=MUTED, align="right")
    y = page.paragraph(first - 14, action.why, x=x, width=360)
    technical = _clean(action.technical)
    return page.paragraph(y - 1, technical, x=x, width=RIGHT - x, size=8, color=MUTED) - 2


def render_pdf(data: ReportData, locale: str, issued: date) -> bytes:
    """The report as a PDF of exactly one page."""
    _register_fonts()
    text = describe(data, locale)
    buffer = BytesIO()
    canvas = Canvas(buffer, pagesize=A4, lang=locale)
    canvas.setTitle(f"{text.title} - {text.demo}" if text.demo else text.title)
    canvas.setAuthor("CutCosts")
    canvas.setCreator("CutCosts")
    page = _Page(canvas)

    y = _header(page, text, data, issued) - 5
    page.rule(y, INK, 1.2)
    top = y - 20
    base = _score(page, text, data, top)
    _savings(page, text, data, top)
    y = _flaws(page, text, base - 28)
    y -= 21
    page.rule(y, INK, 1.2)
    y -= 21
    page.text(MARGIN, y, text.actions_title, BOLD, 14)
    y -= 12
    for number, action in enumerate(text.actions, start=1):
        y = _action(page, y, number, action)
    if text.total:
        page.box(MARGIN, y - 24, INNER, 24, PANEL)
        page.text(MARGIN + 10, y - 15.5, text.total, SEMI, 10)
        y -= 24
    y -= 17
    for note in text.notes:
        y = page.paragraph(y, note, size=7.8, color=MUTED, leading=1.28, max_lines=3) - 2
    if y < BOTTOM - 10:
        raise ReportLayoutError(f"{data.month.period}: {BOTTOM - 10 - y:.0f} points too long")
    page.text(RIGHT, 20, "cutcosts.tech", size=8, color=MUTED, align="right")
    canvas.showPage()
    canvas.save()
    return buffer.getvalue()


def file_name(period: str, locale: str, is_demo: bool) -> str:
    word = "rapport" if locale == "fr" else "report"
    demo = ("-demonstration" if locale == "fr" else "-demo") if is_demo else ""
    return f"cutcosts-{word}-{period}{demo}.pdf"
