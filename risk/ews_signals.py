"""On-commit evaluation, plus scheduler covers bulk updates and data aging."""
import logging
from django.db import transaction
from django.db.models.signals import post_save, post_delete
from .ews_models import EWSRule

log=logging.getLogger(__name__)

def evaluate_ids(ids):
    def run():
        from .ews_services import evaluate_rule
        for pk in ids:
            try: evaluate_rule(pk)
            except EWSRule.DoesNotExist: pass
            except Exception:
                # Avoid logging source values, credentials, or email bodies.
                log.error('Evaluasi EWS gagal untuk aturan %s; jalankan ews_tick.',pk)
    transaction.on_commit(run)

def changed(sender,instance,**kwargs):
    label=sender._meta.label_lower
    rules=EWSRule.objects.all()
    if label=='risk.ewsrule': rules=rules.filter(pk=instance.pk)
    elif label=='risk.ewsfxposition': rules=rules.filter(pk=instance.rule_id)
    elif label=='corporate_risk.montecarlometrichistory': rules=rules.filter(source='actual',metric_id=instance.metric_id)
    elif label=='risk.riskforecastresult': rules=rules.filter(source='forecast',metric_id=instance.risk_metric_id)
    elif label=='corporate_risk.multimetricmontecarloresult': rules=rules.filter(risk_id=instance.corporate_risk_item_id).exclude(source__in=['actual','forecast','kri_realization'])
    elif label=='corporate_risk.krirealization': rules=rules.filter(source='kri_realization',kri_setup_id=instance.setup_id,active=True)
    elif label=='risk.penugasanunitbisnis': rules=rules.filter(unit_id=instance.unit_bisnis_id)
    else: return
    # Missing EWS tables before migrate must not break old application writes.
    from django.db import connection
    if EWSRule._meta.db_table not in connection.introspection.table_names(): return
    evaluate_ids(list(rules.values_list('pk',flat=True)))

for label in ('risk.EWSFXPosition','risk.EWSRule','corporate_risk.KRIRealization','corporate_risk.MonteCarloMetricHistory',
              'risk.RiskForecastResult','corporate_risk.MultiMetricMonteCarloResult','risk.PenugasanUnitBisnis'):
    post_save.connect(changed,sender=label,dispatch_uid='ews-save-'+label,weak=False)
    post_delete.connect(changed,sender=label,dispatch_uid='ews-delete-'+label,weak=False)
