#!/usr/bin/env python3
"""Install the reviewed SPIN merge, with a fresh offline backup and guarded recovery."""
from __future__ import annotations

import ast
from contextlib import closing
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time

TRIAL_SHA = "1c5b37b4a9b6216b42dfdbe5b83cdc3b8804e640e133caeb5ffb434f43b25239"
RESOLVER_SHA = "966bc158c2edb40763bae1ce96683d25bb35a5003937856a88dea26927bce0e2"
INCOMING = "1219d4842eb47e00fe221f6dfd2e19a16d1b7017"
BRANCH = "fix/infra-impact-local"
RELEASE_REF = "refs/heads/deploy/spin-prod-20261206"
SERVICE = "erm.service"


def run(args, *, cwd=None, env=None, data=None, capture=True):
    result = subprocess.run(args, cwd=cwd, env=env, input=data, text=True,
                            capture_output=capture)
    if result.returncode:
        detail = (result.stderr or result.stdout or "").strip() if capture else ""
        raise RuntimeError(detail or "Perintah gagal: " + str(args[0]))
    return result.stdout.strip() if capture else None


def git(root, *args):
    return run(["git", "-C", str(root), *args])


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def load_module(name, path, expected):
    path = Path(path).resolve(strict=True)
    if digest(path) != expected:
        raise RuntimeError("Checksum alat pendamping berbeda: " + path.name)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def entries(root):
    value = subprocess.check_output(["git", "-C", str(root), "ls-files", "--stage", "-z"])
    return hashlib.sha256(value).hexdigest()


def clean(root):
    git(root, "diff", "--quiet")
    git(root, "diff", "--cached", "--quiet")


def branch_guard(production):
    if git(production, "symbolic-ref", "--short", "HEAD") != BRANCH:
        raise RuntimeError("Branch checkout produksi berubah.")
    clean(production)


def guard_added_paths(production, review, base, candidate):
    added = subprocess.check_output([
        "git", "-C", str(review), "diff", "--name-only", "--diff-filter=A",
        "-z", base, candidate, "--",
    ]).decode().rstrip("\0").split("\0")
    for name in filter(None, added):
        target = production / name
        if target.exists() or target.is_symlink():
            raise RuntimeError("Berkas lokal bertabrakan dengan file baru rilis: " + name)
        parent = target.parent
        while parent != production:
            if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
                raise RuntimeError("Direktori file rilis bertabrakan: " + str(parent))
            parent = parent.parent


def check_safeguard(old_text, new_text):
    def nodes(text):
        return {n.name: ast.dump(n, include_attributes=False)
                for n in ast.parse(text).body if isinstance(n, ast.FunctionDef)}
    name = "_refuse_sample_delete_after_submit"
    before, after = nodes(old_text), nodes(new_text)
    if name not in before or after.get(name) != before[name]:
        raise RuntimeError("Pengaman penghapusan sampel CSA berubah.")


def prepare_release(production, review, receipt, resolver):
    """Commit only the tested tree; also accept the same already-created merge."""
    branch_guard(production)
    base, incoming = receipt["production_head"], receipt["incoming"]
    if incoming != INCOMING or git(production, "rev-parse", "HEAD") != base:
        raise RuntimeError("HEAD produksi atau sumber SPIN berbeda dari uji yang lulus.")
    common = lambda p: (p / git(p, "rev-parse", "--git-common-dir")).resolve()
    if not (review / ".git").is_file() or common(review) != common(production):
        raise RuntimeError("Review harus linked worktree dari produksi.")
    if subprocess.run(["git", "-C", str(review), "symbolic-ref", "-q", "HEAD"],
                      capture_output=True).returncode == 0:
        raise RuntimeError("Review harus tetap detached HEAD.")
    if entries(review) != receipt["review_entries"]:
        raise RuntimeError("Isi staging berbeda dari versi yang diuji.")
    git(review, "diff", "--quiet")
    old_models = git(production, "show", base + ":icofr/models.py")
    new_models = (review / "icofr/models.py").read_text()
    resolver.validate_models(new_models, old_models)
    check_safeguard(old_models, new_models)
    current = git(review, "rev-parse", "HEAD")
    if current == base:
        ctx = resolver.Context(review, production)
        ctx.check_finished()
        tree = git(review, "write-tree")
    else:
        clean(review)
        if git(review, "show", "-s", "--format=%P", current).split() != [base, incoming]:
            raise RuntimeError("Commit review bukan merge dua parent yang sudah diuji.")
        tree = git(review, "rev-parse", current + "^{tree}")
    changes = set(git(review, "diff", "--name-only", base, tree, "--").splitlines())
    if changes != resolver.SPIN_PATHS | {resolver.MERGE}:
        raise RuntimeError("Daftar file rilis berbeda dari 21 file SPIN yang ditelaah.")
    if (review / resolver.MERGE).read_text() != resolver.MIGRATION_TEXT:
        raise RuntimeError("Isi migrasi penghubung berbeda.")
    git(review, "diff", "--exit-code", base, tree, "--", "smt", "static", "deploy",
        resolver.PRIVATE)
    git(review, "diff", "--check", base, tree, "--")
    guard_added_paths(production, review, base, tree)
    if current == base:
        git(review, "-c", "commit.gpgsign=false", "commit", "-m",
            "Deploy SPIN with production evidence safeguards")
        current = git(review, "rev-parse", "HEAD")
    if git(review, "show", "-s", "--format=%P", current).split() != [base, incoming]:
        raise RuntimeError("Parent commit rilis berbeda.")
    if git(review, "rev-parse", current + "^{tree}") != tree or entries(review) != receipt["review_entries"]:
        raise RuntimeError("Tree atau index berubah saat commit; produksi belum diganti.")
    clean(review)
    existing = subprocess.run(["git", "-C", str(production), "rev-parse", "--verify", RELEASE_REF],
                              capture_output=True, text=True)
    if existing.returncode:
        git(production, "update-ref", RELEASE_REF, current, "0" * 40)
    elif existing.stdout.strip() != current:
        raise RuntimeError("Branch rilis sudah menunjuk commit lain; tidak ditimpa.")
    print("RELEASE COMMIT:", current, flush=True)
    return current


def snapshot(source, destination):
    source = Path(source).resolve(strict=True)
    destination = Path(destination)
    if destination.exists() or source == destination.resolve():
        raise RuntimeError("Tujuan backup harus file baru yang terpisah.")
    fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(fd)
    deadline = time.monotonic() + 180

    def progress(status, remaining, total):
        if time.monotonic() > deadline:
            raise TimeoutError("Pembuatan backup melewati batas waktu.")

    with closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True, timeout=15)) as reader:
        with closing(sqlite3.connect(destination)) as writer:
            reader.backup(writer, pages=512, progress=progress, sleep=0.1)
    with closing(sqlite3.connect(destination.as_uri() + "?mode=ro", uri=True)) as check:
        if check.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise RuntimeError("Integritas backup tidak lulus.")


def service_state():
    out = run(["systemctl", "show", SERVICE, "--property=ActiveState", "--property=SubState",
               "--property=MainPID"])
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def stop_service():
    run(["sudo", "-n", "systemctl", "stop", SERVICE])
    state = service_state()
    if state.get("ActiveState") not in {"inactive", "failed"} or int(state.get("MainPID") or 0):
        raise RuntimeError("Layanan belum berhenti; database tidak boleh diubah.")


def start_service():
    run(["sudo", "-n", "systemctl", "start", SERVICE])
    deadline, stable_pid, stable_since = time.monotonic() + 30, None, None
    while time.monotonic() < deadline:
        state = service_state()
        pid = state.get("MainPID")
        good = state.get("ActiveState") == "active" and int(pid or 0) > 0
        if good:
            if pid != stable_pid:
                stable_pid, stable_since = pid, time.monotonic()
            elif time.monotonic() - stable_since >= 5:
                print("SERVICE ACTIVE:", SERVICE, "PID", pid, flush=True)
                return
        else:
            stable_pid, stable_since = None, None
            if state.get("ActiveState") == "failed":
                break
        time.sleep(1)
    raise RuntimeError("Layanan belum stabil setelah start; periksa journal erm.service.")


def runtime_caps(production, helper, env):
    out = run([sys.executable, "-c", helper.PROBE, str(production)], cwd=production, env=env)
    records = [line.removeprefix("SPIN_SETTINGS_JSON:") for line in out.splitlines()
               if line.startswith("SPIN_SETTINGS_JSON:")]
    if len(records) != 1:
        raise RuntimeError("Konfigurasi proses belum dapat dicocokkan.")
    return json.loads(records[0])


def live_child(payload, smoke=False):
    """Use real service settings; reject a different database before any command."""
    production, source = [Path(payload[n]).resolve(strict=True) for n in ("production", "source")]
    sys.path.insert(0, str(production))
    os.chdir(production)
    import django
    from django.conf import settings
    if settings.SETTINGS_MODULE != payload["module"] or settings.DATABASE_ROUTERS:
        raise RuntimeError("Settings/routing migrasi produksi berbeda.")
    config = settings.DATABASES["default"]
    if config["ENGINE"] != "django.db.backends.sqlite3" or Path(config["NAME"]).resolve() != source:
        raise RuntimeError("Koneksi produksi tidak cocok dengan backup terbaru.")
    django.setup()
    from django.core.management import call_command
    from django.db import connections
    from django.db.migrations.executor import MigrationExecutor
    executor = MigrationExecutor(connections["default"])
    executor.loader.check_consistent_history(connections["default"])
    if executor.loader.detect_conflicts():
        raise RuntimeError("Masih ada konflik graph migrasi produksi.")
    target = "0007_merge_spin_private_evidence"
    plan = executor.migration_plan([("icofr", target)])
    allowed = {("icofr", n) for n in (
        "0004_spin_scope", "0005_remove_rcmimportbatch_spin_import_has_scope_and_more",
        "0006_spinrisklink", target)}
    if any(backwards or (migration.app_label, migration.name) not in allowed
           for migration, backwards in plan):
        raise RuntimeError("Rencana migrasi produksi melampaui empat migrasi SPIN.")
    if not smoke:
        call_command("check")
        call_command("migrate", "icofr", target, interactive=False, verbosity=1)
    else:
        if plan:
            raise RuntimeError("Migrasi produksi belum lengkap.")
        from django.apps import apps
        for name in ("RCMSet", "RCMImportBatch", "SPINRiskLink"):
            model = apps.get_model("icofr", name)
            list(model._default_manager.all()[:1])
        from django.test import Client
        from django.urls import get_resolver, reverse
        host = next((h.lstrip(".") for h in settings.ALLOWED_HOSTS
                     if h and h != "*" and ":" not in h), "localhost")
        namespaces = get_resolver().namespace_dict
        candidates = [name for name in ("risk_admin", "admin") if name in namespaces]
        candidates += [name for name, item in namespaces.items()
                       if name not in candidates and getattr(item[1], "app_name", None) == "admin"]
        if not candidates:
            raise RuntimeError("URL login admin belum dapat ditemukan.")
        response = Client(HTTP_HOST=host).get(reverse(candidates[0] + ":login"), secure=True)
        if response.status_code != 200:
            raise RuntimeError("Pemeriksaan halaman login internal: HTTP " + str(response.status_code))
        print("APP SMOKE PASS: model SPIN terbaca; login internal HTTP 200.", flush=True)
    connections.close_all()


class Cutover:
    def __init__(self, production, review, source, release, base, env, caps, helper, root):
        self.production, self.review, self.source = production, review, source
        self.release, self.base, self.env, self.caps = release, base, env, caps
        self.helper, self.root = helper, root
        self.backup = root / "before.sqlite3"
        self.database_touched = False
        self.start_attempted = False
        self.stop_attempted = False
        self.record = {"production": str(production), "source": str(source),
                       "old_commit": base, "release_commit": release,
                       "settings": caps["module"], "backup": str(self.backup)}

    def phase(self, name, **items):
        self.record.update(items)
        self.record["phase"] = name
        (self.root / "deployment.json").write_text(json.dumps(self.record, indent=2) + "\n")
        print("PHASE:", name, flush=True)

    def subprocess_live(self, smoke=False):
        payload = {"production": str(self.production), "source": str(self.source),
                   "module": self.caps["module"]}
        run([sys.executable, str(Path(__file__).resolve()), "--smoke" if smoke else "--live"],
            cwd=self.production, env=self.env, data=json.dumps(payload), capture=False)

    def rehearse(self):
        target = self.root / "trial.sqlite3"
        snapshot(self.backup, target)
        payload = {"root": str(self.root), "review": str(self.review), "trial": str(target),
                   "source": str(self.source), "caps": self.caps}
        run([sys.executable, str(Path(self.helper.__file__).resolve()), "--child"],
            cwd=self.production, env=self.env, data=json.dumps(payload), capture=False)
        info = json.loads((self.root / "trial_model_tables.json").read_text())
        self.helper.validate_trial_data(self.backup, target, info)
        return info

    def restore_database(self):
        if digest(self.backup) != self.record["backup_sha256"]:
            raise RuntimeError("Backup pemulihan telah berubah.")
        with closing(self.helper.readonly(self.backup)) as reader:
            with closing(sqlite3.connect(self.source.as_uri() + "?mode=rw", uri=True, timeout=15)) as writer:
                deadline = time.monotonic() + 180

                def progress(status, remaining, total):
                    if time.monotonic() > deadline:
                        raise TimeoutError("Pemulihan database melewati batas waktu.")

                reader.backup(writer, pages=512, progress=progress, sleep=0.1)
        with closing(self.helper.readonly(self.backup)) as db:
            tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        before = self.helper.fingerprint(self.backup, table_names=tables)
        if before != self.helper.fingerprint(self.source, before):
            raise RuntimeError("Isi database hasil pemulihan belum cocok dengan backup.")

    def recover(self):
        if self.start_attempted:
            # Once users might have connected, restoring a snapshot could lose new writes.
            self.phase("NEEDS_REVIEW_AFTER_START")
            stop_service()
            raise RuntimeError("Layanan dihentikan karena pemeriksaan setelah start gagal. Kode/database baru dipertahankan agar data baru tidak tertimpa.")
        stop_service()
        branch_guard(self.production)
        head = git(self.production, "rev-parse", "HEAD")
        if head not in {self.base, self.release}:
            raise RuntimeError("Kode produksi berubah oleh proses lain; pemulihan otomatis ditahan.")
        if self.database_touched:
            self.restore_database()
        if head == self.release:
            git(self.production, "-c", "commit.gpgsign=false", "revert", "-m", "1", "--no-edit", self.release)
            if git(self.production, "rev-parse", "HEAD^{tree}") != git(self.production, "rev-parse", self.base + "^{tree}"):
                raise RuntimeError("Tree kode setelah revert belum cocok dengan sebelum pemasangan.")
            clean(self.production)
        self.phase("ROLLED_BACK", rollback_commit=git(self.production, "rev-parse", "HEAD"))
        start_service()
        print("ROLLBACK PASS: kode/database sebelum pemasangan aktif kembali.", flush=True)

    def execute(self):
        self.phase("PREPARED")
        try:
            self.stop_attempted = True
            stop_service()
            self.phase("SERVICE_STOPPED")
            with closing(self.helper.readonly(self.source)) as monitor:
                version = monitor.execute("PRAGMA data_version").fetchone()[0]
                snapshot(self.source, self.backup)
                self.phase("FRESH_BACKUP_PASS", backup_sha256=digest(self.backup))
                info = self.rehearse()
                if monitor.execute("PRAGMA data_version").fetchone()[0] != version:
                    raise RuntimeError("Database masih ditulis proses lain selama jeda layanan.")
            branch_guard(self.production)
            if git(self.production, "rev-parse", "HEAD") != self.base:
                raise RuntimeError("HEAD berubah selama backup.")
            if git(self.review, "rev-parse", "HEAD") != self.release:
                raise RuntimeError("Commit review berubah selama backup.")
            clean(self.review)
            guard_added_paths(self.production, self.review, self.base, self.release)
            self.phase("FRESH_REHEARSAL_PASS")
            git(self.production, "merge", "--ff-only", self.release)
            self.phase("CODE_INSTALLED")
            self.database_touched = True
            self.subprocess_live()
            self.helper.validate_trial_data(self.backup, self.source, info)
            self.phase("PRODUCTION_MIGRATION_PASS")
            self.subprocess_live(smoke=True)
            branch_guard(self.production)
            if git(self.production, "rev-parse", "HEAD") != self.release:
                raise RuntimeError("Commit produksi berubah sebelum start.")
            self.phase("PRESTART_CHECKS_PASS")
            self.start_attempted = True
            start_service()
            self.phase("DEPLOY_PASS")
            print("DEPLOY PASS: kode SPIN terpasang, migrasi produksi lulus, erm.service aktif.", flush=True)
            print("BACKUP:", self.backup, flush=True)
            print("RECEIPT:", self.root / "deployment.json", flush=True)
        except (Exception, KeyboardInterrupt) as exc:
            print("INSTALL ERROR:", str(exc) or type(exc).__name__, flush=True)
            if self.stop_attempted:
                try:
                    self.recover()
                except Exception as recovery_error:
                    print("RECOVERY NEEDS REVIEW:", recovery_error, flush=True)
            raise RuntimeError("Pemasangan belum dinyatakan berhasil. Detail: " + str(self.root / "deployment.json")) from exc


def main():
    os.umask(0o077)
    home = Path.home()
    with (home / "prisma_spin_deploy.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Pemasangan SPIN sedang dijalankan pada sesi lain.")
        production = (home / "erm").resolve(strict=True)
        review = Path((home / "prisma_spin_review_path.txt").read_text().strip()).resolve(strict=True)
        prior = Path((home / "prisma_spin_db_review_path.txt").read_text().strip()).resolve(strict=True)
        receipt = json.loads((prior / "rehearsal_pass.json").read_text())
        metadata = json.loads((prior / "metadata.json").read_text())
        helper = load_module("spin_db_helper", Path(__file__).with_name("prisma_spin_db_trial.py"), TRIAL_SHA)
        resolver = load_module("spin_resolver", home / "prisma_spin_tools.TwsTEM/prisma_spin_review_fix/resolve_review.py", RESOLVER_SHA)
        source = Path(receipt["service_database"]).resolve(strict=True)
        if source != (production / "db.sqlite3").resolve(strict=True):
            raise RuntimeError("Lokasi database berbeda dari sumber yang diuji.")
        if review != Path(metadata["review"]).resolve(strict=True) or production == review or review.is_relative_to(production):
            raise RuntimeError("Lokasi review berbeda dari uji yang lulus.")
        if receipt["production_head"] != metadata["production_head"] or receipt["backup_sha256"] != metadata["backup_sha256"]:
            raise RuntimeError("Receipt dan metadata backup tidak cocok.")
        if digest(prior / "before.sqlite3") != receipt["backup_sha256"]:
            raise RuntimeError("Backup uji terdahulu berubah.")
        env, props = helper.service_environment(production)
        caps = runtime_caps(production, helper, env)
        cfg = caps["databases"].get("default", {})
        if caps["module"] != receipt["service_settings"] or cfg.get("ENGINE") != "django.db.backends.sqlite3":
            raise RuntimeError("Settings layanan berbeda dari uji yang lulus.")
        configured = Path(cfg.get("NAME", "")).expanduser()
        if not configured.is_absolute():
            configured = production / configured
        if configured.resolve(strict=True) != source or caps["DATABASE_ROUTERS"]:
            raise RuntimeError("Database/routing layanan berbeda.")
        if shutil.disk_usage(home).free < source.stat().st_size * 3 + 20_000_000:
            raise RuntimeError("Ruang disk belum cukup untuk backup dan uji terbaru.")
        release = prepare_release(production, review, receipt, resolver)
        root = Path(tempfile.mkdtemp(prefix="prisma_spin_deploy_", dir=home))
        os.chmod(root, 0o700)
        (home / "prisma_spin_deployment_path.txt").write_text(str(root) + "\n")
        print("SERVICE SETTINGS:", caps["module"], flush=True)
        print("SERVICE DATABASE:", source, flush=True)
        print("MAINTENANCE: erm.service dihentikan sementara untuk backup dan migrasi.", flush=True)
        Cutover(production, review, source, release, receipt["production_head"], env, caps, helper, root).execute()


if __name__ == "__main__":
    try:
        if sys.argv[1:] in (["--live"], ["--smoke"]):
            live_child(json.load(sys.stdin), smoke=sys.argv[1] == "--smoke")
        elif sys.argv[1:]:
            raise RuntimeError("Argumen tidak dikenali.")
        else:
            main()
    except (Exception, KeyboardInterrupt) as exc:
        raise SystemExit("STOP: " + (str(exc) or type(exc).__name__))
