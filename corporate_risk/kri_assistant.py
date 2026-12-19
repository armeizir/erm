"""Local KRI advisory: candidate definitions, never an approved specification."""
import re
from copy import deepcopy
from difflib import SequenceMatcher
from .kri_quality import norm,interval,severity_checks

# Match explicit indicator concepts, not risk titles or arbitrary codes.
# Methods are examples for confirmation, never claims about actual data.
RULES=[
 (r"equivalent availability factor|\beaf\b","EAF","%","Lagging","Lebih tinggi lebih baik","100 × equivalent available hours / period hours. Konfirmasi aturan pembobotan derating, outage dan agregasi unit.","Laporan kinerja pembangkit; verifikasi jam periode dan jam tersedia ekuivalen.","Ketersediaan aktual; untuk peringatan lebih dini, pasangkan dengan indikator backlog pemeliharaan atau anomali kondisi."),
 (r"equivalent forced outage rate|\befor\b","EFOR","%","Lagging","Lebih rendah lebih baik","Gunakan formula EFOR resmi yang berlaku; definisikan jam forced outage ekuivalen, jam operasi dan denominator sesuai standar internal. Jangan menyamakan EFOR dengan jumlah trip.","Log outage dan laporan kinerja pembangkit.","Mengukur gangguan aktual; pasangkan dengan pemantauan kondisi sebelum gangguan."),
 (r"reserve margin|cadangan daya.*beban puncak","Cadangan daya","%","Leading","Lebih tinggi lebih baik","Contoh: 100 × (daya mampu tersedia − beban puncak) / beban puncak. Tetapkan periode proyeksi, daya mampu, dan pengecualian beban nol.","Neraca daya dan proyeksi beban.","Memantau kecukupan daya sebelum defisit; konfirmasi horizon dan kriteria operasi."),
 (r"derating.*daya terpasang","Derating","%","Lagging","Lebih rendah lebih baik","Contoh: 100 × kapasitas derating (MW) / daya terpasang (MW), untuk unit dan waktu yang sama. Bedakan nilai sesaat dan agregasi periode.","Log daya mampu, derating dan kapasitas terpasang.","Mengukur kehilangan kapasitas yang telah terjadi; konfirmasi apakah dipakai sebagai sinyal risiko berikutnya."),
 (r"vulnerability.*(?:remediate|di-patch|di-mitigate)","Remediasi kerentanan","%","Leading","Lebih tinggi lebih baik","100 × jumlah kerentanan dalam cakupan yang ditangani sesuai tenggat / jumlah kerentanan dalam cakupan yang wajib ditangani. Definisikan cohort, umur, bukti mitigasi dan denominator nol; pertahankan tenggat sumber.","Rekap pemindaian dan bukti tindak lanjut yang tervalidasi.","Mengukur efektivitas pengendalian sebelum insiden; bukan bukti tidak ada insiden."),
 (r"%.*(?:restore test|backup restore test)","Pengujian pemulihan","%","Leading","Lebih tinggi lebih baik","100 × pengujian pemulihan yang berhasil dan lolos pemeriksaan integritas / pengujian yang wajib dilakukan pada periode. Konfirmasi denominator dan kriteria keberhasilan.","Rekap pengujian dan bukti integritas.","Kesiapan pemulihan; konfirmasi keterkaitan dengan skenario risiko."),
 (r"jumlah orphaned account","Akun tidak lagi berhak","akun","Leading","Lebih rendah lebih baik","Hitung akun unik aktif yang memenuhi definisi tidak lagi berhak pada cut-off sesuai tenggat sumber. Tentukan inventaris cakupan dan deduplikasi; jangan samakan data kosong dengan nol.","Rekap inventaris akun dan status masa kerja/kontrak; tanpa menyalin identitas ke AI.","Mengukur kelemahan pengendalian akses sebelum insiden."),
 (r"(?:%|persentase).*pemeliharaan preventif.*(?:tepat|jadwal)|(?:%|persentase).*patroli/inspeksi.*jadwal","Kepatuhan jadwal","%","Leading","Lebih tinggi lebih baik","100 × pekerjaan terjadwal yang selesai tepat waktu / pekerjaan yang jatuh tempo pada periode. Tetapkan definisi tepat waktu, pengecualian yang disetujui dan denominator nol.","Jadwal pekerjaan dan bukti penyelesaian.","Keterlambatan memberi sinyal sebelum kegagalan peralatan."),
 (r"jumlah.*(?:trip|misoperation|salah kerja|kejadian frekuensi)","Kejadian operasional","kejadian","Lagging","Lebih rendah lebih baik","Hitung kejadian unik yang memenuhi kriteria sumber per periode. Tetapkan cakupan aset, definisi satu kejadian dan rekonsiliasi log.","Log kejadian operasional dan laporan gangguan.","Kejadian telah terjadi; evaluasi indikator kondisi untuk peringatan dini."),
 (r"availability (?:transmisi|trafo|scada|peralatan|dan)","Availability","%","Lagging","Lebih tinggi lebih baik","Contoh: 100 × waktu tersedia / waktu yang dipersyaratkan tersedia; definisikan boundary aset, periode, downtime dan agregasi yang disetujui.","Log availability dan downtime aset.","Mengukur ketersediaan aktual; dapat menjadi sinyal perubahan tren risiko."),
 (r"stok batubara.*hari operasi","Hari cadangan batubara","hari","Leading","Lebih tinggi lebih baik","Contoh: stok layak pakai / kebutuhan harian yang disepakati. Konfirmasi proyeksi konsumsi, kualitas stok, periode, dan kondisi konsumsi nol.","Rekap stok dan rencana konsumsi.","Persediaan rendah dapat mendahului kekurangan pasokan."),

 (r"%.*(?:mfa|log source|log forwarding|endpoint protection|privileged access|agent data loss prevention|application whitelisting|usb device control|network ids)","Cakupan kontrol keamanan","%","Leading","Lebih tinggi lebih baik","100 × objek unik yang memenuhi seluruh kriteria kontrol pada indikator / seluruh objek dalam cakupan yang diwajibkan. Konfirmasi inventaris, cut-off, pengecualian, dan data tidak tersedia.","Rekap cakupan kontrol dan inventaris terverifikasi; bukan konfigurasi teknis.","Kelengkapan kontrol dapat menjadi sinyal paparan sebelum insiden; konfirmasi risiko residual."),
 (r"%.*alert.*(?:triage|closed/resolved)","Penyelesaian alert","%","Leading","Lebih tinggi lebih baik","100 × alert dalam cohort yang telah ditangani sesuai kriteria cut-off / alert dalam cohort yang wajib ditangani. Definisikan alert duplikat, carry-over dan denominator nol.","Rekap tindak lanjut alert dan bukti penyelesaian.","Backlog alert dapat menjadi sinyal kelemahan pengendalian. Tidak membuktikan semua insiden telah dicegah."),
 (r"jumlah.*koneksi langsung|kerentanan siber critical.*belum ditangani","Paparan belum ditangani","","Leading","Lebih rendah lebih baik","Hitung objek atau temuan unik yang masih memenuhi definisi paparan sumber pada waktu cut-off. Konfirmasi batas cakupan, pengecualian dan bukti penyelesaian.","Rekap inventaris dan temuan pengendalian yang telah divalidasi.","Mengukur paparan sebelum insiden; konfirmasi satuan objek/temuan."),
 (r"tersedianya dokumen laporan cryptographic inventory|ketersediaan penanggung jawab keamanan siber ot","Kesiapan tata kelola","","Leading","Konfirmasi status kategorikal","Definisikan daftar kriteria kelengkapan, status pengesahan dan masa berlaku. Gunakan status hanya jika semua bukti yang dipersyaratkan tersedia; sepakati kategori aman/hati-hati/bahaya.","Dokumen terkendali dan bukti penetapan resmi.","Kesiapan tata kelola merupakan indikator kontrol; bukan pengukuran dampak insiden."),
 (r"pelaksanaan (?:phishing simulation|ot security awareness)","Pelaksanaan latihan","","Leading","Konfirmasi apakah jumlah atau status","Tentukan kegiatan yang wajib dilakukan, periode, bukti pelaksanaan, populasi sasaran dan apakah indikator mengukur frekuensi, cakupan, atau hasil latihan.","Jadwal kegiatan dan bukti pelaksanaan yang disetujui.","Mengukur kesiapan; hasil latihan perlu dinilai terpisah."),
 (r"% realisasi pasokan gas terhadap kebutuhan","Pemenuhan pasokan gas","%","Leading","Lebih tinggi lebih baik","Contoh: 100 × volume pasokan aktual / volume kebutuhan pada basis dan periode yang sama. Tetapkan satuan energi/volume, kebutuhan nol, dan perlakuan pasokan di atas kebutuhan.","Rekap pasokan dan kebutuhan pembangkit.","Kekurangan pasokan dapat menjadi sinyal gangguan operasi."),
 (r"pertumbuhan beban aktual di atas proyeksi","Deviasi pertumbuhan beban","%","Leading","Konfirmasi toleransi deviasi","Contoh: selisih pertumbuhan aktual dengan proyeksi dalam poin persentase, atau deviasi relatif bila itu yang disepakati. Jangan mencampur kedua definisi; cocokkan ambang.","Rekap pertumbuhan beban dan proyeksi RUPTL versi terkendali.","Deviasi permintaan dapat mendahului kebutuhan kapasitas tambahan."),
 (r"jumlah.*belum memenuhi kriteria n-1|jumlah ruas transmisi radial","Kecukupan redundansi","","Leading","Lebih rendah lebih baik","Hitung ruas atau aset unik yang memenuhi definisi sumber, berdasarkan hasil evaluasi kriteria sistem yang disetujui. Konfirmasi jenis aset, skenario dan cut-off.","Daftar aset dan hasil evaluasi keandalan sistem.","Keterbatasan redundansi merupakan sinyal kerentanan sistem."),
 (r"temuan.*belum (?:ditangani|tertangani)|hasil uji.*belum ditangani","Backlog temuan","","Leading","Lebih rendah lebih baik","Tentukan apakah indikator menghitung temuan unik, aset terdampak, atau status ada/tidak ada. Batasi kategori dan umur temuan sesuai sumber, sertakan bukti penutupan.","Register temuan, inspeksi dan tindak lanjut.","Temuan terbuka dapat mendahului kegagalan; konfirmasi unit ukur."),
 (r"(?:%|persentase).*suku cadang kritikal","Kesiapan suku cadang","%","Leading","Lebih tinggi lebih baik","100 × item kritikal yang memenuhi kriteria stok / seluruh item kritikal yang dipersyaratkan. Konfirmasi daftar kritikal, jumlah minimum, dan ketersediaan aktual.","Daftar suku cadang kritikal dan rekap persediaan.","Kesenjangan stok dapat memperpanjang gangguan."),
 (r"lead time pengadaan|durasi penyelesaian spk|jam operasi.*melebihi jadwal","Waktu dan keterlambatan","","Leading","Lebih rendah lebih baik","Tetapkan titik mulai/akhir atau deviasi terhadap jadwal. Definisikan hari kalender/jam operasi, metode agregasi, dan penanganan pekerjaan belum selesai.","Jadwal, rekam waktu dan bukti penyelesaian.","Keterlambatan dapat mendahului kegagalan target; pastikan waktu pengukuran cukup dini."),
 (r"heat rate|\bsfc\b","Deviasi efisiensi pembangkit","","Lagging","Lebih rendah lebih baik untuk kenaikan","Contoh: selisih atau persentase deviasi heat rate/SFC aktual terhadap acuan kontrak pada kondisi yang sebanding. Konfirmasi satuan resmi dan faktor koreksi.","Laporan performa dan nilai acuan kontrak.","Memantau penurunan efisiensi yang sudah terukur."),
 (r"persentase.*(?:bersertifikat|kewajiban|persyaratan)|%.*lulus pelatihan","Cakupan kompetensi/kepatuhan","%","Leading","Lebih tinggi lebih baik","100 × objek/orang/kewajiban yang memenuhi seluruh kriteria yang berlaku / populasi yang wajib memenuhi, pada cut-off. Validasi masa berlaku dan pengecualian.","Rekap kompetensi atau pemenuhan kewajiban dan bukti verifikasi.","Kesenjangan terhadap persyaratan menjadi sinyal kebutuhan pengendalian."),
 (r"%.*(?:relai|relay|skema islanding|beban yang tercakup|porsi pembangkitan|kesesuaian koordinasi)","Cakupan kesiapan sistem","%","Leading","Konfirmasi arah sesuai desain","100 × cakupan yang memenuhi definisi dan kriteria desain pada indikator / cakupan yang dipersyaratkan. Untuk porsi ketergantungan, gunakan pembilang dan total yang relevan, bukan kelulusan uji.","Rekap pengujian/desain yang telah disetujui.","Pastikan ukuran menggambarkan kesiapan atau konsentrasi risiko, sesuai indikator."),
 (r"%.*(?:peremajaan|dirabas|overhaul|planned outage)|persentase.*(?:pentanahan|pemeliharaan balance of plant)","Pemenuhan program pengendalian","%","Leading","Lebih tinggi lebih baik","100 × objek/pekerjaan yang memenuhi kriteria sumber pada cut-off / objek/pekerjaan yang wajib dipenuhi. Tetapkan periode, populasi, pengecualian dan bukti kelulusan.","Jadwal, inventaris dan hasil pemeriksaan atau pekerjaan.","Kesenjangan pelaksanaan dapat menjadi peringatan sebelum kegagalan."),
]
FIELDS=(("unit","Satuan"),("method","Metode pengukuran"),("classification","Klasifikasi"),("frequency","Frekuensi"),("evidence","Sumber data"),("green","Aman"),("yellow","Hati-hati"),("red","Bahaya"),("target","Target"))
META={"unit":"target_unit","method":"measurement_method","classification":"classification_note","target":"target"}
def values(row):
    n=row.source_notes or {}
    raw={k:(n.get(META[k]) if k in META else getattr(row,k,None)) for k,_ in FIELDS}
    return {k:str(v) if v is not None else "" for k,v in raw.items()}
def advise(row):
    current=values(row)
    title=norm(row.indicator)
    matched=[r for r in RULES if re.search(r[0],title)]
    proposals={};note="Tidak ada pola definisi spesifik yang cukup kuat. BPO harus menetapkan formula dan klasifikasi; AI opsional dapat membantu."
    kind="Panduan umum";direction="Konfirmasi arah bersama BPO"
    if len(matched)==1:
        _,kind,unit,cls,direction,method,evidence,note=matched[0]
        proposals={k:v for k,v in dict(unit=unit,method=method,classification=cls,evidence=evidence).items() if v}
    elif not matched and (title.startswith(("%","persentase ")) or all("%" in current[k] for k in ("green","yellow","red"))):
        proposals["unit"]="%"
        note="Persentase terindikasi dari nama/ketiga ambang. Definisikan pembilang, penyebut, populasi, periode, data kosong dan penyebut nol. Tidak cukup bukti untuk menentukan klasifikasi atau arah."
    # Don't infer a replacement for a numeric threshold or a frequency.
    a,b,c=(interval(current[k]) for k in ("green","yellow","red"))
    observed="Belum dapat disimpulkan dari format sumber"
    if a and b and c:
        if a[2] is None and c[0] is None:observed="Hijau pada nilai tinggi"
        elif a[0] is None and c[2] is None:observed="Hijau pada nilai rendah"
    initial=current.copy()
    # Only prefill missing fields; ambiguous classification may be proposed.
    for k,v in proposals.items():
        if not norm(current[k]) or k=="classification" and norm(current[k]) not in ("leading","lagging"):
            initial[k]=v
    return dict(kind=kind,note=note,direction=direction,observed=observed,current=current,initial=initial,
                comparison=[dict(key=k,label=l,current=current[k],proposal=proposals.get(k,""),preview=initial[k]) for k,l in FIELDS])
def candidate(row,changes):
    obj=deepcopy(row);obj.source_notes=deepcopy(row.source_notes or {})
    for k,_ in FIELDS:
        if k in changes:
            if k in META:obj.source_notes[META[k]]=changes[k]
            else:setattr(obj,k,changes[k])
    return obj
def compare(row,changes,peers):
    before=severity_checks(row,peers)
    new=candidate(row,changes);after=severity_checks(new,peers)
    old=values(row);newvals=values(new)
    prior={x["key"]:x for x in before["checks"]}
    return dict(before=before,after=after,delta=after["score"]-before["score"],
        fields=[dict(label=l,old=old[k],new=newvals[k]) for k,l in FIELDS if old[k]!=newvals[k]],
        checks=[dict(label=x["label"],old=prior[x["key"]]["state"],new=x["state"],hint=x["hint"]) for x in after["checks"]])
def similar(row,peers):
    base=norm(row.indicator)
    if not base:return []
    out=[]
    for p in peers:
        if p.pk==row.pk or p.risk_id!=row.risk_id:continue
        other=norm(p.indicator)
        if not other:continue
        ratio=SequenceMatcher(None,base,other,autojunk=False).ratio()
        if ratio>=.78:out.append(dict(pk=p.pk,code=p.code,indicator=p.indicator,score=round(100*ratio),exact=base==other))
    return sorted(out,key=lambda x:(-x["score"],x["code"]))[:10]
