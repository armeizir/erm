from django.conf import settings
from django.db import models

SECTIONS = [('mc','Monte Carlo 2026'),('profile','Profil Risiko 2027'),('kri','KRI 2027')]

class MRKWhatsAppSchedule(models.Model):
    section = models.CharField(max_length=10, choices=SECTIONS, unique=True)
    enabled = models.BooleanField(default=False)
    weekdays = models.JSONField(default=list)
    hour = models.PositiveSmallIntegerField(default=8)
    minute = models.PositiveSmallIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)

class MRKWhatsAppAudit(models.Model):
    progress_snapshot = models.JSONField(default=dict, blank=True)
    progress_target_hash = models.CharField(max_length=64, blank=True, default='', db_index=True)
    section = models.CharField(max_length=10, choices=SECTIONS)
    mode = models.CharField(max_length=12)
    status = models.CharField(max_length=20)
    recipient_mask = models.CharField(max_length=40)
    profile_id_used = models.PositiveIntegerField()
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        ordering = ['-created_at','-pk']
