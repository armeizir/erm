"""Recommendation preview using the existing revision form."""

from django.core.exceptions import ValidationError
from .kri_threshold_proposals import propose as threshold_proposal
from .kri_metadata_proposals import propose as metadata_proposal
from .kri_inline_advice import threshold_check


def recommendations(row, form, meta):
    if form.is_bound:
        return []

    result = []
    notes = row.source_notes or {}

    def add(name, old, value):
        field = form.fields.get(name)

        if field is None or field.disabled:
            return

        try:
            value = field.clean(value)
        except ValidationError:
            return

        if str(old or "").strip() == str(value):
            return

        result.append({
            "field": name,
            "label": field.label or name,
            "before": old,
            "after": value,
        })

    if threshold_check(row)[0] == "block":
        p = threshold_proposal(row.green, row.yellow, row.red)
        if p:
            add("yellow", row.yellow, p["yellow"])

    candidates = metadata_proposal(
        row.indicator, row.green, row.yellow, row.red
    )

    for field_name, source_key in meta.items():
        key = (
            "classification"
            if source_key == "classification_note"
            else source_key
        )

        if key not in candidates:
            continue

        if str(notes.get(source_key) or "").strip():
            continue

        add(
            field_name,
            notes.get(source_key),
            candidates[key]["value"]
        )

    return result


def prefill(form, items):
    if form.is_bound:
        return

    for item in items:
        form.initial[item["field"]] = item["after"]
