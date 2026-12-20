"""Read-only advisory. Text similarity is not proof of duplication."""
import re

def reason_text(row, event=None):
    note=str((row.source_notes or {}).get("notes") or "").strip()
    if event and event.action=="resubmitted":
        note=str(event.reason or "").strip() or note
    return "" if note.lower() in ("","-","—","belum dicatat","belum ditetapkan","n/a","none") else note

def terms(s):
    return set(re.findall(r"[a-z0-9]{3,}",str(s).lower()))-{
        "yang","dan","atau","pada","dari","untuk","dengan","terhadap","jumlah","persentase","tingkat","indikator","dalam"}

def analyze(row,candidates,event=None):
    title=str(row.indicator or "").strip()
    low=title.lower()
    activity=bool(re.match(r"^(penambahan|pemasangan|pengadaan|pelaksanaan|penggantian|pembangunan|penyusunan)\b",low))
    measure=bool(re.match(r"^(%|persentase|jumlah|frekuensi|durasi|rasio|tingkat|rata-rata)\b",low) or low.startswith("%"))
    reason=reason_text(row,event)
    matches=[]
    for c in candidates:
        shared=terms(title)&terms(c.indicator)
        if shared:
            matches.append((len(shared)*2/(len(terms(title))+len(terms(c.indicator))),str(c.code),c,sorted(shared)))
    matches.sort(key=lambda x:(-x[0],x[1]))
    gaps=[]
    notes=row.source_notes or {}
    if not notes.get("target_unit"):gaps.append("Satuan pengukuran belum eksplisit.")
    if not notes.get("measurement_method"):gaps.append("Metode pengukuran belum tersedia.")
    if not reason:gaps.append("Alasan usulan take out belum dicatat oleh BPO.")
    if activity:gaps.append("Nama indikator berbentuk aktivitas mitigasi, belum menyatakan ukuran paparan atau perubahan risiko.")
    if not measure and not activity:gaps.append("Pastikan definisi indikator menunjukkan ukuran risiko, bukan sekadar aktivitas atau kinerja.")
    lightning=activity and "petir" in low and "transmisi" in low
    return dict(
        classification="Indikasi aktivitas mitigasi (risk treatment)" if activity else ("Indikasi metrik terukur; KRI/KPI perlu konfirmasi" if measure else "Belum dapat diklasifikasikan"),
        relevance="Berpotensi relevan dengan risiko terkait; pemetaan penyebab risiko dan efektivitas pengendalian harus dikonfirmasi BPO/MRK.",
        gaps=gaps,reason=reason,
        recommendation="Minta Klarifikasi BPO" if not reason or activity else "Review substansi bersama BPO sebelum memutuskan",
        rationale="Alasan pengeluaran belum memadai atau aktivitas perlu dibedakan dari indikator risiko." if not reason or activity else "Catatan sumber tersedia, tetapi substitusi dan cakupan risiko belum diverifikasi.",
        leading=("Persentase lokasi transmisi rawan petir yang belum memiliki proteksi sesuai standar teknis perusahaan. Satuan %; pembilang lokasi yang belum memenuhi standar, penyebut seluruh lokasi rawan petir yang ditetapkan. Jika penyebut nol, tandai tidak berlaku setelah konfirmasi." if lightning else "Pertimbangkan ukuran paparan atau kelemahan pengendalian yang terukur sebelum kejadian risiko; konfirmasi unit dan metode."),
        lagging=("Frekuensi gangguan transmisi akibat sambaran petir per periode; satuan kejadian, berdasarkan klasifikasi penyebab yang telah diverifikasi." if lightning else "Pertimbangkan jumlah/frekuensi kejadian atau dampak yang telah terjadi, jika relevan."),
        metric_note="Progres penambahan proteksi petir dapat dipantau sebagai KPI/rencana perlakuan risiko, terpisah dari ukuran paparan." if lightning else "Indikator penyelesaian pekerjaan dapat menjadi KPI atau indikator efektivitas kontrol; nilai fungsi peringatan dini sebelum klasifikasi.",
        matches=[dict(row=c,shared=", ".join(shared)) for _,_,c,shared in matches[:3]])
