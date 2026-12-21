from io import BytesIO

def build(tables, today, profile):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    wb=Workbook(); ws=wb.active; ws.title="Petunjuk"
    def add(sheet, values):
        sheet.append([str(v) for v in values])
        for cell in sheet[sheet.max_row]:
            cell.data_type="s"
            cell.alignment=Alignment(wrap_text=True,vertical="top")
    for row in [
        ("Status","Draft kertas kerja pemetaan PI; data live, bukan laporan disahkan"),
        ("Tanggal pengambilan (WIB)",today),("ID profil",profile),
        ("Level K/D/L","Kemungkinan, dampak, level tercatat pada profil, bukan hitungan ulang"),
        ("Realisasi","Terakhir terverifikasi dalam konfigurasi valid, dapat berbeda periode antar KRI"),
        ("RAS","Hanya mapping/binding tercatat dalam cakupan akses RAF; bukan validasi binding atau penilaian pelanggaran limit"),
        ("EWS","Status tercatat, bukan verifikasi kesiapan atau pengiriman alert")
    ]: add(ws,row)
    ws.column_dimensions["A"].width=30; ws.column_dimensions["B"].width=100
    for table in tables:
        ws=wb.create_sheet(table["name"]); add(ws,table["headers"])
        for c in ws[1]:
            c.font=Font(bold=True,color="FFFFFF");c.fill=PatternFill("solid",fgColor="245666")
        for row in table["rows"]:add(ws,row)
        for i in range(1,len(table["headers"])+1):ws.column_dimensions[get_column_letter(i)].width=28
        ws.freeze_panes="C2";ws.auto_filter.ref=ws.dimensions
    out=BytesIO();wb.save(out);return out.getvalue()
