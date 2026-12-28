"""PDF PI/IK dengan susunan dokumen SMT; lampiran sumber tetap terpisah."""
from io import BytesIO
from xml.sax.saxutils import escape

from django.contrib.staticfiles import finders
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (
    BaseDocTemplate, Frame, NextPageTemplate, PageBreak, PageTemplate,
    Image, Paragraph, Spacer, Table, TableStyle,
)
from reportlab.platypus.tableofcontents import TableOfContents
from .richtext import pdf_flowables


COMPANY = 'PT. PELAYANAN LISTRIK NASIONAL BATAM'


def _roman(number):
    result = ''
    for value, digit in [(1000, 'm'), (900, 'cm'), (500, 'd'), (400, 'cd'),
                         (100, 'c'), (90, 'xc'), (50, 'l'), (40, 'xl'),
                         (10, 'x'), (9, 'ix'), (5, 'v'), (4, 'iv'), (1, 'i')]:
        count, number = divmod(number, value)
        result += digit * count
    return result


class _SMTDocTemplate(BaseDocTemplate):
    def beforeDocument(self):
        # multiBuild runs this again while resolving the table of contents.
        self.body_start = None
        self.front_start = None
        self.final_flow_start = None

    def afterFlowable(self, flowable):
        if getattr(flowable, '_rev06_drawio_final', False):
            self.final_flow_start = self.page
        if isinstance(flowable, Paragraph) and flowable.style.name == 'SMTHeading':
            page = (self.page - self.body_start + 1 if self.body_start is not None
                    else -(self.page - self.front_start + 1))
            self.notify('TOCEntry', (0, flowable.getPlainText(), page))


def build_document_pdf(document):
    output = BytesIO()
    styles = getSampleStyleSheet()
    for name, size, leading, alignment, font in [
        ('SMTTitle', 18, 25, TA_CENTER, 'Helvetica-Bold'),
        ('SMTBody', 11, 16, TA_LEFT, 'Helvetica'),
        ('SMTCenter', 11, 16, TA_CENTER, 'Helvetica'),
        ('SMTHeading', 12, 18, TA_LEFT, 'Helvetica-Bold'),
        ('SMTPageTitle', 13, 19, TA_CENTER, 'Helvetica-Bold'),
        ('SMTSmall', 9, 12, TA_LEFT, 'Helvetica'),
    ]:
        styles.add(ParagraphStyle(name=name, fontName=font, fontSize=size,
                                  leading=leading, alignment=alignment,
                                  spaceAfter=8, splitLongWords=True,
                                  keepWithNext=name == 'SMTHeading'))

    def p(value, style='SMTBody'):
        return Paragraph(escape(str(value or '-')).replace('\n', '<br/>'), styles[style])

    logo = finders.find('risk/brand/pln-batam.jpg')

    def brand(width):
        if logo:
            image = Image(logo)
            image.drawHeight *= width / image.drawWidth
            image.drawWidth = width
            return image
        return p('PLN BATAM', 'SMTCenter')

    width, height = A4
    margin = 1.8 * cm
    usable = width - 2 * margin

    def table(rows, widths, heights=None):
        result = Table(rows, colWidths=widths, rowHeights=heights, hAlign='LEFT',
                       repeatRows=1, splitByRow=1)
        result.setStyle(TableStyle([
            ('GRID', (0, 0), (-1, -1), .6, colors.black),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('LEFTPADDING', (0, 0), (-1, -1), 8),
            ('RIGHTPADDING', (0, 0), (-1, -1), 8),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ]))
        return result

    kind = 'PROSEDUR INTEGRASI' if document.jenis == 'PI' else 'INSTRUKSI KERJA'
    date_text = (document.tanggal_berlaku.strftime('%d.%m.%Y')
                 if document.tanggal_berlaku else 'Belum ditetapkan')

    def cover(canvas):
        # Reproduce the orange/grey header artwork from the Word cover's VML.
        def polygon(left, top, box_width, box_height, points, color):
            path = canvas.beginPath()
            for index, (x, y) in enumerate(points):
                px = -31.8 + (left + x * box_width) * 225.95 / 34076
                py = height - (-9.35 + (top + y * box_height) * 196.5 / 29639)
                (path.moveTo if index == 0 else path.lineTo)(px, py)
            path.close()
            canvas.setFillColor(colors.HexColor(color))
            canvas.drawPath(path, fill=1, stroke=0)

        for left, top, w, h, xmax, xleft, xright, color in [
            (0, 8382, 23980, 21257, 12544, 5905, 6697, '#d9d9d9'),
            (10096, 0, 23980, 21257, 12544, 5905, 6697, '#f79646'),
            (10858, 3429, 11751, 10633, 11367, 5513, 5991, '#7f7f7f'),
        ]:
            polygon(left, top, w, h,
                    [(0, 1), (xleft/xmax, 0), (1, 0), (xright/xmax, 1)], color)

        image = brand(4.8*cm)
        image.wrap(4.8*cm, 3*cm)
        image.drawOn(canvas, width - 6.2*cm, height - 3.1*cm)

        names = ['smk3.png', 'smp.png', 'iso45001.jpg', 'iso14001.jpeg',
                 'iso9001.png', 'iso37001.png', 'iso37301.png']
        cell_width = usable / len(names)
        for index, name in enumerate(names):
            image = Image(finders.find(f'smt/cover/{name}'))
            scale = min((cell_width-.3*cm)/image.drawWidth, 1.9*cm/image.drawHeight)
            image.drawWidth *= scale
            image.drawHeight *= scale
            image.drawOn(canvas, margin + index*cell_width +
                         (cell_width-image.drawWidth)/2, height - 8.5*cm +
                         (1.9*cm-image.drawHeight)/2)

        def text(value, top, style, x=margin, available=usable):
            paragraph = Paragraph(escape(str(value)).replace('\n', '<br/>'), style)
            _, h = paragraph.wrap(available, height)
            paragraph.drawOn(canvas, x, height - top - h)
            return h

        title_style = ParagraphStyle('CoverTitle', fontName='Helvetica-Bold',
                                     fontSize=18, leading=23, alignment=TA_CENTER)
        text('SISTEM MANAJEMEN TERINTEGRASI', 9.2*cm, title_style)
        standard_style = ParagraphStyle('CoverStandards', fontName='Helvetica',
                                        fontSize=8.5, leading=13, alignment=TA_CENTER)
        text('SMK3 (PP No. 50 Tahun 2012 & ISO 45001:2018); '
             'SMP (PERKAPOLRI No. 24 Tahun 2007);\n'
             'SML (ISO 14001:2015); SMM (ISO 9001:2015); SMAP (ISO 37001:2016);\n'
             'SMK (ISO 37301:2021)',
             10.2*cm, standard_style)
        kind_style = ParagraphStyle('CoverKind', fontName='Helvetica-Bold',
                                    fontSize=72, leading=80,
                                    textColor=colors.HexColor('#ff9900'))
        text(document.jenis, 12.0*cm, kind_style, margin+1.5*cm, 4.2*cm)
        label_style = ParagraphStyle('CoverKindLabel', fontName='Helvetica-Bold',
                                     fontSize=18, leading=25)
        text('Prosedur\nIntegrasi' if document.jenis == 'PI' else 'Instruksi\nKerja',
             12.5*cm, label_style, margin+6*cm, usable-6*cm)
        # Long document names must remain inside the fixed cover title area.
        for size in (18, 17, 16, 15, 14, 13):
            title_style.fontSize, title_style.leading = size, size*1.3
            paragraph = Paragraph(escape(document.judul.upper()), title_style)
            if paragraph.wrap(usable, height)[1] <= 3.1*cm:
                break
        text(document.judul.upper(), 16.2*cm, title_style)
        metadata_style = ParagraphStyle('CoverMetadata', fontName='Helvetica',
                                        fontSize=11, leading=16)
        metadata = Table([[Paragraph(label, metadata_style),
                           Paragraph(':', metadata_style),
                           Paragraph(escape(str(value)), metadata_style)]
                          for label, value in [('Nomor Dokumen', document.nomor),
                                               ('Revisi', document.revisi),
                                               ('Tanggal', date_text)]],
                         colWidths=[3.7*cm, .4*cm, 8.2*cm])
        metadata.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'),
                                      ('LEFTPADDING', (0, 0), (-1, -1), 0),
                                      ('BOTTOMPADDING', (0, 0), (-1, -1), 5)]))
        _, h = metadata.wrap(usable, height)
        metadata.drawOn(canvas, margin+2.2*cm, height-20.3*cm-h)
        company_style = ParagraphStyle('CoverCompany', fontName='Helvetica-Bold',
                                       fontSize=14, leading=19, alignment=TA_CENTER)
        text(COMPANY, 26.3*cm, company_style)

    def page_header(canvas, doc):
        canvas.saveState()
        width, height = doc.pageTemplate.pagesize or A4
        usable = width - 2 * margin
        if doc.pageTemplate.id == 'body' and doc.body_start is None:
            doc.body_start = doc.page
        if doc.pageTemplate.id == 'front' and doc.front_start is None:
            doc.front_start = doc.page
        if doc.pageTemplate.id == 'cover':
            cover(canvas)
        else:
            grey = colors.HexColor('#808080')
            metadata_style = ParagraphStyle('HeaderMetadata', fontName='Helvetica',
                                            fontSize=11, leading=14, textColor=grey)
            metadata_text = (escape(str(document.nomor)) + '<br/>Rev : '
                             + escape(str(document.revisi)))
            for size in (11, 10, 9, 8, 7):
                metadata_style.fontSize = size
                metadata_style.leading = size * 1.25
                metadata = Paragraph(metadata_text, metadata_style)
                _, metadata_height = metadata.wrap(usable - 4.5*cm, height)
                if metadata_height <= 1.6*cm:
                    break
            metadata.drawOn(canvas, margin, height - .65*cm - metadata_height)
            image = brand(3.7*cm)
            image.wrap(3.7*cm, 2*cm)
            image.drawOn(canvas, width - margin - 3.7*cm, height - .4*cm - image.drawHeight)
            title_style = ParagraphStyle('HeaderTitle', fontName='Helvetica-Bold',
                                         fontSize=14, leading=17, alignment=TA_CENTER,
                                         textColor=grey)
            for size in (14, 13, 12, 11, 10, 9):
                title_style.fontSize = size
                title_style.leading = size * 1.2
                title = Paragraph(escape(document.judul.upper()), title_style)
                _, title_height = title.wrap(usable, height)
                if title_height <= 1.1*cm:
                    break
            title.drawOn(canvas, margin, height - 3.35*cm + (.1*cm))
            canvas.setStrokeColor(grey)
            canvas.setLineWidth(2)
            canvas.line(margin, height - 3.5*cm, width - margin, height - 3.5*cm)
            label = (str(doc.page - doc.body_start + 1)
                     if doc.body_start is not None
                     else _roman(doc.page - doc.front_start + 1))
            if doc.pageTemplate.id.startswith('native_final_'):
                label = 'Lampiran 7'
            canvas.setFont('Helvetica', 9)
            canvas.drawCentredString(width/2, .9*cm, label)
        if doc.pageTemplate.id != 'cover':
            canvas.setFont('Helvetica', 8)
            canvas.drawString(margin, .9*cm, document.get_status_display())
        canvas.restoreState()

    pdf = _SMTDocTemplate(output, pagesize=A4, leftMargin=margin,
                          rightMargin=margin, topMargin=4.2*cm,
                          bottomMargin=1.6*cm, title=document.judul,
                          author='PRISMA - PT PLN Batam')
    frame = Frame(margin, 1.6*cm, usable, height - 5.8*cm,
                  leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    pdf.addPageTemplates([
        PageTemplate(id=name, pagesize=A4, frames=[frame], onPage=page_header)
        for name in ('cover', 'front', 'body')
    ])

    lw, lh = landscape(A4)
    pdf.addPageTemplates(PageTemplate(id='diagram_landscape', pagesize=(lw, lh),
        frames=[Frame(margin, 1.6*cm, lw-2*margin, lh-5.8*cm, leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)], onPage=page_header))
    for template_name, page_size in [('native_final_portrait', A4), ('native_final_landscape', landscape(A4))]:
        pw, ph = page_size
        pdf.addPageTemplates(PageTemplate(id=template_name, pagesize=page_size,
            frames=[Frame(margin, 1.6*cm, pw-2*margin, ph-5.8*cm,
                leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)], onPage=page_header))
    # PI_MRK02_REV06_DRAWIO_FINAL_V1: keep the editable native diagram as source.
    native_final = (str(document.jenis), str(document.nomor).lower(), str(document.revisi)) == (
        'PI', 'pi-bright-corp-mrk-02', '06')
    diagram = document.process_diagrams.first()
    # The ordered annex engine renders active diagrams at their current position.
    def diagram_pages():
        if not diagram or not diagram.include_pdf:
            return []
        if native_final and (not str(diagram.xml or '').strip() or not diagram.preview_png):
            from django.core.exceptions import ValidationError
            raise ValidationError('Bagan Draw.io Rev.06 belum lengkap. Simpan bagan beserta preview PNG sebelum mengunduh PDF.')
        if not diagram.preview_png:
            return [p('Bagan alir tersedia sebagai master Draw.io; preview belum dibuat.', 'SMTSmall')] if document.status in {'draft','review'} else []
        from .diagram_preview_sync import checked_png
        image = Image(BytesIO(checked_png(bytes(diagram.preview_png), diagram.xml)))
        wide = diagram.orientation == 'landscape' or (diagram.orientation == 'auto' and image.imageWidth > image.imageHeight)
        pw, ph = landscape(A4) if wide else A4
        heading = p('Lampiran 7 - Alur Proses Pengambilan Keputusan Direksi dengan Konsep 4 Eyes Principle'
                    if native_final else 'Bagan Alir Prosedur', 'SMTPageTitle')
        if native_final:
            heading._rev06_drawio_final = True
            _, title_height = heading.wrap(pw-2*margin, ph)
            image_height = ph - 5.8*cm - title_height - heading.style.spaceAfter - 6
        else:
            image_height = ph - 7.4*cm
        scale = min((pw-2*margin)/image.imageWidth, image_height/image.imageHeight)
        image.drawWidth, image.drawHeight = image.imageWidth*scale, image.imageHeight*scale
        image.hAlign = 'CENTER'
        destination = ('native_final_landscape' if wide else 'native_final_portrait') if native_final else ('diagram_landscape' if wide else 'body')
        return [NextPageTemplate(destination), PageBreak(),
                heading, image, NextPageTemplate('body')]

    story = [Spacer(1, 1), NextPageTemplate('front'), PageBreak(),
              p('LEMBAR PENGESAHAN', 'SMTHeading')]
    from .electronic_approval import printable_rows, latest
    electronic = latest(document) if document.pk else None
    for role, key in (('PENYUSUN', 'penyusun'), ('VERIFIKASI', 'verifikator'), ('DISAHKAN OLEH', 'pengesah')):
        from .multi_approval import approval_rows
        rows = [[p('NAMA DAN JABATAN', 'SMTCenter'), p('TANDA TANGAN', 'SMTCenter')]]
        from .approval_qr import approval_cell
        role_people = [
            person for person in electronic.roster
            if person['role'] == key
        ] if electronic and electronic.state != 'returned' else []
        role_events = {
            str(event.actor_id): event
            for event in electronic.events.filter(
                action='sign', role=key
            )
        } if role_people else {}
        for row_index, (name, position, signed_date) in enumerate(
            printable_rows(document, key) if electronic
            else approval_rows(document, key)
        ):
            date_label = signed_date.strftime('%d/%m/%Y') if signed_date else '-'
            identity = [p(position), p(name), p('Tanggal: ' + date_label, 'SMTSmall')]
            if key != 'penyusun' and not signed_date and document.status in {'draft', 'review'}:
                identity.append(p('Belum diverifikasi' if key == 'verifikator' else 'Belum disahkan', 'SMTSmall'))
            if electronic:
                event = (
                    role_events.get(str(role_people[row_index]['user_id']))
                    if row_index < len(role_people) else None
                )
                signature = approval_cell(electronic, event, p)
            else:
                signature = [Spacer(1, 2.3*cm)]
            rows.append([identity, signature])
        story += [p(role, 'SMTPageTitle'),
                  table(rows, [usable*.6, usable*.4]),
                  Spacer(1, .4*cm)]
    statement = ('Persetujuan elektronik internal berbasis akun PRISMA; bukan TTE bersertifikat. Status proses: '
                 + electronic.state if electronic else
                 'Tanggal dicatat saat proses aplikasi; bukan tanda tangan elektronik. Tanda tangan merujuk lampiran lembar pengesahan.')
    story += [p(statement + ' Status dokumen: ' + document.get_status_display() + '.', 'SMTSmall'), PageBreak(),
              p('DAFTAR ISI', 'SMTPageTitle')]
    toc = TableOfContents()
    toc.formatter = lambda page: _roman(-page) if page < 0 else str(page)
    toc.levelStyles = [ParagraphStyle('SMTContents', fontName='Helvetica',
                                      fontSize=10, leading=16, spaceBefore=8)]
    story += [toc, PageBreak(), p('DAFTAR PERUBAHAN DOKUMEN', 'SMTHeading')]
    # SMT_REVISION_HISTORY_TABLE_V1
    from .revision_history import revision_rows, revision_note_flowables
    rows = [[p('REVISI', 'SMTCenter'), p('TANGGAL BERLAKU', 'SMTCenter'),
             p('URAIAN PERUBAHAN', 'SMTCenter')]]
    for revision, effective_date, note in revision_rows(document):
        rows.append([p(revision, 'SMTCenter'),
                     p(effective_date.strftime('%d.%m.%Y') if effective_date else 'Belum ditetapkan'),
                     revision_note_flowables(note, styles['SMTBody'])])
    revision_table = table(rows, [2*cm, 4*cm, usable-6*cm])
    revision_table.splitInRow = 1
    story.append(revision_table)
    story += [NextPageTemplate('body'), PageBreak()]
    sections = [('TUJUAN', document.tujuan), ('LINGKUP', document.ruang_lingkup),
                ('REFERENSI', document.referensi),
                ('TANGGUNG JAWAB', document.tanggung_jawab),
                ('PROSEDUR DAN LANGKAH KERJA', document.langkah_kerja)]
    for index, (title, value) in enumerate(sections, 1):
        story.append(p(f'{index}. {title}', 'SMTHeading'))
        story.extend(pdf_flowables(value, styles['SMTBody'], section=index))
    if diagram and not native_final and diagram.placement == 'prosedur':
        story.extend(diagram_pages())
        if diagram.include_pdf and diagram.preview_png:
            story.append(PageBreak())
    attachments = list(document.lampiran.all())
    if native_final:
        # The earlier source-page PDF remains stored but is not the diagram source.
        attachments = [a for a in attachments if a.nama !=
                       'Alur Proses Pengambilan Keputusan Direksi - 4 Eyes Principle (Rev.06)']
    attachment_intro = [p('6. LAMPIRAN', 'SMTHeading'),
                        p('Berkas lampiran, termasuk lembar pengesahan dan bagan alir '
                          'yang diunggah, diunduh terpisah melalui halaman dokumen SMT '
                          'di PRISMA.', 'SMTSmall')]
    if (document.jenis == 'PI' and str(document.nomor).lower() == 'pi-bright-corp-mrk-02'
            and str(document.revisi) == '06' and any(
                a.nama == 'Lampiran Evaluasi Kinerja MR - Rev.06 (PDF Terintegrasi)' for a in attachments)):
        attachment_intro[1] = p('Lampiran evaluasi kinerja Manajemen Risiko disertakan setelah daftar ini. '
                                'Berkas Word dan Excel yang dapat diedit serta gambar bagan tetap tersedia '
                                'untuk diunduh pada halaman dokumen SMT di PRISMA.', 'SMTSmall')
    items = [p(f'6.{index}. {attachment.nama} ({attachment.get_jenis_display()})')
             for index, attachment in enumerate(attachments, 1)]
    if native_final:
        from .ordered_annex import load_data, read_file, ANNEX_NAME, entries
        integrated = [a for a in attachments if a.nama == ANNEX_NAME and a.jenis == 'form']
        if len(integrated) != 1:
            from django.core.exceptions import ValidationError
            raise ValidationError('Lampiran PDF Terintegrasi harus tersedia tepat satu berkas.')
        numbered = entries(load_data(read_file(integrated[0].berkas)).data)
        items = [p(f'Lampiran {a["number"]}. {a["title"]}') for a in numbered]
        attachment_intro[1] = p('Lampiran disusun sesuai urutan aktif pada halaman dokumen PRISMA. '
                                'Nomor dan halaman lampiran mengikuti susunan tersebut.', 'SMTSmall')
    if not items:
        items = [p('Belum ada lampiran.')]
    attachment_intro[1].keepWithNext = True
    story.extend(attachment_intro + items)
    if diagram and not native_final and diagram.placement == 'lampiran':
        story.extend(diagram_pages())
    pdf.multiBuild(story)
    # PI_MRK02_REV06_ANNEX_V1: explicit attachment, scoped to this revision.
    from .pi_mrk02_annex import append_rev06_annex
    return append_rev06_annex(document, output.getvalue(),
                              final_flow_start=pdf.final_flow_start)
