"""Official BI endpoint only; bounded, fail-closed XML parsing."""
from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import xml.etree.ElementTree as ET
from urllib import request,error

URL='https://www.bi.go.id/biwebservice/wskursbi.asmx/getSubKursJisdor1'
MAX_BYTES=1024*1024
class FXFeedError(Exception):pass
class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None

def parse_jisdor(raw,today):
    if b'\x00' in raw or len(raw)>MAX_BYTES or b'<!DOCTYPE' in raw.upper() or b'<!ENTITY' in raw.upper():raise FXFeedError('XML sumber ditolak.')
    try:root=ET.fromstring(raw)
    except ET.ParseError:raise FXFeedError('Respons BI bukan XML kurs yang valid.') from None
    candidates=[]
    for element in root.iter():
        fields={c.tag.rsplit('}',1)[-1].lower():(c.text or '').strip() for c in element}
        # BI DataSet publishes JISDOR through the subkursasing row schema.
        if not {'tgl_subkursasing','jual_subkursasing','mts_subkursasing'} <= fields.keys():continue
        if fields['mts_subkursasing'].upper()!='USD':continue
        try:
            day=date.fromisoformat(fields['tgl_subkursasing'][:10])
            rate=Decimal(fields['jual_subkursasing'])
            if not rate.is_finite() or rate<=0 or rate>=Decimal('1000000000000') or day>today or rate!=rate.quantize(Decimal('0.000001')):raise ValueError
        except (ValueError,InvalidOperation):raise FXFeedError('Tanggal atau nilai JISDOR USD tidak valid.') from None
        candidates.append((day,rate))
    if not candidates:raise FXFeedError('Struktur data JISDOR USD tidak dikenali; tidak memakai angka tebakan.')
    latest=max(d for d,r in candidates)
    rates={r for d,r in candidates if d==latest}
    if len(rates)!=1:raise FXFeedError('Publikasi JISDOR terakhir ambigu.')
    return latest,rates.pop(),hashlib.sha256(raw).hexdigest()

def fetch_jisdor(today):
    req=request.Request(URL,headers={'Accept':'application/xml','User-Agent':'PRISMA-EWS/1.0'})
    try:
        with request.build_opener(NoRedirect()).open(req,timeout=20) as response:
            raw=response.read(MAX_BYTES+1)
    except error.HTTPError as exc:
        raise FXFeedError('Layanan BI mengembalikan HTTP '+str(exc.code)+'. Tidak ada kurs baru yang dipakai.') from None
    except Exception as exc:
        raise FXFeedError('Pengambilan JISDOR gagal ('+type(exc).__name__+').') from None
    return parse_jisdor(raw,today)
