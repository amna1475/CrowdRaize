"""`manage.py reconcile [--date YYYY-MM-DD]`: compare the ledger with the payment provider; exit 1 on mismatches."""

from datetime import date
from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser

from crowdraise.distributions import reconcile


class Command(BaseCommand):
    help = "Compare the ledger with the payment provider's balances."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--date", type=date.fromisoformat, default=None, help="Date stored on the run.")

    def handle(self, *args: Any, **options: Any) -> None:
        run = reconcile.run(options["date"], "command")
        counts = f"checked={run.checked} skipped={run.skipped}"
        for row in run.mismatches:
            detail = row.get("error") or f"ledger={row['ledger_minor']} provider={row['provider_minor']}"
            self.stdout.write(f"{row['account']}: {detail}")
        if run.mismatches:
            raise CommandError(f"{len(run.mismatches)} mismatches ({counts})")
        self.stdout.write(f"ok: {counts}")
