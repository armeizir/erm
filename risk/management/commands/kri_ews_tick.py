"""Evaluate KRI-linked EWS only. Never dispatch email."""
from django.core.management.base import BaseCommand,CommandError
from risk.ews_models import EWSRule
from risk.ews_services import evaluate_rule,snapshot_for
class Command(BaseCommand):
    help="Evaluasi EWS KRI saja; default read-only, --apply mencatat hasil tanpa SMTP."
    def add_arguments(self,parser):
        parser.add_argument("--apply",action="store_true")
    def handle(self,*args,**options):
        rules=list(EWSRule.objects.filter(source="kri_realization",active=True).values_list("pk",flat=True))
        failed=0
        for pk in rules:
            try:
                if options["apply"]:
                    evaluate_rule(pk)
                    level=EWSRule.objects.values_list("last_level",flat=True).get(pk=pk)
                else:
                    level=snapshot_for(EWSRule.objects.get(pk=pk),include_ai=False)["level"]
                self.stdout.write(f"Aturan KRI {pk}: {level}")
            except Exception as exc:
                failed+=1;self.stderr.write(f"Aturan {pk} gagal ({type(exc).__name__})")
        self.stdout.write(f"Mode {'APPLY' if options['apply'] else 'DRY-RUN'}: {len(rules)} aturan aktif, tidak mengirim email.")
        if failed:raise CommandError("Sebagian evaluasi perlu diperiksa.")
