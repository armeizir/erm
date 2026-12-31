"""Deterministic KRI quality checks. No writes, no operational assessment."""
from . import kri_takeout_state as take
from decimal import Decimal, InvalidOperation
import re

def norm(v):
    return " ".join(str(v or "").casefold().split())

def number(v):
    try:
        s=str(v).strip().replace(",",".")
        if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?",s):return None
        # Ambiguous thousands separators: require clarification.
        if re.fullmatch(r"[+-]?[1-9]\d{0,2}[.,]\d{3}",str(v).strip()):return None
        d=Decimal(s)
        return d if d.is_finite() else None
    except (InvalidOperation,ValueError):return None

def interval(v):
    """(lower, lower inclusive, upper, upper inclusive, suffix) for simple numeric rules."""
    s=str(v or "").strip().replace("≥",">=").replace("≤","<=").replace("–","-").replace("—","-").replace("−","-")
    # Only percent suffix or no suffix. Other textual units need human review.
    num=r"[+-]?\d+(?:[.,]\d+)?"

    # Explicit two-sided interval: lower AND upper.
    dual=re.fullmatch(
        rf"(>=|>)\s*({num})\s*(%)?\s+dan\s+(<=|<)\s*({num})\s*(%)?",
        s,re.I
    )
    if dual:
        lop,a,u,hop,b,w=dual.groups()
        a,b=number(a),number(b)
        if a is None or b is None or a>=b or u!=w:
            return None
        return (a,lop==">=",b,hop=="<=",u)

    m=re.fullmatch(rf"(<=|>=|<|>|=)?\s*({num})\s*(%)?",s)
    if m:
        op,x,suffix=m.groups();x=number(x)
        if x is None:return None
        if op in ("<","<="):return (None,False,x,op=="<=",suffix)
        if op in (">",">="):return (x,op==">=",None,False,suffix)
        return (x,True,x,True,suffix)
    m=re.fullmatch(rf"({num})\s*(%)?\s*(?:-|s\.d\.)\s*(<|<=)?\s*({num})\s*(%)?",s,re.I)
    if m:
        a,u,op,b,w=m.groups();a,b=number(a),number(b)
        if a is None or b is None or a>b or (a==b and op=="<"):return None
        return (a,True,b,op!="<",u or w)
    return None


def target_check(row):
    n = row.source_notes or {}
    value = n.get("target")

    target = interval(value)
    green = interval(getattr(row, "green", None))

    if (
        target and green
        and target[0] is not None
        and target[0] == target[2]
        and target[1] and target[3]
        and target[4] == green[4]
    ):
        x = target[0]
        lo, li, hi, ui, _ = green

        inside = (
            (lo is None or x > lo or (x == lo and li))
            and
            (hi is None or x < hi or (x == hi and ui))
        )

        return {
            "state": "pass" if inside else "review",
            "reason": "inside" if inside else "outside",
            "hint": "Pastikan target selaras dengan batas hijau.",
        }

    if value not in (None, ""):
        return {
            "state": "review",
            "reason": "manual",
            "hint": (
                "Target/ambang tidak dapat dibandingkan otomatis; "
                "periksa manual."
            ),
        }

    return {
        "state": "review",
        "reason": "missing",
        "hint": (
            "Tetapkan target atau konfirmasi target tidak relevan."
        ),
    }


def severity_checks(row,peers=()):
    n=row.source_notes or {}
    checks=[]
    def add(ik,label,state,hint):
        checks.append(dict(key=ik,label=label,state=state,hint=hint))
    for k,label,hint in (
        ("category","Kategori","Tentukan kategori risiko atau sumber risiko."),
        ("indicator","Indikator","Tulis indikator spesifik dan dapat diukur."),
        ("frequency","Frekuensi","Tentukan periode pemantauan."),
        ("pic","PIC","Tentukan penanggung jawab."),
        ("evidence","Sumber data","Tentukan laporan atau bukti yang dapat diverifikasi."),
    ):
        value=norm(getattr(row,k,None))
        add(k,label,"pass" if value and not (k=="evidence" and value.startswith("belum ditetapkan")) else "block",hint)
    for k,label,hint in (
        ("target_unit","Satuan","Lengkapi satuan pengukuran."),
        ("measurement_method","Metode","Lengkapi formula, populasi, pembilang/penyebut jika relevan, dan penanganan nilai kosong."),
    ):
        add(k,label,"pass" if norm(n.get(k)) else "block",hint)
    cls=norm(n.get("classification_note"))
    add("classification","Klasifikasi","pass" if cls in ("leading","lagging") else "review" if cls.startswith(("leading","lagging")) else "block",
        "Konfirmasi secara eksplisit Leading atau Lagging; judul sheet bukan verifikasi substansi.")
    add("risk","Relasi profil risiko","pass" if row.risk_id else "block","Hubungkan dengan peristiwa risiko; MRK tetap menilai relevansi substansi.")
    weight=take.effective(row)
    w=number(weight)
    # Imported repeating decimals are valid Decimal values even though parser
    # refuses ambiguous short thousands strings.
    try:
        w=Decimal(str(weight)) if weight not in (None,"") else None
        if w is not None and not w.is_finite():w=None
    except InvalidOperation:w=None
    add("weight","Bobot individu","pass" if w is not None and 0<=w<=100 else "block","Isi bobot 0–100%; kelompok pembobotan tetap perlu konfirmasi.")
    from .kri_inline_advice import threshold_check,enrich
    raw=[getattr(row,k,None) for k in ("green","yellow","red")]
    threshold_state,threshold_hint=threshold_check(row)
    if threshold_state == "block":
        from .kri_threshold_proposals import propose
        candidate = propose(row.green, row.yellow, row.red)
        if candidate and "Usulan untuk dibahas:" not in threshold_hint:
            threshold_hint += (
                " Rekomendasi batas yang tidak tumpang tindih: "
                "Hijau " + candidate["green"] +
                "; Kuning " + candidate["yellow"] +
                "; Merah " + candidate["red"] +
                ". Perlu konfirmasi BPO/MRK."
            )
    add("threshold","Ambang",threshold_state,threshold_hint)
    target_result = target_check(row)
    add("target","Target vs hijau",target_result["state"],target_result["hint"])
    others=[p.code for p in peers if p.pk!=row.pk and not take.excluded(p) and p.risk_id==row.risk_id and norm(p.indicator)==norm(row.indicator) and norm(row.indicator)]
    add("duplicate","Duplikasi teks","review" if others else "pass","Indikator sama persis: "+", ".join(others[:8]) if others else "Tidak ada duplikasi teks identik pada risiko ini; kemiripan substansi belum dinilai.")
    if take.unresolved(row):
        add("takeout","Usul takeout","block","Selesaikan keputusan takeout melalui MRK sebelum BA.")
    if not take.excluded(row) and take.weight_error(row):
        add("group_weight","Persetujuan bobot kelompok","block",take.weight_error(row))
    state="Perlu dilengkapi" if any(c["state"]=="block" for c in checks) else "Perlu review" if any(c["state"]=="review" for c in checks) else "Siap review MRK"
    passed=sum(c["state"]=="pass" for c in checks)
    enrich(row,checks)
    from .kri_metadata_proposals import propose as propose_metadata
    candidates = propose_metadata(
        row.indicator, row.green, row.yellow, row.red
    )
    for check in checks:
        candidate = candidates.get(check["key"])
        if candidate and check["state"] != "pass":
            check["hint"] += (
                " Usulan metadata: " + candidate["value"] +
                ". " + candidate["basis"] +
                " Perlu konfirmasi BPO/MRK."
            )
    return dict(checks=checks,state=state,passed=passed,total=len(checks),score=round(passed*100/len(checks)))

def groups(rows):
    result={}
    for r in rows:
        key=(r.risk_id,r.proposer,r.domain)
        g=result.setdefault(key,dict(risk=str(r.risk.no_risiko),proposer=r.proposer,domain=r.domain,count=0,excluded=0,total=Decimal(0),missing=0))
        n=r.source_notes or {}
        if take.blocked(r):
            g["excluded"]+=1;continue
        g["count"]+=1
        try:
            w=Decimal(str(take.effective(r)))
            if not w.is_finite() or not 0<=w<=100:raise InvalidOperation
            g["total"]+=w
        except (InvalidOperation,ValueError,TypeError):g["missing"]+=1
    for g in result.values():
        g["review"]=bool(g["missing"] or not g["count"] or abs(g["total"]-100)>Decimal("0.01"))
    return list(result.values())
