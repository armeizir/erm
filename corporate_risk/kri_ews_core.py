"""Exact KRI color mapping, no reimplementation of threshold semantics."""
from decimal import Decimal
from .kri_simulator import simulate,parse_rule
from .kri_monitoring_core import value_status,periods

LEVEL={"Aman":"normal","Hati-hati":"watch","Bahaya":"critical"}

def markers(config):
    """Legacy EWS marker fields only. Exact inclusivity remains in BA rules."""
    rules=config["rules"];unit=config["unit"]
    result=simulate(rules,unit,config["low"],config["high"],config["mode"],"")
    if not result["valid"]:raise ValueError("Threshold BA tidak valid.")
    order=[]
    for p in result["witnesses"]:
        if not order or order[-1]!=p["status"]:order.append(p["status"])
    green,_,red=[parse_rule(x,unit) for x in rules]
    if order==["Aman","Hati-hati","Bahaya"]:
        direction,warning,critical="high",green[2],red[0]
    elif order==["Bahaya","Hati-hati","Aman"]:
        direction,warning,critical="low",green[0],red[2]
    else:raise ValueError("Integrasi EWS tahap ini hanya untuk tiga zona monotonic.")
    if warning is None or critical is None or (direction=="high" and warning>=critical) or (direction=="low" and warning<=critical):
        raise ValueError("Batas transisi belum dapat dipetakan pada EWS.")
    if any(v!=v.quantize(Decimal("0.0001")) for v in (warning,critical)):
        raise ValueError("Batas EWS maksimal empat desimal; jangan membulatkan.")
    return direction,warning,critical

def mapped_level(config,value):
    return LEVEL[value_status(config,value)[1]]

def latest_closed(config,start,today):
    return next(((a,b) for a,b in reversed(list(periods(start,config["frequency"],today))) if b<today),None)
