#!/usr/bin/env python3
"""Create original offline XLSX, PPTX and PDF fixtures for ONLYOFFICE smoke."""
from __future__ import annotations

from pathlib import Path
import sys


def build(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)

    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Localzet review"
    sheet["A1"] = "Localzet OS — Offline spreadsheet review"
    sheet["A1"].font = Font(bold=True, color="205EA8", size=16)
    sheet["A2"] = "Проверка кириллицы: Привет, мир."
    sheet["A3"] = "LOCALZET XLSX RENDER"
    sheet["A3"].font = Font(bold=True, color="205EA8", size=14)
    sheet["B1"] = "Value"
    sheet["B2"] = 42
    sheet["B2"].fill = PatternFill("solid", fgColor="E8DDFB")
    sheet.column_dimensions["A"].width = 52
    sheet.column_dimensions["B"].width = 18
    workbook.save(directory / "Localzet-offline-review.xlsx")

    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Inches, Pt

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    title = slide.shapes.add_textbox(Inches(0.8), Inches(0.8), Inches(8.5), Inches(1.0))
    paragraph = title.text_frame.paragraphs[0]
    paragraph.text = "Localzet OS — Offline presentation review"
    paragraph.font.size = Pt(28)
    paragraph.font.bold = True
    paragraph.font.color.rgb = RGBColor(32, 94, 168)
    body = slide.shapes.add_textbox(Inches(0.8), Inches(2.2), Inches(8.5), Inches(1.4))
    body.text_frame.text = "LOCALZET PPTX RENDER\nПроверка кириллицы: Привет, мир."
    presentation.save(directory / "Localzet-offline-review.pptx")

    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas

    font_path = Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")
    if not font_path.is_file():
        raise SystemExit("DejaVu Sans is required for the Cyrillic PDF fixture")
    pdfmetrics.registerFont(TTFont("LocalzetDejaVu", str(font_path)))
    target = directory / "Localzet-offline-review.pdf"
    page = canvas.Canvas(str(target), pagesize=A4)
    page.setFont("LocalzetDejaVu", 20)
    page.setFillColorRGB(32 / 255, 94 / 255, 168 / 255)
    page.drawString(54, 780, "Localzet OS — Offline PDF review")
    page.setFont("LocalzetDejaVu", 13)
    page.setFillColorRGB(0.16, 0.13, 0.22)
    page.drawString(54, 735, "LOCALZET PDF RENDER")
    page.drawString(54, 705, "Проверка кириллицы: Привет, мир.")
    page.save()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: office-formats-fixture.py OUTPUT_DIRECTORY")
    build(Path(sys.argv[1]))
