"""Read-only adapters for existing corporate risk data."""
from collections import Counter
from hashlib import sha256
import json
from django.apps import apps
from .profile_visuals import VISUAL_SOURCES, build_visual_rows

# Stable keys bound to allowed section codes.
SOURCES = {
    'register': ('Daftar risiko dan taksonomi', ('2.2.1',)),
    'inherent': ('Penilaian risiko inheren', ('2.2.2','2.4.1')),
    'priority': ('Matriks level inheren tercatat', ('2.3.1',)),
    'residual': ('Penilaian risiko residual', ('2.4.2',)),
    'kri_summary': ('Jumlah draft KRI per risiko', ('2.4.4',)),
    'inherent_justification': (
        'Penilaian inheren dan justifikasi',
        ('2.2.2',),
    ),
    **VISUAL_SOURCES,
}

def val(value):
    if value is None or str(value).strip()=='':
        return 'Belum diisi'
    return str(value)

def score(value):
    # A zero may be an initial placeholder; never infer the risk score.
    return '0 (konfirmasi)' if value==0 else val(value)

def label(r):
    return [val(r.no_risiko),val(r.peristiwa_risiko)]

def build_rows(profile, key):
    if key not in SOURCES:
        raise ValueError('Jenis data tidak dikenal.')
    Risk=apps.get_model('risk','ProfilRisikoKorporatItem')
    qs=Risk.objects.filter(summary=profile).order_by('no_risiko','pk')
    risks=list(qs)
    if not risks:
        raise ValueError('Profil yang dipilih belum memiliki data risiko.')
    if key in VISUAL_SOURCES:
        return build_visual_rows(profile,key,risks)
    if key=='inherent_justification':
        from .inherent_assessment import build_justification_rows
        rows=build_justification_rows(risks)
    elif key=='register':
        rows=[['No.','Peristiwa Risiko','Kategori Risiko','Taksonomi T3','Status sumber']]
        rows.extend(label(r)+[val(r.kategori_risiko),val(r.taksonomi_t3),val(r.status)] for r in risks)
    elif key in ('inherent','priority'):
        rows=[['No.','Peristiwa Risiko','Kemungkinan inheren','Dampak inheren','Level inheren tercatat','Status sumber']]
        rows.extend(label(r)+[score(r.kemungkinan),score(r.dampak),score(r.level_risiko),val(r.status)] for r in risks)
    elif key=='residual':
        rows=[['No.','Peristiwa Risiko','Kemungkinan residual','Dampak residual','Level residual tercatat','Status sumber']]
        rows.extend(label(r)+[score(r.residual_kemungkinan),score(r.residual_dampak),score(r.residual_level_risiko),val(r.status)] for r in risks)
    else:
        KRI=apps.get_model('corporate_risk','CorporateKRIDraft')
        counts=Counter(KRI.objects.filter(risk__summary=profile).values_list('risk_id',flat=True))
        rows=[['No.','Peristiwa Risiko','Jumlah draft KRI tercatat*']]
        rows.extend(label(r)+[str(counts[r.pk])] for r in risks)
        rows.append(['','TOTAL',str(sum(counts.values()))])
    if len(rows)>100 or any(len(c)>2000 for r in rows for c in r):
        raise ValueError('Data melebihi batas blok. Perlu pembagian tabel; isi tidak dipotong.')
    return rows

def fingerprint(profile,key,rows,style=None):
    data={
        'profile_id':profile.pk,
        'profile_title':profile.judul,
        'year':profile.tahun,
        'key':key,
        'rows':rows,
    }
    if style is not None:
        data['style']=style
    raw=json.dumps(
        data,
        ensure_ascii=False,
        sort_keys=True,
        separators=(',',':'),
    ).encode()
    return sha256(raw).hexdigest()
