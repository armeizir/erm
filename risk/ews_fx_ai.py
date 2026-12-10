"""Optional qualitative Gemini draft. Never grants approval or sends email."""
import json,re
from urllib.parse import urlsplit,quote
from urllib import request
from .ews_fx_feed import NoRedirect
from django.db import transaction
from .ews_models import EWSRule
from .ews_fx_models import EWSFXPosition,EWSFXAIDraft
from .ews_services import snapshot_for,digest,classify
from decimal import Decimal

class FXAIError(Exception):pass

def validate_ai(raw):
    try:data=json.loads(raw)
    except (ValueError,TypeError):raise FXAIError('Respons AI bukan JSON yang valid.') from None
    if not isinstance(data,dict) or set(data)!={'analysis','actions'}:raise FXAIError('Struktur AI tidak valid.')
    analysis=data['analysis'];actions=data['actions']
    if not isinstance(analysis,str) or not analysis.strip() or not isinstance(actions,list) or not 1<=len(actions)<=4:raise FXAIError('Isi AI tidak lengkap.')
    if not all(isinstance(v,str) and v.strip() for v in actions):raise FXAIError('Usulan tindak lanjut tidak valid.')
    text=analysis.strip()+'\n'+'\n'.join('- '+v.strip() for v in actions)
    if len(text)>1800 or re.search(r'\d|%|https?://|<|>',text):raise FXAIError('Narasi AI memuat angka/tautan/markup atau terlalu panjang; tidak digunakan.')
    return text

def _request_gemini(config,prompt):
    model=(config.ai_model or '').strip()
    if not re.fullmatch(r'[A-Za-z0-9._-]{1,120}',model):raise FXAIError('Nama model Gemini belum valid.')
    endpoint=(config.ai_base_url or 'https://generativelanguage.googleapis.com/v1beta').rstrip('/')+'/models/'+quote(model,safe='')+':generateContent'
    payload={'contents':[{'role':'user','parts':[{'text':prompt}]}],
        'generationConfig':{'temperature':float(config.ai_temperature or 0.2),'maxOutputTokens':2048,'responseMimeType':'application/json'}}
    try:
        key=config.runtime_ai_api_key
        if not isinstance(key,str) or not key.strip():raise ValueError
        req=request.Request(endpoint,data=json.dumps(payload).encode(),method='POST',
            headers={'x-goog-api-key':key.strip(),'Content-Type':'application/json'})
        with request.build_opener(NoRedirect()).open(req,timeout=30) as response:
            raw=response.read(65537)
        if len(raw)>65536:raise ValueError
        data=json.loads(raw);candidate=data['candidates'][0]
        if candidate.get('finishReason')!='STOP':raise ValueError
        return ''.join(p.get('text','') for p in candidate.get('content',{}).get('parts',[]) if not p.get('thought'))
    except Exception:raise FXAIError('Respons Gemini gagal, timeout, atau tidak lengkap; tidak ada secret ditampilkan.') from None

def generate_fx_draft(rule):
    position=EWSFXPosition.objects.filter(rule=rule,ai_enabled=True).first()
    if not position or not rule.active:return False
    base=snapshot_for(rule,include_ai=False)
    if base['source_data']['value'] is None or base['level']=='normal':return False
    key=digest(base)
    if EWSFXAIDraft.objects.filter(rule=rule,base_digest=key).exists():return False
    from .models import AppSetting
    config=AppSetting.get_solo()
    if not config.ai_aktif or config.ai_provider!='gemini' or not config.ai_api_key:raise FXAIError('Gemini PRISMA belum aktif atau belum lengkap.')
    try:
        url=urlsplit(config.ai_base_url or 'https://generativelanguage.googleapis.com/v1beta')
        valid=(url.scheme=='https' and url.hostname=='generativelanguage.googleapis.com'
            and url.port in (None,443) and not (url.username or url.password or url.query or url.fragment))
    except ValueError:valid=False
    if not valid:raise FXAIError('Alamat Gemini bukan endpoint resmi yang diizinkan.')
    # Recipient email, user names, secrets and free-text position notes are not sent.
    data=base['source_data']
    facts={k:data[k] for k in ('rate','date','net_usd','adverse_deviation_pct','estimated_impact_rp')}
    prompt=('Susun usulan kualitatif EWS risiko USD/IDR dalam Bahasa Indonesia. '
        'Keluarkan JSON tepat {"analysis":"...","actions":["..."]}. '
        'Jangan tulis angka, persentase, tanggal, status risiko, URL, HTML, atau sebab pasar yang tidak dibuktikan. '
        'Jangan meramalkan kurs atau memerintahkan transaksi. '
        'Jelaskan sensitivitas posisi neto terhadap kurs acuan dan usulkan validasi posisi, '
        'evaluasi jadwal arus kas dan koordinasi fungsi terkait. Semua usulan diperiksa Pairing Officer. '
        'Angka ditampilkan terpisah oleh PRISMA. Fakta sistem: '+json.dumps(facts))
    try:text=validate_ai(_request_gemini(config,prompt))
    except FXAIError:raise
    except Exception:raise FXAIError('Layanan AI gagal; draf deterministik tetap tersedia untuk review.') from None
    with transaction.atomic():
        current=EWSRule.objects.select_for_update().get(pk=rule.pk)
        if not current.active or digest(snapshot_for(current,include_ai=False))!=key:raise FXAIError('Data berubah saat AI bekerja; usulan dibuang.')
        EWSFXAIDraft.objects.update_or_create(rule=current,defaults=dict(base_digest=key,text=text,model=(config.ai_model or '')[:150]))
    return True
