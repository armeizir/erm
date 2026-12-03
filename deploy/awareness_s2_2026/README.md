# PRISMA – Awareness Manajemen Risiko Semester II 2026

Paket impor data untuk aplikasi Django `awareness`. Tidak menyalin/mengganti file aplikasi, tidak menjalankan migrasi, tidak mengirim email, tidak mengubah Semester I. Jalankan satu proses instalasi pada satu waktu; jangan membuat campaign yang sama secara paralel melalui admin.

## Konfigurasi
- 3–31 Desember 2026 (inklusif, mengikuti timezone aplikasi).
- Topic: `risiko_korporat` (label admin: Risiko Korporat); tema lengkap tercantum pada deskripsi.
- 15 soal, bobot 1, empat opsi, jawaban dan pembahasan; 10 soal 2026 dan 5 soal outlook 2027.
- Passing score 70; dua percobaan; estimasi 15 menit, tanpa batas waktu paksa.
- Campaign aktif. Tidak mengisi target pegawai per unit, created_by atau material_image; tidak mengubah mekanisme randomisasi, pembahasan atau notifikasi yang sudah ada.
- Outlook 2027 bersifat antisipatif, belum dianggap profil yang disahkan. Validasi materi dengan dokumen korporat terbaru sebelum penerapan produksi.

## Instalasi lokal
Aktifkan virtualenv dan buka direktori yang benar-benar memuat `manage.py` (misalnya riskproject). Pastikan pengaturan database menunjuk lingkungan lokal yang dimaksud. Jalankan:

```bash
PKG="$HOME/Downloads/PRISMA_AWARENESS_S2_2026"
unzip -o "$HOME/Downloads/PRISMA_AWARENESS_S2_2026.zip" -d "$HOME/Downloads"
bash "$PKG/install.sh" --check
```

Backup data awareness sebelum apply (file memuat data internal; simpan aman, jangan commit/unggah):

```bash
(umask 077; mkdir -p "$HOME/PRISMA_Backup"; python manage.py dumpdata awareness --indent 2 > "$HOME/PRISMA_Backup/awareness-before-s2-$(date +%Y%m%d-%H%M%S).json")
```

Jika CHECK OK dan backup berhasil:

```bash
bash "$PKG/install.sh" --apply
bash "$PKG/install.sh" --verify
```

Cek halaman admin Awareness dan halaman peserta: campaign, periode, status aktif, 15 soal. Jangan gunakan akun peserta produksi untuk uji coba yang membuat histori tidak valid. Uji alur kuis dengan akun test di database lokal. Untuk tes modul (gunakan database test terpisah): `python manage.py test awareness`.

## Rollback operasional

```bash
bash "$PKG/install.sh" --deactivate
```

Menonaktifkan campaign baru tanpa menghapus soal, jawaban atau hasil peserta. Tidak menonaktifkan campaign lain. Jika apply gagal sebelum commit, transaksi dibatalkan otomatis. Jika data berbeda dari paket, instalasi berhenti, tidak menimpa. Jika campaign sudah dinonaktifkan, aktifkan ulang secara sadar dari admin setelah meninjau tanggal/periode. Jangan memulihkan dump seluruh modul secara sembarangan ke database aktif.

## Produksi
Impor database lokal tidak ikut terbawa oleh git push/pull. Setelah validasi lokal dan persetujuan, salin ZIP ke server dan jalankan perintah yang sama dari direktori manage.py production dengan virtualenv serta konfigurasi database production yang tepat. Lakukan backup production sesuai prosedur. Tidak perlu restart layanan untuk perubahan data biasa.

## Pengujian paket
Skrip menggunakan skema model historis AwarenessCampaign/AwarenessQuestion/AwarenessAttempt; kompatibilitas dengan versi PRISMA saat ini diperiksa oleh --check. Paket belum dijalankan pada database PRISMA pengguna.
