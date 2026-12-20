"""Append-only operational decisions; imported draft data remains intact."""
from django.conf import settings
from django.db import models

class KRITakeOutEvent(models.Model):
    kri = models.ForeignKey("corporate_risk.CorporateKRIDraft", on_delete=models.PROTECT, related_name="takeout_events")
    replacement = models.ForeignKey("corporate_risk.CorporateKRIDraft", on_delete=models.PROTECT, null=True, blank=True, related_name="+")
    action = models.CharField(max_length=24)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    actor_name = models.CharField(max_length=150)
    reason = models.TextField()
    snapshot = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering = ("-pk",)
        constraints = [models.CheckConstraint(condition=models.Q(action__in=("approved","rejected","clarification","resubmitted")), name="kri_takeout_action_valid")]

class KRIWeightApproval(models.Model):
    group_key = models.CharField(max_length=255, db_index=True)
    anchor = models.ForeignKey("corporate_risk.CorporateKRIDraft", on_delete=models.PROTECT, related_name="+")
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="+")
    actor_name = models.CharField(max_length=150)
    mode = models.CharField(max_length=16)
    reason = models.TextField()
    signature = models.CharField(max_length=64)
    snapshot = models.JSONField()
    weights = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering = ("-pk",)
        constraints = [models.CheckConstraint(condition=models.Q(mode__in=("equal","proportional","manual")), name="kri_weight_mode_valid")]
