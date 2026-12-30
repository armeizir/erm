from django.conf import settings
from django.db import models

class BookApprovalMail(models.Model):
    round=models.ForeignKey('risk_book.BookApprovalRound',on_delete=models.PROTECT,related_name='mails')
    recipient=models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name='risk_book_approval_mails')
    email=models.EmailField(blank=True)
    stage=models.CharField(max_length=16)
    state=models.CharField(max_length=16,default='pending',choices=[
        ('pending','Menunggu'),('sending','Reservasi'),('accepted','Diterima SMTP'),
        ('unconfirmed','Belum terkonfirmasi'),('skipped','Dilewati')])
    detail=models.CharField(max_length=250,blank=True)
    created_at=models.DateTimeField(auto_now_add=True)
    updated_at=models.DateTimeField(auto_now=True)
    attempted_at=models.DateTimeField(null=True,blank=True)
    sent_at=models.DateTimeField(null=True,blank=True)
    class Meta:
        ordering=('pk',)
        constraints=[models.UniqueConstraint(fields=['round','recipient','stage'],name='risk_book_mail_unique_stage_recipient')]
        indexes=[models.Index(fields=['state','id'],name='rb_mail_state_id_idx')]
