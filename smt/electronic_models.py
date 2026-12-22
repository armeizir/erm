"""Internal approval records, not certificate-based signatures."""
import uuid
from django.conf import settings
from django.db import models


class ApprovalRound(models.Model):
    document = models.ForeignKey('smt.Document', on_delete=models.PROTECT, related_name='electronic_rounds')
    uid = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    state = models.CharField(max_length=16, default='preparing')
    roster = models.JSONField(default=list)
    content_hash = models.CharField(max_length=64)
    stamp = models.CharField(max_length=64)
    url = models.URLField(max_length=500)
    final_pdf = models.BinaryField(null=True, editable=False)
    pdf_hash = models.CharField(max_length=64, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['document'],
            condition=models.Q(state__in=['preparing', 'verifying', 'approving']),
            name='smt_one_open_electronic_round')]


class ApprovalEvent(models.Model):
    round = models.ForeignKey(ApprovalRound, on_delete=models.PROTECT, related_name='events')
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    role = models.CharField(max_length=16)
    action = models.CharField(max_length=16)
    name = models.CharField(max_length=255)
    position = models.CharField(max_length=255, blank=True)
    note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['id']
        constraints = [models.UniqueConstraint(fields=['round', 'actor'],
            condition=models.Q(action='sign'), name='smt_one_electronic_sign_per_actor')]


class ApprovalMail(models.Model):
    round = models.ForeignKey(ApprovalRound, on_delete=models.PROTECT, related_name='mail')
    recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    email = models.EmailField()
    stage = models.CharField(max_length=16)
    state = models.CharField(max_length=16, default='queued')
    subject = models.CharField(max_length=200)
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['round', 'recipient', 'stage'],
            name='smt_one_electronic_email_per_stage')]
