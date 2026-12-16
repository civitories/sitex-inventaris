import io
import logging
from datetime import date, datetime
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

from flask import current_app

from sitex.security import format_rupiah, nice_date, sanitize_excel_cell

log = logging.getLogger("sitex.export")

try:
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    OPENPYXL_AVAILABLE = True
except ImportError:
    openpyxl = None
    OPENPYXL_AVAILABLE = False

try:
    from reportlab.lib import colors as rl_colors
    from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import Image as RLImage, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    REPORTLAB_AVAILABLE = True
except ImportError:
    REPORTLAB_AVAILABLE = False


def _x(val, default="-") -> str:
    txt = str(val) if val not in (None, "") else default
    return xml_escape(txt).replace("\n", "<br/>")


def export_xlsx(
    rows: list[dict],
    columns: list[tuple[str, str]],
    sheet_name: str = "Data",
    currency_keys: set[str] | None = None,
    totals_row: dict | None = None,
) -> io.BytesIO | None:
    if not OPENPYXL_AVAILABLE:
        return None
    currency_keys = currency_keys or set()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name[:30]

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill("solid", fgColor="1E293B")
    thin_side = Side(style="thin", color="CBD5E1")
    cell_border = Border(left=thin_side, right=thin_side, top=thin_side, bottom=thin_side)

    col_widths = [max(len(label) + 4, 12) for _, label in columns]

    for ci, (_, label) in enumerate(columns, start=1):
        c = ws.cell(row=1, column=ci, value=label)
        c.font = header_font
        c.fill = header_fill
        c.alignment = Alignment(horizontal="center", vertical="center")
        c.border = cell_border

    for ri, row in enumerate(rows, start=2):
        for ci, (key, _) in enumerate(columns, start=1):
            raw = row.get(key)
            val = sanitize_excel_cell(raw)
            cell = ws.cell(row=ri, column=ci, value=val)
            cell.border = cell_border
            if key in currency_keys and isinstance(val, (int, float)):
                cell.number_format = '#,##0'
                cell.alignment = Alignment(horizontal="right", vertical="center")
            elif isinstance(val, (int, float)):
                cell.alignment = Alignment(horizontal="right", vertical="center")
            col_widths[ci - 1] = min(48, max(col_widths[ci - 1], len(str(val or "")) + 3))

    if totals_row:
        tr_idx = len(rows) + 2
        total_fill = PatternFill("solid", fgColor="F1F5F9")
        total_font = Font(bold=True, color="0F172A")
        for ci, (key, _) in enumerate(columns, start=1):
            val = sanitize_excel_cell(totals_row.get(key, ""))
            cell = ws.cell(row=tr_idx, column=ci, value=val)
            cell.font = total_font
            cell.fill = total_fill
            cell.border = cell_border
            if key in currency_keys and isinstance(val, (int, float)):
                cell.number_format = '#,##0'
                cell.alignment = Alignment(horizontal="right", vertical="center")

    for ci, w in enumerate(col_widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(ci)].width = w

    bio = io.BytesIO()
    wb.save(bio)
    bio.seek(0)
    return bio


def _pdf_styles():
    styles = getSampleStyleSheet()
    return {
        "title": ParagraphStyle("stx_t", parent=styles["Title"], alignment=TA_CENTER, fontSize=15, textColor=rl_colors.HexColor("#0F172A"), spaceAfter=4),
        "subtitle": ParagraphStyle("stx_s", parent=styles["Normal"], alignment=TA_CENTER, fontSize=10, textColor=rl_colors.HexColor("#475569"), spaceAfter=10),
        "heading": ParagraphStyle("stx_h", parent=styles["Heading2"], fontSize=11, textColor=rl_colors.HexColor("#1D4ED8"), spaceBefore=10, spaceAfter=6),
        "body": ParagraphStyle("stx_b", parent=styles["Normal"], fontSize=9, leading=13, textColor=rl_colors.HexColor("#0F172A")),
        "body_right": ParagraphStyle("stx_br", parent=styles["Normal"], fontSize=9, leading=13, alignment=TA_RIGHT, textColor=rl_colors.HexColor("#0F172A")),
        "header": ParagraphStyle("stx_hdr", parent=styles["Normal"], fontSize=9, leading=11, textColor=rl_colors.white),
        "footer": ParagraphStyle("stx_ftr", parent=styles["Normal"], alignment=TA_CENTER, fontSize=8, textColor=rl_colors.HexColor("#64748B")),
    }


def export_qc_pdf_bytes(inspection: dict, items: list[dict]) -> io.BytesIO | None:
    if not REPORTLAB_AVAILABLE:
        return None
    bio = io.BytesIO()
    doc = SimpleDocTemplate(
        bio, pagesize=A4, rightMargin=1.5 * cm, leftMargin=1.5 * cm, topMargin=1.5 * cm, bottomMargin=1.5 * cm,
        title=f"Laporan Inspeksi QC - {inspection.get('form_code', '')}",
    )
    st = _pdf_styles()
    story = [
        Paragraph("LAPORAN INSPEKSI QUALITY CONTROL", st["title"]),
        Paragraph(f"{_x(current_app.config.get('APP_NAME', 'SiteX Konstruksi'))}", st["subtitle"]),
    ]
    if inspection.get("doc_number"):
        story.append(Paragraph(f"No. Dokumen: <b>{_x(inspection['doc_number'])}</b>", st["subtitle"]))

    result = inspection.get("result", "N/A")
    res_col = {"PASS": rl_colors.HexColor("#15803D"), "FAIL": rl_colors.HexColor("#B91C1C")}.get(result, rl_colors.grey)
    story.append(Table(
        [[Paragraph(f"<b>HASIL: {_x(result)}</b>", ParagraphStyle("r", parent=st["body"], fontSize=11, textColor=rl_colors.white, alignment=TA_CENTER))]],
        colWidths=[17 * cm],
        style=TableStyle([("BACKGROUND", (0, 0), (-1, -1), res_col), ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7)]),
    ))
    story.append(Spacer(1, 10))
    story.append(Paragraph("I. INFORMASI UMUM", st["heading"]))
    info_rows = [
        ["Kode Form", _x(inspection.get("form_code")), "Kategori", _x(inspection.get("category"))],
        ["Nama Proyek", _x(inspection.get("project")), "Lokasi / Area", _x(inspection.get("location"))],
        ["Inspector", _x(inspection.get("inspector")), "Tanggal Inspeksi", _x(inspection.get("inspection_date"))],
        ["Status", _x(inspection.get("status", "OPEN")), "Dibuat", _x(inspection.get("created_at"))],
    ]
    info_cells = [[Paragraph(c, st["body"]) for c in row] for row in info_rows]
    story.append(Table(info_cells, colWidths=[3.5 * cm, 5 * cm, 3.5 * cm, 5 * cm], style=TableStyle([
        ("BACKGROUND", (0, 0), (0, -1), rl_colors.HexColor("#F1F5F9")),
        ("BACKGROUND", (2, 0), (2, -1), rl_colors.HexColor("#F1F5F9")),
        ("GRID", (0, 0), (-1, -1), 0.4, rl_colors.HexColor("#CBD5E1")),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ])))

    story.append(Spacer(1, 10))
    story.append(Paragraph("II. HASIL INSPEKSI ITEM", st["heading"]))
    item_rows = [[Paragraph("<b>No</b>", st["header"]), Paragraph("<b>Item Inspeksi</b>", st["header"]),
                  Paragraph("<b>Hasil</b>", st["header"]), Paragraph("<b>Catatan</b>", st["header"])]]
    ok_count = nok_count = na_count = 0
    for i, it in enumerate(items, start=1):
        res = it.get("result", "N/A")
        if res == "OK":
            ok_count += 1
        elif res == "NOK":
            nok_count += 1
        else:
            na_count += 1
        item_rows.append([str(i), Paragraph(_x(it.get("item")), st["body"]), Paragraph(f"<b>{_x(res)}</b>", st["body"]), Paragraph(_x(it.get("note")), st["body"])])

    story.append(Table(item_rows, colWidths=[1 * cm, 9.5 * cm, 2 * cm, 4.5 * cm], repeatRows=1, style=TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), rl_colors.HexColor("#1E293B")),
        ("GRID", (0, 0), (-1, -1), 0.4, rl_colors.HexColor("#CBD5E1")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [rl_colors.white, rl_colors.HexColor("#F8FAFC")]),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ])))

    total = len(items)
    pass_pct = round((ok_count / total) * 100, 1) if total else 0
    story.append(Spacer(1, 10))
    story.append(Paragraph("III. RINGKASAN", st["heading"]))
    story.append(Table([
        ["Total Item", str(total), "OK", str(ok_count)],
        ["Persentase OK", f"{pass_pct}%", "Tidak OK", str(nok_count)],
        ["Kesimpulan", "LULUS" if result == "PASS" else "TIDAK LULUS", "N/A", str(na_count)],
    ], colWidths=[3.5 * cm, 5 * cm, 3.5 * cm, 5 * cm], style=TableStyle([
        ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
        ("GRID", (0, 0), (-1, -1), 0.4, rl_colors.HexColor("#CBD5E1")),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ])))
    if inspection.get("notes"):
        story.append(Paragraph("IV. CATATAN UMUM", st["heading"]))
        story.append(Paragraph(_x(inspection["notes"]), st["body"]))

    story.append(Spacer(1, 24))
    story.append(Table([[
        Paragraph("Dibuat oleh,<br/><br/><br/>___________________<br/>Inspector", st["body"]),
        Paragraph("Diverifikasi oleh,<br/><br/><br/>___________________<br/>Pengawas", st["body"]),
        Paragraph("Disetujui oleh,<br/><br/><br/>___________________<br/>Project Manager", st["body"]),
    ]], colWidths=[5.67 * cm] * 3, style=TableStyle([("ALIGN", (0, 0), (-1, -1), "CENTER")])))
    story.append(Spacer(1, 16))
    story.append(Paragraph(f"<i>Dicetak melalui SiteX pada {datetime.now().strftime('%d %b %Y %H:%M')}</i>", st["footer"]))
    doc.build(story)
    bio.seek(0)
    return bio


def export_qc_blank_pdf_bytes(form_code: str, tpl: dict) -> io.BytesIO | None:
    if not REPORTLAB_AVAILABLE or not tpl or "items" not in tpl:
        return None
    bio = io.BytesIO()
    doc = SimpleDocTemplate(bio, pagesize=A4, rightMargin=1.5 * cm, leftMargin=1.5 * cm, topMargin=1.5 * cm, bottomMargin=1.5 * cm)
    st = _pdf_styles()
    story = [
        Paragraph("FORM INSPEKSI QUALITY CONTROL", st["title"]),
        Paragraph(f"<b>{_x(form_code)}</b> — {_x(tpl.get('name'))} ({_x(tpl.get('category'))})", st["subtitle"]),
        Paragraph("I. INFORMASI UMUM", st["heading"]),
        Table([
            ["Nama Proyek", "", "Lokasi / Area", ""],
            ["Inspector", "", "Tanggal Inspeksi", ""],
            ["Cuaca", "", "Jam Inspeksi", ""],
        ], colWidths=[3.5 * cm, 5 * cm, 3.5 * cm, 5 * cm], style=TableStyle([
            ("BACKGROUND", (0, 0), (0, -1), rl_colors.HexColor("#F1F5F9")),
            ("BACKGROUND", (2, 0), (2, -1), rl_colors.HexColor("#F1F5F9")),
            ("FONTNAME", (0, 0), (0, -1), "Helvetica-Bold"),
            ("FONTNAME", (2, 0), (2, -1), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 9),
            ("GRID", (0, 0), (-1, -1), 0.4, rl_colors.HexColor("#CBD5E1")),
            ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ])),
        Spacer(1, 10),
        Paragraph("II. ITEM INSPEKSI", st["heading"]),
    ]
    item_rows = [[Paragraph("<b>No</b>", st["header"]), Paragraph("<b>Item Inspeksi</b>", st["header"]),
                  Paragraph("<b>Hasil<br/>(OK / NOK / NA)</b>", st["header"]), Paragraph("<b>Catatan</b>", st["header"])]]
    is_manual = bool(tpl.get("manual"))
    for i, it in enumerate(tpl.get("items", []), start=1):
        txt = "" if is_manual else _x(it.get("text") if isinstance(it, dict) else it)
        item_rows.append([str(i), Paragraph(txt, st["body"]), "", ""])
    row_heights = [0.9 * cm] + [1.0 * cm] * len(tpl.get("items", []))
    story.append(Table(item_rows, colWidths=[1 * cm, 9.5 * cm, 2.5 * cm, 4 * cm], repeatRows=1, rowHeights=row_heights, style=TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), rl_colors.HexColor("#1E293B")),
        ("GRID", (0, 0), (-1, -1), 0.4, rl_colors.HexColor("#CBD5E1")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ])))
    story.append(Spacer(1, 18))
    story.append(Paragraph(f"<i>Form kosong dicetak melalui SiteX pada {datetime.now().strftime('%d %b %Y %H:%M')}</i>", st["footer"]))
    doc.build(story)
    bio.seek(0)
    return bio


def export_rab_pdf_bytes(project: dict, items: list[dict], total_anggaran: float, total_realisasi: float) -> io.BytesIO | None:
    if not REPORTLAB_AVAILABLE:
        return None
    bio = io.BytesIO()
    doc = SimpleDocTemplate(
        bio, pagesize=A4, rightMargin=1.2 * cm, leftMargin=1.2 * cm, topMargin=1.4 * cm, bottomMargin=1.4 * cm,
        title=f"RAB - {project.get('nama', '')}",
    )
    st = _pdf_styles()
    pct = (total_realisasi / total_anggaran * 100) if total_anggaran else 0.0
    selisih = total_anggaran - total_realisasi

    story = [
        Paragraph("RENCANA ANGGARAN BIAYA (RAB)", st["title"]),
        Paragraph(f"Proyek: <b>{_x(project.get('nama'))}</b> ({_x(project.get('kode'))})", st["subtitle"]),
        Table([
            [Paragraph("<b>Lokasi</b>", st["body"]), Paragraph(_x(project.get("lokasi")), st["body"]),
             Paragraph("<b>Klien</b>", st["body"]), Paragraph(_x(project.get("klien")), st["body"])],
            [Paragraph("<b>Total Anggaran</b>", st["body"]), Paragraph(f"<b>{_x(format_rupiah(total_anggaran))}</b>", st["body"]),
             Paragraph("<b>Realisasi</b>", st["body"]), Paragraph(f"{_x(format_rupiah(total_realisasi))} ({pct:.1f}%)", st["body"])],
        ], colWidths=[3 * cm, 6 * cm, 3 * cm, 6.5 * cm], style=TableStyle([
            ("BACKGROUND", (0, 0), (0, -1), rl_colors.HexColor("#F1F5F9")),
            ("BACKGROUND", (2, 0), (2, -1), rl_colors.HexColor("#F1F5F9")),
            ("GRID", (0, 0), (-1, -1), 0.4, rl_colors.HexColor("#CBD5E1")),
            ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ])),
        Spacer(1, 10),
    ]

    rows = [[
        Paragraph("<b>No</b>", st["header"]),
        Paragraph("<b>Kode</b>", st["header"]),
        Paragraph("<b>Uraian Pekerjaan</b>", st["header"]),
        Paragraph("<b>Vol</b>", st["header"]),
        Paragraph("<b>Sat</b>", st["header"]),
        Paragraph("<b>Harga Satuan</b>", st["header"]),
        Paragraph("<b>Jumlah Harga</b>", st["header"]),
        Paragraph("<b>Bobot</b>", st["header"]),
    ]]
    for idx, it in enumerate(items, start=1):
        vol = float(it.get("volume") or 0)
        hrg = float(it.get("harga_satuan") or 0)
        tot = vol * hrg
        bobot = (tot / total_anggaran * 100) if total_anggaran else 0.0
        rows.append([
            str(idx),
            Paragraph(_x(it.get("kode"), ""), st["body"]),
            Paragraph(_x(it.get("uraian")), st["body"]),
            Paragraph(f"{vol:.2f}", st["body_right"]),
            Paragraph(_x(it.get("satuan")), st["body"]),
            Paragraph(format_rupiah(hrg), st["body_right"]),
            Paragraph(format_rupiah(tot), st["body_right"]),
            Paragraph(f"{bobot:.1f}%", st["body_right"]),
        ])
    rows.append([
        "", "", Paragraph("<b>TOTAL ANGGARAN</b>", st["body"]), "", "", "",
        Paragraph(f"<b>{format_rupiah(total_anggaran)}</b>", st["body_right"]),
        Paragraph("<b>100.0%</b>", st["body_right"]),
    ])
    rows.append([
        "", "", Paragraph("<b>SISA ANGGARAN (Anggaran - Realisasi)</b>", st["body"]), "", "", "",
        Paragraph(f"<b>{format_rupiah(selisih)}</b>", st["body_right"]),
        "",
    ])

    story.append(Table(
        rows,
        colWidths=[0.9 * cm, 1.6 * cm, 5.7 * cm, 1.5 * cm, 1.3 * cm, 2.9 * cm, 3.2 * cm, 1.4 * cm],
        repeatRows=1,
        style=TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), rl_colors.HexColor("#1E293B")),
            ("GRID", (0, 0), (-1, -1), 0.4, rl_colors.HexColor("#CBD5E1")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("ROWBACKGROUNDS", (0, 1), (-1, -3), [rl_colors.white, rl_colors.HexColor("#F8FAFC")]),
            ("BACKGROUND", (0, -2), (-1, -1), rl_colors.HexColor("#F1F5F9")),
            ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]),
    ))
    story.append(Spacer(1, 14))
    story.append(Paragraph(f"<i>Diekspor oleh SiteX pada {datetime.now().strftime('%d %b %Y %H:%M')}</i>", st["footer"]))
    doc.build(story)
    bio.seek(0)
    return bio


def export_report_pdf_bytes(report: dict, photos: list[dict]) -> io.BytesIO | None:
    if not REPORTLAB_AVAILABLE:
        return None
    bio = io.BytesIO()
    doc = SimpleDocTemplate(
        bio, pagesize=A4, rightMargin=1.5 * cm, leftMargin=1.5 * cm, topMargin=1.5 * cm, bottomMargin=1.5 * cm,
        title=f"{report.get('type', 'Laporan')} - {report.get('date', '')}",
    )
    st = _pdf_styles()
    story = [
        Paragraph(_x((report.get("type") or "LAPORAN HARIAN").upper()), st["title"]),
        Paragraph(f"Proyek: <b>{_x(report.get('project'))}</b> &bull; Tanggal: <b>{_x(nice_date(report.get('date')))}</b>", st["subtitle"]),
        Table([
            [Paragraph("<b>PIC / Pengawas</b>", st["body"]), Paragraph(_x(report.get("pic")), st["body"]),
             Paragraph("<b>Status</b>", st["body"]), Paragraph(_x(report.get("status")), st["body"])],
            [Paragraph("<b>Cuaca</b>", st["body"]), Paragraph(_x(report.get("weather")), st["body"]),
             Paragraph("<b>Jumlah Pekerja</b>", st["body"]), Paragraph(f"{int(report.get('worker_count') or 0)} orang", st["body"])],
            [Paragraph("<b>Rencana (%)</b>", st["body"]), Paragraph(f"{float(report.get('plan') or 0):.1f}%", st["body"]),
             Paragraph("<b>Realisasi (%)</b>", st["body"]), Paragraph(f"{float(report.get('actual') or 0):.1f}%", st["body"])],
        ], colWidths=[3.5 * cm, 5 * cm, 3.5 * cm, 5 * cm], style=TableStyle([
            ("BACKGROUND", (0, 0), (0, -1), rl_colors.HexColor("#F1F5F9")),
            ("BACKGROUND", (2, 0), (2, -1), rl_colors.HexColor("#F1F5F9")),
            ("GRID", (0, 0), (-1, -1), 0.4, rl_colors.HexColor("#CBD5E1")),
            ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ])),
        Spacer(1, 10),
        Paragraph("I. PEKERJAAN DILAKSANAKAN", st["heading"]),
        Paragraph(_x(report.get("activities") or report.get("notes")), st["body"]),
        Paragraph("II. KENDALA / CATATAN LAPANGAN", st["heading"]),
        Paragraph(_x(report.get("obstacles") or "-"), st["body"]),
    ]

    if report.get("notes") and report.get("activities"):
        story.append(Paragraph("III. CATATAN TAMBAHAN", st["heading"]))
        story.append(Paragraph(_x(report.get("notes")), st["body"]))

    if photos:
        story.append(Spacer(1, 10))
        story.append(Paragraph("DOKUMENTASI FOTO LAPANGAN", st["heading"]))
        upload_dir = Path(current_app.config["UPLOAD_DIR"]) / "reports"
        for p in photos:
            fpath = upload_dir / p["file_name"]
            if fpath.exists():
                try:
                    img = RLImage(str(fpath), width=11 * cm, height=7.5 * cm, kind="proportional")
                    story.append(img)
                    if p.get("caption"):
                        story.append(Paragraph(_x(p["caption"]), st["footer"]))
                    story.append(Spacer(1, 8))
                except Exception as exc:
                    log.warning("Gagal menyisipkan foto laporan ke PDF: %s", exc)

    story.append(Spacer(1, 16))
    story.append(Paragraph(f"<i>Diekspor oleh SiteX pada {datetime.now().strftime('%d %b %Y %H:%M')}</i>", st["footer"]))
    doc.build(story)
    bio.seek(0)
    return bio


def export_findings_pdf_bytes(findings: list[dict], project_name: str = "Semua Proyek") -> io.BytesIO | None:
    if not REPORTLAB_AVAILABLE:
        return None
    bio = io.BytesIO()
    doc = SimpleDocTemplate(bio, pagesize=A4, rightMargin=1.2 * cm, leftMargin=1.2 * cm, topMargin=1.4 * cm, bottomMargin=1.4 * cm)
    st = _pdf_styles()
    story = [
        Paragraph("DAFTAR CATATAN TEMUAN & NCR LAPANGAN", st["title"]),
        Paragraph(f"Proyek: <b>{_x(project_name)}</b> &bull; Tanggal Cetak: {date.today().strftime('%d %b %Y')}", st["subtitle"]),
    ]
    rows = [[
        Paragraph("<b>No</b>", st["header"]),
        Paragraph("<b>Tanggal</b>", st["header"]),
        Paragraph("<b>Proyek</b>", st["header"]),
        Paragraph("<b>Temuan / Deskripsi</b>", st["header"]),
        Paragraph("<b>PIC</b>", st["header"]),
        Paragraph("<b>Tenggat</b>", st["header"]),
        Paragraph("<b>Status</b>", st["header"]),
    ]]
    for idx, f in enumerate(findings, start=1):
        rows.append([
            str(idx),
            Paragraph(_x(str(f.get("created_at", ""))[:10]), st["body"]),
            Paragraph(_x(f.get("_project_nama")), st["body"]),
            Paragraph(_x(f.get("judul") or f.get("deskripsi")), st["body"]),
            Paragraph(_x(f.get("pic")), st["body"]),
            Paragraph(_x(f.get("tenggat")), st["body"]),
            Paragraph(f"<b>{_x(f.get('status'))}</b>", st["body"]),
        ])
    story.append(Table(rows, colWidths=[0.8 * cm, 2.2 * cm, 3.2 * cm, 6.3 * cm, 2.2 * cm, 2.1 * cm, 1.8 * cm], repeatRows=1, style=TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), rl_colors.HexColor("#1E293B")),
        ("GRID", (0, 0), (-1, -1), 0.4, rl_colors.HexColor("#CBD5E1")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ])))
    doc.build(story)
    bio.seek(0)
    return bio
