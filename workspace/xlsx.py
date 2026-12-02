"""Write the single-sheet recording platform workbook with Python's standard library."""

from io import BytesIO
import re
from xml.sax.saxutils import escape
from zipfile import ZIP_DEFLATED, ZipFile

HEADERS = (
    "样本编号", "采集类型", "录制人", "性别", "录制文本", "语气要求", "表演提示", "人员编号",
)
MAX_ROWS = 1_048_575
XML_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
XML = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PACKAGE_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
CONTENT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"


def text_problem(value):
    if XML_TEXT.search(value):
        return "含 Excel 无法保存的字符"
    if len(value.encode("utf-16-le")) // 2 > 32_767:
        return "内容超过单元格字符上限"
    return ""


def cell_xml(column, row, value, style):
    if problem := text_problem(value):
        raise ValueError(f"{column}{row} {problem}")
    text = escape(value).replace("\r", "&#13;")
    return f'<c r="{column}{row}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


def worksheet_xml(rows):
    last = len(rows) + 1
    widths = (18, 20, 17, 10, 60, 14, 70, 18)
    columns = "".join(f'<col min="{n}" max="{n}" width="{w}" customWidth="1"/>'
                      for n, w in enumerate(widths, start=1))
    content = [
        f'<worksheet xmlns="{SHEET_NS}"><dimension ref="A1:H{last}"/>',
        '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" '
        'activePane="bottomLeft" state="frozen"/><selection pane="bottomLeft" activeCell="A2" '
        'sqref="A2"/></sheetView></sheetViews><sheetFormatPr defaultRowHeight="20"/>',
        f"<cols>{columns}</cols><sheetData>",
    ]
    for index, row in enumerate((HEADERS, *rows), start=1):
        style = 1 if index == 1 else 2 + index % 2
        cells = "".join(cell_xml(chr(65 + col), index, value, style) for col, value in enumerate(row))
        height = ' ht="26" customHeight="1"' if index == 1 else ""
        content.append(f'<row r="{index}"{height}>{cells}</row>')
    content.extend(("</sheetData>", f'<autoFilter ref="A1:H{last}"/>'))
    if rows:
        content.append(f'<dataValidations count="1"><dataValidation type="list" showErrorMessage="1" '
                       f'sqref="D2:D{last}"><formula1>"男,女"</formula1></dataValidation></dataValidations>')
    content.append("</worksheet>")
    return "".join(content)


STYLES = f"""<styleSheet xmlns="{SHEET_NS}">
<fonts count="2"><font><sz val="11"/><color rgb="FF203829"/><name val="Calibri"/></font>
<font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Calibri"/></font></fonts>
<fills count="4"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FF184F38"/><bgColor indexed="64"/></patternFill></fill>
<fill><patternFill patternType="solid"><fgColor rgb="FFEBF4EC"/><bgColor indexed="64"/></patternFill></fill></fills>
<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
<cellXfs count="4">
<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>
<xf numFmtId="49" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment vertical="center"/></xf>
<xf numFmtId="49" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>
<xf numFmtId="49" fontId="0" fillId="3" borderId="0" xfId="0" applyNumberFormat="1" applyFill="1" applyAlignment="1"><alignment vertical="center" wrapText="1"/></xf>
</cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
</styleSheet>"""


def recording_xlsx(rows):
    if len(rows) > MAX_ROWS or any(len(row) != len(HEADERS) for row in rows):
        raise ValueError("录制清单超出工作表范围")
    mime = "application/vnd.openxmlformats-officedocument.spreadsheetml."
    parts = {
        "[Content_Types].xml": f"""<Types xmlns="{CONTENT_NS}">
<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="{mime}sheet.main+xml"/>
<Override PartName="/xl/worksheets/sheet1.xml" ContentType="{mime}worksheet+xml"/>
<Override PartName="/xl/styles.xml" ContentType="{mime}styles+xml"/></Types>""",
        "_rels/.rels": f'<Relationships xmlns="{PACKAGE_REL_NS}"><Relationship Id="rId1" '
                       f'Type="{REL_NS}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'<workbook xmlns="{SHEET_NS}" xmlns:r="{REL_NS}"><bookViews><workbookView/>'
                           '</bookViews><sheets><sheet name="录制清单" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'<Relationships xmlns="{PACKAGE_REL_NS}">'
                                      f'<Relationship Id="rId1" Type="{REL_NS}/worksheet" Target="worksheets/sheet1.xml"/>'
                                      f'<Relationship Id="rId2" Type="{REL_NS}/styles" Target="styles.xml"/></Relationships>',
        "xl/styles.xml": STYLES,
        "xl/worksheets/sheet1.xml": worksheet_xml(rows),
    }
    data = BytesIO()
    with ZipFile(data, "w", ZIP_DEFLATED) as workbook:
        for path, content in parts.items():
            workbook.writestr(path, (XML + content).encode("utf-8"))
    return data.getvalue()
