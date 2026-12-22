# Bukti pengujian — 22 Desember 2026

- Baseline V1.3 (`85da6a5`): **153 tests SMT PASS**, 11.714 detik waktu test runner (di luar setup DB).
- Source V1.4 final: **175 tests PASS, tanpa skip**, 34.987 detik waktu test runner (di luar setup DB).
- Rincian final: 153 test existing SMT + 7 regresi reliability + 1 shared-cache multiprocess + 1 browser HTTPS + 13 test existing keamanan autentikasi.
- `manage.py check --settings=riskproject.settings.test`: no issues.
- `git diff --check` dan pemeriksaan diff staged: bersih.

Log final: [tests.log](tests.log). Screenshot final: [browser-final.png](browser-final.png).

## Perintah aktual

Dijalankan dari `/private/tmp/prisma-smt-v1-4`:

```bash
PYTHONPATH=/Users/armeizir/risk_app/riskproject/.venv/lib/python3.12/site-packages \
SMT_BROWSER_TEST=1 \
SMT_BROWSER_SCREENSHOT=/private/tmp/smt-v14-browser.png \
/private/tmp/smt-browser-venv/bin/python manage.py test \
  smt risk.test_security_fixes_auth \
  --settings=riskproject.settings.test --noinput
```

Interpreter browser sementara memakai Playwright 1.66.1 dan dependency Django dari `.venv` existing. Chrome executable: `/Applications/Google Chrome.app/Contents/MacOS/Google Chrome`. Tidak ada dependency production yang diubah. Untuk menjalankan ulang di mesin lain, gunakan interpreter dengan requirements aplikasi + Playwright terpasang dan set `SMT_CHROME_PATH` ke executable Chrome yang tersedia. `SMT_BROWSER_TEST=1` wajib agar browser test dijalankan; tanpa flag ini, test browser sengaja di-skip. Test memerlukan izin membuka port loopback dan menjalankan Chrome.

## Yang dibuktikan browser

- Lima akun test: dua Penyusun, dua Verifikator, satu Pengesah.
- HTTPS nyata pada live server lokal, DEBUG=False, CSRF/session cookie Secure dan SameSite=Lax.
- 20 POST browser membawa Origin dan Referer; tidak ada nested approval form atau duplicate CSRF input di form approval.
- Cookie CSRF sebelum dan setelah reauthentication berbeda; form konfirmasi memakai hasil render sesudah login.
- Login/GET saja tidak menambah signature event; konfirmasi POST eksplisit menghasilkan tepat lima event.
- Pengesahan mencapai `approved`; PDF yang diunduh byte-identical dengan snapshot final.

## Regresi dan batas pengujian

Django client dengan CSRF enforcement menguji login LDAP salah via mock backend existing, token sebelum login ditolak sesudah rotasi, konfirmasi baru, akun lain, session hilang, proof dihapus/expired, duplicate/replay, Origin asing, Referer hilang saat diperlukan, token/cookie hilang atau invalid, recovery dan sanitasi log. Simulasi expiry menghilangkan intent cache seperti expiry, bukan menunggu lima menit wall-clock.

Empat proses Python terpisah membaca intent dari satu database SQLite cache test; saat mengonsumsi bersamaan, tepat satu diterima dan tiga ditolak. Ini membuktikan mekanisme pada konfigurasi test bersama, bukan bahwa semua worker production menggunakan konfigurasi yang sama.

Suite existing tetap menguji multi-approval, pengembalian, email outbox, PDF/Draw.io/revisi, izin, audit dan rollback PDF gagal. Test backend existing mencakup akun inactive, fallback superuser-only, throttle dan identitas LDAP.

Sertifikat HTTPS test self-signed dan pengecekan trust Chrome diabaikan hanya pada context browser test. Backend browser memakai akun darurat lokal existing; LDAP nyata, Nginx, PAM, SMTP production dan dokumen Rev.06 production tidak diuji. Logo media pada screenshot tidak tersedia karena media bisnis tidak disalin ke test environment. Tidak ada data bisnis production yang diubah.

Implementasi awal sempat gagal pada template recovery dan integrasi ORM di harness browser; keduanya diperbaiki sebelum hasil final di atas. Kegagalan sandbox membuka port diatasi dengan izin eksekusi test lokal. Hasil final tidak mencakup klaim bahwa insiden CSRF production sudah selesai.
