"""RAF 3A3A: proposal review only. No grants, policy activation, or DB writes."""
from collections import defaultdict
from django import forms
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseBadRequest, HttpResponseNotAllowed
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.utils.html import strip_tags
from django.views.decorators.csrf import csrf_protect
from risk.models import ProfilRisikoKorporatRelasiUnit, ProfilRisikoKorporatSumber
from smt.models import Document
from .views import page, owner_groups
from .evaluation_services import evaluation_period
from .mapping_services import period_end


def review_inventory(user, start, cutoff):
    if not (user.is_active and user.is_staff and user.is_superuser):
        raise PermissionDenied
    groups = dict(owner_groups(user).values_list('pk', 'name'))
    owners = defaultdict(dict)
    for risk_id, group_id, role in ProfilRisikoKorporatRelasiUnit.objects.filter(
            risiko_korporat__summary__tahun=start.year, unit_bisnis_id__in=groups).values_list(
            'risiko_korporat_id', 'unit_bisnis_id', 'role'):
        owners[risk_id][group_id] = role
    docs = list(Document.objects.filter(status='active').select_related('unit_pemilik').order_by('pk'))
    documents = []
    for doc in docs:
        scope = strip_tags(doc.ruang_lingkup or '').strip()
        documents.append(dict(doc=doc, scope=scope, scope_present=bool(scope),
            date_ok=bool(doc.tanggal_berlaku and doc.tanggal_berlaku <= start)))
    rows, pairs = [], {}
    sources = ProfilRisikoKorporatSumber.objects.filter(risiko_korporat__summary__tahun=start.year,
        reassessment_item__summary__tahun=start.year, reassessment_item__is_active=True).select_related(
        'risiko_korporat', 'reassessment_item__summary', 'reassessment_item__unit_bisnis').order_by('pk')
    for source in sources:
        item = source.reassessment_item
        linked = owners[source.risiko_korporat_id]
        if item.unit_bisnis_id in linked and item.unit_bisnis_id == item.summary.unit_bisnis_id:
            continue  # already same-unit candidate under RAF 2B
        valid_unit = item.unit_bisnis_id in groups and item.unit_bisnis_id == item.summary.unit_bisnis_id
        valid_period = (not item.valid_from or item.valid_from <= start) and (not item.valid_to or item.valid_to >= cutoff)
        valid_definition = bool((item.key_risk_indicators or '').strip())
        reasons = []
        if not valid_unit: reasons.append('Unit sumber tidak konsisten / tidak aktif')
        if not linked: reasons.append('Tidak ada owner resmi aktif')
        if not valid_period: reasons.append('Masa berlaku KRI tidak mencakup periode')
        if not valid_definition: reasons.append('Definisi KRI kosong')
        row = dict(source=source, item=item, owners=', '.join(groups[g]+' ('+role+')' for g,role in sorted(linked.items())),
            reasons=reasons, provider=groups.get(item.unit_bisnis_id, str(item.unit_bisnis)))
        rows.append(row)
        if not reasons:
            for gid,role in sorted(linked.items()):
                if gid != item.unit_bisnis_id:
                    pairs[f'{source.pk}:{gid}'] = dict(row=row, owner=groups[gid], owner_id=gid, role=role)
    return documents, rows, pairs


class ReviewForm(forms.Form):
    document = forms.ChoiceField(label='Dokumen SMT yang direview')
    pair = forms.ChoiceField(label='Sumber lintas unit dan calon risk owner', required=False)
    clause = forms.CharField(label='Klausul / halaman dasar cakupan (usulan)', max_length=1000, widget=forms.Textarea(attrs={'rows':2}))
    rationale = forms.CharField(label='Alasan kebutuhan dan rencana verifikasi', max_length=2000, widget=forms.Textarea(attrs={'rows':3}))

    def __init__(self, documents, pairs, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['document'].choices = [('', 'Pilih dokumen')] + [(str(d['doc'].pk), str(d['doc'])) for d in documents]
        self.fields['pair'].choices = [('', 'Review kebijakan saja')] + [(key, f"KRI #{p['row']['source'].pk} | {p['row']['source'].risiko_korporat.short_label} | {p['owner']} ← {p['row']['provider']}") for key,p in pairs.items()]


@permission_required('risk_appetite.view_riskappetiteversion', raise_exception=True)
@csrf_protect
def governance_review(request):
    if not (request.user.is_active and request.user.is_staff and request.user.is_superuser):
        raise PermissionDenied
    if request.method not in ('GET','HEAD','POST'):
        return HttpResponseNotAllowed(['GET','HEAD','POST'])
    today = timezone.localdate()
    try:
        start, cutoff = evaluation_period(request.GET.get('period'), today)
    except (ValueError, OverflowError):
        return HttpResponseBadRequest('Periode tidak valid.')
    docs, rows, pairs = review_inventory(request.user,start,period_end(start))
    form = ReviewForm(docs,pairs,request.POST if request.method=='POST' else None)
    proposal = None
    status = 200
    if request.method=='POST':
        if form.is_valid():
            data = form.cleaned_data
            doc = next(d for d in docs if str(d['doc'].pk)==data['document'])
            proposal = dict(document=doc, pair=pairs.get(data['pair']), clause=data['clause'], rationale=data['rationale'])
        else:
            status = 400
    response = page(request,'governance_review.html', title='RAF Corporate Policy & Cross-unit Review',
        period=start.strftime('%Y-%m'), cutoff=cutoff, documents=docs, rows=rows, pair_count=len(pairs), form=form, proposal=proposal)
    response.status_code = status
    add_never_cache_headers(response)
    return response
