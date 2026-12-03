"""Append the active dynamic annex catalogue to the scoped Rev.06 procedure."""
from io import BytesIO
from django.core.exceptions import ValidationError
from .ordered_annex import ANNEX_NAME,is_target,read_file,load_data,render_pdf,order

def append_rev06_annex(document,body,*,final_flow_start=None):
    if not is_target(document):return body
    rows=list(document.lampiran.filter(nama=ANNEX_NAME,jenis='form'))
    if len(rows)!=1:raise ValidationError('PDF Terintegrasi harus tersedia tepat satu berkas.')
    if final_flow_start is not None:raise ValidationError('Renderer prosedur belum sesuai pengelolaan lampiran dinamis; ekspor dihentikan.')
    data=load_data(read_file(rows[0].berkas)).data
    if not order(data):return body
    from pypdf import PdfReader,PdfWriter
    main=PdfReader(BytesIO(body));annex=PdfReader(BytesIO(render_pdf(data,document)));writer=PdfWriter()
    for page in main.pages:writer.add_page(page)
    for page in annex.pages:writer.add_page(page)
    writer.add_metadata({'/Title':f'{document.nomor} - Rev.{document.revisi}','/Subject':'Prosedur dan lampiran sesuai urutan aktif PRISMA'})
    out=BytesIO();writer.write(out);return out.getvalue()
