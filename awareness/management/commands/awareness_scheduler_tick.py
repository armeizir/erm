from django.core.management.base import BaseCommand, CommandError
from awareness.scheduler import tick


class Command(BaseCommand):
    help = "Jalankan jadwal email awareness. Default dry-run, tidak mengirim atau membuat audit."

    def add_arguments(self, parser):
        parser.add_argument("--send", action="store_true", help="Kirim hanya jadwal aktif yang jatuh tempo.")
        parser.add_argument("--base-url", help="Base URL HTTPS wajib untuk --send.")

    def handle(self, *args, **options):
        try:
            outcomes = list(tick(send=options["send"], base_url=options["base_url"]))
        except ValueError as exc:
            raise CommandError(str(exc)) from exc
        for campaign_id, status in outcomes:
            self.stdout.write(f"Campaign #{campaign_id}: {status}")
        self.stdout.write(f"Mode: {'SEND' if options['send'] else 'DRY-RUN'} | {len(outcomes)} jadwal jatuh tempo")
        if any(s in ("INVALID", "UNCONFIRMED") for _, s in outcomes):
            raise CommandError("Ada jadwal yang perlu pemeriksaan manual; tidak diulang otomatis.")
