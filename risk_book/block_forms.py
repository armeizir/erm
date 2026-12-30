import csv
import io
import warnings
from hashlib import sha256
from django import forms
from PIL import Image, ImageOps, UnidentifiedImageError

MAX_UPLOAD = 5 * 1024 * 1024
MAX_NORMALIZED = 8 * 1024 * 1024
MAX_PIXELS = 8_000_000

def parse_table(value):
    if len(value) > 100000:
        raise forms.ValidationError('Tabel terlalu panjang.')
    try:
        rows = list(csv.reader(io.StringIO(value), delimiter='\t', strict=True))
    except csv.Error:
        raise forms.ValidationError('Format tabel tidak valid. Salin kembali dari Excel.')
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows or len(rows)>100 or not (1 <= len(rows[0]) <= 12):
        raise forms.ValidationError('Tabel harus memiliki 1–100 baris dan 1–12 kolom.')
    if any(len(r)!=len(rows[0]) or any(len(c)>2000 for c in r) for r in rows):
        raise forms.ValidationError('Jumlah kolom harus sama; maksimum 2.000 karakter per sel.')
    return rows

def normalize_image(upload):
    if upload.size > MAX_UPLOAD:
        raise forms.ValidationError('Maksimal 5 MB.')
    try:
        raw = upload.read(MAX_UPLOAD+1)
        if len(raw)>MAX_UPLOAD: raise ValueError('size')
        with warnings.catch_warnings():
            warnings.simplefilter('error', Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw)) as im:
                if im.format not in ('PNG','JPEG') or im.width*im.height>MAX_PIXELS or getattr(im,'n_frames',1)!=1:
                    raise ValueError('format')
                im.verify()
            with Image.open(io.BytesIO(raw)) as im:
                safe = ImageOps.exif_transpose(im).convert('RGBA' if im.mode in ('RGBA','LA') or 'transparency' in im.info else 'RGB')
                safe.info.clear()
                out=io.BytesIO()
                safe.save(out,format='PNG')
                data=out.getvalue()
                if len(data)>MAX_NORMALIZED: raise ValueError('size')
                return data,sha256(data).hexdigest()
    except (OSError,ValueError,UnidentifiedImageError,Image.DecompressionBombError,Image.DecompressionBombWarning):
        raise forms.ValidationError('Hanya PNG/JPEG statis yang valid, maksimal 8 juta piksel dan 5 MB unggahan.')

class BlockForm(forms.Form):
    caption = forms.CharField(label='Judul tabel/gambar',max_length=250)
    source_note = forms.CharField(label='Sumber',max_length=500,required=False)
    position = forms.IntegerField(label='Urutan', min_value=1,max_value=9999,initial=10)
    expected_version = forms.IntegerField(min_value=0,widget=forms.HiddenInput,initial=0)
    def __init__(self,*args,kind,block=None,**kwargs):
        super().__init__(*args,**kwargs)
        self.kind=kind
        self.block=block
        if block:
            self.initial.update(caption=block.caption,source_note=block.source_note,position=block.position,expected_version=block.version)
        if kind=='table':
            self.fields['table_text']=forms.CharField(label='Isi tabel (salin dari Excel)',widget=forms.Textarea(attrs={'rows':12,'style':'width:100%;box-sizing:border-box'}),strip=False)
            if block:
                out=io.StringIO()
                csv.writer(out,delimiter='\t',lineterminator='\n').writerows(block.rows)
                self.initial['table_text']=out.getvalue()
        else:
            self.fields['image']=forms.FileField(label='Gambar PNG/JPEG',required=not bool(block),help_text='Maksimal 5 MB; file tetap berada di database PRISMA.')
    def clean_table_text(self):
        return parse_table(self.cleaned_data['table_text'])
    def clean_image(self):
        upload=self.cleaned_data.get('image')
        return normalize_image(upload) if upload else None
    def clean(self):
        d=super().clean()
        if d.get('expected_version')!=(self.block.version if self.block else 0):
            raise forms.ValidationError('Data berubah; muat ulang halaman.')
        return d
