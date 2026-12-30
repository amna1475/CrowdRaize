from django.apps import AppConfig


class DistributionsConfig(AppConfig):
    name = "crowdraise.distributions"
    label = "distributions"
    verbose_name = "Distributions"

    def ready(self) -> None:
        from crowdraise import disputes
        from crowdraise.files import storage
        from crowdraise.funding import refunds as funding_refunds
        from crowdraise.funding import retries
        from crowdraise.milestones import payouts
        from crowdraise.payments.webhooks import register_kind

        from . import batch, challenges, constants, funding, payout_holds, refunds, reports

        # F01: whoever may read a report may read its attachment.
        storage.register_access_rule(constants.ATTACHMENT_KIND, reports.can_read_attachment)
        # F04: disputes about a distribution payment, and holds that also stop MILE's payouts.
        disputes.register_subject(
            constants.SUBJECT_PAYOUT, resolve=challenges.resolve_payout, freeze=challenges.freeze_payout
        )
        payouts.register_blocker(payout_holds.payout_blocker)
        # F05: the founder's payment and the refund of a correction.
        register_kind(constants.WEBHOOK_KIND, funding.handle_payment)
        funding_refunds.register_refund_owner(refunds.handle_refund_event)
        retries.register_executor(refunds.RETRY_KIND, refunds.retry_executor, ref_types=(constants.REF_REFUND,))
        retries.register_error_reader(constants.REF_REFUND, refunds.latest_error)
        # F06: Admin-confirmed transfers.
        retries.register_executor(batch.RETRY_KIND, batch.retry_executor, ref_types=(constants.REF_ALLOCATION,))
        retries.register_error_reader(constants.REF_ALLOCATION, batch.latest_error)
