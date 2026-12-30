import json
from hashlib import sha256

from .inherent_models import InherentRiskJustification

SOURCE_KEY = "inherent_justification"

DEFINITION = (
    "Level dan skor mengikuti matriks risiko PRISMA yang terhubung. "
    "Justifikasi berasal dari input MRK pada risiko yang sama. "
    "Data kosong atau tidak konsisten wajib ditinjau. "
    "Tabel merupakan snapshot, bukan perubahan data sumber."
)

EMPTY = "Belum dilengkapi"


def digest(data):
    return sha256(
        json.dumps(
            data,
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        ).encode()
    ).hexdigest()


def assessment_data(risk):
    cell = risk.matrix_cell_inheren

    return {
        "risk_id": risk.pk,
        "profile_id": risk.summary_id,
        "number": risk.no_risiko,
        "event": risk.peristiwa_risiko,
        "likelihood": risk.kemungkinan,
        "impact": risk.dampak,
        "recorded_score": risk.level_risiko,
        "cell": {
            "id": cell.pk,
            "likelihood": cell.skala_probabilitas_id,
            "impact": cell.skala_dampak_id,
            "score": cell.skor,
            "level": str(cell.level_risiko),
            "level_id": cell.level_risiko_id,
            "color": cell.warna_hex,
            "active": cell.aktif,
        } if cell else None,
    }


def assessment_hash(risk):
    return digest(assessment_data(risk))


def level_label(risk):
    cell = risk.matrix_cell_inheren

    if cell is None or risk.level_risiko is None:
        return EMPTY

    if not cell.aktif:
        return "Perlu verifikasi — matriks tidak aktif"

    if (
        str(cell.skor) != str(risk.level_risiko)
        or str(cell.skala_probabilitas_id) != str(risk.kemungkinan)
        or str(cell.skala_dampak_id) != str(risk.dampak)
    ):
        return "Perlu verifikasi konsistensi matriks"

    label = getattr(cell.level_risiko, "nama", cell.level_risiko)

    return f"{label} ({cell.skor})"


def edit_token(risk, note):
    return digest({
        "assessment": assessment_hash(risk),
        "note": {
            "likelihood": note.likelihood,
            "impact": note.impact,
            "reference": note.reference,
            "hash": note.assessment_hash,
            "updated": note.updated_at,
        } if note else None,
    })


def build_justification_rows(risks):
    notes = {
        note.risk_id: note
        for note in InherentRiskJustification.objects.filter(
            risk_id__in=[r.pk for r in risks]
        )
    }

    rows = [[
        "Identifikasi Risiko",
        "Level Risiko",
        "Justifikasi Kemungkinan",
        "Justifikasi Dampak",
    ]]

    for risk in risks:
        note = notes.get(risk.pk)

        likelihood = EMPTY
        impact = EMPTY

        if note:
            if note.assessment_hash == assessment_hash(risk):
                likelihood = note.likelihood.strip() or EMPTY
                impact = note.impact.strip() or EMPTY

                if note.reference.strip():
                    impact += "\nReferensi: " + note.reference.strip()
            else:
                likelihood = "Perlu review ulang — penilaian berubah"
                impact = "Perlu review ulang — penilaian berubah"

        rows.append([
            f"Risk #{risk.no_risiko} — {risk.peristiwa_risiko}",
            level_label(risk),
            likelihood,
            impact,
        ])

    return rows


def snapshot_details(profile, rows):
    from django.apps import apps
    from .inherent_style import valid_color

    Risk = apps.get_model("risk", "ProfilRisikoKorporatItem")

    risks = list(
        Risk.objects.filter(summary=profile)
        .select_related("matrix_cell_inheren")
        .order_by("no_risiko", "pk")
    )

    if len(rows) != len(risks) + 1:
        raise ValueError("Data risiko berubah. Ulangi preview.")

    colors = []
    hashes = []

    for risk, row in zip(risks, rows[1:]):
        expected = (
            f"Risk #{risk.no_risiko} — {risk.peristiwa_risiko}"
        )

        if row[0] != expected or row[1] != level_label(risk):
            raise ValueError("Data risiko berubah. Ulangi preview.")

        cell = risk.matrix_cell_inheren

        color = ""

        if (
            cell is not None
            and cell.aktif
            and level_label(risk).endswith(f" ({cell.skor})")
        ):
            color = valid_color(cell.warna_hex)

        colors.append(color)
        hashes.append(assessment_hash(risk))

    return {
        "row_colors": colors,
        "assessment_hashes": hashes,
    }
