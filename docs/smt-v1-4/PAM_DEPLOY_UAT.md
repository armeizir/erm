# Pemeriksaan PAM, deployment, rollback, dan UAT

Belum dijalankan pada production. Jangan push/deploy sebelum pengguna meninjau hasil test dan menyetujui. Semua pemeriksaan berikut dilakukan oleh operator dalam sesi PAM yang sah. Jangan menyalin secret, cookie, proof, raw log atau isi environment.

## 1. Bukti read-only sebelum deploy

```bash
cd /home/adminsvr/erm
git status --short
git rev-parse HEAD
git log -3 --oneline
git merge-base --is-ancestor 85da6a5 HEAD
systemctl show erm.service -p MainPID -p ActiveEnterTimestamp -p WorkingDirectory
systemctl is-active erm.service nginx.service erm-smt-approval-mail.timer
pgrep -a -P "$(systemctl show erm.service -p MainPID --value)"
```

Inspect unit locally to confirm ExecStart/WorkingDirectory/settings and four workers; do not copy environment values. `git merge-base` exit 0 only proves code ancestry, not worker reload.

In the **same environment as erm.service** (do not print secrets):

```bash
venv/bin/python manage.py shell --settings=riskproject.settings.prod -c 'from django.conf import settings; from django.core.cache import cache; from django.db import connection; print("DEBUG", settings.DEBUG); print("cache backend", settings.CACHES["default"]["BACKEND"]); print("cache table present", settings.CACHES["default"]["LOCATION"] in connection.introspection.table_names()); print("session engine",settings.SESSION_ENGINE); print("referrer policy", settings.SECURE_REFERRER_POLICY); print("CSRF secure",settings.CSRF_COOKIE_SECURE); print("session secure",settings.SESSION_COOKIE_SECURE); print("CSRF middleware", "django.middleware.csrf.CsrfViewMiddleware" in settings.MIDDLEWARE)'
```

Inspect headers without outputting Set-Cookie:

```bash
curl -sS -D - -o /dev/null https://erm.plnbatam.com/admin/login/ | awk 'BEGIN{IGNORECASE=1} /^HTTP\// || /^Referrer-Policy:/ || /^Cache-Control:/ || /^X-PRISMA-SMT-Release:/ || /^Age:/ || /^Via:/ || /^X-Cache:/'
```

Repeat on the actual Gunicorn listener found in the unit, with `Host: erm.plnbatam.com` and `X-Forwarded-Proto: https`. Compare with public response. Do not guess the listener. Review `sudo nginx -T` **locally only** for server/location, `proxy_set_header Host`, trusted `X-Forwarded-Proto`, `add_header Referrer-Policy`, `proxy_hide_header`, cache, and log formats. Output can contain confidential configuration; do not share it unfiltered. Require exactly one effective Referrer-Policy, no cache HIT on login/approval, and no publicly reachable Gunicorn bypassing trusted proxy.

For a failed browser request, record only: stage (pengajuan/login/konfirmasi), status, release header, presence (not values) of cookie/Origin/Referer, token rotation yes/no, document identifier and timestamp. After V1.4, correlate the page reference with `prisma.csrf` safe log lines. Existing Django CSRF log may embed URLs: operator should report only the reason category.

## 2. LOCAL push — setelah persetujuan

```bash
cd /private/tmp/prisma-smt-v1-4
git status --short
git log -1 --oneline
git diff 85da6a5 HEAD --stat
git push -u origin deploy/smt-electronic-approval-v1-4
```

## 3. Production pull — setelah persetujuan

Use a maintenance window; ask users to finish/restart approval flows. Record previous commit and secure backup of source/.env/media and SQLite via SQLite backup API. Do not copy a live database file with cp. Use the verified runtime DB path, not an assumed path. Ensure no unsaved tracked files; do not stash/reset other work automatically.

```bash
cd /home/adminsvr/erm
git status --short
git rev-parse HEAD > /home/adminsvr/erm-before-smt-v14.commit
git fetch origin deploy/smt-electronic-approval-v1-4
git merge-base --is-ancestor HEAD origin/deploy/smt-electronic-approval-v1-4
```

**Stop if ancestry check fails**: production contains commits not in this release; reconcile in a separate reviewed branch. Do not force reset.

```bash
sudo systemctl stop erm-smt-approval-mail.timer
sudo systemctl stop erm-smt-approval-mail.service
sudo systemctl stop erm.service
git pull --ff-only origin deploy/smt-electronic-approval-v1-4
venv/bin/python manage.py check --deploy --settings=riskproject.settings.prod
venv/bin/python manage.py showmigrations smt --settings=riskproject.settings.prod
venv/bin/python manage.py createcachetable --settings=riskproject.settings.prod
venv/bin/python manage.py collectstatic --noinput --settings=riskproject.settings.prod
sudo systemctl start erm.service
sudo systemctl start erm-smt-approval-mail.timer
systemctl is-active erm.service nginx.service erm-smt-approval-mail.timer
```

V1.4 adds no migration. Existing SMT migrations through 0009 must already be applied. If not, stop and review the actual migration plan before applying. Use the service environment for management commands; do not invent production SECRET_KEY. Review check warnings rather than silencing them. Nginx reload is only needed if an independently reviewed config change is made; run nginx -t first.

Verify four new workers, same expected commit and release header on repeated requests through HTTPS. Verify all nodes if behind a load balancer. Existing V1.3 worker processes must be replaced, not merely assumed restarted.

## 4. Rollback

If smoke tests fail, close approval access and stop mail timer/web service. Preserve post-deploy data; no schema rollback is needed. With a clean worktree:

```bash
cd /home/adminsvr/erm
sudo systemctl stop erm-smt-approval-mail.timer
sudo systemctl stop erm-smt-approval-mail.service
sudo systemctl stop erm.service
git switch -c rollback/smt-v14 "$(cat /home/adminsvr/erm-before-smt-v14.commit)"
venv/bin/python manage.py collectstatic --noinput --settings=riskproject.settings.prod
sudo systemctl start erm.service
sudo systemctl start erm-smt-approval-mail.timer
```

If branch name already exists use a new unique rollback name. Do not restore the old SQLite snapshot over new approvals. Verify health, original commit and workers. Rollback restores earlier behavior, including the unresolved 403 risk. Never replay POST automatically or automatically retry ambiguous email delivery.

## 5. UAT production — perlu izin perubahan dokumen

Read-only checks can be done first. Use a dedicated approved UAT document and designated accounts; do not sign or modify PI-bright-CORP-MRK-02 Rev.06 as a test without explicit authorization.

- [ ] Verify active release/commit/workers, one Referrer-Policy, no caching and safe access-log format.
- [ ] Initial GET: stages, identities, pending users, history, mail and Periksa PDF visible; no document change.
- [ ] Penyusun A submits, wrong LDAP password fails; correct login displays confirmation only. No approval until explicit POST.
- [ ] Observe CSRF rotation and Secure/Lax cookies without exporting values.
- [ ] Penyusun A confirms, then B; verifiers cannot act before both complete.
- [ ] Verifikator A/B verify individually; no Pengesah before all verify.
- [ ] Pengesah specifies allowed effective date; final PDF includes all identities/times, attachments, Draw.io and internal-approval disclaimer. PDF remains frozen.
- [ ] Return with note moves to Draft, keeps history and emails note. Re-submit produces new round.
- [ ] Back, another-tab login, expired session and expired five-minute proof fail safely or offer new form. No automatic action.
- [ ] Duplicate confirmation/replay/wrong account/unauthorized account cannot create another event or elevate rights.
- [ ] In dedicated controlled UAT only: invalid Origin, missing Referer when Origin absent, missing/mismatched CSRF are 403 with a safe reference.
- [ ] Mail timer/outbox advances once per stage; inspect delivery without automatic retries; no duplicate notification.
- [ ] Check audit identity/action/timestamp and admin log against each decision.
- [ ] If 403 persists, capture stage/reference/category and header-presence evidence; stop claim of success until cause is resolved.
