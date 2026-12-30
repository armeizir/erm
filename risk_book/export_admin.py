import hashlib
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import Http404,HttpResponse,HttpResponseNotAllowed
from django.shortcuts import get_object_or_404
from .models import RiskProfileBook,BookBlock
from .book_preview import prepare_book
from .book_export import ExportError,pdf_export,docx_export
from . import approval_service as approval

def private(response):
    response['Cache-Control']='private, no-store'
    response['X-Content-Type-Options']='nosniff'
    return response

def book_export(admin,request,pk,fmt):
    if request.method!='GET':return HttpResponseNotAllowed(['GET'])
    if fmt not in ('pdf','docx'):raise Http404
    try:
        with transaction.atomic():
            book=get_object_or_404(RiskProfileBook.objects.select_related('profile'),pk=pk)
            if not approval.can_read(request.user,book):raise PermissionDenied
            r=approval.current(book)
            if r and r.state=='approved' and fmt=='pdf':return admin.approval_final(request,r.uid)
            data=prepare_book(book,lambda s,b:'')
            image_items=[i for e in data['entries'] for i in e['blocks'] if i['block'].kind=='image']
            images=BookBlock.objects.filter(pk__in=[i['block'].pk for i in image_items],section__book=book,is_active=True).values_list('pk','image_data','image_sha256')
            images={pk:(bytes(raw or b''),digest) for pk,raw,digest in images}
            for i in image_items:
                raw,digest=images.get(i['block'].pk,(b'',''))
                if not raw or hashlib.sha256(raw).hexdigest()!=digest:
                    raise ExportError('Integritas gambar tidak cocok. Tinjau ulang blok gambar.')
                i['image_bytes']=raw
        if fmt=='pdf':
            from reportlab.platypus.doctemplate import LayoutError
            try:payload,_=pdf_export(book,data)
            except LayoutError as exc:raise ExportError('Layout PDF tidak dapat disusun. Periksa panjang narasi atau ukuran blok.') from exc
            ctype='application/pdf'
        else:
            payload=docx_export(book,data)
            ctype='application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    except ExportError as exc:
        return private(HttpResponse(str(exc),status=409,content_type='text/plain; charset=utf-8'))
    except ImportError:
        return private(HttpResponse('Dependensi ekspor belum terpasang. Hubungi administrator.',status=503,content_type='text/plain; charset=utf-8'))
    # The generation functions must finish before any document bytes are sent.
    response=HttpResponse(payload,content_type=ctype)
    response['Content-Disposition']=f'attachment; filename="Risk_Profile_{book.year}_Draft_{book.pk}.{fmt}"'
    return private(response)
