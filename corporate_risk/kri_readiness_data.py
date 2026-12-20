"""Pure reporting and non-persistent weight proposals."""
from . import kri_takeout_state as take
from decimal import Decimal,InvalidOperation,localcontext,ROUND_FLOOR
from collections import Counter,defaultdict
import json
STATES=("Perlu dilengkapi","Perlu review","Siap review MRK")

def group_key(row):
    return json.dumps([row.risk_id,row.proposer,row.domain],ensure_ascii=False,separators=(",",":"))

def source_weight(row):
    try:
        d=Decimal(str((row.source_notes or {}).get("weight_pct")))
        return d if d.is_finite() and 0<=d<=100 else None
    except (InvalidOperation,ValueError,TypeError):return None

def group_report(items):
    groups={}
    for item in items:
        r=item["row"]
        g=groups.setdefault(group_key(r),dict(key=group_key(r),risk=str(r.risk.no_risiko),proposer=r.proposer,
            domain=r.domain,count=0,excluded=0,missing=0,total=Decimal(0),rows=[]))
        if take.blocked(r):
            g["excluded"]+=1;continue
        g["count"]+=1;g["rows"].append(r)
        try:
            d=Decimal(str(take.effective(r)))
            if not d.is_finite() or not 0<=d<=100:d=None
        except (InvalidOperation,ValueError,TypeError):d=None
        if d is None:g["missing"]+=1
        else:g["total"]+=d
    for g in groups.values():
        g["review"]=bool(any(take.weight_error(r) for r in g["rows"]) or g["missing"] or not g["count"] or abs(g["total"]-100)>Decimal(".01"))
        g["difference"]=g["total"]-100
        g["total_count"]=g["count"]+g["excluded"]
        g["bar"]=min(100,float(g["total"])/110*100)
    return list(groups.values())

def summary(items):
    items=[i for i in items if not take.excluded(i["row"])]
    states=Counter(i["quality"]["state"] for i in items)
    issues={};units={}
    for i in items:
        r=i["row"];q=i["quality"]
        u=units.setdefault(r.proposer,dict(proposer=r.proposer,total=0,ready=0,block=0,review=0,takeout=0))
        u["total"]+=1
        u["ready"]+=q["state"]==STATES[2]
        u["block"]+=q["state"]==STATES[0]
        u["review"]+=q["state"]==STATES[1]
        u["takeout"]+=take.unresolved(r)
        for c in q["checks"]:
            if c["state"]=="pass":continue
            item=issues.setdefault(c["key"],dict(key=c["key"],label=c["label"],block=0,review=0,total=0))
            item[c["state"]]+=1;item["total"]+=1
    for u in units.values():u["pct"]=round(u["ready"]*100/u["total"],1) if u["total"] else 0
    all_count=len(items);ready=states[STATES[2]]
    return dict(states=[dict(label=s,count=states[s]) for s in STATES],
        issues=sorted(issues.values(),key=lambda i:(-i["block"],-i["total"],i["label"])),
        units=sorted(units.values(),key=lambda i:i["proposer"]),total=all_count,ready=ready,
        takeout=sum(u["takeout"] for u in units.values()),ready_pct=round(100*ready/all_count,1) if all_count else 0)

def select(items,proposer="",risk="",domain="",state="",issue="",severity=""):
    return [i for i in items if (not proposer or i["row"].proposer==proposer)
        and (not risk or str(i["row"].risk_id)==risk) and (not domain or i["row"].domain==domain)
        and (not state or i["quality"]["state"]==state)
        and (not issue or any(c["key"]==issue and c["state"]!="pass" and (not severity or c["state"]==severity)
                              for c in i["quality"]["checks"]))]

def simulate_group(g,mode):
    rows=g["rows"]
    if not rows:raise ValueError("Tidak ada indikator yang dapat dihitung.")
    if mode not in ("equal","proportional"):raise ValueError("Metode simulasi tidak valid.")
    weights=[source_weight(r) for r in rows]
    if mode=="proportional" and (any(w is None for w in weights) or sum(weights)==0):
        raise ValueError("Bobot proporsional memerlukan semua bobot sumber valid dan total lebih dari nol.")
    base=weights if mode=="proportional" else [Decimal(1)]*len(rows)
    with localcontext() as c:
        c.prec=80
        total=sum(base)
        exact=[w*10000/total for w in base]
        cents=[int(v.to_integral_value(rounding=ROUND_FLOOR)) for v in exact]
        remainder=10000-sum(cents)
        if not 0<=remainder<len(rows)+1:raise ValueError("Presisi bobot tidak dapat dihitung.")
        order=sorted(range(len(rows)),key=lambda i:(-(exact[i]-cents[i]),str(rows[i].code),rows[i].pk))
        for i in order[:remainder]:cents[i]+=1
        result=[]
        for r,w,x in zip(rows,weights,cents):
            new=Decimal(x)/100
            result.append(dict(code=r.code,indicator=r.indicator,source=w,proposed=new,delta=new-w if w is not None else None))
    assert sum(r["proposed"] for r in result)==100
    return result
