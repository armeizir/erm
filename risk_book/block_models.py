from django.conf import settings
from django.db import models

class BookBlock(models.Model):
    section = models.ForeignKey('risk_book.BookSection', related_name='blocks', on_delete=models.CASCADE)
    kind = models.CharField(max_length=8, choices=[('table','Tabel'),('image','Gambar')])
    caption = models.CharField(max_length=250)
    source_note = models.CharField(max_length=500, blank=True)
    position = models.PositiveIntegerField(default=10)
    rows = models.JSONField(default=list, blank=True)
    source_meta = models.JSONField(default=dict, blank=True)
    image_data = models.BinaryField(blank=True, default=bytes)
    image_sha256 = models.CharField(max_length=64, blank=True)
    is_active = models.BooleanField(default=True)
    version = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name='created_risk_book_blocks')
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name='updated_risk_book_blocks')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        ordering = ('position','pk')
        verbose_name = 'Blok buku'
        verbose_name_plural = 'Blok buku'
