"""Calendar and threshold calculations, no Django or I/O."""
from datetime import date,timedelta
from calendar import monthrange
from .kri_simulator import simulate,parse_number,SimError
START=date(2027,1,1);END=date(2027,12,31)
FREQUENCIES={"harian":"daily","mingguan":"weekly","bulanan":"monthly","triwulanan":"quarterly","semesteran":"semester","semester":"semester","tahunan":"annual"}
def frequency(value):return FREQUENCIES.get(str(value or "").strip().casefold())
def period(day,kind):
    if not START<=day<=END:raise ValueError("Tanggal harus berada pada tahun 2027.")
    if kind=="daily":return day,day
    if kind=="weekly":return max(START,day-timedelta(days=day.weekday())),min(END,day+timedelta(days=6-day.weekday()))
    n={"monthly":1,"quarterly":3,"semester":6,"annual":12}.get(kind)
    if not n:raise ValueError("Frekuensi belum didukung; perlu desain jadwal berbasis kejadian.")
    m=((day.month-1)//n)*n+1;last=m+n-1
    return date(2027,m,1),date(2027,last,monthrange(2027,last)[1])
def periods(start,kind,until=END):
    d=start
    while d<=min(until,END):
        a,b=period(d,kind)
        yield a,b
        d=b+timedelta(days=1)
def due_summary(start,kind,grace,today,latest):
    overdue=0;pending=0;complete=0;next_due=None
    for a,b in periods(start,kind):
        deadline=b+timedelta(days=grace)
        item=latest.get(a)
        if item=="verified":complete+=1
        elif item=="submitted":pending+=1
        elif deadline<today:overdue+=1
        elif next_due is None:next_due=deadline
    return dict(overdue=overdue,pending=pending,complete=complete,next_due=next_due)
def validate_threshold(rules,unit,low,high,mode):
    result=simulate(rules,unit,low,high,mode,"")
    if not result["valid"]:raise ValueError("Ambang tidak valid pada domain yang dipilih (celah/tumpang tindih atau warna tidak terjangkau). Gunakan Simulator Threshold.")
def value_status(config,raw):
    # Reject input that could inject multiple samples/labels.
    number=parse_number(raw)
    result=simulate(config["rules"],config["unit"],config["low"],config["high"],config["mode"],format(number,"f"))
    if not result["valid"] or len(result["rows"])!=1 or result["rows"][0]["status"] not in ("Aman","Hati-hati","Bahaya"):
        raise ValueError("Nilai tidak dapat diklasifikasikan secara tunggal atau berada di luar domain.")
    return format(number,"f"),result["rows"][0]["status"]
DEMO_CONFIG={"rules":[">=85%","80-<85%","<80%"],"unit":"%","low":"0","high":"100","mode":"continuous"}
def demo_rows():
    return [dict(period=p,value=v,status=value_status(DEMO_CONFIG,v)[1]) for p,v in (("Januari","87"),("Februari","83"),("Maret","78"))]
