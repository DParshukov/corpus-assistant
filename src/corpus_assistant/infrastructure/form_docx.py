from io import BytesIO

from docx import Document
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


def render_form(title: str, fields: list[tuple[str, str]]) -> bytes:
    document = Document()
    section = document.sections[0]
    section.top_margin = section.bottom_margin = Inches(1)
    section.left_margin = section.right_margin = Inches(1)
    normal = document.styles["Normal"]
    heading = document.styles["Title"]
    for style, size in ((normal, 12), (heading, 18)):
        style.font.name = "Times New Roman"
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor.from_string("000000")
        fonts = style.element.xpath("./w:rPr/w:rFonts")[0]
        for key in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
            fonts.attrib.pop(qn("w:" + key), None)
    for border in heading.element.xpath("./w:pPr/w:pBdr/w:bottom"):
        border.set(qn("w:val"), "nil")
    normal.paragraph_format.line_spacing = 1.1
    normal.paragraph_format.space_after = Pt(6)
    document.core_properties.title = title
    document.core_properties.author = "Корпус"
    document.add_paragraph(title, style="Title")
    for label, value in fields:
        paragraph = document.add_paragraph()
        paragraph.add_run(label + "\n").bold = True
        paragraph.add_run(value)
    output = BytesIO()
    document.save(output)
    return output.getvalue()
