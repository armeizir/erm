"""Cash-flow sensitivity, not a prediction of FX or an accounting loss."""
from datetime import date,timedelta
from decimal import Decimal,InvalidOperation
from django.utils import timezone
from .ews_fx_models import EWSFXPosition,EWSFXQuote,EWSFXFeed,EWSFXAIDraft
from .ews_services import digest

def fx_source_data(rule,today):
    data=dict(value=None,date=None,source_model='risk.EWSFXQuote',source_id=None,detail='',period='')
    position=EWSFXPosition.objects.filter(rule=rule).first()
    feed=EWSFXFeed.objects.select_related('quote').filter(name='jisdor').first()
    quote=feed.quote if feed else None
    if not position:data['detail']='Posisi USD belum diisi.';return data
    data['position']=dict(budget_rate=str(position.budget_rate),payables=str(position.uncovered_payables),
        receivables=str(position.uncovered_receivables),as_of=str(position.as_of),horizon_end=str(position.horizon_end),
        note=position.note,quote_max_age_days=position.quote_max_age_days,ai_enabled=position.ai_enabled)
    data['period']=f'{position.as_of} s.d. {position.horizon_end}'
    if quote:data.update(date=str(quote.date),source_id=quote.pk,rate=str(quote.rate),source_url=quote.source_url)
    if not position.note.strip() or not 1<=position.quote_max_age_days<=10:
        data['detail']='Dasar posisi atau umur maksimum kurs belum valid.';return data
    if rule.direction!='high' or rule.value_unit!=('%' if rule.source=='fx_deviation' else 'Rp') or rule.warning<=0 or rule.critical<=rule.warning:
        data['detail']='Arah, satuan atau ambang kurs tidak valid.';return data
    if not quote or not feed or not feed.healthy:
        data['detail']='Sumber kurs belum berhasil diperbarui.';return data
    if not feed.last_attempt or not timedelta(0)<=timezone.now()-feed.last_attempt<=timedelta(days=1):
        data['detail']='Jadwal pengambilan kurs belum berjalan dalam 24 jam.';return data
    if not 0<=(today-quote.date).days<=position.quote_max_age_days:
        data['detail']='Kurs melewati umur maksimum atau bertanggal masa depan.';return data
    if not 0<=(today-position.as_of).days<=rule.max_age_days or today>position.horizon_end:
        data['detail']='Posisi valas belum mutakhir atau horizon telah berakhir.';return data
    try:
        rate,budget=quote.rate,position.budget_rate
        pay,receive=position.uncovered_payables,position.uncovered_receivables
        if not all(v.is_finite() for v in (rate,budget,pay,receive)) or budget<=0 or rate<=0 or min(pay,receive)<0:raise InvalidOperation
        net=pay-receive
        impact=max((rate-budget)*net,Decimal(0))
        deviation=max((rate-budget)/budget*100*(1 if net>0 else -1 if net<0 else 0),Decimal(0))
        value=deviation if rule.source=='fx_deviation' else impact
        data.update(value=str(value),net_usd=str(net),adverse_deviation_pct=str(deviation),estimated_impact_rp=str(impact),
            detail='Sensitivitas arus kas terhadap kurs acuan pada posisi USD belum terlindungi; bukan kerugian akuntansi atau kurs eksekusi bank.')
    except (InvalidOperation,ZeroDivisionError):data['detail']='Angka posisi/kurs tidak valid.'
    return data

def number(value):
    return f'{Decimal(str(value)):,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')

def add_fx_body(rule,snapshot):
    d=snapshot['source_data']
    if d.get('value') is not None:
        snapshot['body']=snapshot['body'].replace('Nilai: '+d['value']+' '+rule.value_unit, 'Nilai: '+number(d['value'])+' '+rule.value_unit)
        snapshot['body']+='\n\nRincian posisi USD:\n'+ '\n'.join([
            'Kurs JISDOR (Rp/USD): '+number(d['rate']), 'Sumber: '+d['source_url'],
            'Kurs acuan anggaran: '+number(d['position']['budget_rate']),
            'Kewajiban belum terlindungi USD: '+number(d['position']['payables']),
            'Penerimaan belum terlindungi USD: '+number(d['position']['receivables']),
            'Posisi neto USD: '+number(d['net_usd']),
            'Deviasi merugikan (%): '+number(d['adverse_deviation_pct']),
            'Estimasi tambahan beban arus kas (Rp): '+number(d['estimated_impact_rp']),
            'Dasar posisi/netting: '+d['position']['note'],d['detail']])
    return snapshot

def add_saved_ai(rule,snapshot):
    if not snapshot['source_data'].get('position',{}).get('ai_enabled'):return snapshot
    draft=EWSFXAIDraft.objects.filter(rule=rule,base_digest=digest(snapshot)).first()
    if draft:
        snapshot['ai']=dict(provider='gemini',model=draft.model,text=draft.text)
        snapshot['body']+='\n\nUsulan AI untuk diperiksa Pairing Officer:\n'+draft.text
    return snapshot
