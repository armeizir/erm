"""Review suggestions from the 2026 local inventory; never authoritative policy."""


def norm(value):
    return ' '.join(str(value or '').casefold().split()).strip()


def code(value):
    return norm(value).strip(' ."')


CATEGORY = {
    1: ('11', 'keuangan'), 2: ('16', 'operasional'),
    10: ('15', 'sosial & lingkungan'), 9: ('14', 'teknologi & keamanan siber'),
    8: ('4', 'sdm'),
}
TAXONOMY = {
    2: ('3.6.11', 'keuangan'), 1: ('3.6.16', 'operasional'),
    10: ('3.6.15', 'sosial dan lingkungan'), 9: ('3.6.14', 'keamanan siber'),
    7: ('1.2.4', 'sumber daya manusia'),
}


def matches_master(obj, expected):
    return bool(obj and obj.aktif and code(obj.kode) == expected[0]
                and expected[1] in norm(obj.nama))


def suggestion(risk, categories, taxonomies):
    row = PROPOSALS.get(risk.pk)
    if not row or risk.summary.tahun != 2026 or risk.no_item != row[0] or norm(risk.peristiwa_risiko) != norm(row[1]):
        return None, None
    cid, tid = row[2:]
    return (cid if matches_master(categories.get(cid), CATEGORY[cid]) else None,
            tid if matches_master(taxonomies.get(tid), TAXONOMY[tid]) else None)


def master_warnings(categories, taxonomies):
    warnings = []
    for label, records in [('Kategori', categories), ('Taksonomi', taxonomies)]:
        groups = {}
        for obj in records:
            groups.setdefault(norm(obj.nama).strip(' ."'), []).append(obj.pk)
        for name, ids in groups.items():
            if name and len(ids) > 1:
                warnings.append(f'{label}: nama mirip/ganda {name} — ID {ids}')
    if 2 in {x.pk for x in categories} and 4 in {x.pk for x in categories}:
        warnings.append('Audit 2026: kategori Operasional ID 2 dan ID 4 (MASTER) perlu verifikasi.')
    if 8 in {x.pk for x in taxonomies} and 9 in {x.pk for x in taxonomies}:
        warnings.append('Audit 2026: taksonomi Siber ID 8 dan ID 9 perlu verifikasi kode dan nama.')
    return warnings


PROPOSALS = {
    2: (1, 'Likuiditas Perusahaan terganggu', 1, 2),
    3: (2, 'Potensi demand tidak terlayani', 2, 1),
    4: (3, 'Tarif dibawah harga keekonomian', 1, 2),
    5: (4, 'Ketidakpastian Pendapatan dari Revenue Stream off grid', 1, 2),
    6: (5, 'Gangguan Padam parsial dan atau blackout sistem ketenagalistrikan pada pelanggan premium', 2, 1),
    7: (6, 'Perubahan Iklim terhadap keandalan sistem ketenagalistrikan', 10, 10),
    8: (7, 'Ketidakcukupan Reserve Margin mengakibatkan defisit system ketenagalistrikan', 2, 1),
    9: (8, 'Gangguan Pembangkit MPP', 2, 1),
    10: (9, 'Kendala Pasokan Energi Primer', 2, 1),
    11: (10, 'Kenaikan harga energi primer', 1, 2),
    16: (11, 'Serangan Cyber terhadap IT dan OT yang berdampak pada operasional Perusahaan', 9, 9),
    12: (12, 'Kendala Pemenuhan Parameter Sustainability (Enviromental, Social Governance) ESG Risk Ratings', 10, 10),
    13: (13, 'Ketidaksiapan organisasi dan SDM dalam mendukung sasaran strategis perusahaan', 8, 7),
    14: (14, 'Terjadinya kecelakaan kerja dalam lingkungan kerja perusahaan', 2, 1),
    15: (15, 'Depresiasi Nilai Tukar Rupiah terhadap USD', 1, 2),
}
