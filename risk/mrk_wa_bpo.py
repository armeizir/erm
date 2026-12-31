"""WhatsApp presentation of canonical BPO readiness.

No delivery, schedule mutation, approval or persistence.
"""

from collections import defaultdict
from urllib.parse import urlencode, urlsplit, urlunsplit

from risk.mrk_wa_progress import pct


VERSION = 1


def build_readiness(rows, year):
    from corporate_risk.kri_bpo_readiness import (
        build_report,
    )

    from corporate_risk.kri_target_apply import (
        KRIMonitorSetup,
    )

    monitor_ids = set(
        KRIMonitorSetup.objects.filter(
            kri_id__in=[r.pk for r in rows]
        ).values_list(
            "kri_id", flat=True
        )
    )

    return build_report(
        rows,
        year,
        monitor_ids,
    )


def readiness_snapshot(report, active):
    members = defaultdict(list)

    for row in active:
        name = str(row.proposer or "")

        members[name].append(
            str(row.pk)
        )

    groups = {}

    for item in report["items"]:
        name = item["bpo"]

        ids = sorted(members[name])

        if (
            len(ids) != item["total"]
            or len(ids) != len(set(ids))
        ):
            raise ValueError(
                "Cakupan snapshot BPO tidak konsisten."
            )

        groups[name] = {
            "ids": ids,
            "total": item["total"],
            "without_blocker": item["without_blocker"],
            "document_complete": item["document_complete"],
            "ba_recorded": item["ba_recorded"],
        }

    if set(groups) != set(members):
        raise ValueError(
            "Keanggotaan BPO tidak konsisten."
        )

    return {
        "version": VERSION,
        "groups": groups,
    }


def readiness_lines(report, examination_bpos):
    totals = report["totals"]

    lines = [
        "*Kelengkapan Dokumen dan Kesiapan BA*",

        f'Dokumen lengkap: '
        f'{totals["document_complete"]}/{totals["total"]} '
        f'({pct(totals["document_complete"], totals["total"])})',

        f'KRI bebas temuan wajib: '
        f'{totals["without_blocker"]}/{totals["total"]} '
        f'({pct(totals["without_blocker"], totals["total"])})',

        f'Bebas seluruh temuan: '
        f'{totals["without_findings"]}/{totals["total"]}',

        f'BA tercatat: {totals["ba_recorded"]}/{totals["total"]}'
        f' | Lolos gate BA: {totals["ba_eligible"]}',

        f'Bobot kelompok disetujui: '
        f'{totals["weight_approved"]}/{totals["weight_groups"]}',

        f'Target belum diisi: {totals["target_missing"]}',

        "",
        "*Ranking Quality Readiness per BPO*",

        "Readiness = KRI tanpa temuan wajib. "
        "Skor = kualitas pemeriksaan.",
    ]

    for item in report["items"]:
        name = item["bpo"]

        examinations = examination_bpos.get(name, {})

        score = pct(
            examinations.get("pass", 0),
            examinations.get("total", 0),
        )

        lines.append(
            f'• #{item["rank"]} {name}: '
            f'{item["without_blocker"]}/{item["total"]} '
            f'({pct(item["without_blocker"], item["total"])})'
            f' | skor {score}'
            f' | wajib {item["blockers"]}'
        )

    if not report["items"]:
        lines.append(
            "Tidak ada BPO aktif pada cakupan profil."
        )

    return lines


def integrate_lines(existing_lines, report, examination_bpos):
    lines = list(existing_lines)

    start = lines.index("*Kualitas per BPO*")
    end = lines.index("*Kualitas per Risiko*")

    if start >= end:
        raise ValueError(
            "Struktur laporan KRI tidak sesuai."
        )

    return (
        lines[:start]
        + readiness_lines(report, examination_bpos)
        + [""]
        + lines[end:]
    )


def valid_entry(entry):
    if not isinstance(entry, dict):
        return False

    ids = entry.get("ids")
    total = entry.get("total")
    ready = entry.get("without_blocker")

    if (
        not isinstance(ids, list)
        or type(total) is not int
        or type(ready) is not int
        or not all(isinstance(v, str) for v in ids)
    ):
        return False

    return (
        total > 0
        and 0 <= ready <= total
        and len(ids) == total
        and len(set(ids)) == total
    )


def compare_bpo(previous, current):
    if not previous:
        return "BPO Readiness: baseline progres pertama."

    if (
        not isinstance(previous, dict)
        or not isinstance(current, dict)
        or previous.get("version") != VERSION
        or current.get("version") != VERSION
    ):
        return (
            "BPO Readiness: versi baseline berubah, "
            "delta tidak tersedia."
        )

    old = previous.get("groups")
    new = current.get("groups")

    if (
        not isinstance(old, dict)
        or not isinstance(new, dict)
    ):
        return "BPO Readiness: riwayat tidak valid."

    changes = []

    for name in sorted(new):
        current_item = new[name]
        previous_item = old.get(name)

        if name not in old:
            changes.append(
                f"{name} baseline baru"
            )
            continue

        if (
            not valid_entry(previous_item)
            or not valid_entry(current_item)
        ):
            changes.append(
                f"{name} tidak sebanding"
            )
            continue

        if (
            set(previous_item["ids"])
            != set(current_item["ids"])
        ):
            changes.append(
                f"{name} cakupan berubah"
            )
            continue

        before = (
            previous_item["without_blocker"]
            * 100 / previous_item["total"]
        )

        after = (
            current_item["without_blocker"]
            * 100 / current_item["total"]
        )

        delta = round(after - before, 2)

        if delta == 0:
            delta = 0.0

        label = f"{delta:+.2f}".replace(".", ",")

        changes.append(
            f"{name} {label} pp"
        )

    for name in sorted(set(old) - set(new)):
        changes.append(
            f"{name} keluar dari cakupan"
        )

    if not changes:
        return "BPO Readiness: tidak ada BPO aktif."

    return (
        "Delta readiness BPO (pp): "
        + "; ".join(changes)
        + "."
    )


def dashboard_link(existing_link, profile_id):
    parts = urlsplit(existing_link)

    path = parts.path.rstrip("/")

    if path.endswith("/corporatekridraft"):
        path += "/quality/"

    elif path.endswith("/corporatekridraft/quality"):
        path += "/"

    else:
        return existing_link

    return urlunsplit((
        parts.scheme,
        parts.netloc,
        path,
        urlencode({
            "profile": profile_id,
            "bpo_readiness": 1,
        }),
        "",
    ))


def compact_message(text, limit):
    if len(text) <= limit:
        return text

    lines = text.splitlines()

    # Remove only optional details when necessary.
    # Preserve summary, BPO ranking, history and footer.
    optional_sections = (
        "*Kualitas per Risiko*",
        "*Kelengkapan Pemeriksaan*",
    )

    for heading in optional_sections:
        if len("\n".join(lines)) <= limit:
            break

        if heading not in lines:
            continue

        start = lines.index(heading)

        end = next(
            (
                i for i in range(start + 1, len(lines))
                if lines[i].startswith("*")
                and lines[i].endswith("*")
            ),
            None,
        )

        if end is None:
            continue

        replacement = [
            heading,
            "Rincian tersedia di dashboard PRISMA.",
            "",
        ]

        if len("\n".join(replacement)) < len(
            "\n".join(lines[start:end])
        ):
            lines[start:end] = replacement

    # Existing delivery guard remains authoritative if
    # essential content still exceeds the internal limit.
    return "\n".join(lines)
