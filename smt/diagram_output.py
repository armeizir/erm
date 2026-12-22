"""Bounded PNG validation; no external renderer or network access."""
from io import BytesIO
from PIL import Image, UnidentifiedImageError, PngImagePlugin
from .diagram_preview_sync import STAMP, master_hash, validate_embedded_master
from django.core.exceptions import ValidationError
from .diagram_service import parse_xml

MAX_PNG = 8_000_000

def normalize_png(upload, xml, *, require_embedded=False):
    root = parse_xml(xml)
    if root.tag == 'mxfile' and len(root) != 1:
        raise ValidationError('Output PDF v2 hanya mendukung diagram satu halaman. Pisahkan halaman diagram terlebih dahulu.')
    if upload.size > MAX_PNG:
        raise ValidationError('PNG maksimal 8 MB.')
    try:
        with Image.open(BytesIO(upload.read(MAX_PNG+1))) as im:
            if im.format != 'PNG' or im.width * im.height > 24_000_000 or max(im.size) > 12000 or getattr(im,'n_frames',1) != 1:
                raise ValueError('format/size')
            im.load()
            paired = validate_embedded_master(im, xml, required=require_embedded)
            rgba = im.convert('RGBA')
            rgb = Image.new('RGB', rgba.size, 'white')
            rgb.paste(rgba, mask=rgba.getchannel('A'))
            meta = PngImagePlugin.PngInfo()
            if paired:
                meta.add_text(STAMP, master_hash(xml))
            out = BytesIO(); rgb.save(out, 'PNG', pnginfo=meta)
            result = out.getvalue()
            if len(result) > MAX_PNG:
                raise ValueError('size')
            return result
    except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError) as exc:
        raise ValidationError('PNG tidak valid atau terlalu besar.') from exc
