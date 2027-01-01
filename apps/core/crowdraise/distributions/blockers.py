"""Payout blocker registered with MILE: an active hold on the release or on the recipient stops the payout."""

from typing import Any

from crowdraise.accounts.models import User
from crowdraise.distributions import constants as c
from crowdraise.distributions import payout_holds


def payout_hold_blocker(recipient: User, release: Any) -> str | None:
    if payout_holds.active_for(c.SCOPE_USER, recipient.pk):
        return c.WAIT_PAYOUT_HOLD
    if release is not None and payout_holds.active_for(c.SCOPE_RELEASE, release.pk):
        return c.WAIT_PAYOUT_HOLD
    return None
