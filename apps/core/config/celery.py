"""The Celery app. Broker/result settings come from Django settings (`CELERY_*`); the beat schedule lives here."""

import os

from celery import Celery
from celery.schedules import crontab

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

app = Celery("crowdraise")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()  # imports `tasks.py` of every installed app

# Run exactly one beat process (Compose service `beat`, one replica).
app.conf.beat_schedule = {
    "advisory-reconcile-index": {"task": "advisory.reconcile_index", "schedule": crontab(hour=4, minute=45)},
    "events-dispatch-pending": {"task": "events.dispatch_pending", "schedule": 30.0},
    "platform-purge-idempotency": {"task": "platform.purge_idempotency", "schedule": crontab(hour=2, minute=30)},
    "jobs-sweep-stuck": {"task": "jobs.sweep_stuck", "schedule": 300.0},
    "funding-open-due-phases": {"task": "funding.open_due_phases", "schedule": 600.0},
    "funding-retry-treasury-moves": {"task": "funding.retry_treasury_moves", "schedule": 1800.0},
    "funding-process-phase-deadlines": {
        "task": "funding.process_phase_deadlines",
        "schedule": crontab(minute="*/15"),
    },
    "audit-verify-chain-daily": {"task": "audit.verify_chain_daily", "schedule": crontab(hour=3, minute=0)},
    "startups-form-d-reminders": {"task": "startups.form_d_reminders", "schedule": crontab(hour=9, minute=0)},
    "onboarding-abandon-stale-interviews": {
        "task": "onboarding.abandon_stale_interviews",
        "schedule": crontab(hour=3, minute=30),
    },
    "onboarding-notify-pending-reviews": {"task": "onboarding.notify_pending_reviews", "schedule": crontab(minute=7)},
    "onboarding-purge-kyc-images": {"task": "onboarding.purge_kyc_images", "schedule": crontab(hour=4, minute=15)},
    "onboarding-accreditation-expiry": {"task": "onboarding.accreditation_expiry", "schedule": crontab(minute=17)},
    "deals-scan-deadlocks": {"task": "deals.scan_deadlocks", "schedule": crontab(minute="*/15")},
    "milestones-process-pending-releases": {
        "task": "milestones.process_pending_releases",
        "schedule": crontab(minute="*/15"),
    },
    "milestones-process-reminders": {"task": "milestones.process_reminders", "schedule": crontab(minute=5)},
    "milestones-evaluate-completions": {
        "task": "milestones.evaluate_completions",
        "schedule": crontab(hour=0, minute=30),
    },
    "milestones-escalate-reviews": {"task": "milestones.escalate_reviews", "schedule": crontab(minute="*/15")},
    "distributions-process-pnl-reminders": {
        "task": "distributions.process_pnl_reminders",
        "schedule": crontab(minute=25),
    },
    "distributions-funding-reminders": {
        "task": "distributions.funding_reminders",
        "schedule": crontab(hour=9, minute=15),
    },
    "distributions-run-pending": {"task": "distributions.run_pending", "schedule": crontab(hour=6, minute=0)},
    "distributions-reconcile": {"task": "distributions.reconcile", "schedule": crontab(hour=2, minute=0)},
    "legal-reconcile-envelopes": {"task": "legal.reconcile_envelopes", "schedule": 900.0},
    "contracts-expire-termination-requests": {"task": "contracts.expire_termination_requests", "schedule": 900.0},
    "contracts-fire-cooling-off-elapsed": {"task": "contracts.fire_cooling_off_elapsed", "schedule": 60.0},
    "integrations-schedule-syncs": {"task": "integrations.schedule_syncs", "schedule": crontab(minute="*/15")},
    "integrations-live-refresh-tick": {"task": "integrations.live_refresh_tick", "schedule": 15.0},
    "integrations-prune-snapshots": {"task": "integrations.prune_snapshots", "schedule": crontab(hour=4, minute=45)},
    "auth-purge-refresh-tokens": {"task": "crowdauth.purge_refresh_tokens", "schedule": crontab(hour=4, minute=0)},
    "poc-sweep-previews": {"task": "poc.sweep_previews", "schedule": crontab(hour=4, minute=30)},
    "poc-expire-chat-previews": {"task": "poc.expire_chat_previews", "schedule": crontab(hour=4, minute=35)},
    "poc-expiry-daily": {"task": "poc.expiry_daily", "schedule": crontab(hour=3, minute=30)},
    "poc-retry-pending-snapshots": {"task": "poc.retry_pending_snapshots", "schedule": 600.0},
    "poc-flush-views": {"task": "poc.flush_views", "schedule": 300.0},
    "poc-upgrade-idle": {"task": "poc.upgrade_idle", "schedule": 600.0},
    "poc-upgrade-expire": {"task": "poc.upgrade_expire", "schedule": crontab(minute=15)},
    "matching-reconcile-scores": {"task": "matching.reconcile_scores", "schedule": crontab(hour=4, minute=15)},
}
