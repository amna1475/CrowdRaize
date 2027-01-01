from django.apps import AppConfig


class MilestonesConfig(AppConfig):
    name = "crowdraise.milestones"
    label = "milestones"
    verbose_name = "Milestones"

    def ready(self) -> None:
        from rest_framework import serializers

        from crowdraise import contracts, disputes
        from crowdraise.files import storage
        from crowdraise.funding import retries
        from crowdraise.payments.webhooks import register_type

        from . import constants, dispute_subjects, holds, outcomes, payouts, releases, reminders, services

        # MILE-F02: the investor (and dispute/contract admins) may read the founder's evidence files.
        storage.register_access_rule(constants.EVIDENCE_KIND, services.investor_can_read_evidence)
        # MILE-F04 (MILE-A10): connected account updates from the payment provider.
        register_type("account.", payouts.handle_account_event)
        # MILE-F05: payout webhooks and the money-retry executor for kind `payout` (MILE-A7).
        register_type("payout.", payouts.handle_payout_event)
        retries.register_executor(constants.RETRY_KIND, releases.retry_executor)
        retries.register_amount_reader(constants.REF_RELEASE_TRANSFER, releases.transfer_amount)
        retries.register_amount_reader(constants.REF_RELEASE_FEE_MOVE, releases.fee_amount)
        retries.register_amount_reader(constants.REF_PAYOUT, payouts.retry_amount)
        retries.register_amount_reader(constants.REF_DISPUTE, outcomes.retry_amount)
        # MILE-F06 (MILE-A15): the contract detail shows whether a milestone is overdue.
        contracts.register_detail_field(
            "has_overdue_milestone",
            reminders.has_overdue_milestone,
            lambda: serializers.BooleanField(
                read_only=True, help_text="A milestone is past its due date and not released yet (MILE-F06)."
            ),
        )
        # MILE-F10: dispute subjects, the payout hold of a disputed release and the outcome retry executor.
        disputes.register_subject(
            constants.SUBJECT_MILESTONE,
            resolve=dispute_subjects.resolve_milestone,
            freeze=dispute_subjects.freeze_milestone,
        )
        disputes.register_subject(
            constants.SUBJECT_RELEASE,
            resolve=dispute_subjects.resolve_release,
            freeze=dispute_subjects.freeze_release,
        )
        payouts.register_blocker(dispute_subjects.release_dispute_blocker)
        retries.register_executor(constants.DISPUTE_RETRY_KIND, outcomes.retry_executor)
        # MILE-F11 (MILE-A9): a bank account change holds this founder's releases and payouts.
        releases.register_release_blocker(holds.release_blocker)
        payouts.register_blocker(holds.payout_blocker)
