"""Shared SMT notification presentation; no workflow or SMTP side effects."""
from django.utils.html import escape
from django.utils.text import Truncator
from urllib.parse import urlsplit

STAGES = {
    'preparing': ('Permintaan Persetujuan Penyusun', 'Menunggu Penyusun', 'Mohon periksa dan tanda tangani dokumen secara internal.', 'Buka Dokumen dan Setujui', '#2563eb'),
    'verifying': ('Permintaan Verifikasi', 'Menunggu Verifikator', 'Mohon periksa dokumen dan berikan persetujuan atau catatan perbaikan.', 'Buka Dokumen dan Verifikasi', '#b45309'),
    'approving': ('Permintaan Pengesahan', 'Menunggu Pengesah', 'Mohon periksa dan sahkan dokumen melalui PRISMA.', 'Buka Dokumen dan Sahkan', '#b45309'),
    'returned': ('Permintaan Perbaikan', 'Dikembalikan', 'Mohon tindak lanjuti catatan pengembalian sebelum mengajukan ulang.', 'Buka Dokumen', '#b91c1c'),
    'approved': ('Dokumen Telah Disahkan', 'Disahkan', 'Proses persetujuan telah selesai. Dokumen dapat dilihat melalui PRISMA.', 'Lihat Dokumen', '#15803d'),
}

def notification(round, stage, person, note=''):
    doc = round.document
    heading, status, instruction, button, color = STAGES[stage]
    clean = lambda value: ' '.join(str(value).split())
    subject = Truncator(clean(f'[PRISMA SMT] {heading} | {doc.nomor} | Rev. {doc.revisi} | {doc.judul}')).chars(200)
    lines = [f'Yth. {person["name"]},', '', heading, '',
             f'Nama dokumen SMT: {doc.judul}', f'Nomor dokumen: {doc.nomor}',
             f'Jenis dokumen: {doc.get_jenis_display()}', f'Revisi: {doc.revisi}', f'Status: {status}']
    for role in ('penyusun', 'verifikator', 'pengesah'):
        names = ['{}{}'.format(p['name'], ' — ' + p['position'] if p.get('position') else '') for p in round.roster if p['role'] == role]
        lines.append(f'{role.capitalize()}: ' + '; '.join(names))
    if note:
        lines.extend(['', 'Catatan pengembalian: ' + note])
    lines.extend(['', instruction, '', f'Buka PRISMA (login diperlukan): {round.url}', '', 'Terima kasih.', 'PRISMA – PT PLN Batam', 'Notifikasi internal otomatis. Mohon tidak membalas atau meneruskan email ini.'])
    return subject, '\n'.join(lines)


def html_body(body, stage, url):
    # Render the immutable queued text, not mutable document fields at delivery.
    heading, status, instruction, button, color = STAGES[stage]
    parsed = urlsplit(url)
    safe = ((parsed.scheme, parsed.netloc) in {('https', 'erm.plnbatam.com'), ('http', '127.0.0.1:8000'), ('http', 'localhost:8000')} and parsed.path.startswith('/admin/') and not parsed.query and not parsed.fragment)
    link = (f'<p><a href="{escape(url)}" style="display:inline-block;background:#075985;color:#ffffff;padding:14px 22px;text-decoration:none;font-weight:bold">{escape(button)}</a></p>' if safe else '')
    content = str(escape(body)).replace('\n', '<br>')
    return f'''<!doctype html><html lang="id"><body style="margin:0;background:#eef2f6;font-family:Arial,sans-serif;color:#243447"><table role="presentation" width="100%" cellspacing="0" cellpadding="0" bgcolor="#eef2f6"><tr><td align="center" style="padding:24px 8px"><table role="presentation" width="600" cellspacing="0" cellpadding="0" style="width:100%;max-width:600px;background:#ffffff"><tr><td bgcolor="#075985" style="padding:24px;color:#ffffff"><strong style="font-size:28px">PRISMA</strong><br>Sistem Manajemen Terintegrasi<br>PT PLN Batam</td></tr><tr><td style="padding:24px;font-size:15px;line-height:1.6"><h2 style="font-size:20px;color:#075985;margin:0 0 12px">{escape(heading)}</h2><p style="color:{color};font-weight:bold">{escape(status)}</p><div style="border-top:1px solid #dbe3ea;padding-top:16px">{content}</div>{link}</td></tr><tr><td bgcolor="#e8eef3" style="padding:18px;font-size:12px;color:#475569;text-align:center">PRISMA | PT PLN Batam<br>Notifikasi internal Sistem Manajemen Terintegrasi</td></tr></table></td></tr></table></body></html>'''
