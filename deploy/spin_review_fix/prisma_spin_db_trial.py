#!/usr/bin/env python3
"""Rehearse only the reviewed ICOFR/SPIN migrations on a private SQLite copy."""
from __future__ import annotations

import ast
from contextlib import closing
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
from unittest.mock import patch

EXPECTED = {
    "0004_spin_scope",
    "0005_remove_rcmimportbatch_spin_import_has_scope_and_more",
    "0006_spinrisklink",
    "0007_merge_spin_private_evidence",
}
TARGET = "0007_merge_spin_private_evidence"
RESOLVER_SHA = "966bc158c2edb40763bae1ce96683d25bb35a5003937856a88dea26927bce0e2"


def sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def readonly(path):
    return sqlite3.connect(Path(path).resolve(strict=True).as_uri() + "?mode=ro", uri=True)


def quote(name):
    return '"' + name.replace('"', '""') + '"'


def fingerprint(path, layout=None, table_names=()):
    result = {}
    with closing(readonly(path)) as db:
        if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise RuntimeError("Integritas database salinan tidak lulus.")
        if layout is None:
            layout = {}
            tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
            for table in sorted(t for t in tables if t.startswith("icofr_") or t in table_names):
                info = db.execute("PRAGMA table_info(" + quote(table) + ")").fetchall()
                layout[table] = {
                    "columns": [r[1] for r in info],
                    "order": [r[1] for r in sorted(info, key=lambda r: r[5]) if r[5]],
                }
            if not layout:
                raise RuntimeError("Tabel ICOFR tidak tersedia pada backup.")
        for table, info in layout.items():
            columns = ",".join(map(quote, info["columns"]))
            order = ",".join(map(quote, info["order"] or info["columns"]))
            digest, count = hashlib.sha256(), 0
            for row in db.execute("SELECT " + columns + " FROM " + quote(table) + " ORDER BY " + order):
                encoded = json.dumps(row, ensure_ascii=True, separators=(",", ":"),
                                     default=lambda v: {"bytes": v.hex()}).encode()
                digest.update(len(encoded).to_bytes(8, "big"))
                digest.update(encoded)
                count += 1
            result[table] = {**info, "rows": count, "sha256": digest.hexdigest()}
    return result


PROBE = '''import json, sys
sys.path.insert(0, sys.argv[1])
from django.conf import settings
caps = {
    "module": settings.SETTINGS_MODULE,
    "databases": {alias: {"ENGINE": cfg["ENGINE"], "NAME": str(cfg["NAME"])}
                  for alias, cfg in settings.DATABASES.items()},
    "INSTALLED_APPS": list(settings.INSTALLED_APPS),
    "AUTH_USER_MODEL": settings.AUTH_USER_MODEL,
    "DEFAULT_AUTO_FIELD": settings.DEFAULT_AUTO_FIELD,
    "MIGRATION_MODULES": settings.MIGRATION_MODULES,
    "DATABASE_ROUTERS": settings.DATABASE_ROUTERS,
    "USE_TZ": settings.USE_TZ,
    "TIME_ZONE": settings.TIME_ZONE,
    "LANGUAGE_CODE": settings.LANGUAGE_CODE,
}
print("SPIN_SETTINGS_JSON:" + json.dumps(caps))
'''


def proc_bytes(path):
    try:
        return Path(path).read_bytes()
    except PermissionError:
        out = subprocess.run(["sudo", "-n", "cat", str(path)], capture_output=True)
        if out.returncode:
            raise RuntimeError("Environment layanan belum terbaca. Jalankan sudo -v, lalu ulangi alat ini.")
        return out.stdout


def service_environment(production):
    output = subprocess.check_output([
        "systemctl", "show", "erm.service", "--property=MainPID",
        "--property=WorkingDirectory", "--property=User", "--property=ActiveState",
    ], text=True)
    props = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
    if props.get("ActiveState") != "active" or int(props.get("MainPID") or 0) <= 0:
        raise RuntimeError("Layanan ERM tidak aktif; konfigurasi proses belum dapat dicocokkan.")
    if Path(props["WorkingDirectory"]).resolve() != production:
        raise RuntimeError("WorkingDirectory layanan berbeda dari checkout yang direview.")
    import pwd
    if props.get("User") != pwd.getpwuid(os.geteuid()).pw_name:
        raise RuntimeError("Jalankan alat sebagai user layanan, bukan melalui sudo untuk seluruh skrip.")
    pid = int(props["MainPID"])
    raw = proc_bytes(f"/proc/{pid}/environ")
    env = dict(os.fsdecode(item).split("=", 1) for item in raw.split(b"\0") if b"=" in item)
    args = [os.fsdecode(item) for item in proc_bytes(f"/proc/{pid}/cmdline").split(b"\0") if item]
    for i, value in enumerate(args):
        item = args[i + 1] if value in ("--env", "-e") and i + 1 < len(args) else value.removeprefix("--env=")
        if item.startswith("DJANGO_SETTINGS_MODULE="):
            env["DJANGO_SETTINGS_MODULE"] = item.split("=", 1)[1]
    defaults = []
    for node in ast.walk(ast.parse((production / "riskproject/wsgi.py").read_text())):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "setdefault" and len(node.args) >= 2
                and isinstance(node.args[0], ast.Constant)
                and node.args[0].value == "DJANGO_SETTINGS_MODULE"
                and isinstance(node.args[1], ast.Constant)):
            defaults.append(node.args[1].value)
    if "DJANGO_SETTINGS_MODULE" not in env:
        if len(defaults) != 1:
            raise RuntimeError("Default settings WSGI belum dapat ditentukan secara tunggal.")
        env["DJANGO_SETTINGS_MODULE"] = defaults[0]
    if not env["DJANGO_SETTINGS_MODULE"].startswith("riskproject.settings."):
        raise RuntimeError("Modul settings layanan di luar konfigurasi yang ditelaah.")
    return env, props


def run_child(payload):
    review, trial, root = [Path(payload[name]).resolve(strict=True) for name in ("review", "trial", "root")]
    source = Path(payload["source"]).resolve(strict=True)
    if trial != root / "trial.sqlite3" or trial == source or source.is_relative_to(root):
        raise RuntimeError("Target uji harus database salinan di direktori terpisah.")
    caps = payload["caps"]
    sys.path.insert(0, str(review))
    os.chdir(review)
    os.environ["DJANGO_SETTINGS_MODULE"] = "riskproject.settings.test"
    from django.conf import settings
    for key in ("INSTALLED_APPS", "AUTH_USER_MODEL", "DEFAULT_AUTO_FIELD", "MIGRATION_MODULES",
                "USE_TZ", "TIME_ZONE", "LANGUAGE_CODE"):
        setattr(settings, key, caps[key])
    settings.DATABASES = {alias: {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": str(trial) if alias == "default" else ":memory:",
    } for alias in caps["databases"]}
    settings.DATABASE_ROUTERS = []
    settings.BASE_DIR = review
    settings.CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.LOGGING_CONFIG = None
    settings.LOGGING = {}
    isolated = Path(tempfile.mkdtemp(prefix="trial_files_", dir=root))
    os.chmod(isolated, 0o700)
    destinations = {"MEDIA_ROOT", "PRIVATE_EVIDENCE_ROOT", "STATIC_ROOT"}
    destinations |= {name for name in dir(settings)
                     if name.endswith(("_ROOT", "_DIR")) and any(
                         token in name for token in ("EVIDENCE", "UPLOAD", "PRIVATE_MEDIA"))}
    for name in destinations:
        target = isolated / name.lower()
        target.mkdir(mode=0o700)
        setattr(settings, name, str(target))

    def deny(*args, **kwargs):
        raise RuntimeError("Koneksi eksternal ditahan selama uji migrasi salinan.")

    with patch.object(socket.socket, "connect", deny), patch.object(socket.socket, "connect_ex", deny):
        import django
        django.setup()
        from django.db import connections
        from django.db.migrations.executor import MigrationExecutor
        from django.core.management import call_command
        connection = connections["default"]
        if Path(connection.settings_dict["NAME"]).resolve() != trial:
            raise RuntimeError("Koneksi uji belum mengarah ke salinan.")
        executor = MigrationExecutor(connection)
        executor.loader.check_consistent_history(connection)
        conflicts = executor.loader.detect_conflicts()
        if conflicts:
            raise RuntimeError("Konflik graph migrasi: " + repr(conflicts))
        plan = executor.migration_plan([("icofr", TARGET)])
        actual = {(migration.app_label, migration.name) for migration, backwards in plan}
        if any(backwards for migration, backwards in plan) or not actual <= {("icofr", n) for n in EXPECTED}:
            raise RuntimeError("Rencana migrasi di luar empat migrasi SPIN: " + repr(sorted(actual)))
        print("TRIAL DATABASE:", trial, flush=True)
        print("PLAN:", ", ".join(migration.name for migration, backwards in plan) or "sudah diterapkan pada salinan", flush=True)
        from django.apps import apps
        scope_names = ("scope_icofr", "scope_operations", "scope_compliance", "scope_nonfinancial")
        model_info = {
            "tables": sorted({model._meta.db_table for model in
                              apps.get_app_config("icofr").get_models(include_auto_created=True)
                              if not model._meta.proxy}),
            "scope_models": {},
            "risk_link_table": apps.get_model("icofr", "SPINRiskLink")._meta.db_table,
        }
        for name in ("RCMSet", "RCMImportBatch"):
            model = apps.get_model("icofr", name)
            model_info["scope_models"][name] = {
                "table": model._meta.db_table,
                "columns": {name: model._meta.get_field(name).column for name in scope_names},
            }
        baseline = fingerprint(root / "before.sqlite3", table_names=model_info["tables"])
        if fingerprint(trial, baseline) != baseline:
            raise RuntimeError("Isi kolom lama pada trial berbeda dari backup.")
        call_command("migrate", "icofr", TARGET, interactive=False, verbosity=1)
        (root / "trial_model_tables.json").write_text(json.dumps(model_info, indent=2) + "\n")
        connections.close_all()


def validate_trial_data(backup, trial, model_info):
    baseline = fingerprint(backup, table_names=model_info["tables"])
    after = fingerprint(trial, baseline)
    if after != baseline:
        changed = [table for table in baseline if baseline[table] != after.get(table)]
        raise RuntimeError("Data kolom lama berubah pada salinan: " + ", ".join(changed))
    with closing(readonly(trial)) as db:
        if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise RuntimeError("Relasi foreign key pada salinan tidak konsisten.")
        applied = {r[0] for r in db.execute("SELECT name FROM django_migrations WHERE app='icofr'")}
        if not EXPECTED <= applied or "0004_private_evidence_storage" not in applied:
            raise RuntimeError("Status migrasi salinan belum lengkap.")
        for name in ("RCMSet", "RCMImportBatch"):
            info = model_info["scope_models"][name]
            columns = info["columns"]
            conditions = " OR ".join(
                quote(columns[field]) + " IS NOT " + str(value)
                for field, value in (("scope_icofr", 1), ("scope_operations", 0),
                                     ("scope_compliance", 0), ("scope_nonfinancial", 0))
            )
            bad = db.execute("SELECT COUNT(*) FROM " + quote(info["table"]) + " WHERE " + conditions).fetchone()[0]
            if bad:
                raise RuntimeError("Cakupan awal data lama berubah: " + info["table"])
        if db.execute("SELECT COUNT(*) FROM " + quote(model_info["risk_link_table"])).fetchone()[0]:
            raise RuntimeError("Pemetaan risiko baru seharusnya masih kosong pada salinan.")
    return baseline


def main():
    os.umask(0o077)
    home = Path.home()
    production = (home / "erm").resolve(strict=True)
    root = Path((home / "prisma_spin_db_review_path.txt").read_text().strip()).resolve(strict=True)
    if root == production or production in root.parents:
        raise RuntimeError("Folder salinan harus terpisah dari checkout produksi.")
    metadata = json.loads((root / "metadata.json").read_text())
    source, backup, trial = [Path(metadata[key]).resolve(strict=True) for key in ("source", "backup", "trial")]
    if backup != root / "before.sqlite3" or trial != root / "trial.sqlite3" or len({source, backup, trial}) != 3:
        raise RuntimeError("Lokasi database belum sesuai dengan backup yang dibuat.")
    if sha(backup) != metadata["backup_sha256"]:
        raise RuntimeError("Isi backup sudah berubah; uji ditahan.")
    review = Path(metadata["review"]).resolve(strict=True)
    if review != Path((home / "prisma_spin_review_path.txt").read_text().strip()).resolve(strict=True):
        raise RuntimeError("Lokasi review berubah sejak backup dibuat.")
    resolver_path = home / "prisma_spin_tools.TwsTEM/prisma_spin_review_fix/resolve_review.py"
    if sha(resolver_path) != RESOLVER_SHA:
        raise RuntimeError("Versi alat review berbeda.")
    spec = importlib.util.spec_from_file_location("spin_review_resolver", resolver_path)
    resolver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(resolver)
    ctx = resolver.Context(review, production)
    ctx.check_finished()
    if ctx.head != metadata["production_head"]:
        raise RuntimeError("HEAD produksi berubah sejak backup dibuat.")
    entries = ctx.entries()
    env, props = service_environment(production)
    probe = subprocess.run([sys.executable, "-c", PROBE, str(production)], cwd=production,
                           env=env, capture_output=True, text=True)
    if probe.returncode:
        (root / "settings_probe_error.log").write_text(probe.stderr)
        raise RuntimeError("Settings layanan gagal dimuat. Detail privat: " + str(root / "settings_probe_error.log"))
    records = [line.removeprefix("SPIN_SETTINGS_JSON:") for line in probe.stdout.splitlines()
               if line.startswith("SPIN_SETTINGS_JSON:")]
    if len(records) != 1:
        raise RuntimeError("Hasil pemeriksaan settings belum dapat dibaca.")
    caps = json.loads(records[0])
    config = caps["databases"].get("default", {})
    print("SERVICE SETTINGS:", caps["module"], flush=True)
    print("SERVICE DATABASE:", config.get("NAME"), flush=True)
    configured = Path(config.get("NAME", "")).expanduser()
    if not configured.is_absolute():
        configured = production / configured
    if config.get("ENGINE") != "django.db.backends.sqlite3" or configured.resolve(strict=True) != source:
        raise RuntimeError("Database layanan berbeda dari sumber backup. Tidak ada migrasi dijalankan.")
    if caps["DATABASE_ROUTERS"] or caps["MIGRATION_MODULES"].get("icofr", "icofr.migrations") is None:
        raise RuntimeError("Routing atau modul migrasi khusus perlu ditelaah terlebih dahulu.")
    payload = {"root": str(root), "review": str(review), "trial": str(trial),
               "source": str(source), "caps": caps}
    child = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--child"],
                           input=json.dumps(payload), text=True, cwd=production, env=env)
    if child.returncode:
        raise RuntimeError("Uji migrasi pada salinan gagal; produksi tidak dimigrasi.")
    model_info = json.loads((root / "trial_model_tables.json").read_text())
    baseline = validate_trial_data(backup, trial, model_info)
    if sha(backup) != metadata["backup_sha256"]:
        raise RuntimeError("Backup berubah selama pengujian.")
    ctx.check_finished()
    if ctx.entries() != entries:
        raise RuntimeError("Staging kode berubah selama pengujian.")
    receipt = {"production_head": ctx.head, "incoming": ctx.incoming, "review_entries": entries,
               "backup_sha256": metadata["backup_sha256"], "trial": str(trial),
               "service_settings": caps["module"], "service_database": str(configured.resolve()),
               "service_pid": props["MainPID"], "legacy_tables": baseline,
               "model_tables": model_info}
    (root / "rehearsal_pass.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print("LEGACY DATA PASS:", len(baseline), "tabel;", sum(t["rows"] for t in baseline.values()), "baris lama tetap sama.")
    print("COPY MIGRATION PASS: empat migrasi SPIN lulus pada salinan data produksi.")
    print("RECEIPT:", root / "rehearsal_pass.json")
    print("Produksi belum dimigrasi, di-commit, atau direstart oleh alat ini.")


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--child"]:
            run_child(json.load(sys.stdin))
        elif sys.argv[1:]:
            raise RuntimeError("Argumen tidak dikenali.")
        else:
            main()
    except Exception as exc:
        raise SystemExit("STOP: " + str(exc))
