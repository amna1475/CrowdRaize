from django.apps import AppConfig


class FundingConfig(AppConfig):
    name = "crowdraise.funding"
    label = "funding"
    verbose_name = "Funding"

    def ready(self) -> None:
        from crowdraise import contracts
        from crowdraise.funding import held, refunds, retries, treasury
        from crowdraise.funding.webhooks import handle_funding
        from crowdraise.payments.webhooks import register_kind, register_type

        register_kind("funding", handle_funding)
        # CNTR-A11: dispute freezes and dispute-bound release caps read the held payment balance.
        contracts.register_held_balance_provider(held.balance)
        # FUND-F07: an Admin-confirmed retry of a failed treasury move.
        retries.register_executor("transfer", treasury.retry_executor)
        retries.register_amount_reader(treasury.REF_TYPE, treasury.retry_amount)
        # FUND-F09: Admin-confirmed refund retries and the processor's later refund confirmations.
        retries.register_executor("refund", refunds.retry_refund)
        retries.register_amount_reader("refund", refunds.retry_amount)
        register_type("refund.", refunds.handle_refund_event)
