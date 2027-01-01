from django.apps import AppConfig


class DistributionsConfig(AppConfig):
    name = "crowdraise.distributions"
    label = "distributions"  # fixed: dashboards/readers.py reads models by this label
    verbose_name = "P&L and distributions"

    def ready(self) -> None:
        from crowdraise import disputes
        from crowdraise.files import storage
        from crowdraise.funding import refunds, retries
        from crowdraise.milestones import payouts
        from crowdraise.payments.webhooks import register_kind

        from . import access, batch, blockers, challenges, constants, funding

        storage.register_access_rule(access.ATTACHMENT_KIND, access.can_read_attachment)
        # DIST-F04: the `payout` dispute subject, and holds stop MILE's payouts too.
        disputes.register_subject("payout", resolve=challenges.resolve, freeze=challenges.freeze)
        payouts.register_blocker(blockers.payout_hold_blocker)
        # DIST-F05: the founder's payment, and refunds to the founder after a correction.
        register_kind(constants.PAYMENT_KIND, funding.handle_payment)
        refunds.register_refund_owner(funding.handle_refund_event)
        retries.register_executor("refund", funding.retry_refund, ref_types=(constants.REF_REFUND,))
        retries.register_error_reader(constants.REF_REFUND, funding.refund_error)
        retries.register_amount_reader(constants.REF_REFUND, funding.refund_amount)
        # DIST-F06: the Admin retry of a failed transfer to an investor.
        retries.register_executor("transfer", batch.retry, ref_types=(constants.REF_ALLOCATION,))
        retries.register_error_reader(constants.REF_ALLOCATION, batch.last_error)
        retries.register_amount_reader(constants.REF_ALLOCATION, batch.retry_amount)
