from io import BytesIO

def build(content, period, report_id, missing):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb=Workbook(); meta=wb.active; meta.title="Petunjuk"
    def add(ws, values):
        ws.append([str(v) for v in values])
        # Force string data type: untrusted risk text cannot become Excel formulas.
        for c in ws[ws.max_row]:
            c.data_type="s"
            c.alignment=Alignment(wrap_text=True,vertical="top")
    for row in (
        ("Dokumen","PI MRK-02 Rev.06 — DRAFT / kertas kerja pemetaan"),
        ("Periode",period),("ID MRR",report_id),
        ("Snapshot approved belum tersedia",missing),
        ("Status","Bukan laporan PI yang disahkan. Tidak mengubah profil/approval."),
        ("Belum dipetakan","Data/atribut belum dapat dipetakan secara tepercaya; bukan nilai nol."),
        ("Batas","Kategori Aman/Hati-hati/Bahaya berasal dari profil; bukan lower/upper yang dihitung."),
        ("Satuan","Anggaran hanya nilai biaya rencana, bukan daftar kebutuhan sumber daya."),
        ("Lampiran 3.C / laporan","Pakai peta III.C dan laporan web yang sudah tersedia."),
    ): add(meta,row)
    meta.column_dimensions["A"].width=36;meta.column_dimensions["B"].width=100
    for table in content:
        ws=wb.create_sheet(table["name"])
        add(ws,table["headers"])
        for c in ws[1]:
            c.font=Font(bold=True,color="FFFFFF")
            c.fill=PatternFill("solid",fgColor="245666")
        for row in table["rows"]:add(ws,row)
        for i in range(1,len(table["headers"])+1):
            ws.column_dimensions[get_column_letter(i)].width=30
        ws.freeze_panes="E2";ws.auto_filter.ref=ws.dimensions
    out=BytesIO();wb.save(out);return out.getvalue()
