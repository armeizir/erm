"""Read-only book progress reporting for MRK WhatsApp digest."""

from html import unescape
from urllib.parse import urlsplit, urlunsplit

from django.apps import apps
from django.utils.html import strip_tags

from risk.mrk_wa_progress import pct, percentage


def has_narrative(content):
    return bool(
        unescape(strip_tags(str(content or ""))).strip()
    )


def book_progress(profile, profile_rows):
    from risk_book.models import (
        RiskProfileBook,
        BookBlock,
        InherentRiskJustification,
    )
    from risk_book.approval_models import BookApprovalRound
    from risk_book.inherent_assessment import (
        assessment_hash,
        level_label,
    )

    books = RiskProfileBook.objects.filter(
        profile_id=profile.pk,
        year=2027,
    ).order_by("-created_at", "-pk")

    book_count = books.count()
    book = books.first()

    if book is None:
        return {
            "book_id": None,
            "book_count": 0,
        }

    sections = list(
        book.sections.order_by("position", "pk")
    )

    required = [s for s in sections if s.required]

    completed = [
        s for s in required
        if has_narrative(s.content)
    ]

    reviewed = [
        s for s in completed if s.reviewed
    ]

    blocks = BookBlock.objects.filter(
        section__book_id=book.pk,
        is_active=True,
        kind="table",
    ).values_list("source_meta", flat=True)

    integrated = sum(
        isinstance(meta, dict)
        and meta.get("kind") == "prisma_profile"
        for meta in blocks
    )

    Risk = apps.get_model(
        "risk", "ProfilRisikoKorporatItem"
    )

    ids = {r.pk for r in profile_rows}

    risks = list(
        Risk.objects.filter(
            summary_id=profile.pk,
            pk__in=ids,
        ).select_related(
            "matrix_cell_inheren__level_risiko"
        )
    )

    notes = {
        note.risk_id: note
        for note in InherentRiskJustification.objects.filter(
            risk_id__in=ids
        )
    }

    assessed = 0
    justified = 0

    for risk in risks:
        cell = risk.matrix_cell_inheren

        if (
            cell is not None
            and cell.aktif
            and level_label(risk).endswith(
                f" ({cell.skor})"
            )
        ):
            assessed += 1

        note = notes.get(risk.pk)

        if (
            note
            and note.likelihood.strip()
            and note.impact.strip()
            and note.assessment_hash == assessment_hash(risk)
        ):
            justified += 1

    state = (
        BookApprovalRound.objects.filter(book=book)
        .order_by("-pk")
        .values_list("state", flat=True)
        .first()
    ) or "draft"

    return {
        "book_id": book.pk,
        "book_count": book_count,
        "edition": str(book.edition),
        "sections": len(sections),
        "required": len(required),
        "required_codes": sorted(s.code for s in required),
        "completed": len(completed),
        "reviewed": len(reviewed),
        "integrated": integrated,
        "risks": len(risks),
        "assessed": assessed,
        "justified": justified,
        "state": state,
    }


def approval_label(state):
    return {
        "draft": "Belum diajukan",
        "preparing": "Konfirmasi penyusun",
        "verifying": "Verifikasi",
        "approving": "Pengesahan",
        "approved": "Disahkan",
        "returned": "Dikembalikan",
    }.get(state, "Perlu diperiksa")


def ratio(n, d):
    return f"{n}/{d} ({pct(n, d)})"


def book_link(data, profile_link):
    url = urlsplit(profile_link)

    if url.scheme not in ("http", "https") or not url.netloc:
        return ""

    path = "/admin/risk_book/riskprofilebook/"

    if data.get("book_id"):
        path += f'{data["book_id"]}/builder/'

    return urlunsplit(
        (url.scheme, url.netloc, path, "", "")
    )


def progress_lines(data, profile_link="", compact=False):
    lines = ["*Progress Buku Profil Risiko 2027*"]

    if not data["book_id"]:
        lines.append("Buku belum dibuat untuk profil ini.")
        link = book_link(data, profile_link)
        if link:
            lines.append(f"Buku: {link}")
        return lines

    edition = " ".join(data["edition"].split())[:40]

    lines.append(
        f'Edisi: {edition} | '
        + approval_label(data["state"])
    )

    if data["book_count"] > 1:
        lines.append(
            f'Edisi terbaru dibuat dari {data["book_count"]} buku.'
        )

    n = data["required"]

    if compact:
        lines.extend([
            f'Narasi: {ratio(data["completed"],n)}',
            f'Review: {ratio(data["reviewed"],n)}',
            f'Blok PRISMA: {data["integrated"]}',
            f'Inheren: {ratio(data["assessed"],data["risks"])}',
            f'Justifikasi: {ratio(data["justified"],data["risks"])}',
        ])
    else:
        lines.extend([
            f'Struktur: {data["sections"]} bab/subbab',
            f'Narasi wajib lengkap: {ratio(data["completed"],n)}',
            f'Narasi wajib direview: {ratio(data["reviewed"],n)}',
            f'Blok data PRISMA aktif: {data["integrated"]}',
            f'Penilaian inheren valid: '
            f'{ratio(data["assessed"],data["risks"])}',
            f'Justifikasi lengkap: '
            f'{ratio(data["justified"],data["risks"])}',
            f'Progress buku: {pct(data["reviewed"],n)}',
        ])

    link = book_link(data, profile_link)

    if link:
        lines.append(f"Buku: {link}")

    return lines


def compare_book(previous, current):
    if not previous:
        return "Buku: baseline progres pertama."

    if previous.get("book_id") != current.get("book_id"):
        return "Buku: edisi/cakupan berubah; baseline baru."

    if not current.get("book_id"):
        return "Buku: belum dibuat."

    if (
        previous.get("required_codes")
        != current.get("required_codes")
    ):
        return "Buku: struktur berubah; baseline baru."

    a = percentage(
        previous["reviewed"], previous["required"]
    )

    b = percentage(
        current["reviewed"], current["required"]
    )

    if a is None or b is None:
        return "Buku: belum dapat dibandingkan."

    delta = f"{b-a:+.2f}".replace(".", ",")

    return (
        f'Buku: {pct(previous["reviewed"],previous["required"])}'
        f' → {pct(current["reviewed"],current["required"])}'
        f' ({delta} pp); '
        f'blok PRISMA {previous["integrated"]}'
        f' → {current["integrated"]}.'
    )


def augment_message(text, data, profile_link, limit):
    marker = "*Prioritas Perbaikan*"

    def insert(base, lines):
        block = "\n".join(lines)

        if marker in base:
            return base.replace(
                marker, block + "\n\n" + marker, 1
            )

        return base + "\n\n" + block

    full = insert(
        text,
        progress_lines(data, profile_link)
    )

    if len(full) <= limit:
        return full

    compact = insert(
        text,
        progress_lines(data, profile_link, compact=True)
    )

    if len(compact) <= limit:
        return compact

    # Ringkas detail per risiko hanya jika batas pesan terlampaui.
    # Ringkasan profil, prioritas perbaikan dan tautan tetap tersedia.
    import re

    kept = [
        line for line in text.splitlines()
        if not re.match(r"^•\s+R\d+\s*\|", line)
    ]

    if len(kept) < len(text.splitlines()):
        kept.append(
            "Rincian per risiko tersedia pada dashboard PRISMA."
        )

    return insert(
        "\n".join(kept),
        progress_lines(data, profile_link, compact=True)
    )
