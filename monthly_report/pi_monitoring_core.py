"""Draft Rev.06 mapping: read-only, no inference of missing PI attributes."""

MISSING = "Belum tercatat"
UNMAPPED = "Belum dipetakan"
FROZEN = {"approved", "locked"}
MONTHS = ("Jan","Feb","Mar","Apr","Mei","Jun","Jul","Agu","Sep","Okt","Nov","Des")

def shown(value):
    if value is None or (isinstance(value, str) and not value.strip()):
        return MISSING
    return str(value)

def source(item, name):
    # No fallback to live profile for an approved/locked report.
    if item.report.status in FROZEN:
        return (item.profile_snapshot or {}).get(name)
    return getattr(item.risk_event, name, None)

def marked(value):
    try:
        return int(value or 0) > 0
    except (ValueError,TypeError):
        return False

def months(item):
    planned = [MONTHS[i-1] for i in range(1, 13) if marked(source(item, f"timeline_{i}"))]
    return ", ".join(planned) or MISSING

def identity(item):
    return (shown(source(item,"kode_penyebab_risiko") or source(item,"no_risiko")),
            shown(source(item,"peristiwa_risiko")),
            shown(source(item,"deskripsi_peristiwa_risiko")), shown(source(item,"penyebab_risiko")))

def actual(item):
    # Text and numeric realizations may both be present; do not discard zero.
    text = getattr(item,"realisasi_kri_text",None)
    number = getattr(item,"realisasi_nilai_kri",None)
    return " | ".join(shown(v) for v in (number,text) if v is not None and str(v).strip()) or MISSING

def plan_row(item):
    return (*identity(item),shown(source(item,"rencana_perlakuan_risiko")),
        shown(source(item,"pic_display") or source(item,"pic")),UNMAPPED,shown(source(item,"biaya_perlakuan_risiko")),
        months(item),UNMAPPED,UNMAPPED)

def kri_row(item):
    return (*identity(item),shown(source(item,"key_risk_indicators")),UNMAPPED,UNMAPPED,UNMAPPED,
        shown(source(item,"threshold_aman")),shown(source(item,"threshold_hati_hati")),shown(source(item,"threshold_bahaya")),
        shown(source(item,"unit_satuan_kri")),actual(item),shown(item.realisasi_threshold_kri),
        shown(item.realisasi_threshold_kri_skor),UNMAPPED,UNMAPPED,shown(item.next_action))

def mitigation_row(item):
    return (*identity(item),shown(item.realisasi_rencana_perlakuan),
        shown(item.progress_pelaksanaan_percent),shown(item.efektivitas_perlakuan_risiko),
        shown(item.issue_summary),shown(item.next_action))

ID = ("ID risiko / penyebab", "Peristiwa risiko", "Deskripsi risiko", "Penyebab")
HEADERS = (
    ("3.A Rencana", (*ID,"Rencana perlakuan","PIC","Kebutuhan sumber daya","Anggaran rencana (Rp)","Bulan rencana (bukan tenggat)","Media pemantauan","Frekuensi")),
    ("3.B KRI", (*ID,"KRI","Target","Lower threshold","Upper threshold","Aman (sumber)","Hati-hati (sumber)","Bahaya (sumber)","Parameter / satuan","Realisasi","Status tercatat","Rentang tercatat","Perlu tindak lanjut?","Preventif / responsif","Uraian tindak lanjut")),
    ("5 Mitigasi", (*ID,"Realisasi rencana perlakuan","Progres aktual (%)","Efektivitas perlakuan (sumber)","Kendala","Tindak lanjut")),
)
def tables(items):
    rows = [[],[],[]]
    for item in items:
        for target, mapper in zip(rows,(plan_row,kri_row,mitigation_row)):
            target.append(mapper(item))
    return [{"name":name,"headers":headers,"rows":data} for (name,headers),data in zip(HEADERS,rows)]
