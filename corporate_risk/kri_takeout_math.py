"""Exact hundredth-percent validation and distributions."""
from decimal import Decimal, InvalidOperation, localcontext, ROUND_FLOOR

def distribute(rows,mode,manual=None):
    if not rows:raise ValueError("Kelompok tidak memiliki indikator yang dipertahankan.")
    ids=[str(r.pk) for r in rows]
    if mode=="manual":
        if set(manual or {})!=set(ids):raise ValueError("Bobot harus diisi untuk seluruh indikator yang dipertahankan.")
        try:
            vals=[Decimal(str(manual[i]).strip().replace(",",".")) for i in ids]
            if any(not x.is_finite() or not 0<=x<=100 or x!=x.quantize(Decimal(".01")) for x in vals):raise ValueError
        except (InvalidOperation,ValueError):raise ValueError("Bobot manual 0–100 dengan maksimum dua desimal.")
        if sum(vals)!=100:raise ValueError("Total bobot harus tepat 100,00%.")
    elif mode in ("equal","proportional"):
        try:
            base=[Decimal(1) if mode=="equal" else Decimal(str((r.source_notes or {}).get("weight_pct"))) for r in rows]
            if any(not x.is_finite() or not 0<=x<=100 for x in base) or not sum(base):raise ValueError
        except (InvalidOperation,ValueError):raise ValueError("Bobot sumber proporsional tidak valid; gunakan merata atau manual.")
        with localcontext() as ctx:
            ctx.prec=80
            raw=[x*10000/sum(base) for x in base]
            cents=[int(x.to_integral_value(rounding=ROUND_FLOOR)) for x in raw]
            order=sorted(range(len(rows)),key=lambda i:(-(raw[i]-cents[i]),ids[i]))
            for i in order[:10000-sum(cents)]:cents[i]+=1
            vals=[Decimal(x)/100 for x in cents]
    else:raise ValueError("Metode bobot tidak valid.")
    return {i:format(x,".2f") for i,x in zip(ids,vals)}
