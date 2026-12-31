"""Transactional threshold approval using the existing PRISMA simulator."""

from copy import deepcopy
from decimal import Decimal
from urllib.parse import urlencode
from uuid import uuid4

from django.contrib import messages
from django.core import signing
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import DatabaseError, transaction
from django.http import HttpResponseBadRequest, HttpResponseNotAllowed
from django.shortcuts import redirect, render
from django.utils import timezone

from . import kri_target_apply as target
from . import kri_profile_scope as ps
from . import kri_kqr_views as kqr
from . import kri_takeout_state as take
from . import kri_batch_review as batch
from . import kri_batch_apply as existing

from .kri_inline_advice import threshold_check
from .kri_quality import target_check, interval
from .kri_simulator import simulate, parse_number, SimError


SALT = "prisma.kri.threshold.apply.v28d2"
MAX_AGE = 900
MAX_ITEMS = 20

DOMAIN_KEY = "threshold_domain_approval"

FIELDS = ("green", "yellow", "red")

DIRECTIONS = {
    "higher": ["Bahaya", "Hati-hati", "Aman"],
    "lower": ["Aman", "Hati-hati", "Bahaya"],
}


def permitted(admin, request):
    return target.permitted(admin, request)


def validate_target_domain(row, config):

    if not isinstance(config, dict):
        raise ValidationError("Metadata domain threshold tidak valid.")

    rules = [getattr(row, f) for f in FIELDS]

    unit = str(
        (row.source_notes or {}).get("target_unit") or ""
    ).strip()

    if (
        config.get("version") != 1
        or config.get("rules") != rules
        or config.get("unit") != unit
    ):

        raise ValidationError(
            "Threshold atau satuan berubah sejak persetujuan domain. "
            "Lakukan review threshold kembali."
        )

    raw_target = (row.source_notes or {}).get("target")

    if raw_target in (None, ""):
        return

    parsed = interval(raw_target)

    if (
        target_check(row)["reason"] != "inside"
        or not parsed
        or parsed[0] is None
        or parsed[0] != parsed[2]
    ):

        raise ValidationError(
            "Target yang telah tercatat harus selaras dengan hijau."
        )

    try:

        result = simulate(
            rules,
            unit,
            config["low"],
            config["high"],
            config["mode"],
            format(parsed[0], "f"),
        )

    except (ValueError, KeyError) as exc:

        raise ValidationError(
            f"Validasi domain target gagal: {exc}"
        ) from None

    if (
        not result["valid"]
        or len(result["rows"]) != 1
        or result["rows"][0]["status"] != "Aman"
    ):

        raise ValidationError(
            "Target berada di luar domain atau ambang hijau."
        )


def normalize(items):

    if not items or len(items) > MAX_ITEMS:

        raise ValidationError(
            "Pilih maksimal 20 KRI per batch threshold."
        )

    result = []

    for item in items:

        try:
            pk = int(item["pk"])
        except (ValueError, TypeError, KeyError):
            raise ValidationError("ID KRI tidak valid.") from None

        if pk <= 0:
            raise ValidationError("ID KRI tidak valid.")

        cleaned = {"pk": pk}

        for field, maximum in (
            ("green", 500),
            ("yellow", 500),
            ("red", 500),
            ("low", 32),
            ("high", 32),
            ("mode", 20),
            ("direction", 20),
            ("reference", 300),
        ):

            value = str(item.get(field) or "").strip()

            if not value or len(value) > maximum:

                raise ValidationError(
                    f"Field {field} wajib diisi, "
                    f"maksimal {maximum} karakter."
                )

            cleaned[field] = value

        if cleaned["mode"] not in ("continuous", "integer"):
            raise ValidationError("Tipe domain tidak valid.")

        if cleaned["direction"] not in DIRECTIONS:
            raise ValidationError("Arah indikator wajib dikonfirmasi.")

        result.append(cleaned)

    if len({i["pk"] for i in result}) != len(result):
        raise ValidationError("KRI terpilih tidak boleh ganda.")

    return sorted(result, key=lambda i: i["pk"])


def validate_candidate(row, item):

    obj = deepcopy(row)

    unit = str(
        (row.source_notes or {}).get("target_unit") or ""
    ).strip()

    if not unit:

        raise ValidationError(
            f"{row.code}: satuan pengukuran belum tersedia."
        )

    rules = [item[k] for k in FIELDS]

    try:

        result = simulate(
            rules,
            unit,
            item["low"],
            item["high"],
            item["mode"],
            "",
        )

    except (ValueError, SimError) as exc:

        raise ValidationError(
            f"{row.code}: {exc}"
        ) from None

    if not result["valid"]:

        raise ValidationError(
            f"{row.code}: terdapat celah, tumpang tindih, "
            "atau warna yang tidak dapat dijangkau."
        )

    # Check actual classification throughout the domain.
    ordered = sorted(
        result["witnesses"],
        key=lambda w: Decimal(w["value"])
    )

    sequence = []

    for witness in ordered:

        value = witness["status"]

        if not sequence or value != sequence[-1]:
            sequence.append(value)

    if sequence != DIRECTIONS[item["direction"]]:

        raise ValidationError(
            f"{row.code}: urutan warna tidak sesuai "
            "arah indikator yang dikonfirmasi."
        )

    for field, value in zip(FIELDS, rules):
        setattr(obj, field, value)

    state, hint = threshold_check(obj)

    if state == "block":

        raise ValidationError(
            f"{row.code}: {hint}"
        )

    config = {
        "version": 1,
        "rules": rules,
        "unit": unit,
        "low": item["low"],
        "high": item["high"],
        "mode": item["mode"],
        "direction": item["direction"],
        "reference": item["reference"],
    }

    notes = deepcopy(row.source_notes or {})

    notes[DOMAIN_KEY] = config

    obj.source_notes = notes

    validate_target_domain(obj, config)

    changes = []

    for field in FIELDS:

        old = getattr(row, field)
        new = getattr(obj, field)

        if old != new:

            changes.append({
                "field": field,
                "before": old,
                "after": new,
            })

    previous_config = (row.source_notes or {}).get(DOMAIN_KEY)

    if previous_config != config:

        changes.append({
            "field": DOMAIN_KEY,
            "before": previous_config,
            "after": config,
        })

    if not changes:

        raise ValidationError(
            f"{row.code}: tidak ada perubahan."
        )

    return {
        "row": row,
        "candidate": obj,
        "item": item,
        "config": config,
        "changes": changes,
        "fingerprint": target.fingerprint(row),
        "before_state": threshold_check(row)[0],
        "after_state": state,
        "target_state": target_check(obj)["reason"],
    }


def prepare(rows, items):

    indexed = {r.pk: r for r in rows}

    plans = []

    for item in normalize(items):

        row = indexed.get(item["pk"])

        if row is None:
            raise ValidationError("KRI di luar cakupan profil.")

        target.guard(row)

        plans.append(
            validate_candidate(row, item)
        )

    candidates = {
        p["row"].pk: p["candidate"]
        for p in plans
    }

    proposed = [
        candidates.get(r.pk, r)
        for r in rows
    ]

    for p in plans:

        before = batch.blocker_keys(p["row"], rows)

        after = batch.blocker_keys(
            p["candidate"], proposed
        )

        if after - before:

            raise ValidationError(
                f"{p['row'].code}: perubahan menimbulkan blocker baru."
            )

    return plans


def issue_token(admin, request, profile, plans):

    if not permitted(admin, request):
        raise PermissionDenied

    if not plans or len(plans) > MAX_ITEMS:
        raise ValidationError("Pilihan batch tidak valid.")

    return signing.dumps(
        {
            "actor": str(request.user.pk),
            "profile": profile.pk,
            "items": [p["item"] for p in plans],
            "fingerprints": [
                p["fingerprint"] for p in plans
            ],
        },
        salt=SALT,
        compress=True,
    )


def persist(plan, user, reason, batch_id):

    old = plan["row"]
    obj = plan["candidate"]

    notes = obj.source_notes

    revision = int(
        notes.get("draft_revision", 0)
    ) + 1

    history = list(notes.get("draft_history", []))

    history.append({
        "revision": revision,
        "actor": user.get_username(),
        "actor_id": user.pk,
        "at": timezone.now().isoformat(),
        "reason": reason,
        "changes": plan["changes"],
        "batch_id": batch_id,
        "source": "batch_threshold_apply",
    })

    notes["draft_revision"] = revision
    notes["draft_history"] = history

    missing = [
        f for f in (
            "category", "frequency", "pic", "evidence"
        )
        if not getattr(old, f)
        and getattr(old, f) == getattr(obj, f)
    ]

    obj.full_clean(exclude=missing)

    obj.save(
        update_fields=[
            "green", "yellow", "red", "source_notes"
        ]
    )


@transaction.atomic
def commit(admin, request, profile, token, reason, confirmed):

    if not permitted(admin, request):
        raise PermissionDenied

    if not confirmed:
        raise ValidationError("Konfirmasi MRK wajib.")

    reason = str(reason or "").strip()

    if not reason or len(reason) > 1000:
        raise ValidationError("Alasan wajib, maksimal 1000 karakter.")

    try:

        payload = signing.loads(
            token, salt=SALT, max_age=MAX_AGE
        )

    except signing.BadSignature:

        raise ValidationError(
            "Preview tidak valid atau kedaluwarsa."
        ) from None

    if (
        payload["actor"] != str(request.user.pk)
        or payload["profile"] != profile.pk
    ):
        raise PermissionDenied

    rows = target.scope_rows(
        request.user, profile, lock=True
    )

    plans = prepare(rows, payload["items"])

    if [
        p["fingerprint"] for p in plans
    ] != payload["fingerprints"]:

        raise ValidationError(
            "Data berubah. Ulangi preview."
        )

    before = existing.all_blockers(rows)

    batch_id = uuid4().hex

    for plan in plans:

        persist(
            plan, request.user, reason, batch_id
        )

    fresh = target.scope_rows(
        request.user, profile
    )

    after = existing.all_blockers(fresh)

    if set(before) != set(after):
        raise ValidationError("Keanggotaan profil berubah.")

    if any(after[pk] - before[pk] for pk in before):

        raise ValidationError(
            "Blocker baru terdeteksi. Batch dibatalkan."
        )

    indexed = {r.pk: r for r in fresh}

    for plan in plans:

        old = plan["row"]
        saved = indexed[old.pk]

        config = plan["config"]

        if [getattr(saved, f) for f in FIELDS] != config["rules"]:
            raise ValidationError("Integritas threshold gagal.")

        if saved.source_notes.get(DOMAIN_KEY) != config:
            raise ValidationError("Integritas domain gagal.")

        for key in (
            "target", "target_reference", "target_unit",
            "weight_pct", "weight_exact",
        ):

            if (
                saved.source_notes.get(key)
                != (old.source_notes or {}).get(key)
            ):

                raise ValidationError(
                    f"Data {key} berubah di luar cakupan."
                )

        validate_target_domain(saved, config)

    return {
        "count": len(plans),
        "batch_id": batch_id,
    }


def dashboard(admin, request):

    if not permitted(admin, request):
        raise PermissionDenied

    if request.method not in ("GET", "POST"):
        return HttpResponseNotAllowed(["GET", "POST"])

    profile = ps.request_profile(request)

    if profile is None:
        return HttpResponseBadRequest("Profil tidak tersedia.")

    rows = target.scope_rows(
        request.user, profile
    )

    path = kqr.route(admin, "kqr")

    base = {
        "profile": profile.pk,
        "threshold_batch": "1",
        "threshold_apply": "1",
    }

    risk = request.GET.get("risk", "")
    proposer = request.GET.get("proposer", "")

    risks = sorted({
        (str(r.risk_id), str(r.risk.no_risiko))
        for r in rows
    })

    proposers = sorted({r.proposer for r in rows})

    if risk and risk not in {k for k, v in risks}:
        return HttpResponseBadRequest("Filter risiko tidak valid.")

    if proposer and proposer not in proposers:
        return HttpResponseBadRequest("Filter BPO tidak valid.")

    chosen = [
        r for r in rows
        if not take.excluded(r)
        and (not risk or str(r.risk_id) == risk)
        and (not proposer or r.proposer == proposer)
    ]

    priority = {"block": 0, "review": 1, "pass": 2}

    chosen.sort(
        key=lambda r: (
            priority[threshold_check(r)[0]],
            r.code,
        )
    )

    filters = {
        **base,
        "risk": risk,
        "proposer": proposer,
    }

    page = Paginator(
        chosen, MAX_ITEMS
    ).get_page(request.GET.get("page", 1))

    url = path + "?" + urlencode({
        **filters, "page": page.number
    })

    plans = []
    token = ""
    error = ""

    if request.method == "POST":

        action = request.POST.get("action")

        try:

            if action == "approve":

                result = commit(
                    admin,
                    request,
                    profile,
                    request.POST.get("approval_token", ""),
                    request.POST.get("reason"),
                    request.POST.get("confirm") == "yes",
                )

                messages.success(
                    request,
                    f"{result['count']} threshold tersimpan. "
                    f"Batch: {result['batch_id']}"
                )

                return redirect(url)

            if action != "simulate":
                raise ValidationError("Aksi tidak valid.")

            selected = request.POST.getlist("selected")

            visible_ids = {
                str(r.pk) for r in page.object_list
            }

            if (
                not selected
                or len(selected) > MAX_ITEMS
                or len(selected) != len(set(selected))
                or not set(selected).issubset(visible_ids)
            ):

                raise ValidationError(
                    "Pilih KRI dari halaman yang ditampilkan."
                )

            items = []

            for pk in selected:

                item = {"pk": pk}

                for field in (
                    *FIELDS,
                    "low", "high", "mode",
                    "direction", "reference",
                ):

                    item[field] = request.POST.get(
                        field + "_" + pk
                    )

                items.append(item)

            plans = prepare(rows, items)

            token = issue_token(
                admin, request, profile, plans
            )

        except ValidationError as exc:

            error = "; ".join(exc.messages)
            token = ""
            plans = []

        except DatabaseError:

            error = "Database sibuk. Transaksi dibatalkan."
            token = ""
            plans = []

    entries = []

    for row in page.object_list:

        notes = row.source_notes or {}

        config = notes.get(DOMAIN_KEY) or {}

        if not isinstance(config, dict):
            config = {}

        if (
            config.get("rules") !=
            [getattr(row, f) for f in FIELDS]
            or config.get("unit") !=
            str(notes.get("target_unit") or "").strip()
        ):
            config = {}

        values = {
            **{f: getattr(row, f) for f in FIELDS},
            "low": config.get("low", ""),
            "high": config.get("high", ""),
            "mode": config.get("mode", "continuous"),
            "direction": config.get("direction", ""),
            "reference": config.get("reference", ""),
        }

        if request.POST.get("action") == "simulate":

            for field in values:

                name = field + "_" + str(row.pk)

                if name in request.POST:

                    values[field] = request.POST[name]

        locked = ""

        try:
            target.guard(row)
        except ValidationError as exc:
            locked = "; ".join(exc.messages)

        if not notes.get("target_unit"):
            locked = "Satuan pengukuran belum tersedia."

        entries.append({
            "row": row,
            "values": values,
            "locked": locked,
            "target": notes.get("target"),
            "unit": notes.get("target_unit"),
            "state": threshold_check(row)[0],
        })

    paging = {
        "previous": (
            path + "?" + urlencode({
                **filters, "page": page.previous_page_number()
            })
            if page.has_previous() else ""
        ),
        "next": (
            path + "?" + urlencode({
                **filters, "page": page.next_page_number()
            })
            if page.has_next() else ""
        ),
    }

    response = render(
        request,
        kqr.BASE + "threshold_apply.html",
        {
            **kqr.ctx(
                admin, request,
                title="Batch Threshold Apply — 2027",
            ),
            "profile": profile,
            "path": path,
            "url": url,
            "back_url": path + "?" + urlencode({
                "profile": profile.pk,
                "threshold_batch": "1",
            }),
            "risks": risks,
            "proposers": proposers,
            "risk": risk,
            "proposer": proposer,
            "entries": entries,
            "page": page,
            "paging": paging,
            "plans": plans,
            "approval_token": token,
            "error": error,
        }
    )

    response["Cache-Control"] = "private, no-store"

    return response
