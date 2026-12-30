"""Draft metadata recommendations; no automatic approval or persistence."""

import re

NUM = r"\d+(?:[.,]\d+)?"
UNIT = r"%|bulan|hari|jam|menit|MW|MWh|kWh"

SCALAR = re.compile(
    rf"^\s*(?:>=|<=|≥|≤|>|<|=)?\s*{NUM}\s*({UNIT})\s*$",
    re.I
)

RANGE = re.compile(
    rf"^\s*{NUM}\s*({UNIT})?\s*[-–—]\s*{NUM}\s*({UNIT})\s*$",
    re.I
)


def explicit_unit(value):
    raw = str(value or "")
    scalar = SCALAR.fullmatch(raw)

    if scalar:
        return scalar.group(1).lower()

    interval = RANGE.fullmatch(raw)

    if interval:
        a, b = interval.groups()
        if not a or a.lower() == b.lower():
            return b.lower()

    return None


def propose(indicator, green, yellow, red):
    result = {}
    text = str(indicator or "").strip()

    units = [explicit_unit(v) for v in (green, yellow, red)]

    if units[0] and len(set(units)) == 1:
        unit = units[0]
        result["target_unit"] = {
            "value": unit,
            "basis": "Satuan eksplisit dan konsisten pada tiga threshold."
        }

        if unit == "%":
            ratio = re.fullmatch(
                r"(%\s*|realisasi\s+)(.+?)\s+terhadap\s+(.+)",
                text,
                flags=re.I
            )

            if ratio:
                left = ratio.group(2)
                right = ratio.group(3)

                if ratio.group(1).lower().startswith("realisasi"):
                    left = "Realisasi " + left

                result["measurement_method"] = {
                    "value": f"({left}) / ({right}) x 100%",
                    "basis": (
                        "Usulan interpretasi rasio berdasarkan indikator; "
                        "konfirmasi populasi, periode dan penyebut nol."
                    )
                }

    if re.match(r"^(proyeksi|forecast|prakiraan)\b", text, re.I):
        result["classification"] = {
            "value": "Leading",
            "basis": (
                "Indikator bersifat prospektif; "
                "konfirmasi terhadap peristiwa risiko."
            )
        }

    return result


def propose_for_row(row):
    from .kri_catalog_v27 import enrich
    return enrich(row, propose(row.indicator, row.green, row.yellow, row.red))
