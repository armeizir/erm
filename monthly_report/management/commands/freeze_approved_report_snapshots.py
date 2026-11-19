from django.core.management.base import BaseCommand
from django.db import transaction

from monthly_report.models import FROZEN_STATUSES, MonthlyRiskReport, MonthlyRiskReportItem


class Command(BaseCommand):
    help = (
        "Freeze profile snapshots for approved/locked reports that have none (C15 backfill). "
        "Values frozen are the live values at run time. Dry run unless --apply."
    )

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Write the snapshots.")
        parser.add_argument("--dry-run", action="store_true", help="Only report (default).")

    def handle(self, *args, **options):
        apply = options["apply"] and not options["dry_run"]
        reports = MonthlyRiskReport.objects.filter(
            status__in=FROZEN_STATUSES, items__profile_snapshot__isnull=True
        ).distinct()
        reports = list(reports)
        for report in reports:
            rows = list(
                report.items.filter(profile_snapshot__isnull=True).select_related(
                    "risk_event__summary__unit_bisnis"
                )
            )
            missing = len(rows)
            if apply:
                # Only fill gaps: never overwrite a snapshot taken at approval.
                with transaction.atomic():
                    for row in rows:
                        row.freeze_profile()
                    MonthlyRiskReportItem.objects.bulk_update(rows, ["profile_snapshot"])
            self.stdout.write(
                f"{'FROZEN' if apply else 'WOULD FREEZE'} report={report.pk} items_without_snapshot={missing}"
            )
        self.stdout.write(f"{'Applied' if apply else 'Dry run'}: {len(reports)} report(s).")
