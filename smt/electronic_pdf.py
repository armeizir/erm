"""Final PDF snapshot plus internal approval receipt and QR URL (login required)."""
from io import BytesIO
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import simpleSplit
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.graphics import renderPDF
from django.utils import timezone
from pypdf import PdfReader, PdfWriter


def final_pdf(document, round):
    from .pdf import build_document_pdf
    raw = build_document_pdf(document)
    receipt = BytesIO()
    c = canvas.Canvas(receipt, pagesize=A4)
    width, height = A4
    x, y = 42, height-45

    def line(value, bold=False):
        nonlocal y
        font = 'Helvetica-Bold' if bold else 'Helvetica'
        for part in simpleSplit(str(value), font, 10, width-84):
            if y < 60:
                c.showPage()
                y = height-45
            c.setFont(font, 10)
            c.drawString(x, y, part)
            y -= 15

    line('BUKTI PERSETUJUAN ELEKTRONIK INTERNAL PRISMA', True)
    line(f'{document.nomor} / Rev. {document.revisi}')
    line(f'ID proses: {round.uid}')
    line(f'Tanggal berlaku: {document.tanggal_berlaku}')
    line('SHA-256 isi yang disetujui: ' + round.content_hash)
    line('Persetujuan berbasis akun dan autentikasi ulang; bukan TTE bersertifikat.')
    line('Verifikasi melalui PRISMA (login dan izin dokumen diperlukan).')
    line(round.url)
    widget = QrCodeWidget(round.url)
    x1, y1, x2, y2 = widget.getBounds()
    drawing = Drawing(94, 94, transform=[94/(x2-x1),0,0,94/(y2-y1),0,0])
    drawing.add(widget)
    renderPDF.draw(drawing, c, x, y-100)
    y -= 112
    for record in round.events.filter(action='sign'):
        line(f'{record.role.upper()} — {record.name}', True)
        line(record.position or '-')
        line(timezone.localtime(record.created_at).strftime('%d/%m/%Y %H:%M:%S %Z'))
        y -= 7
    c.save()
    writer = PdfWriter()
    writer.append(PdfReader(BytesIO(raw)))
    writer.append(PdfReader(BytesIO(receipt.getvalue())))
    output = BytesIO()
    writer.write(output)
    return output.getvalue()
