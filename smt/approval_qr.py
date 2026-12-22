"""Individual internal approval QR evidence."""
from urllib.parse import urlencode, urlsplit
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from django.utils import timezone


def evidence_url(round, event):
    if (
        event.round_id != round.pk
        or event.action != "sign"
        or round.state == "returned"
    ):
        raise ValueError("Invalid approval evidence")

    parsed = urlsplit(round.url)
    if parsed.query or parsed.fragment:
        raise ValueError("Invalid approval URL")

    return round.url + "?" + urlencode({
        "approval_round": str(round.uid),
        "approval_event": event.pk,
    })


def qr_drawing(url, size=64):
    widget = QrCodeWidget(url)
    x1, y1, x2, y2 = widget.getBounds()
    sx = size / (x2 - x1)
    sy = size / (y2 - y1)

    drawing = Drawing(
        size, size,
        transform=[sx, 0, 0, sy, -x1*sx, -y1*sy]
    )
    drawing.add(widget)
    drawing.hAlign = "CENTER"
    return drawing


def approval_cell(round, event, paragraph):
    if not event or round.state == "returned":
        return [paragraph("Belum diproses", "SMTSmall")]

    stamp = timezone.localtime(event.created_at)

    return [
        qr_drawing(evidence_url(round, event)),
        paragraph("Persetujuan internal tercatat", "SMTSmall"),
        paragraph(stamp.strftime("%d/%m/%Y %H:%M:%S %Z"), "SMTSmall"),
        paragraph("Pindai untuk verifikasi", "SMTSmall"),
    ]
