"""Explain existing checks using local assistant rules. No DB writes or calls to AI."""
from .kri_quality import interval,norm

COLORS=("Aman","Hati-Hati","Bahaya")
def display_number(n,suffix):
    s=format(n,"f")
    if "." in s:s=s.rstrip("0").rstrip(".")
    return s.replace(".",",") + suffix

def intersection(a,b):
    """Exact real-valued intersection incl/excl, None for disjoint."""
    if a[0] is None:lo,li=b[:2]
    elif b[0] is None:lo,li=a[:2]
    elif a[0]>b[0]:lo,li=a[:2]
    elif b[0]>a[0]:lo,li=b[:2]
    else:lo,li=a[0],a[1] and b[1]
    if a[2] is None:hi,ui=b[2:4]
    elif b[2] is None:hi,ui=a[2:4]
    elif a[2]<b[2]:hi,ui=a[2:4]
    elif b[2]<a[2]:hi,ui=b[2:4]
    else:hi,ui=a[2],a[3] and b[3]
    if lo is not None and hi is not None and (lo>hi or (lo==hi and not(li and ui))):return None
    return lo,li,hi,ui

def threshold_check(row):
    raw=[getattr(row,k,None) for k in ("green","yellow","red")]
    if not all(norm(x) for x in raw):return "block","Lengkapi ketiga ambang; jangan menetapkan nilai tanpa sumber kesepakatan."
    if len(set(map(norm,raw)))<3:return "block","Ambang tidak boleh identik; tetapkan tiga kategori yang berbeda."
    ints=[interval(x) for x in raw]
    if not all(ints):return "review","Format kompleks/non-numerik: konfirmasi aturan kategori, domain, satuan, arah dan presisi di Simulator Threshold."
    n=row.source_notes or {}
    unit=norm(n.get("target_unit"))
    pct=[x[4]=="%" for x in ints]
    # Unambiguous if all have % or all omit it; mixed marks only comparable
    # when the unit was explicitly confirmed as percent.
    incompatible=any(pct) and unit not in ("%","persen","percentage")
    mixed=any(pct) and not all(pct) and incompatible
    suffix="%" if any(pct) else ""
    points=[];overlap=[]
    for i in range(3):
        for j in range(i+1,3):
            hit=intersection(ints[i],ints[j])
            if hit is None:continue
            lo,li,hi,ui=hit
            if lo is not None and hi is not None and lo==hi:
                p=display_number(lo,suffix)
                points.append((i,j,lo,p));overlap.append(f"{p} masuk {COLORS[i]} dan {COLORS[j]}")
            else:overlap.append(f"{COLORS[i]} dan {COLORS[j]} memiliki rentang yang sama sebagian")
    unit_note=" Satuan pengukuran perlu dikonfirmasi sesuai tanda persen pada ambang." if incompatible else ""
    if overlap:
        msg="; ".join(overlap)+"."
        if mixed:
            return "review","Potensi tumpang tindih bila satuannya sama: "+msg+" Konfirmasi satuan tiap ambang sebelum menetapkan konflik."+unit_note
        msg="Ambang bertumpang tindih: "+msg+" Setiap nilai hanya boleh masuk satu kategori."
        # Specific boundary proposal only for the unambiguous monotonic
        # higher-is-better case with a shared single green/yellow point.
        if len(overlap)==1 and len(points)==1:
            i,j,x,p=points[0]
            g,y,r=ints
            if (i,j)==(0,1) and g[0]==x and g[2] is None and y[2]==x and y[0] is not None and r[0] is None and r[2]==y[0] and not r[3] and y[1]:
                msg+=f" Usulan untuk dibahas: Aman ≥ {p}; Hati-Hati {display_number(y[0],suffix)} sampai < {p}; Bahaya < {display_number(y[0],suffix)}. Batas nominal tidak diubah."
            else:msg+=f" Usulan: sepakati satu kategori yang mencakup nilai {p}, buat kategori lain eksklusif pada titik itu."
        return "block",msg+unit_note
    if incompatible:return "review","Tidak ditemukan tumpang tindih numerik pada interpretasi yang dapat dibaca. Konfirmasi konsistensi tanda persen dengan satuan sumber."+unit_note
    ordered=sorted(range(3),key=lambda i:(ints[i][0] is not None,ints[i][0] or 0))
    if ordered not in ([0,1,2],[2,1,0]):return "review","Urutan warna tidak monoton; konfirmasi indikator dua arah atau aturan khusus."
    gap=False
    for i,j in zip(ordered,ordered[1:]):
        a,b=ints[i],ints[j]
        if a[2] is not None and b[0] is not None and (a[2]<b[0] or (a[2]==b[0] and not a[3] and not b[1])):gap=True
    # Preserve symmetric old check and fix missing outer boundary on either side.
    if gap or ints[ordered[0]][0] is not None or ints[ordered[-1]][2] is not None:
        return "review","Konfirmasi domain nilai, presisi/pembulatan, dan kemungkinan celah rentang. Gunakan Simulator Threshold agar nilai di setiap batas dapat diuji."
    return "pass","Rentang yang terbaca tidak tumpang tindih; cakupan domain dan arah tetap perlu dikonfirmasi."

def enrich(row,checks):
    # Import only when called; assistant imports the rule engine.
    from .kri_assistant import advise
    a=advise(row)
    proposed={x["key"]:x["proposal"] for x in a["comparison"] if x["proposal"]}
    n=row.source_notes or {}
    for c in checks:
        k=c["key"];status=c["state"];hint=c["hint"]
        if status=="pass":
            if k=="category":hint="Kategori telah tercatat: "+str(row.category)+"."
            elif k=="indicator":hint="Nama indikator telah tercatat. Relevansi dan definisi substantif tetap diperiksa MRK."
            elif k=="frequency":hint="Frekuensi tercatat: "+str(row.frequency)+". Konfirmasi sesuai kebutuhan peringatan dini."
            elif k=="pic":hint="PIC telah tercatat. Konfirmasi penugasan dan tanggung jawabnya."
            elif k=="evidence":hint="Sumber bukti telah dicantumkan; ketersediaan dan validitas dokumen belum diperiksa."
            elif k=="target_unit":hint="Satuan tercatat: "+str(n.get("target_unit"))+"."
            elif k=="measurement_method":hint="Metode telah dicantumkan; validasi formula, populasi dan perlakuan data kosong masih diperlukan."
            elif k=="classification":
                hint="Klasifikasi tercatat: "+str(n.get("classification_note"))+"."
                if proposed.get("classification") and norm(proposed["classification"])!=norm(n.get("classification_note")):
                    hint+=" Usulan pola lokal: "+proposed["classification"]+". Konfirmasi dengan BPO/MRK; status kelengkapan tidak berarti klasifikasi sudah benar."
            elif k=="risk":hint="Terhubung ke Profil Risiko Korporat #"+str(row.risk.no_risiko)+". Konfirmasi relevansi terhadap penyebab risiko dan RAS."
            elif k=="weight":hint="Bobot individu tersedia dalam rentang 0–100%. Total kelompok diperiksa terpisah."
            elif k=="target":hint="Target numerik terbaca dalam rentang hijau. Validasi terhadap RKAP/RAS yang berlaku."
        else:
            field={"target_unit":"unit","measurement_method":"method","classification":"classification","evidence":"evidence"}.get(k)
            if field in proposed:
                hint="Usulan PRISMA (konfirmasi BPO/MRK): "+proposed[field]+"."
                if k=="classification":hint+=" "+a["note"]
            elif k=="measurement_method":
                hint="Tentukan cara hitung untuk indikator ini: definisi objek, populasi, periode, pembilang/penyebut bila relevan, pengecualian dan perlakuan data kosong. Formula belum cukup jelas untuk diusulkan."
            elif k=="target_unit":hint="Tentukan satuan berdasarkan definisi dan ambang sumber; belum cukup bukti untuk mengusulkan satuan."
            elif k=="target":hint="Tetapkan target dari RKAP/kontrak/RAS yang berlaku atau dokumentasikan bila tidak relevan. "+hint+" PRISMA tidak menetapkan target numerik otomatis."
        c["hint"]=hint
    return checks
