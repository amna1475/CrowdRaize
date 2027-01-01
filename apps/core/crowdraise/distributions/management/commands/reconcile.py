"""`manage.py reconcile [--date YYYY-MM-DD]`: exit code 1 when the run finds mismatches (DIST-F07)."""

from datetime import date
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser


class Command(BaseCommand):
    help = "Compare the ledger with the payment provider's balances. Changes nothing."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--date", type=date.fromisoformat, help="Date to record the run under (default: today).")

    def handle(self, *args: Any, **options: Any) -> None:
        from crowdraise.distributions import reconcile

        row = reconcile.run(options["date"], "command")
        summary = f"reconcile {row.run_date}: {row.status}, {row.checked} checked, {row.skipped} skipped"
        if row.mismatches:
            for item in row.mismatches:
                self.stderr.write(str(item))
            raise CommandError(summary, returncode=1)
        self.stdout.write(summary)
