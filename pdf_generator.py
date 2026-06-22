import os
import calendar
from datetime import datetime
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch, cm
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, HRFlowable
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT


def generate_payslip_pdf(payroll, output_dir):
    """Generate a professional payslip PDF for the given payroll record."""
    emp = payroll.employee
    dept = emp.department
    month_name = calendar.month_name[payroll.month]

    filename = f"payslip_{emp.employee_code}_{payroll.year}_{payroll.month:02d}.pdf"
    filepath = os.path.join(output_dir, filename)

    doc = SimpleDocTemplate(
        filepath,
        pagesize=A4,
        leftMargin=1.5 * cm,
        rightMargin=1.5 * cm,
        topMargin=1.5 * cm,
        bottomMargin=1.5 * cm
    )

    # ── Colors ──────────────────────────────────────────────────────────────
    PRIMARY = colors.HexColor('#1e3a5f')
    ACCENT = colors.HexColor('#2563eb')
    LIGHT_BG = colors.HexColor('#f0f4ff')
    GREEN = colors.HexColor('#16a34a')
    RED = colors.HexColor('#dc2626')
    GRAY = colors.HexColor('#6b7280')
    BORDER = colors.HexColor('#cbd5e1')

    # ── Styles ───────────────────────────────────────────────────────────────
    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        'Title', parent=styles['Normal'],
        fontSize=22, fontName='Helvetica-Bold',
        textColor=colors.white, alignment=TA_CENTER, spaceAfter=2
    )
    subtitle_style = ParagraphStyle(
        'Subtitle', parent=styles['Normal'],
        fontSize=11, fontName='Helvetica',
        textColor=colors.HexColor('#cbd5e1'), alignment=TA_CENTER
    )
    section_header = ParagraphStyle(
        'SectionHeader', parent=styles['Normal'],
        fontSize=11, fontName='Helvetica-Bold',
        textColor=PRIMARY, spaceBefore=12, spaceAfter=4
    )
    normal = ParagraphStyle('Normal2', parent=styles['Normal'], fontSize=9, fontName='Helvetica')
    bold = ParagraphStyle('Bold2', parent=styles['Normal'], fontSize=9, fontName='Helvetica-Bold')

    story = []

    # ── Header Banner ────────────────────────────────────────────────────────
    header_data = [[
        Paragraph("💼 PayrollPro", title_style),
        Paragraph(f"PAYSLIP — {month_name.upper()} {payroll.year}", subtitle_style)
    ]]
    header_table = Table(header_data, colWidths=[10 * cm, 8 * cm])
    header_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), PRIMARY),
        ('ROWBACKGROUNDS', (0, 0), (-1, -1), [PRIMARY]),
        ('TOPPADDING', (0, 0), (-1, -1), 18),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 18),
        ('LEFTPADDING', (0, 0), (-1, -1), 15),
        ('RIGHTPADDING', (0, 0), (-1, -1), 15),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    ]))
    story.append(header_table)
    story.append(Spacer(1, 0.3 * cm))

    # ── Employee Info ────────────────────────────────────────────────────────
    info_data = [
        ['Employee ID', emp.employee_code, 'Name', emp.full_name],
        ['Department', dept.name if dept else '—', 'Designation', emp.designation],
        ['CNIC', emp.cnic, 'Email', emp.email],
        ['Bank Account', emp.bank_account or '—', 'Phone', emp.phone],
        ['Pay Period', f"{month_name} {payroll.year}", 'Status', payroll.status.title()],
    ]
    info_table = Table(info_data, colWidths=[3.5 * cm, 5 * cm, 3 * cm, 6.5 * cm])
    info_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), LIGHT_BG),
        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
        ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('FONTNAME', (2, 0), (2, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 9),
        ('TEXTCOLOR', (0, 0), (0, -1), GRAY),
        ('TEXTCOLOR', (2, 0), (2, -1), GRAY),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
        ('LEFTPADDING', (0, 0), (-1, -1), 8),
        ('GRID', (0, 0), (-1, -1), 0.5, BORDER),
        ('ROWBACKGROUNDS', (0, 0), (-1, -1), [LIGHT_BG, colors.white]),
    ]))
    story.append(info_table)
    story.append(Spacer(1, 0.4 * cm))

    # ── Earnings & Deductions ─────────────────────────────────────────────────
    col_width = 9 * cm

    # Earnings
    earnings_data = [
        [Paragraph('EARNINGS', ParagraphStyle('H', fontName='Helvetica-Bold', fontSize=10,
                                               textColor=colors.white)), ''],
        ['Basic Salary', f'PKR {payroll.basic_salary:,.2f}'],
        ['House Allowance', f'PKR {payroll.house_allowance:,.2f}'],
        ['Medical Allowance', f'PKR {payroll.medical_allowance:,.2f}'],
        ['Transport Allowance', f'PKR {payroll.transport_allowance:,.2f}'],
        [Paragraph('<b>Gross Salary</b>', normal), Paragraph(f'<b>PKR {payroll.gross_salary:,.2f}</b>', normal)],
    ]

    deductions_data = [
        [Paragraph('DEDUCTIONS', ParagraphStyle('H', fontName='Helvetica-Bold', fontSize=10,
                                                  textColor=colors.white)), ''],
        ['Tax', f'PKR {payroll.tax:,.2f}'],
        ['Loan Deduction', f'PKR {payroll.loan_deduction:,.2f}'],
        ['Other Deductions', f'PKR {payroll.other_deductions:,.2f}'],
        ['Absent Deduction', f'PKR {payroll.absent_deduction:,.2f}'],
        [Paragraph('<b>Total Deductions</b>', normal), Paragraph(f'<b>PKR {payroll.total_deductions:,.2f}</b>', normal)],
    ]

    def make_section_table(data, header_color):
        t = Table(data, colWidths=[col_width * 0.6, col_width * 0.4])
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), header_color),
            ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
            ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (-1, 0), 10),
            ('SPAN', (0, 0), (-1, 0)),
            ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
            ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
            ('FONTSIZE', (0, 1), (-1, -1), 9),
            ('TOPPADDING', (0, 0), (-1, -1), 6),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
            ('LEFTPADDING', (0, 1), (-1, -1), 10),
            ('GRID', (0, 1), (-1, -1), 0.5, BORDER),
            ('ROWBACKGROUNDS', (0, 1), (-1, -2), [colors.white, LIGHT_BG]),
            ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#e8f0fe')),
            ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
        ]))
        return t

    earn_table = make_section_table(earnings_data, ACCENT)
    deduct_table = make_section_table(deductions_data, RED)

    combined = Table([[earn_table, deduct_table]], colWidths=[col_width + 0.5 * cm, col_width - 0.5 * cm])
    combined.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LEFTPADDING', (0, 0), (-1, -1), 0),
        ('RIGHTPADDING', (0, 0), (-1, -1), 0),
    ]))
    story.append(combined)
    story.append(Spacer(1, 0.4 * cm))

    # ── Net Salary ─────────────────────────────────────────────────────────────
    net_data = [['NET SALARY', f'PKR {payroll.net_salary:,.2f}']]
    net_table = Table(net_data, colWidths=[9 * cm, 9 * cm])
    net_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), GREEN),
        ('TEXTCOLOR', (0, 0), (-1, -1), colors.white),
        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 14),
        ('ALIGN', (0, 0), (0, 0), 'LEFT'),
        ('ALIGN', (1, 0), (1, 0), 'RIGHT'),
        ('TOPPADDING', (0, 0), (-1, -1), 12),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 12),
        ('LEFTPADDING', (0, 0), (-1, -1), 20),
        ('RIGHTPADDING', (0, 0), (-1, -1), 20),
    ]))
    story.append(net_table)
    story.append(Spacer(1, 0.4 * cm))

    # ── Attendance Summary ────────────────────────────────────────────────────
    att_data = [
        ['ATTENDANCE SUMMARY', '', '', ''],
        ['Working Days', str(payroll.total_working_days), 'Days Present', str(payroll.days_present)],
        ['Days Absent', str(payroll.days_absent), 'Days on Leave', str(payroll.days_leave)],
    ]
    att_table = Table(att_data, colWidths=[4 * cm, 4 * cm, 4 * cm, 6 * cm])
    att_table.setStyle(TableStyle([
        ('SPAN', (0, 0), (-1, 0)),
        ('BACKGROUND', (0, 0), (-1, 0), GRAY),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 10),
        ('ALIGN', (0, 0), (-1, 0), 'CENTER'),
        ('FONTNAME', (0, 1), (-1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 1), (-1, -1), 9),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ('LEFTPADDING', (0, 0), (-1, -1), 10),
        ('GRID', (0, 1), (-1, -1), 0.5, BORDER),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
        ('FONTNAME', (0, 1), (0, -1), 'Helvetica-Bold'),
        ('FONTNAME', (2, 1), (2, -1), 'Helvetica-Bold'),
        ('TEXTCOLOR', (0, 1), (0, -1), GRAY),
        ('TEXTCOLOR', (2, 1), (2, -1), GRAY),
    ]))
    story.append(att_table)
    story.append(Spacer(1, 0.5 * cm))

    # ── Footer ────────────────────────────────────────────────────────────────
    story.append(HRFlowable(width='100%', color=BORDER))
    footer_style = ParagraphStyle('Footer', parent=styles['Normal'], fontSize=8,
                                   textColor=GRAY, alignment=TA_CENTER, spaceBefore=6)
    story.append(Paragraph(
        f"This is a computer-generated payslip and does not require a signature. "
        f"Generated on {datetime.utcnow().strftime('%B %d, %Y at %H:%M UTC')}",
        footer_style
    ))
    story.append(Paragraph("PayrollPro System — Confidential", footer_style))

    doc.build(story)
    return filepath
