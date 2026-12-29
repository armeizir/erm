from django.utils.crypto import salted_hmac
from risk.mrk_wa_progress import percentage


def target_key(target):
    from risk.management.commands import (
        prisma_mrk_wa_digest_v2 as v2
    )

    if not target:
        return ""

    canonical = v2.canonical_target(target)

    return salted_hmac(
        "prisma-wa-progress-v1",
        canonical,
        algorithm="sha256"
    ).hexdigest()


def kri_snapshot(quality_rows, active):
    ids = {r.pk for r in active}
    records = {}

    for item in quality_rows:
        row = item["row"]

        if row.pk not in ids:
            continue

        checks = {}

        for c in item["quality"]["checks"]:
            assert c["key"] not in checks
            checks[c["key"]] = c["state"]

        records[str(row.pk)] = checks

    return {
        "version": 1,
        "kind": "kri",
        "records": records,
    }


def score(snapshot):
    records = snapshot["records"]

    if snapshot["kind"] == "profile":
        return percentage(
            sum(not r["missing"] for r in records.values()),
            len(records)
        )

    values = [
        state
        for checks in records.values()
        for state in checks.values()
    ]

    return percentage(
        sum(s == "pass" for s in values),
        len(values)
    )


def compare(previous, current):
    if not previous:
        return "Laporan awal: menjadi baseline progres."

    if (
        previous.get("kind") != current["kind"]
        or previous.get("version") != current["version"]
    ):
        return "Baseline berubah; perbandingan tidak tersedia."

    old = previous["records"]
    new = current["records"]

    common = old.keys() & new.keys()

    before = score(previous)
    after = score(current)

    comparable = old.keys() == new.keys()

    resolved = 0
    added = 0

    if current["kind"] == "profile":
        for key in common:
            a = set(old[key]["missing"])
            b = set(new[key]["missing"])
            resolved += len(a-b)
            added += len(b-a)

        label = "Temuan wajib per risiko/komponen"

    else:
        for key in common:
            a = old[key]
            b = new[key]

            if a.keys() != b.keys():
                comparable = False

            for field in a.keys() & b.keys():
                resolved += (
                    a[field] == "block"
                    and b[field] != "block"
                )
                added += (
                    a[field] != "block"
                    and b[field] == "block"
                )

        label = "Blocker pemeriksaan yang sama"

    if before is None or after is None:
        headline = "Perbandingan skor tidak tersedia."
    elif comparable:
        headline = (
            f"{before:.2f}% → {after:.2f}% "
            f"({after-before:+.2f} poin persentase)"
        )
    else:
        headline = (
            f"{before:.2f}% → {after:.2f}%; "
            "cakupan berubah, delta tidak sebanding."
        )

    return (
        headline
        + f"\n{label}: teratasi/tidak lagi terdeteksi "
        + f"{resolved}; baru {added}."
    )


def previous_snapshot(section, profile_id, key):
    from risk.mrk_wa_models import MRKWhatsAppAudit

    if not key:
        return None

    row = MRKWhatsAppAudit.objects.filter(
        section=section,
        profile_id_used=profile_id,
        progress_target_hash=key,
        status="ACCEPTED",
        mode__in=("official", "scheduled"),
    ).exclude(
        progress_snapshot={}
    ).order_by("-updated_at", "-pk").first()

    return row.progress_snapshot if row else None
