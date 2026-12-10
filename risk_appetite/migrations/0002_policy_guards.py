"""Protect released policies and append-only events on the local SQLite database."""
from django.db import migrations


def triggers():
    version = "risk_appetite_riskappetiteversion"
    yield "raf_policy_fields", f"""BEFORE UPDATE OF statement_id, number, year, start, end, objective,
        category_id, policy, classification, rationale, document_id, document_revision, author_id
        ON {version} WHEN OLD.status != 'Draft'"""
    yield "raf_policy_delete", f"BEFORE DELETE ON {version} WHEN OLD.status != 'Draft'"
    yield "raf_policy_status", f"""BEFORE UPDATE OF status ON {version} WHEN NOT (
        OLD.status = NEW.status OR (OLD.status='Draft' AND NEW.status IN ('Review','Withdrawn'))
        OR (OLD.status='Review' AND NEW.status='Approval') OR (OLD.status='Approval' AND NEW.status='Effective')
        OR (OLD.status='Effective' AND NEW.status='Superseded'))"""
    yield "raf_identity", "BEFORE UPDATE ON risk_appetite_riskappetitestatement"
    for child in ["boundary", "mapping"]:
        for operation, refs in [("insert", ["NEW"]), ("update", ["NEW", "OLD"]), ("delete", ["OLD"])]:
            condition = " OR ".join(f"(SELECT status FROM {version} WHERE id={ref}.version_id) != 'Draft'" for ref in refs)
            yield f"raf_{child}_{operation}", f"BEFORE {operation} ON risk_appetite_riskappetite{child} WHEN {condition}"
    for op in ["update", "delete"]:
        yield f"raf_event_{op}", f"BEFORE {op} ON risk_appetite_riskappetiteapproval"


def install(apps, editor):
    if editor.connection.vendor != "sqlite":
        raise RuntimeError("RAF tahap pertama memerlukan SQLite lokal.")
    for name, clause in triggers():
        editor.execute(f"CREATE TRIGGER {name} {clause} BEGIN SELECT RAISE(ABORT, 'RAF policy is locked'); END")


def remove(apps, editor):
    for name, _ in triggers():
        editor.execute(f"DROP TRIGGER {name}")


class Migration(migrations.Migration):
    dependencies = [("risk_appetite", "0001_initial")]
    operations = [migrations.RunPython(install, remove)]
