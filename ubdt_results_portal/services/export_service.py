"""Excel (openpyxl) and PDF (reportlab) exporters for Subject-Wise Class Results."""
import io
from datetime import datetime
from pathlib import Path
from typing import Dict, List

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Image as RLImage, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from config import BASE_DIR, BRANCH_MAP

STATIC_IMAGES = BASE_DIR / "static" / "images"


def _fmt_num(val) -> str:
    f = float(val or 0)
    return str(int(f)) if f.is_integer() else f"{f:.2f}"


def generate_subject_excel(
    subject_code: str,
    subject_name: str,
    rows: List[Dict],
    stats: Dict,
    filters: Dict,
) -> io.BytesIO:
    """Build a styled Excel workbook for subject-wise class results."""
    wb = Workbook()
    ws = wb.active
    ws.title = f"{subject_code[:28]} Results"

    navy_fill = PatternFill(start_color="0F2942", end_color="0F2942", fill_type="solid")
    sub_fill = PatternFill(start_color="E8EEF5", end_color="E8EEF5", fill_type="solid")
    gold_fill = PatternFill(start_color="FDF6E7", end_color="FDF6E7", fill_type="solid")
    verified_fill = PatternFill(start_color="E6F4EA", end_color="E6F4EA", fill_type="solid")
    submitted_fill = PatternFill(start_color="FFF4E5", end_color="FFF4E5", fill_type="solid")
    thin = Side(border_style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    # Title Banner
    ws.merge_cells("A1:H1")
    ws["A1"] = "VISVESVARAYA TECHNOLOGICAL UNIVERSITY, BELAGAVI"
    ws["A1"].font = Font(name="Calibri", size=14, bold=True, color="FFFFFF")
    ws["A1"].fill = navy_fill
    ws["A1"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 28

    ws.merge_cells("A2:H2")
    ws["A2"] = "U.B.D.T. COLLEGE OF ENGINEERING, DAVANGERE — Subject-Wise Class Results"
    ws["A2"].font = Font(name="Calibri", size=11, bold=True, color="0F2942")
    ws["A2"].fill = sub_fill
    ws["A2"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[2].height = 22

    branch_label = BRANCH_MAP.get(filters.get("branch", ""), filters.get("branch") or "All Branches")
    sem_label = f"Semester {filters['semester']}" if filters.get("semester") else "All Semesters"
    ws.merge_cells("A3:H3")
    ws["A3"] = (
        f"Subject: {subject_code}"
        + (f" — {subject_name}" if subject_name else "")
        + f"   |   {sem_label}   |   {branch_label}   |   Generated: {datetime.now().strftime('%d-%m-%Y %I:%M %p')}"
    )
    ws["A3"].font = Font(name="Calibri", size=10, italic=True, color="334155")
    ws["A3"].alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[3].height = 20

    # Summary Row
    ws.merge_cells("A5:B5")
    ws["A5"] = f"Verified Students: {stats['count']}"
    ws.merge_cells("C5:D5")
    ws["C5"] = f"Class Percentage: {stats.get('class_percentage', stats['average_percentage']):.2f}%"
    ws.merge_cells("E5:F5")
    ws["E5"] = f"Sum Total: {_fmt_num(stats.get('sum_total_marks', 0))} / {_fmt_num(stats.get('sum_max_marks', 0))}"
    ws.merge_cells("G5:H5")
    ws["G5"] = f"Pass / Fail: {stats.get('passed_count', 0)} / {stats.get('failed_count', 0)}"
    for col in range(1, 9):
        cell = ws.cell(row=5, column=col)
        cell.fill = gold_fill
        cell.border = border
        cell.font = Font(name="Calibri", size=10, bold=True, color="0F2942")
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[5].height = 22

    headers = [
        "Sl. No.",
        "Student Name",
        "USN",
        "Subject Code",
        "Subject Name",
        "Internal Marks",
        "External Marks",
        "Total Marks",
    ]
    header_row = 7
    for c_idx, title in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=c_idx, value=title)
        cell.font = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        cell.fill = navy_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = border
    ws.row_dimensions[header_row].height = 24

    for idx, r in enumerate(rows, start=1):
        row_idx = header_row + idx
        vals = [
            idx,
            r["student_name"],
            r["usn"],
            r["subject_code"],
            r["subject_name"],
            float(r["internal_marks"]),
            float(r["external_marks"]),
            float(r["total_marks"]),
        ]
        for c_idx, val in enumerate(vals, start=1):
            cell = ws.cell(row=row_idx, column=c_idx, value=val)
            cell.border = border
            cell.font = Font(name="Calibri", size=10)
            if c_idx in (1, 3, 4):
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif c_idx in (2, 5):
                cell.alignment = Alignment(horizontal="left", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="right", vertical="center")
                cell.number_format = "0.##"
            if not r.get("is_pass", True):
                cell.fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
                cell.font = Font(name="Calibri", size=10, color="991B1B")

    widths = [9, 26, 15, 14, 34, 15, 15, 14]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w

    ws.freeze_panes = f"A{header_row + 1}"
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def generate_subject_pdf(
    subject_code: str,
    subject_name: str,
    rows: List[Dict],
    stats: Dict,
    filters: Dict,
) -> io.BytesIO:
    """Build a polished institutional PDF report for subject-wise class results."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=landscape(A4),
        leftMargin=1.4 * cm,
        rightMargin=1.4 * cm,
        topMargin=1.2 * cm,
        bottomMargin=1.2 * cm,
        title=f"{subject_code} Class Results",
    )
    styles = getSampleStyleSheet()
    navy = colors.HexColor("#0F2942")
    gold = colors.HexColor("#C89B3C")
    light_bg = colors.HexColor("#F1F5F9")
    border_col = colors.HexColor("#CBD5E1")

    title_style = ParagraphStyle(
        "UBDTTitle",
        parent=styles["Heading1"],
        fontSize=15,
        textColor=navy,
        alignment=1,
        spaceAfter=2,
        fontName="Helvetica-Bold",
    )
    subtitle_style = ParagraphStyle(
        "UBDTSubtitle",
        parent=styles["Normal"],
        fontSize=10,
        textColor=colors.HexColor("#334155"),
        alignment=1,
        spaceAfter=2,
    )
    meta_style = ParagraphStyle(
        "UBDTMeta",
        parent=styles["Normal"],
        fontSize=9,
        textColor=colors.HexColor("#475569"),
        alignment=1,
    )

    elements = []

    # Header with VTU & UBDT logos
    vtu_path = STATIC_IMAGES / "vtu_logo.jpg"
    ubdt_path = STATIC_IMAGES / "ubdt_logo.jpg"
    left_logo = RLImage(str(vtu_path), width=1.8 * cm, height=1.8 * cm) if vtu_path.exists() else ""
    right_logo = RLImage(str(ubdt_path), width=1.8 * cm, height=1.8 * cm) if ubdt_path.exists() else ""

    header_text = [
        Paragraph("VISVESVARAYA TECHNOLOGICAL UNIVERSITY, BELAGAVI", title_style),
        Paragraph("<b>U.B.D.T. COLLEGE OF ENGINEERING, DAVANGERE</b>", subtitle_style),
        Paragraph("Subject-Wise Class Academic Results Report", meta_style),
    ]
    header_table = Table(
        [[left_logo, header_text, right_logo]],
        colWidths=[2.3 * cm, 22.0 * cm, 2.3 * cm],
    )
    header_table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("ALIGN", (0, 0), (0, 0), "LEFT"),
                ("ALIGN", (2, 0), (2, 0), "RIGHT"),
                ("LINEBELOW", (0, 0), (-1, -1), 1.8, gold),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    elements.append(header_table)
    elements.append(Spacer(1, 0.35 * cm))

    branch_label = BRANCH_MAP.get(filters.get("branch", ""), filters.get("branch") or "All Branches")
    sem_label = f"Semester {filters['semester']}" if filters.get("semester") else "All Semesters"
    info_data = [
        [
            Paragraph(f"<b>Subject Code:</b> {subject_code}", styles["Normal"]),
            Paragraph(f"<b>Subject Name:</b> {subject_name or 'N/A'}", styles["Normal"]),
            Paragraph(f"<b>Filter:</b> {sem_label} | {branch_label}", styles["Normal"]),
            Paragraph(f"<b>Generated:</b> {datetime.now().strftime('%d-%m-%Y %I:%M %p')}", styles["Normal"]),
        ]
    ]
    info_tbl = Table(info_data, colWidths=[5.0 * cm, 8.8 * cm, 6.8 * cm, 6.0 * cm])
    info_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), light_bg),
                ("BOX", (0, 0), (-1, -1), 0.6, border_col),
                ("INNERGRID", (0, 0), (-1, -1), 0.4, border_col),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    elements.append(info_tbl)
    elements.append(Spacer(1, 0.25 * cm))

    # Summary strip
    summary_data = [
        [
            f"Verified Students: {stats['count']}",
            f"Class Percentage: {stats.get('class_percentage', stats['average_percentage']):.2f}%",
            f"Sum: {_fmt_num(stats.get('sum_total_marks', 0))} / {_fmt_num(stats.get('sum_max_marks', 0))}",
            f"Highest: {_fmt_num(stats['highest_marks'])}",
            f"Lowest: {_fmt_num(stats['lowest_marks'])}",
        ]
    ]
    summary_tbl = Table(summary_data, colWidths=[4.8 * cm, 6.2 * cm, 5.8 * cm, 4.9 * cm, 4.9 * cm])
    summary_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FDF6E7")),
                ("BOX", (0, 0), (-1, -1), 0.7, gold),
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("TEXTCOLOR", (0, 0), (-1, -1), navy),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    elements.append(summary_tbl)
    elements.append(Spacer(1, 0.35 * cm))

    # Results Table (exact 8 columns, verified only, ascending USN order)
    table_data = [[
        "Sl. No.",
        "Student Name",
        "USN",
        "Subject Code",
        "Subject Name",
        "Internal Marks",
        "External Marks",
        "Total Marks",
    ]]
    for idx, r in enumerate(rows, start=1):
        table_data.append(
            [
                str(idx),
                r["student_name"],
                r["usn"],
                r["subject_code"],
                r["subject_name"],
                _fmt_num(r["internal_marks"]),
                _fmt_num(r["external_marks"]),
                _fmt_num(r["total_marks"]),
            ]
        )

    col_widths = [1.4 * cm, 4.6 * cm, 3.0 * cm, 2.7 * cm, 7.5 * cm, 2.5 * cm, 2.5 * cm, 2.4 * cm]
    results_tbl = Table(table_data, colWidths=col_widths, repeatRows=1)
    style_cmds = [
        ("BACKGROUND", (0, 0), (-1, 0), navy),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, 0), 9),
        ("ALIGN", (0, 0), (-1, 0), "CENTER"),
        ("FONTSIZE", (0, 1), (-1, -1), 8.5),
        ("GRID", (0, 0), (-1, -1), 0.5, border_col),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("ALIGN", (0, 1), (0, -1), "CENTER"),
        ("ALIGN", (1, 1), (1, -1), "LEFT"),
        ("ALIGN", (2, 1), (3, -1), "CENTER"),
        ("ALIGN", (4, 1), (4, -1), "LEFT"),
        ("ALIGN", (5, 1), (7, -1), "CENTER"),
    ]
    for i in range(1, len(table_data)):
        if not rows[i - 1].get("is_pass", True):
            style_cmds.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#FEE2E2")))
            style_cmds.append(("TEXTCOLOR", (0, i), (-1, i), colors.HexColor("#991B1B")))
        elif i % 2 == 0:
            style_cmds.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#F8FAFC")))

    results_tbl.setStyle(TableStyle(style_cmds))
    elements.append(results_tbl)

    doc.build(elements)
    buf.seek(0)
    return buf
