import json
from django.apps import apps
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = 'Cetak struktur model terkait risiko; tanpa nilai data, konfigurasi atau secret.'

    def handle(self, *args, **options):
        result = {'models': []}
        for model in apps.get_models():
            if model._meta.app_label not in {'risk','corporate_risk','monthly_report','icofr','spin','report_escalation','smt'}:
                continue
            if model._meta.model_name == 'appsetting':
                continue
            fields=[]
            for field in model._meta.get_fields():
                target=getattr(field,'related_model',None)
                fields.append(dict(name=field.name,type=type(field).__name__,
                                   target=target._meta.label if target is not None else None))
            result['models'].append(dict(label=model._meta.label,fields=fields))
        self.stdout.write(json.dumps(result,ensure_ascii=False,indent=2))
