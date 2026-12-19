"""Read-only KRI register exports. Source thresholds, not operational results."""
from io import BytesIO
from xml.sax.saxutils import escape

TITLE = "MATRIKS KEY RISK INDICATOR (KRI) KORPORAT"
NOTICE = ("Register draft — ambang dan bobot berdasarkan sumber BPO. "
          "Bukan realisasi indikator atau EWS aktif. Usul takeout masih perlu review.")
HEADERS = ("Kode / identitas", "Kategori", "Key Risk Indicator", "Aman",
           "Hati-hati", "Bahaya", "Frekuensi", "PIC", "Sumber data / Evidence",
           "Catatan / Review MRK", "Bobot (%)")
DOMAINS = {"TI": "Information Technology (TI)", "OT": "Operational Technology (OT)",
           "BU": "BID/UB — KRI Operasional"}

def fmt(value):
    return "" if value is None else str(value)

def join(*values):
    return "\n".join(fmt(v) for v in values if v is not None and v != "")

def values(row):
    n = row.source_notes or {}
    return (
        join(row.code, row.get_status_display(), f"Risiko #{row.risk.no_risiko} · {row.risk.summary.tahun}",
             row.risk.peristiwa_risiko, row.proposer, f"Revisi {row.revision}"),
        row.category,
        join(row.indicator, n.get("classification_note"),
             "Satuan: "+fmt(n.get("target_unit"))+"; Metode: "+fmt(n.get("measurement_method")) if (n.get("source_kind")=="manual" or n.get("draft_revision")) else "",
             join("Target: " + fmt(n["target"]) + " " + fmt(n.get("target_unit"))) if n.get("target") not in (None, "") else "",
             "Usul takeout — review MRK" if n.get("proposed_takeout") else ""),
        row.green, row.yellow, row.red, row.frequency, row.pic, row.evidence,
        join(n.get("notes"), "Review: " + row.review_notes if row.review_notes else "",
             join(row.source_file, n.get("source_sheet"),
                  "Baris " + fmt(n["source_row"]) if n.get("source_row") else "")),
        join(n.get("weight_pct"), n.get("weight_exact") if n.get("weight_exact") else ""),
    )

def pdf(rows, stamp):
    import os
    import reportlab
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A3, landscape
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import SimpleDocTemplate, Paragraph, LongTable, TableStyle, Spacer
    fonts = os.path.join(os.path.dirname(reportlab.__file__), "fonts")
    pdfmetrics.registerFont(TTFont("KRIVera", os.path.join(fonts, "Vera.ttf")))
    pdfmetrics.registerFont(TTFont("KRIVeraBold", os.path.join(fonts, "VeraBd.ttf")))
    out = BytesIO()
    size = landscape(A3)
    doc = SimpleDocTemplate(out, pagesize=size, leftMargin=24, rightMargin=24,
                            topMargin=73, bottomMargin=34, title=TITLE, author="PRISMA ERM")
    body = ParagraphStyle("kri", fontName="KRIVera", fontSize=8, leading=10.5, splitLongWords=True)
    head = ParagraphStyle("krihead", parent=body, fontName="KRIVeraBold", textColor=colors.white)
    group_style = ParagraphStyle("krigroup", parent=body, fontName="KRIVeraBold", fontSize=12,
                                 leading=16, spaceBefore=8, spaceAfter=5, keepWithNext=True)
    def para(v, style=body):
        return Paragraph(escape(fmt(v)).replace("\n", "<br/>") or "—", style)
    def page(c, d):
        w,h = size
        c.setFillColor(colors.HexColor("#06384a"))
        c.setFont("KRIVeraBold", 13)
        c.drawString(24,h-24,"PT PLN BATAM  |  PRISMA ERM")
        c.setFont("KRIVeraBold",11)
        c.drawString(24,h-41,TITLE)
        c.setFont("KRIVera",8)
        c.drawString(24,h-55,f"DRAFT  |  {len(rows)} indikator sesuai filter  |  {stamp}")
        c.setStrokeColor(colors.HexColor("#008d9e"))
        c.line(24,h-62,w-24,h-62)
        c.setFont("KRIVera",7)
        c.drawString(24,18,"Dokumen kerja — belum merupakan hasil pengesahan KRI.")
        c.drawRightString(w-24,18,f"Halaman {d.page}")
    story = [para(NOTICE), Spacer(1,6)]
    ordered = list(dict.fromkeys(r.domain for r in rows))
    for domain in ordered:
        group = [r for r in rows if r.domain==domain]
        story.append(para(f"{DOMAINS.get(domain, domain)} — {len(group)} indikator",group_style))
        table = LongTable([[para(x,head) for x in HEADERS]] +
                          [[para(x) for x in values(r)] for r in group],
                          colWidths=[doc.width*p/100 for p in (11,7,20,7,7,7,6,8,9,13,5)],
                          repeatRows=1, splitByRow=1, splitInRow=1)
        table.setStyle(TableStyle([
            ("BACKGROUND",(0,0),(-1,0),colors.HexColor("#244f60")),
            ("BACKGROUND",(3,1),(3,-1),colors.HexColor("#e3f3e5")),
            ("BACKGROUND",(4,1),(4,-1),colors.HexColor("#fff1bf")),
            ("BACKGROUND",(5,1),(5,-1),colors.HexColor("#fbe1e1")),
            ("GRID",(0,0),(-1,-1),.35,colors.HexColor("#aabcc3")),
            ("VALIGN",(0,0),(-1,-1),"TOP"),
            ("LEFTPADDING",(0,0),(-1,-1),4),("RIGHTPADDING",(0,0),(-1,-1),4),
            ("TOPPADDING",(0,0),(-1,-1),5),("BOTTOMPADDING",(0,0),(-1,-1),5),
        ]))
        story.extend([table,Spacer(1,8)])
    if not rows:
        story.append(para("Tidak ada draft KRI sesuai filter."))
    doc.build(story,onFirstPage=page,onLaterPages=page)
    return out.getvalue()

def excel(rows, stamp):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.page import PageMargins
    from decimal import Decimal, InvalidOperation
    book = Workbook()
    sheet = book.active
    sheet.title = "Matriks KRI"
    headers = ("Tahun","No. risiko","Peristiwa risiko","Domain","Unit pengusul","Revisi",
               "Kode KRI","Status","Kategori","Key Risk Indicator","Aman","Hati-hati","Bahaya",
               "Frekuensi","PIC","Sumber data / Evidence","Target","Satuan target","Usul takeout",
               "Bobot (%)","Bobot eksak","Catatan sumber","Review MRK","Klasifikasi",
               "File sumber","Sheet sumber","Baris sumber")
    widths = (10,12,45,12,22,10,23,12,24,60,24,24,24,15,24,40,23,18,17,12,13,45,45,35,34,28,13)
    def put(row, col, val):
        cell=sheet.cell(row,col)
        if isinstance(val,(int,float,Decimal)) and not isinstance(val,bool):
            cell.value=val
        else:
            cell.value=fmt(val)
            cell.data_type="s"  # never execute formula-like source text
        return cell
    for i,v in enumerate(("PT PLN BATAM | PRISMA ERM | "+TITLE,
                          f"DRAFT | {len(rows)} indikator sesuai filter | {stamp}",NOTICE),1):
        sheet.merge_cells(start_row=i,start_column=1,end_row=i,end_column=len(headers))
        c=put(i,1,v); c.font=Font(bold=i<3,color="173F50",size=14 if i==1 else 11)
        sheet.row_dimensions[i].height=23
    for j,h in enumerate(headers,1):
        c=put(4,j,h);c.fill=PatternFill("solid",fgColor="244F60")
        c.font=Font(bold=True,color="FFFFFF");c.alignment=Alignment(wrap_text=True,vertical="center")
        sheet.column_dimensions[get_column_letter(j)].width=widths[j-1]
    sheet.row_dimensions[4].height=30
    for i,r in enumerate(rows,5):
        n=r.source_notes or {}
        weight=n.get("weight_pct")
        try:
            if weight not in (None,""):
                val=Decimal(str(weight))
                if val.is_finite():weight=val
        except InvalidOperation:
            pass
        vals=(r.risk.summary.tahun,r.risk.no_risiko,r.risk.peristiwa_risiko,r.domain,r.proposer,r.revision,
              r.code,r.get_status_display(),r.category,join(r.indicator,"Metode: "+fmt(n.get("measurement_method"))) if (n.get("source_kind")=="manual" or n.get("draft_revision")) else r.indicator,r.green,r.yellow,r.red,r.frequency,r.pic,r.evidence,
              n.get("target"),n.get("target_unit"),"Ya — review MRK" if n.get("proposed_takeout") else "",
              weight,n.get("weight_exact"),n.get("notes"),r.review_notes,n.get("classification_note"),
              r.source_file,n.get("source_sheet"),n.get("source_row"))
        lines=1
        for j,v in enumerate(vals,1):
            c=put(i,j,v);c.alignment=Alignment(vertical="top",wrap_text=True)
            color={11:"E3F3E5",12:"FFF1BF",13:"FBE1E1"}.get(j,"F2F7F8" if i%2==0 else "FFFFFF")
            c.fill=PatternFill("solid",fgColor=color)
            lines=max(lines,sum(max(1,(len(s)+int(widths[j-1])-1)//int(widths[j-1])) for s in fmt(v).split("\n")))
            if j==20 and isinstance(v,(int,float,Decimal)):c.number_format="0.00"
        sheet.row_dimensions[i].height=min(409,max(30,lines*16+6))
    sheet.freeze_panes="D5"
    sheet.auto_filter.ref=f"A4:{get_column_letter(len(headers))}{max(4,4+len(rows))}"
    sheet.sheet_view.showGridLines=False
    sheet.print_title_rows="1:4"
    sheet.page_setup.orientation="landscape"
    sheet.page_setup.paperSize=sheet.PAPERSIZE_A3
    sheet.page_setup.fitToWidth=1
    sheet.page_setup.fitToHeight=0
    sheet.sheet_properties.pageSetUpPr.fitToPage=True
    sheet.page_margins=PageMargins(left=.2,right=.2,top=.3,bottom=.3,header=.1,footer=.1)
    out=BytesIO();book.save(out);return out.getvalue()
