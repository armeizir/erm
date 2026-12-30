"""Draft proposals curated from the R7 Readiness export, never an approval."""
from functools import lru_cache
from pathlib import Path
import json

@lru_cache(maxsize=1)
def catalog():
    return json.loads(Path(__file__).with_name("kri_catalog_v27.json").read_text(encoding="utf-8"))

def norm(value):
    return " ".join(str(value or "").split())

def unit_norm(value):
    s=norm(value).casefold().replace(" ","")
    aliases={"x":"kali","rasio":"kali","bulan":"","%":"%","persen":"%"}
    # Count and time units are not interchangeable; avoid guessing.
    return aliases.get(s,s) if s!="bulan" else s

def matching(row):
    d=catalog()
    risk = getattr(row, "risk", None)
    summary = getattr(risk, "summary", None)
    if risk is None or summary is None:
        return None
    if not getattr(row, "code", None):
        return None
    if norm(getattr(summary, "judul", "")) != d["profile"]:
        return None
    entry=d["rows"].get(row.code)
    if not entry:
        return None
    if (norm(row.indicator)!=norm(entry["indicator"])
        or str(row.risk.no_risiko)!=entry["risk"]
        or str(row.proposer)!=entry["bpo"]
        or str(row.domain)!=entry["domain"]):
        return None
    return entry

def enrich(row, original):
    result=dict(original)
    entry=matching(row)
    if not entry:
        return result
    from . import kri_takeout_state as take
    # Do not add new proposals while a Take Out is unresolved or approved.
    if take.blocked(row):
        return result
    notes=row.source_notes or {}
    keys={"classification":"classification_note","measurement_method":"measurement_method","target_unit":"target_unit"}
    for key, proposal in entry["proposals"].items():
        if str(notes.get(keys[key]) or "").strip():
            continue
        # Original engine has precedence for explicit source-derived units,
        # formulas and classifications. Never overwrite its suggestions.
        if key in result:
            continue
        result[key]=dict(proposal)
    return result
