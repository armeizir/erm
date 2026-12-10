"""USD/IDR EWS pilot. Positions are entered/validated by the business owner."""
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator, MaxValueValidator
from django.db import models
from django.utils import timezone

FX_SOURCES={'fx_deviation','fx_impact'}

class EWSFXPosition(models.Model):
    rule=models.OneToOneField('risk.EWSRule',on_delete=models.PROTECT,related_name='fx_position',verbose_name='Aturan EWS')
    budget_rate=models.DecimalField('Kurs acuan anggaran (Rp per USD)',max_digits=18,decimal_places=6,validators=[MinValueValidator(Decimal('0.000001'))])
    uncovered_payables=models.DecimalField('Kewajiban USD belum terlindungi',max_digits=24,decimal_places=2,validators=[MinValueValidator(0)])
    uncovered_receivables=models.DecimalField('Penerimaan USD belum terlindungi',max_digits=24,decimal_places=2,validators=[MinValueValidator(0)])
    as_of=models.DateField('Tanggal validasi posisi oleh BPO')
    horizon_end=models.DateField('Berlaku sampai / horizon posisi')
    quote_max_age_days=models.PositiveSmallIntegerField('Umur maksimum kurs (hari kalender)',default=5,validators=[MinValueValidator(1),MaxValueValidator(10)])
    ai_enabled=models.BooleanField('Izinkan usulan narasi Gemini',default=False)
    note=models.TextField('Dasar posisi dan cakupan netting',help_text='Hanya posisi yang sebanding pada horizon ini. Jangan masukkan bagian yang sudah terlindungi.')
    updated_at=models.DateTimeField(auto_now=True)
    class Meta:
        verbose_name='Posisi USD EWS'
        verbose_name_plural='EWS — Posisi USD dan Kurs Anggaran'
    def clean(self):
        errors={}
        if self.rule_id and self.rule.source not in FX_SOURCES:errors['rule']='Aturan harus memakai sumber EWS kurs.'
        if self.as_of and self.as_of>timezone.localdate():errors['as_of']='Tanggal validasi tidak boleh di masa depan.'
        if self.as_of and self.horizon_end and self.horizon_end<self.as_of:errors['horizon_end']='Horizon tidak boleh sebelum tanggal posisi.'
        if errors:raise ValidationError(errors)
    def __str__(self):return str(self.rule)

class EWSFXQuote(models.Model):
    date=models.DateField('Tanggal publikasi BI')
    rate=models.DecimalField('JISDOR Rp per USD',max_digits=18,decimal_places=6,validators=[MinValueValidator(Decimal('0.000001'))])
    fetched_at=models.DateTimeField(auto_now_add=True)
    source_url=models.URLField(max_length=300)
    raw_digest=models.CharField(max_length=64)
    class Meta:
        ordering=['-date','-pk']
        constraints=[models.UniqueConstraint(fields=['date','rate'],name='ews_fx_quote_date_rate_unique')]
        verbose_name='Kurs JISDOR EWS'
        verbose_name_plural='EWS — Riwayat Kurs JISDOR'
    def __str__(self):return f'{self.date}: {self.rate}'

class EWSFXFeed(models.Model):
    name=models.CharField(max_length=20,primary_key=True,default='jisdor')
    quote=models.ForeignKey(EWSFXQuote,null=True,on_delete=models.PROTECT)
    healthy=models.BooleanField(default=False)
    last_attempt=models.DateTimeField(null=True)
    detail=models.CharField(max_length=150,blank=True)
    class Meta:
        verbose_name='Status Sumber Kurs EWS'
        verbose_name_plural='EWS — Status Sumber Kurs'

class EWSFXAIDraft(models.Model):
    rule=models.OneToOneField('risk.EWSRule',on_delete=models.CASCADE,related_name='fx_ai_draft')
    base_digest=models.CharField(max_length=64)
    text=models.TextField()
    model=models.CharField(max_length=150)
    created_at=models.DateTimeField(auto_now=True)
    class Meta:
        verbose_name='Usulan AI EWS Kurs'
        verbose_name_plural='EWS — Usulan AI Kurs'
