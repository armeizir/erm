import uuid
from django.conf import settings
from django.db import models
from django.db.models import Q

ACTIVE_STATES=('preparing','verifying','approving','approved')
class BookApprovalRound(models.Model):
    book=models.ForeignKey('risk_book.RiskProfileBook',on_delete=models.PROTECT,related_name='approval_rounds')
    uid=models.UUIDField(default=uuid.uuid4,unique=True,editable=False)
    state=models.CharField(max_length=16,choices=[('preparing','Konfirmasi penyusun'),('verifying','Verifikasi'),('approving','Pengesahan'),('approved','Disahkan'),('returned','Dikembalikan')])
    roster=models.JSONField(default=dict)
    content_hash=models.CharField(max_length=64)
    pdf_hash=models.CharField(max_length=64,blank=True)
    final_pdf=models.BinaryField(default=bytes,blank=True)
    verification_url=models.URLField(max_length=500,blank=True)
    created_by=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name='created_book_approval_rounds')
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)
    finalized_at=models.DateTimeField(null=True,blank=True)
    class Meta:
        ordering=('-pk',)
        constraints=[models.UniqueConstraint(fields=['book'],condition=Q(state__in=ACTIVE_STATES),name='risk_book_one_locked_round')]

class BookApprovalEvent(models.Model):
    round=models.ForeignKey(BookApprovalRound,on_delete=models.PROTECT,related_name='events')
    actor=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name='book_approval_events')
    role=models.CharField(max_length=16)
    action=models.CharField(max_length=12)
    actor_name=models.CharField(max_length=250)
    note=models.TextField(blank=True,max_length=1000)
    created_at=models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering=('pk',)
        constraints=[models.UniqueConstraint(fields=['round','actor'],condition=Q(action='approve'),name='risk_book_actor_approval_once')]
