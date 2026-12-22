# PRISMA SMT Electronic Approval V1.4

## Status dan batas bukti

Release worktree: `/private/tmp/prisma-smt-v1-4`, branch `deploy/smt-electronic-approval-v1-4`, basis V1.3 `85da6a5`. Backup source sebelum edit: `/private/tmp/prisma-smt-v1-3-source-backup.tar.gz`. Workspace WIP utama tidak diubah. Branch belum dipush, production belum dideploy.

**Akar penyebab insiden production belum terkonfirmasi.** Akses PAM belum tersedia. Tidak ada bukti commit aktif, worker, header Nginx, cookie browser pengguna, maupun alasan penolakan production. V1.3 pada remote-tracking lokal bukan bukti deploy. Jangan menyatakan V1.4 menyelesaikan insiden sebelum UAT production.

Bukti source: V1.3 hanya mengganti Referrer-Policy pada response approval dan menambah test POST pengajuan HTTPS; test tersebut tidak melakukan login ulang dan konfirmasi akhir. Django merotasi CSRF token saat login. Test V1.4 mereproduksi 403 ketika formulir lama dikirim sesudah login; token baru diterima. Itu penyebab yang terverifikasi **untuk skenario lokal**, bukan atribusi insiden production.

## Audit

| Pertanyaan | Temuan source / batas verifikasi |
|---|---|
| POST mana gagal? | Production belum diketahui. Diagnostik baru membedakan submission, login, confirmation, other. |
| Cookie dan formulir cocok? | Template memiliki satu CSRF input per form; browser test memeriksa DOM aktual. Nilai production belum tersedia. |
| Token berubah setelah login? | Ya, perilaku Django login, diuji assertion sebelum/sesudah. |
| Form lama setelah redirect? | Redirect GET membangun form baru. Back/bfcache/multi-tab dapat membawa form lama; recovery eksplisit tersedia, tanpa retry POST otomatis. |
| Nested form / action? | Approval extends base_site, bukan change_form; form logout header terpisah. V1.4 action eksplisit tanpa query proof. |
| Origin / Referer? | Test browser memeriksa keberadaan kedua header pada POST. Production harus dilihat pada DevTools, tanpa menyalin nilainya. |
| Policy ganda? | Source Django same-origin; konfigurasi Nginx belum tersedia. Periksa header publik dan upstream. |
| Cache? | admin_view sudah never_cache. V1.4 no-store/no-cache juga diterapkan pada login dan response penolakan. Nginx/browser production tetap perlu diperiksa. |
| CSRF middleware / admin_view? | Aktif; route dibungkus admin_view; tidak ada csrf_exempt baru. Negative tests tetap menolak Origin/Referer/token tidak sah. |
| Konsistensi intent 4 worker? | Default DatabaseCache `prisma_cache`, bukan LocMemCache. Test empat subprocess memakai SQLite sementara. |
| Shared cache aktual? | Source benar; override/settings/table/runtime production belum terverifikasi. Check deploy baru menolak LocMem/Dummy. |
| Backend mengubah session/token? | PLNLDAPBackend mengembalikan user; Django login mengelola session/token. Backend existing dan validasi transport tidak diubah. |
| Commit/worker benar? | Belum dapat dipastikan tanpa PAM. Header aplikasi baru `X-PRISMA-SMT-Release: 1.4` membantu memeriksa response yang benar-benar dilayani. |

File yang ditelaah: electronic_admin/auth/approval/models/mail/pdf, multi_approval, admin, apps, forms, pdf, kedua template SMT, risk/backends, riskproject/admin_site, settings, base_site dan login bawaan Django. Tidak ada middleware custom pada jalur V1.3; middleware V1.4 hanya mengatur header response. JavaScript editor dokumen tidak dimuat oleh halaman approval.

## Perubahan sebelum → sesudah

- 403 generik → halaman pemulihan dengan kode referensi; administrator mendapat kategori alasan dan tahap POST.
- Form action kosong (dapat membawa query proof) → URL approval eksplisit tanpa query.
- Restorasi bfcache dapat menampilkan form lama → halaman dipanggil ulang via GET saat `pageshow.persisted`; form multi-tab kedaluwarsa tetap ditolak dengan aman.
- Bukti login kedaluwarsa pada POST → pesan kedaluwarsa dan tautan memulai ulang, tetap status 403.
- Cache/header login bergantung pada konfigurasi global → no-store/no-cache, same-origin dan identitas release pada login/approval, termasuk error/redirect.
- Label generik → label Tanda Tangani Internal / Verifikasi / Pengesahan sesuai peran, daftar penunggu.
- Email pengembalian tanpa catatan → catatan audit pengembalian disertakan dalam outbox.
- Test hanya pengajuan HTTPS → login salah (LDAP mock), rotasi token, konfirmasi, session/proof expired, salah akun, replay, klasifikasi CSRF dan uji browser HTTPS lengkap.

Intent tetap menggunakan TTL 300 detik dan shared cache existing; login tidak menandatangani dokumen. Approval hanya setelah POST CSRF valid dan konfirmasi eksplisit. Persyaratan reauthentication, izin peran, stamp, transaksi, unique constraint, outbox, dan PDF final dipertahankan. Tidak ada perubahan skema database.

## Diagnostik aman

`prisma.csrf` mencatat hanya reference acak, reason code, stage, dan boolean secure/cookie/origin/referer. Tidak mencatat user, password, URL, query, cookie, token, session ID, proof atau credential LDAP. Filter logger `django.security.csrf` menghilangkan raw reason/request yang bisa mengandung URL dari header. Kode reference tampil pada halaman 403. DEBUG tetap false di production.

Logging akses Nginx/Gunicorn berada di luar patch aplikasi: konfigurasi `$request` / `$request_uri` / `$http_referer` dapat mencatat query reauth. Sebelum UAT, tinjau format secara lokal melalui PAM; gunakan format tersanitasi berbasis `$uri` untuk jalur login/approval, tanpa query/Referer/cookie/body. Jangan membagikan raw access log, journal atau HAR. Jangan mengubah format tanpa review konfigurasi konkret.

## Pengujian

Lihat `TEST_RESULTS.md` untuk hasil aktual. Semua test memakai database sementara, bukan db.sqlite3 bisnis. Test browser memakai Chrome lokal, HTTPS dengan sertifikat self-signed khusus test (`ignore_https_errors=True`), cookie Secure/Lax dan DEBUG=False. Backend akun darurat existing dipakai untuk browser; jalur LDAP diuji dengan mock pada metode authenticate existing. Tidak menghubungi LDAP/SMTP production. Ini tidak membuktikan sertifikat TLS publik, PAM atau Nginx production.

## Risiko tersisa

- Nginx dapat menambah/menimpa Referrer-Policy atau cache; worker lama dapat masih melayani request. Perlu bukti PAM.
- Sesi global logout saat reauthentication tetap dipertahankan karena belum terbukti perlu mengganti arsitektur; tab lain dapat menjadi kedaluwarsa dan perlu dibuka ulang.
- SQLite yang sibuk/cache penuh dapat menyebabkan intent tidak tersedia; gagal secara tertutup dan pengguna perlu mengajukan ulang. Restart tidak menghapus DatabaseCache tetapi cache eviction/expiry bisa menghapus intent.
- Check cache tidak membuktikan semua mesin memakai database/cache yang sama; uji runtime production tetap wajib.
- Delivery SMTP ambigu tetap `failed/sending` dan tidak otomatis dikirim ulang. Status sent bukan bukti sampai inbox.

## Berkas perubahan

| Berkas | Tujuan |
|---|---|
| `riskproject/csrf.py` | Failure view, kategori diagnostik, sanitasi logger, header middleware |
| `riskproject/settings/base.py`, `prod.py` | Registrasi failure view/middleware/logging |
| `templates/csrf_failure.html` | Pemulihan CSRF dengan style admin PRISMA |
| `smt/electronic_admin.py` | Pemulihan proof expired, pending actors, label peran |
| `smt/templates/admin/smt/electronic_approval.html` | Action eksplisit, pending actors, tautan recovery |
| `smt/templates/admin/smt/change_form.html` | Petunjuk login ulang dan konfirmasi |
| `smt/static/smt/approval_navigation.js` | Reload GET saat pemulihan bfcache |
| `smt/checks.py`, `apps.py` | Deploy check shared cache |
| `smt/electronic_approval.py` | Catatan pengembalian dalam email outbox |
| `smt/test_csrf_reliability.py` | Regression test HTTPS, LDAP mock, recovery, penolakan, email |
| `smt/test_shared_approval_cache.py` | Empat proses dan perebutan one-time proof |
| `smt/test_browser_https.py` | Browser HTTPS end-to-end lima aktor sampai PDF final |
| `docs/smt-v1-4/` | RCA, bukti test, perintah PAM/push/deploy/rollback, UAT |
