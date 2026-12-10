"""Explicit grants do not grant Django permissions or access to source reports."""
import hashlib
import json
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.utils import timezone
from smt.models import Document
from .models import RiskAppetiteAuthorization as Authorization
from .models import RiskAppetiteAuthorizationEvent as Event


def json_data(value):
    return json.loads(json.dumps(value, cls=DjangoJSONEncoder))


def digest(value):
    return hashlib.sha256(json.dumps(json_data(value), sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def document_fingerprint(document):
    # Cover the evidence content, not just a mutable document ID/revision label.
    return digest({field.name: field.value_from_object(document) for field in document._meta.concrete_fields})


def check_actor(user, permission, group_ids=()):
    if not (user.is_active and user.is_staff and user.has_perm('risk_appetite.' + permission)):
        raise PermissionDenied
    from .views import owner_groups
    if group_ids and not user.is_superuser and not owner_groups(user).filter(pk__in=group_ids).exists():
        raise PermissionDenied


def check_document(doc, start, revision=None):
    if doc.status != 'active' or not doc.tanggal_berlaku or doc.tanggal_berlaku > start:
        raise ValidationError('Dokumen SMT harus aktif dan memiliki tanggal berlaku yang mencakup periode.')
    if revision is not None and doc.revisi != revision:
        raise ValidationError('Revisi dokumen SMT berubah; otorisasi baru diperlukan.')


def source_context(auth):
    if auth.kind != 'cross_unit' or not auth.source_id:
        return {}
    source = auth.source
    item = source.reassessment_item
    return json_data(dict(source_id=source.pk, risk_id=source.risiko_korporat_id, item_id=item.pk,
        provider_id=item.unit_bisnis_id, summary_id=item.summary_id, summary_owner=item.summary.unit_bisnis_id,
        year=item.summary.tahun, definition=item.key_risk_indicators, unit=item.unit_satuan_kri,
        direction=item.kri_threshold_direction, start=item.valid_from, end=item.valid_to))


def check_scope(auth):
    from django.contrib.auth.models import Group
    ids = [auth.owner_id] + ([auth.provider_id] if auth.provider_id else [])
    if Group.objects.filter(pk__in=ids, organization_unit_mappings__aktif=True).distinct().count() != len(ids):
        raise ValidationError('Unit otorisasi harus memiliki pemetaan organisasi aktif.')
    if auth.kind == 'cross_unit':
        item = auth.source.reassessment_item
        if (item.unit_bisnis_id != auth.provider_id or item.summary.unit_bisnis_id != auth.provider_id
                or not item.is_active or not (item.key_risk_indicators or '').strip()
                or item.summary.tahun != auth.start.year or auth.end.year != auth.start.year
                or auth.source.risiko_korporat.summary.tahun != auth.start.year
                or (item.valid_from and item.valid_from > auth.start)
                or (item.valid_to and item.valid_to < auth.end)
                or not auth.source.risiko_korporat.relasi_unit.filter(unit_bisnis_id=auth.owner_id).exists()):
            raise ValidationError('Sumber, owner resmi, tahun, atau masa berlaku KRI tidak sesuai.')


@transaction.atomic
def request_authorization(user, **data):
    check_actor(user, 'add_riskappetiteauthorization', [data['owner'].pk])
    auth = Authorization(**data, requester=user)
    auth.document = Document.objects.get(pk=auth.document_id)
    if (not auth.document.unit_pemilik.access_group_mappings.filter(group_id__in=user.groups.values('pk'), aktif=True).exists()
            and not user.has_perm('smt.view_document')):
        raise PermissionDenied('Izin baca dokumen korporat diperlukan.')
    auth.document_revision = auth.document.revisi
    auth.document_fingerprint = document_fingerprint(auth.document)
    auth.source_fingerprint = digest(source_context(auth)) if auth.kind == "cross_unit" else ""
    auth.full_clean()
    if not auth.evidence.strip() or not auth.rationale.strip():
        raise ValidationError('Referensi evidence dan alasan wajib diisi.')
    check_document(auth.document, auth.start)
    check_scope(auth)
    auth.save()
    Event.objects.create(authorization=auth, action='Requested', actor=user, evidence=auth.evidence,
                         snapshot={'authorization': json_data(Authorization.objects.filter(pk=auth.pk).values().get()),
                                   'source': source_context(auth),
                                   'document': json_data({f.name: f.value_from_object(auth.document) for f in auth.document._meta.concrete_fields})})
    return auth


def authorization_valid(auth, start, cutoff, *, historical=False):
    if not (auth.start <= start <= cutoff <= auth.end):
        return False
    try:
        # Always re-read the source: never authorize using a cached relation.
        auth = Authorization.objects.select_related('document', 'source__reassessment_item__summary',
            'source__risiko_korporat__summary').get(pk=auth.pk)
        check_document(auth.document, start, auth.document_revision)
        check_scope(auth)
    except ValidationError:
        return False
    if (document_fingerprint(auth.document) != auth.document_fingerprint
            or (auth.kind == "cross_unit" and digest(source_context(auth)) != auth.source_fingerprint)):
        return False
    events = list(auth.events.all())
    actions = {e.action: e for e in events}
    required = ['OwnerApproved'] + (['ProviderApproved'] if auth.kind == 'cross_unit' else [])
    if 'Requested' not in actions or 'Revoked' in actions or any(a not in actions for a in required):
        return False
    actors = [auth.requester_id] + [actions[a].actor_id for a in required]
    if len(actors) != len(set(actors)):
        return False
    return not historical or all(timezone.localtime(actions[a].created).date() <= cutoff for a in required)


@transaction.atomic
def decide_authorization(user, pk, action, evidence):
    auth = Authorization.objects.select_for_update().get(pk=pk)
    if action not in ('OwnerApproved', 'ProviderApproved', 'Revoked'):
        raise ValidationError('Aksi otorisasi tidak valid.')
    if action == 'ProviderApproved' and auth.kind != 'cross_unit':
        raise ValidationError('Otorisasi kebijakan tidak memiliki penyedia lintas unit.')
    document_groups = list(auth.document.unit_pemilik.access_group_mappings.filter(aktif=True).values_list('group_id', flat=True))
    if action == 'OwnerApproved' and auth.kind == 'corporate_policy':
        # A recipient unit cannot extend a corporate document's scope by itself.
        check_actor(user, 'approve_corporate_authorization', document_groups or [-1])
    else:
        groups = [auth.owner_id, auth.provider_id] if action == 'Revoked' else [auth.provider_id if action == 'ProviderApproved' else auth.owner_id]
        if action == 'Revoked' and auth.kind == 'corporate_policy':
            groups += document_groups
        check_actor(user, 'revoke_authorization' if action == 'Revoked' else 'approve_authorization', groups)
    if auth.events.filter(action__in=[action, 'Revoked']).exists():
        raise ValidationError('Keputusan sudah tercatat atau otorisasi telah dicabut.')
    if user.pk == auth.requester_id or (action != 'Revoked' and auth.events.filter(
            actor=user, action__in=['OwnerApproved', 'ProviderApproved']).exists()):
        raise PermissionDenied('Pengusul dan setiap penyetuju harus berbeda.')
    if not (evidence or '').strip() or len(evidence) > 2000:
        raise ValidationError('Evidence keputusan wajib diisi (maksimal 2000 karakter).')
    if action != 'Revoked':
        check_document(auth.document, auth.start, auth.document_revision)
        check_scope(auth)
        if (document_fingerprint(auth.document) != auth.document_fingerprint or auth.end < timezone.localdate()
                or (auth.kind == 'cross_unit' and digest(source_context(auth)) != auth.source_fingerprint)):
            raise ValidationError('Evidence berubah atau masa berlaku telah berakhir.')
    return Event.objects.create(authorization=auth, actor=user, action=action, evidence=evidence.strip(),
        snapshot={'authorization': auth.pk, 'document_fingerprint': auth.document_fingerprint,
                  'prior_events': list(auth.events.values_list('pk', flat=True))})


def policy_authorization(version, start, cutoff, *, historical=False, strict=False):
    doc = Document.objects.get(pk=version.document_id)
    own = doc.unit_pemilik.access_group_mappings.filter(group_id=version.statement.owner_id, aktif=True).exists()
    if own:
        if strict:
            check_document(doc, start, version.document_revision)
        return None
    for auth in Authorization.objects.filter(kind='corporate_policy', owner_id=version.statement.owner_id,
            document_id=version.document_id, document_revision=version.document_revision):
        if authorization_valid(auth, start, cutoff, historical=historical):
            return auth
    raise ValidationError('Otorisasi kebijakan korporat yang berlaku belum tersedia.')


def cross_unit_authorization(version, source, start, cutoff, *, historical=False):
    item = source.reassessment_item
    owner = version.statement.owner_id
    if item.unit_bisnis_id == owner and item.summary.unit_bisnis_id == owner:
        return None
    for auth in Authorization.objects.filter(kind='cross_unit', owner_id=owner, source=source,
                                             provider_id=item.unit_bisnis_id):
        if authorization_valid(auth, start, cutoff, historical=historical):
            return auth
    raise ValidationError('Otorisasi indikator lintas unit yang berlaku belum tersedia.')
