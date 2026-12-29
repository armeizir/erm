from collections import Counter, defaultdict


def percentage(n, d):
    return round(n * 100 / d, 2) if d else None


def pct(n, d):
    value = percentage(n, d)
    return "N/A" if value is None else f"{value:.2f}%".replace(".", ",")


def summarize(checks):
    total = sum(checks.values())
    return {
        "total": total,
        "pass": checks["pass"],
        "review": checks["review"],
        "block": checks["block"],
        "quality": percentage(checks["pass"], total),
        "nonblocked": percentage(total-checks["block"], total),
    }


def kri_progress(quality_rows, active):
    active_ids = {r.pk for r in active}
    total = Counter()
    attributes = defaultdict(Counter)
    risks = defaultdict(Counter)
    bpos = defaultdict(Counter)
    blockers = set()

    for item in quality_rows:
        row = item["row"]
        if row.pk not in active_ids:
            continue

        for check in item["quality"]["checks"]:
            state = check["state"]

            if state not in ("pass", "review", "block"):
                raise ValueError("Status quality tidak dikenal")

            total[state] += 1
            attributes[check["label"]][state] += 1
            risks[(row.risk_id, row.risk.no_risiko)][state] += 1
            bpos[row.proposer][state] += 1

            if state == "block":
                blockers.add(row.pk)

    return {
        "active": len(active_ids),
        "affected": len(blockers),
        "total": summarize(total),
        "attributes": {
            k: summarize(v) for k, v in attributes.items()
        },
        "risks": [
            dict(risk_id=k[0], number=k[1], **summarize(v))
            for k, v in risks.items()
        ],
        "bpos": {
            k: summarize(v) for k, v in bpos.items()
        },
    }


def kri_progress_lines(quality_rows, active):
    data = kri_progress(quality_rows, active)
    t = data["total"]

    lines = [
        "",
        "*Ringkasan Kualitas KRI Aktif*",
        f'KRI aktif: {data["active"]}',
        f'Skor kualitas: {pct(t["pass"], t["total"])}',
        f'Pemeriksaan tanpa blocker: '
        f'{pct(t["total"]-t["block"], t["total"])}',
        f'KRI dengan blocker: '
        f'{data["affected"]}/{data["active"]}',
        f'Temuan wajib: {t["block"]}',
        f'Temuan review: {t["review"]}',
        "",
        "*Kualitas per BPO*",
    ]

    for name, v in sorted(data["bpos"].items()):
        lines.append(
            f'• {name}: {pct(v["pass"], v["total"])}'
            f' | {v["block"]} blocker'
        )

    lines.append("")
    lines.append("*Kualitas per Risiko*")

    for v in sorted(
        data["risks"],
        key=lambda x: (
            int(x["number"])
            if str(x["number"]).isdigit() else 999,
            x["risk_id"]
        )
    ):
        lines.append(
            f'• R{v["number"]}: '
            f'{pct(v["pass"], v["total"])}'
            f' | {v["block"]} blocker'
        )

    lines.append("")
    lines.append("*Kelengkapan Pemeriksaan*")

    for name, v in data["attributes"].items():
        lines.append(
            f'• {name}: '
            f'{pct(v["pass"], v["total"])} lolos'
            f' | wajib {v["block"]}'
            f' | review {v["review"]}'
        )

    advice = {
        "Satuan": "Konfirmasi satuan sesuai indikator.",
        "Metode": "Lengkapi formula dan metode pengukuran.",
        "Klasifikasi": "Konfirmasi Leading/Lagging.",
        "Ambang": "Perbaiki dan simulasikan batas warna.",
        "Sumber data": "Lengkapi sumber data dan evidence.",
        "Kategori": "Lengkapi kategori indikator.",
        "Persetujuan bobot kelompok":
            "Selesaikan review dan persetujuan bobot.",
        "Bobot individu": "Lengkapi bobot individu.",
        "Usul takeout": "Selesaikan keputusan Take Out.",
        "PIC": "Tetapkan PIC penanggung jawab.",
        "Frekuensi": "Konfirmasi periode pengukuran.",
    }

    lines.append("")
    lines.append("*Prioritas Perbaikan*")

    priorities = sorted(
        data["attributes"].items(),
        key=lambda x: (-x[1]["block"], x[0])
    )

    for name, v in priorities[:5]:
        if v["block"]:
            lines.append(
                f'• {name} ({v["block"]}): '
                + advice.get(name, "Lengkapi dan review MRK.")
            )

    if not t["block"]:
        lines.append("Tidak ada temuan wajib pada cakupan aktif.")

    lines.append(
        "Skor kualitas bukan persetujuan BA "
        "atau verifikasi final MRK."
    )

    return lines
