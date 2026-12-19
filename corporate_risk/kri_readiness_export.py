"""Read-only Excel report; prevent formula interpretation of source strings."""
from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Alignment,Font,PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE

def tab(wb,title,headers,rows,widths):
    ws=wb.create_sheet(title)
    ws.append(headers)
    for c in ws[1]:
        c.fill=PatternFill("solid",fgColor="225565");c.font=Font(color="FFFFFF",bold=True);c.alignment=Alignment(wrap_text=True)
    for row in rows:
        line=[]
        for v in row:
            if isinstance(v,str):v=ILLEGAL_CHARACTERS_RE.sub("",v)[:32767]
            line.append(v)
        ws.append(line)
        for c,v in zip(ws[ws.max_row],line):
            if isinstance(v,str):c.data_type="s"
            c.alignment=Alignment(vertical="top",wrap_text=True)
    for i,w in enumerate(widths,1):ws.column_dimensions[get_column_letter(i)].width=w
    ws.freeze_panes="A2";ws.auto_filter.ref=ws.dimensions
    return ws

def export(items,filters):
    wb=Workbook();wb.remove(wb.active)
    tab(wb,"Informasi",["Parameter","Nilai"],[
        ("Jenis","Readiness KRI 2027 — aturan, bukan persetujuan MRK atau realisasi"),
        ("Jumlah indikator sesuai filter",len(items)),
        ("Catatan","Kekurangan per kategori dapat tumpang tindih antarindikator."),
        *[(k,v or "Semua") for k,v in filters.items()]
    ],[35,100])
    tab(wb,"Daftar KRI",["Kode","Risiko","BPO","Domain","Indikator","Kelengkapan (%)","Status kualitas","Workflow","Usul takeout","Jumlah kekurangan"],[
        (i["row"].code,str(i["row"].risk.no_risiko),i["row"].proposer,i["row"].domain,i["row"].indicator,
         i["quality"]["score"],i["quality"]["state"],i["workflow"],"Ya" if (i["row"].source_notes or {}).get("proposed_takeout") else "Tidak",len(i["issues"]))
        for i in items], [25,12,20,12,90,18,24,30,15,20])
    tab(wb,"Tindak lanjut",["Kode","Risiko","BPO","Indikator","Kekurangan","Prioritas","Arahan PRISMA"],[
        (i["row"].code,str(i["row"].risk.no_risiko),i["row"].proposer,i["row"].indicator,
         c["label"],"Wajib" if c["state"]=="block" else "Review",c["hint"]) for i in items for c in i["issues"]
    ],[25,12,20,80,27,15,100])
    out=BytesIO();wb.save(out);return out.getvalue()
