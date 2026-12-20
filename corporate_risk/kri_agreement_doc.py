"""Generate the exact archived signing copy from a frozen agreement snapshot."""
from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path

TEMPLATE = Path(__file__).parent / "ba_templates" / "ba_kri_rev02.docx"
DAYS = ("Senin","Selasa","Rabu","Kamis","Jumat","Sabtu","Minggu")
MONTHS = ("Januari","Februari","Maret","April","Mei","Juni","Juli","Agustus","September","Oktober","November","Desember")


def show_weight(value):
    if value in (None, ""):
        return "—"
    try:
        n = Decimal(str(value))
        if n.is_finite():
            return f"{n:.2f}".replace(".", ",") + "%"
    except InvalidOperation:
        pass
    return str(value)


def generate(snapshot, template=TEMPLATE):
    from docx import Document
    from docx.shared import Inches, Pt, RGBColor
    from docx.oxml import OxmlElement
    from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml.ns import qn

    doc = Document(template)
    rows = snapshot["rows"]
    year = snapshot["year"]
    ps = doc.paragraphs
    if len(doc.tables) != 2 or not ps[3].text.startswith("Nomor:"):
        raise ValueError("Template BA Rev 02 tidak sesuai")

    def replace(p, value):
        # Retain the existing paragraph and first run formatting.
        if p.runs:
            p.runs[0].text = value
            for r in p.runs[1:]:
                r.text = ""
        else:
            p.add_run(value)

    replace(ps[2], f"KEY RISK INDICATOR (KRI) TAHUN {year}")
    replace(ps[3], "Nomor: " + snapshot["number"])
    day = date.fromisoformat(snapshot["meeting_date"])
    replace(ps[4], f"Pada hari ini, {DAYS[day.weekday()]} tanggal {day.day} bulan {MONTHS[day.month-1]} tahun {day.year}, bertempat di {snapshot['location']}, telah dilaksanakan pembahasan dan penyepakatan Key Risk Indicator (KRI) Tahun {year} antara {snapshot['proposer']} dan BID MRK PT PLN Batam.")
    for p in ps[5:]:
        for r in p.runs:
            if "2027" in r.text:
                r.text = r.text.replace("2027", str(year))
    replace(ps[17], "7.\tRincian KRI yang disepakati pada Bagian III merupakan bagian yang tidak terpisahkan dari Berita Acara ini.")
    replace(ps[20], f"Risiko #{snapshot['risk_no']} — {snapshot['risk_title']}. Rincian {len(rows)} indikator disajikan pada tabel berikut.")
    ps[19].paragraph_format.keep_with_next=True
    ps[20].paragraph_format.keep_with_next=True
    # Preserve original signature layout, filling only the supplied signatory identities.
    matrix, sign = doc.tables
    roles = snapshot["signatories"]
    for i,key in enumerate(("bpo","mrk")):
        c = sign.cell(1,i)
        replace(c.paragraphs[1], roles[key]["role"])
        replace(c.paragraphs[-1], roles[key]["name"])
    for i,key in enumerate(("dir_bpo","dir_mrk")):
        c = sign.cell(3,i)
        replace(c.paragraphs[0], roles[key]["role"])
        replace(c.paragraphs[-1], roles[key]["name"])
    # Equalize first-row signature spacing from the template.
    c=sign.cell(1,0)
    empties=[p for p in c.paragraphs if not p.text.strip()]
    if len(empties)>6:
        old=empties[-1]._p
        old.getparent().remove(old)
    # Keep the four signers on their own page; no implied e-signature.
    ps[28].paragraph_format.page_break_before = True
    replace(ps[28], f"Pengesahan BA Nomor: {snapshot['number']}")
    ps[28].paragraph_format.keep_with_next = True
    sign.autofit = False
    for col in sign.columns:
        col.width = Inches(3.18)
    for row in sign.rows:
        trpr = row._tr.get_or_add_trPr()
        trpr.append(OxmlElement("w:cantSplit"))
        for c in row.cells:
            c.width = Inches(3.18)
    # BA Matrix V2: keep the selected KRI table inside Section III, never as a detached appendix.
    body=doc.element.body
    portrait=deepcopy(ps[29]._p.xpath("./w:pPr/w:sectPr")[0])
    landscape=deepcopy(body.sectPr)
    body.remove(matrix._tbl)
    for p in ps[21:26]+ps[29:]:
        body.remove(p._p)
    body.replace(body.sectPr,deepcopy(portrait))

    # For multiple rows, Section III and IV occupy a landscape section.
    # Signatures retain the original portrait section.
    wide=len(rows)>1 or any(sum(len(str(item.get(k) or "")) for k in ("indicator","method","evidence","agreement_notes","classification_note"))>300 for item in rows)
    def section_break_before(p, sect):
        br=OxmlElement("w:p")
        pr=OxmlElement("w:pPr")
        pr.append(deepcopy(sect))
        br.append(pr)
        p._p.addprevious(br)
    if wide:
        section_break_before(ps[19],portrait)
        section_break_before(ps[28],landscape)
        # A section break already starts the signing page.
        ps[28].paragraph_format.page_break_before=False

    headers=("Kategori","Indikator KRI","Satuan","Hijau\nAman","Kuning\nHati-hati","Merah\nBahaya",
             "Frekuensi","PIC","Sumber Data / Evidence","Keterangan / Catatan","Bobot\n(%)")
    proportions=(.075,.235,.06,.064,.064,.064,.075,.075,.115,.113,.06)
    sect=landscape if wide else portrait
    pg=sect.find(qn("w:pgSz")); mg=sect.find(qn("w:pgMar"))
    avail=(int(pg.get(qn("w:w")))-int(mg.get(qn("w:left")))-int(mg.get(qn("w:right"))))/1440
    widths=[avail*f for f in proportions]
    size=8 if wide else 7
    table=doc.add_table(rows=1,cols=len(headers))
    table.style="Table Grid"
    table.alignment=WD_TABLE_ALIGNMENT.CENTER
    table.autofit=False
    ps[20]._p.addnext(table._tbl)
    pref=table._tbl.tblPr.find(qn("w:tblW"))
    pref.set(qn("w:type"),"dxa");pref.set(qn("w:w"),str(round(avail*1440)))
    for i,w in enumerate(widths):table.columns[i].width=Inches(w)
    margins=OxmlElement("w:tblCellMar")
    for side in ("top","left","bottom","right"):
        elem=OxmlElement("w:"+side);elem.set(qn("w:w"),"35");elem.set(qn("w:type"),"dxa");margins.append(elem)
    table._tbl.tblPr.append(margins)
    def fill(row,values,header=False):
        for i,(c,val) in enumerate(zip(row.cells,values)):
            c.width=Inches(widths[i])
            c.vertical_alignment=WD_CELL_VERTICAL_ALIGNMENT.CENTER if header else WD_CELL_VERTICAL_ALIGNMENT.TOP
            p=c.paragraphs[0]
            p.paragraph_format.space_before=Pt(0);p.paragraph_format.space_after=Pt(0);p.paragraph_format.line_spacing=1.0
            p.alignment=WD_ALIGN_PARAGRAPH.CENTER if header or i in (2,3,4,5,6,10) else WD_ALIGN_PARAGRAPH.LEFT
            r=p.add_run(str(val) if val not in (None,"") else "—")
            r.font.name="Arial";r.font.size=Pt(size);r.bold=header
            if header:
                color={3:"70AD47",4:"FFC000",5:"FF0000"}.get(i,"D9D9D9")
                sh=OxmlElement("w:shd");sh.set(qn("w:fill"),color);c._tc.get_or_add_tcPr().append(sh)
                r.font.color.rgb=RGBColor.from_string("FFFFFF" if i in (3,5) else "000000")
        if header:row._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    fill(table.rows[0],headers,True)
    for item in rows:
        indicator="\n".join(v for v in (item["code"]+" — "+item["indicator"],"Metode: "+item["method"] if item.get("method") else "") if v)
        notes="\n".join(str(v) for v in (item.get("agreement_notes"),item.get("classification_note"),"Versi bobot MRK #"+str(item["weight_approval_id"]) if item.get("weight_approval_id") else "") if v) or "—"
        fill(table.add_row(),(item.get("category"),indicator,item["unit"],item["green"],item["yellow"],item["red"],
            item["frequency"],item["pic"],item.get("evidence"),notes,show_weight(item["weight_pct"])))
    # Let long rows flow over pages instead of truncating them.
    note=doc.add_paragraph("Bobot mengikuti versi persetujuan MRK yang berlaku untuk indikator dengan versi pembobotan; lainnya mengikuti sumber (dua desimal)." if any(x.get("weight_approval_id") for x in rows) else "Bobot ditampilkan sesuai sumber (pembulatan dua desimal); tidak dinormalisasi.")
    for r in note.runs:r.font.size=Pt(8)
    table._tbl.addnext(note._p)
    # Remove stale document author metadata from the template.
    doc.core_properties.author="PT PLN Batam — PRISMA"
    doc.core_properties.title=f"BA Kesepakatan KRI {year} — {snapshot['number']}"
    doc.core_properties.last_modified_by="PRISMA"
    out=BytesIO();doc.save(out)
    return out.getvalue()
