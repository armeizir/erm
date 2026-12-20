"""Read-only effective status, weights, and version gates. No mutation of source."""
from decimal import Decimal, InvalidOperation
import hashlib
import json

LABELS={"none":"Tidak diusulkan","pending":"Usul take out — menunggu MRK","clarification":"Klarifikasi BPO","approved":"Take out disetujui — nonaktif","rejected":"Take out ditolak — dipertahankan"}

def proposed(row):
    return bool((row.source_notes or {}).get("proposed_takeout"))

def event(row):
    if not proposed(row): return None
    if hasattr(row,"_meta") and not row.pk:return None
    rel=getattr(row,"takeout_events",None)
    return next(iter(rel.all()),None) if rel is not None else None

def state(row):
    if not proposed(row): return "none"
    e=event(row)
    return e.action if e and e.action!="resubmitted" else "pending"

def label(row): return LABELS[state(row)]
def excluded(row): return state(row)=="approved"
def unresolved(row): return state(row) in ("pending","clarification")
def blocked(row): return excluded(row) or unresolved(row)

def group_key(row):
    return json.dumps([row.risk_id,row.proposer,row.domain],ensure_ascii=False,separators=(",",":"))

def group_rows(row,lock=False):
    from .models import CorporateKRIDraft
    q=CorporateKRIDraft.objects.filter(risk_id=row.risk_id,proposer=row.proposer,domain=row.domain).order_by("pk")
    if lock:q=q.select_for_update()
    return list(q.prefetch_related("takeout_events"))

def source(row): return (row.source_notes or {}).get("weight_pct")

def membership(rows):
    return [dict(id=r.pk,code=r.code,event=getattr(event(r),"pk",None),state=state(r),source=source(r)) for r in sorted(rows,key=lambda r:r.pk)]

def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,default=str,separators=(",",":")).encode()).hexdigest()

def approval(row,rows=None):
    if not hasattr(row,"_meta") or not row.pk:return None,False
    from .kri_takeout_models import KRIWeightApproval
    a=KRIWeightApproval.objects.filter(group_key=group_key(row)).first()
    if not a:return None,False
    rows=group_rows(row) if rows is None else rows
    return a,a.signature==digest(membership(rows))

def effective(row):
    if excluded(row):return None
    a,valid=approval(row)
    return a.weights.get(str(row.pk)) if valid else source(row)

def exact(row):
    a,valid=approval(row)
    return None if valid or excluded(row) else (row.source_notes or {}).get("weight_exact")

def weight_error(row):
    if not hasattr(row,"_meta") or not row.pk:return ""
    a,valid=approval(row)
    if a and not valid:return "Pembobotan berubah; persetujuan bobot MRK harus diperbarui."
    if not a and row.agreement_items.exists():return ""  # historical BA remains untouched
    if not a and any(proposed(r) for r in group_rows(row)):
        return "Selesaikan keputusan take out dan persetujuan bobot kelompok oleh MRK."
    return ""

def marker(row):
    a,valid=approval(row)
    e=event(row)
    return [getattr(e,"pk",None),a.pk if valid else None] if e or valid else None
