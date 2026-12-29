"""Pure decimal threshold simulation. Never writes or sends data."""
from decimal import Decimal, InvalidOperation, ROUND_CEILING, ROUND_FLOOR, localcontext
import re

COLORS=("Aman","Hati-hati","Bahaya")
NUM=r"[+-]?\d{1,15}(?:[.,]\d{1,8})?"
class SimError(ValueError):pass

def parse_number(raw):
    s=str(raw).strip()
    if not re.fullmatch(NUM,s):raise SimError("Gunakan angka tanpa pemisah ribuan (desimal maksimal 8 digit).")
    if re.fullmatch(r"[+-]?[1-9]\d{0,2}[.,]\d{3}",s):
        raise SimError("Angka ambigu antara desimal dan ribuan; tulis tanpa pemisah ribuan atau gunakan empat digit desimal.")
    v=Decimal(s.replace(",","."))
    if not v.is_finite():raise SimError("Angka tidak valid.")
    return v

def unit_key(x):
    v=" ".join(str(x or "").casefold().split())
    return "%" if v in ("persen","percentage","%") else v

def parse_rule(raw,unit):
    s=str(raw or "").strip().replace("≥",">=").replace("≤","<=").replace("–","-").replace("—","-").replace("−","-")
    # Strip only exact, explicitly confirmed unit suffix; allow suffix on both endpoints.
    u=unit_key(unit)
    if not u:raise SimError("Konfirmasi satuan (mis. %, hari, kali).")
    pattern=re.escape(u)
    if u=="%":pattern=r"(?:%|persen|percentage)"
    s=re.sub(rf"(?<=\d)\s*(?:{pattern})(?=\s*(?:$|-|s\.d\.|sampai|dan\b))","",s,flags=re.I)

    dual=re.fullmatch(
        rf"(>=|>)\s*({NUM})\s+dan\s+(<=|<)\s*({NUM})",
        s,flags=re.I
    )
    if dual:
        left,a,right,b=dual.groups()
        a,b=parse_number(a),parse_number(b)
        if a>=b:
            raise SimError("Rentang kosong atau terbalik.")
        return (a,left==">=",b,right=="<=")

    m=re.fullmatch(rf"(<=|>=|<|>|=)?\s*({NUM})",s)
    if m:
        op,x=m.groups();v=parse_number(x)
        if op=="<":return (None,False,v,False)
        if op=="<=":return (None,False,v,True)
        if op==">":return (v,False,None,False)
        if op==">=":return (v,True,None,False)
        return (v,True,v,True)
    m=re.fullmatch(rf"(>=|>)?\s*({NUM})\s*(?:-|s\.d\.|sampai)\s*(<=|<)?\s*({NUM})",s,flags=re.I)
    if m:
        left,a,right,b=m.groups();a,b=parse_number(a),parse_number(b)
        li=left!=">";ui=right!="<"
        if a>b or a==b and not(li and ui):raise SimError("Rentang kosong atau terbalik.")
        return (a,li,b,ui)
    raise SimError("Format atau satuan tidak dikenali; jangan gunakan hasil otomatis untuk ambang kualitatif/kompleks.")

def match(rule,x):
    lo,li,hi,ui=rule
    return (lo is None or x>lo or x==lo and li) and (hi is None or x<hi or x==hi and ui)

def classify(rules,x):
    hits=[COLORS[i] for i,r in enumerate(rules) if match(r,x)]
    if len(hits)==1:return hits[0],hits
    return ("Celah" if not hits else "Tumpang tindih"),hits

def fmt(x):
    return format(x,"f")

def points(rules,lo,hi,integer):
    """Exact witness coverage for every interval partition within a finite domain."""
    boundaries=sorted({lo,hi,*[v for r in rules for v in (r[0],r[2]) if v is not None and lo<=v<=hi]})
    p=[]
    if integer:
        for b in boundaries:
            for v in (b.to_integral_value(rounding=ROUND_FLOOR)-1,b.to_integral_value(rounding=ROUND_FLOOR),
                      b.to_integral_value(rounding=ROUND_CEILING),b.to_integral_value(rounding=ROUND_CEILING)+1):
                if lo<=v<=hi:p.append(v)
        for a,b in zip(boundaries,boundaries[1:]):
            v=a.to_integral_value(rounding=ROUND_FLOOR)+1
            if a<v<b:p.append(v)
    else:
        p=boundaries+[(a+b)/2 for a,b in zip(boundaries,boundaries[1:])]
    return sorted(set(p))

def simulate(raw_rules,unit,domain_min,domain_max,mode,samples):
    if mode not in ("continuous","integer"):raise SimError("Pilih tipe nilai.")
    if len(raw_rules)!=3:raise SimError("Tiga ambang diperlukan.")
    integer=mode=="integer"
    lo,hi=parse_number(domain_min),parse_number(domain_max)
    if lo>=hi:raise SimError("Minimum domain harus lebih kecil dari maksimum.")
    if integer and (lo!=lo.to_integral_value() or hi!=hi.to_integral_value()):raise SimError("Domain bilangan bulat harus bulat.")
    rules=[]
    for label,raw in zip(COLORS,raw_rules):
        try:rules.append(parse_rule(raw,unit))
        except SimError as exc:raise SimError(label+": "+str(exc)) from None
    with localcontext() as ctx:
        ctx.prec=40
        witnesses=[]
        for x in points(rules,lo,hi,integer):
            status,hits=classify(rules,x)
            witnesses.append(dict(value=fmt(x),status=status,hits=", ".join(hits)))
        errors=[r for r in witnesses if r["status"] in ("Celah","Tumpang tindih")]
        reached={r["status"] for r in witnesses}
        missing=[c for c in COLORS if c not in reached]
        # Detect a color that only matches conflicting values as well.
        rows=[]
        for idx,line in enumerate(str(samples or "").splitlines(),1):
            if not line.strip():continue
            if len(rows)>=100:raise SimError("Maksimum 100 nilai simulasi.")
            parts=line.split(";")
            if len(parts)>2:raise SimError(f"Baris {idx}: format nilai atau label;nilai.")
            label=parts[0].strip()[:80] if len(parts)==2 else f"Data {idx}"
            try:x=parse_number(parts[-1])
            except SimError as exc:raise SimError(f"Baris {idx}: {exc}") from None
            if x<lo or x>hi or integer and x!=x.to_integral_value():
                rows.append(dict(label=label,value=fmt(x),status="Di luar domain",hits=""))
                continue
            status,hits=classify(rules,x)
            rows.append(dict(label=label,value=fmt(x),status=status,hits=", ".join(hits)))
    counts={k:sum(r["status"]==k for r in rows) for k in (*COLORS,"Celah","Tumpang tindih","Di luar domain")}
    return dict(witnesses=witnesses,errors=errors,missing=missing,rows=rows,counts=counts,
                valid=not errors and not missing)
