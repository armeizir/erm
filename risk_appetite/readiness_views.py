"""Read-only readiness audit, deliberately restricted to active staff superusers."""
from collections import defaultdict
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseBadRequest, HttpResponseNotAllowed
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from corporate_risk.models import RiskMetric
from risk.models import KategoriRisiko, TaksonomiT3, ProfilRisikoKorporatItem, ProfilRisikoKorporatSumber
from smt.models import Document
from .views import page, owner_groups
from .models import RiskAppetiteMapping
from .evaluation_services import evaluation_period, policy_ready
from .mapping_services import metric_preview, mrr_preview, period_end
from .evaluation_logic import decimal_value


def numeric_ready(preview):
    try:
        decimal_value(preview.get('value'))
    except ValueError:
        return False
    return True


def inventory(user, start, cutoff, today):
    if not (user.is_active and user.is_staff and user.is_superuser):
        raise PermissionDenied
    closed = cutoff == period_end(start) and cutoff < today
    risks = list(ProfilRisikoKorporatItem.objects.filter(summary__tahun=start.year).select_related(
        'summary', 'kategori_risiko', 'taksonomi_t3').order_by('summary_id', 'no_item', 'pk'))
    ids = [r.pk for r in risks]
    groups = dict(owner_groups(user).values_list('pk', 'name'))
    owners = defaultdict(set)
    for rid, gid in ProfilRisikoKorporatItem.objects.filter(pk__in=ids, relasi_unit__unit_bisnis__in=groups).values_list('pk','relasi_unit__unit_bisnis_id'):
        owners[rid].add(gid)
    docs = list(Document.objects.filter(status='active').select_related('unit_pemilik').order_by('pk'))
    scopes = defaultdict(set)
    for doc in docs:
        if doc.unit_pemilik_id:
            scopes[doc.pk].update(doc.unit_pemilik.access_group_mappings.filter(aktif=True).values_list('group_id',flat=True))
    from .models import RiskAppetiteAuthorization
    from .authorization_services import authorization_valid
    cross_owners = defaultdict(set)
    for auth in RiskAppetiteAuthorization.objects.filter(owner_id__in=groups):
        if authorization_valid(auth, start, cutoff):
            if auth.kind == 'corporate_policy':
                scopes[auth.document_id].add(auth.owner_id)
            else:
                cross_owners[auth.source_id].add(auth.owner_id)
    mapped = defaultdict(set)
    effective = defaultdict(set)
    for m in RiskAppetiteMapping.objects.filter(risk_id__in=ids,version__year=start.year).select_related('version'):
        mapped[m.risk_id].add(m.version_id)
        if closed and policy_ready(m.version,start,cutoff):
            effective[m.risk_id].add(m.version_id)
    sources = defaultdict(list)
    def add(rid, kind, sid, name, unit, direction, eligible, preview):
        doc_ids = [d.pk for d in docs if scopes[d.pk] & eligible]
        dated = [d.pk for d in docs if d.pk in doc_ids and d.tanggal_berlaku and d.tanggal_berlaku <= start]
        sources[rid].append(dict(kind=kind, sid=sid, name=name, unit=unit, direction=direction,
            owners=', '.join(sorted(groups[g] for g in eligible)), owner_ok=bool(eligible),
            docs=len(doc_ids), dated_docs=len(dated), numeric=numeric_ready(preview),
            preview_status=preview.get('status','Belum ada data')))
    for m in RiskMetric.objects.filter(corporate_risk_item_id__in=ids,is_active=True).order_by('pk'):
        p = metric_preview(user,m,start,cutoff) if closed else {'status':'Bulan belum ditutup'}
        add(m.corporate_risk_item_id,'Metric',m.pk,m.name,m.unit,m.direction,owners[m.corporate_risk_item_id],p)
    for s in ProfilRisikoKorporatSumber.objects.filter(risiko_korporat_id__in=ids,
            reassessment_item__summary__tahun=start.year,reassessment_item__is_active=True).select_related('reassessment_item__summary').order_by('pk'):
        i = s.reassessment_item
        eligible = owners[s.risiko_korporat_id] & {i.unit_bisnis_id} if i.unit_bisnis_id == i.summary.unit_bisnis_id else set()
        eligible |= owners[s.risiko_korporat_id] & cross_owners[s.pk]
        if not closed:
            p={'status':'Bulan belum ditutup'}
        elif (i.valid_from and i.valid_from > start) or (i.valid_to and i.valid_to < cutoff):
            p={'status':'Masa berlaku KRI tidak mencakup bulan penuh'}
        else:
            p=mrr_preview(user,s,start,cutoff)
        add(s.risiko_korporat_id,'KRI',s.pk,i.key_risk_indicators,i.unit_satuan_kri,i.kri_threshold_direction,eligible,p)
    rows = [dict(risk=r,category_ok=bool(r.kategori_risiko_id and r.kategori_risiko.aktif),
            taxonomy_ok=bool(r.taksonomi_t3_id and r.taksonomi_t3.aktif),
            objective_ok=bool((r.sasaran_korporat or '').strip()), sources=sources[r.pk],
            mapping_count=len(mapped[r.pk]), effective_count=len(effective[r.pk])) for r in risks]
    all_sources = [s for r in rows for s in r['sources']]
    return dict(rows=rows,total=len(rows), category_count=sum(r['category_ok'] for r in rows),
        taxonomy_count=sum(r['taxonomy_ok'] for r in rows), candidate_count=len(all_sources),
        eligible_count=sum(s['owner_ok'] for s in all_sources), numeric_count=sum(s['numeric'] for s in all_sources),
        scope_count=sum(bool(s['docs']) for s in all_sources), dated_scope_count=sum(bool(s['dated_docs']) for s in all_sources),
        closed=closed, docs=docs, categories=KategoriRisiko.objects.filter(aktif=True),
        taxonomies=TaksonomiT3.objects.filter(aktif=True))


@permission_required('risk_appetite.view_riskappetiteversion', raise_exception=True)
def readiness(request):
    if not (request.user.is_active and request.user.is_staff and request.user.is_superuser):
        raise PermissionDenied
    if request.method not in ('GET','HEAD'):
        return HttpResponseNotAllowed(['GET','HEAD'])
    today=timezone.localdate()
    try:
        start,cutoff=evaluation_period(request.GET.get('period'),today)
    except (ValueError,OverflowError):
        return HttpResponseBadRequest('Periode tidak valid. Gunakan YYYY-MM, tidak di masa depan.')
    response=page(request,'readiness.html',title='RAF Data Readiness',period=start.strftime('%Y-%m'),
                  cutoff=cutoff,**inventory(request.user,start,cutoff,today))
    add_never_cache_headers(response)
    return response
