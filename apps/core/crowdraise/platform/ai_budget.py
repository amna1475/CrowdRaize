"""AI and hosting budget metering with graceful degradation (PLAT-F21).

Every model call passes through `crowdraise.platform.ai`, which runs two hooks registered here:
the pre-call hook refuses tasks the current level does not allow (`AiPaused`, 503) or downgrades the model, and the
post-call hook records the cost. Only `ai.*` consults the budget; non-AI features are never affected.

Levels by share of `AI_MONTHLY_BUDGET` spent: alert 70 %, degrade_1 85 %, degrade_2 95 %, essential_only 100 %.
Modules read `policy()` for the hosted-run cap and the document-regeneration pause.
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any

import structlog
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.db.models import F, Sum
from django.utils import timezone

from crowdraise import events
from crowdraise.audit import services as audit
from crowdraise.platform import ai
from crowdraise.platform import settings as platform_settings
from crowdraise.platform.errors import DomainError
from crowdraise.platform.models import AiBudgetPeriod, AiCostEntry

logger = structlog.get_logger(__name__)

BUDGET_KEY = "AI_MONTHLY_BUDGET"
LEVELS = ("normal", "alert", "degrade_1", "degrade_2", "essential_only")
THRESHOLDS = (("essential_only", 100), ("degrade_2", 95), ("degrade_1", 85), ("alert", 70))  # percent, highest first
HOSTED_RUN_CAPS: dict[str, int | None] = {
    "normal": None,
    "alert": None,
    "degrade_1": 10,
    "degrade_2": 10,
    "essential_only": 0,
}
_ALLOWED: dict[str, frozenset[str]] = {
    "normal": frozenset({"essential", "standard", "reducible"}),
    "alert": frozenset({"essential", "standard", "reducible"}),
    "degrade_1": frozenset({"essential", "standard"}),
    "degrade_2": frozenset({"essential", "standard"}),
    "essential_only": frozenset({"essential"}),
}
MTOK = 1_000_000


# --- Prices -------------------------------------------------------------------------------------------------------


def price_currency() -> str:
    return str(settings.AI_PRICE_CURRENCY)


def price_table() -> dict[str, tuple[int, int]]:
    """`{model: (input_per_mtok_minor, output_per_mtok_minor)}` from `AI_PRICE_TABLE`; `ImproperlyConfigured` if bad."""
    raw = getattr(settings, "AI_PRICE_TABLE", None)
    if raw is None:
        text = str(getattr(settings, "AI_PRICE_TABLE_JSON", "")).strip()
        try:
            raw = json.loads(text) if text else {}
        except ValueError as exc:
            raise ImproperlyConfigured(f"AI_PRICE_TABLE is not valid JSON: {exc}") from None
    if not isinstance(raw, dict):
        raise ImproperlyConfigured("AI_PRICE_TABLE must be a JSON object keyed by model id.")
    table: dict[str, tuple[int, int]] = {}
    for model, entry in raw.items():
        try:
            prices = (entry["input_per_mtok_minor"], entry["output_per_mtok_minor"])
        except (TypeError, KeyError):
            raise ImproperlyConfigured(
                f"AI_PRICE_TABLE[{model!r}] needs input_per_mtok_minor and output_per_mtok_minor."
            ) from None
        if any(isinstance(p, bool) or not isinstance(p, int) or p < 0 for p in prices):
            raise ImproperlyConfigured(f"AI_PRICE_TABLE[{model!r}] prices must be whole numbers, 0 or more.")
        table[str(model)] = (int(prices[0]), int(prices[1]))
    return table


def cost_minor(model: str, input_tokens: int, output_tokens: int) -> int:
    """`ceil((input × input_price + output × output_price) / 1,000,000)` in minor units. A model missing from the
    table is charged at the most expensive entry (WARNING `ai_budget.price_missing`); an empty table costs 0."""
    table = price_table()
    if not table:
        logger.error("ai_budget.price_table_empty", model=model)
        return 0
    prices = table.get(model)
    if prices is None:
        prices = max(table.values(), key=lambda p: p[0] + p[1])
        logger.warning("ai_budget.price_missing", model=model)
    total = input_tokens * prices[0] + output_tokens * prices[1]
    return -(-total // MTOK)


# --- Task registry ------------------------------------------------------------------------------------------------


@lru_cache(maxsize=4)
def _tasks(path: str) -> dict[str, dict[str, Any]]:
    try:
        data = json.loads(Path(path, "ai", "tasks.v1.json").read_text())
    except (OSError, ValueError) as exc:
        raise ImproperlyConfigured(f"The AI task registry cannot be read from {path}/ai/tasks.v1.json: {exc}") from None
    if not isinstance(data, dict):
        raise ImproperlyConfigured("The AI task registry must be a JSON object.")
    return data


def task_info(task: str) -> tuple[str, str | None]:
    """`(budget_class, tier)` of a task. A task the registry does not know is treated as `standard` (the AI gateway
    rejects it anyway)."""
    entry = _tasks(str(settings.SCHEMAS_DIR)).get(task)
    if not isinstance(entry, dict):
        return "standard", None
    return str(entry.get("budget_class", "standard")), entry.get("tier")


# --- Periods and levels -------------------------------------------------------------------------------------------


def _month(now: datetime) -> str:
    return f"{now.astimezone(UTC):%Y-%m}"


def _next_month_start(now: datetime) -> datetime:
    current = now.astimezone(UTC)
    year, month = (current.year + 1, 1) if current.month == 12 else (current.year, current.month + 1)
    return datetime(year, month, 1, tzinfo=UTC)


def level_for(spent_minor: int, budget_minor: int | None) -> str:
    if not budget_minor:
        return "normal"
    for level, percent in THRESHOLDS:
        if spent_minor * 100 >= budget_minor * percent:
            return level
    return "normal"


def pct(spent_minor: int, budget_minor: int | None) -> Decimal:
    if not budget_minor:
        return Decimal("0.00")
    return (Decimal(spent_minor) * 100 / Decimal(budget_minor)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _budget() -> tuple[int | None, str]:
    value = platform_settings.get(BUDGET_KEY)
    if value is None:
        return None, price_currency()
    return int(value["amount_minor"]), str(value["currency"])


def current_period(now: datetime | None = None) -> AiBudgetPeriod:
    """This month's period, created on first use. Follows the budget setting: when it changed, the period is
    updated and its level recomputed (this also covers the delay of the `settings.changed` handler)."""
    moment = now or timezone.now()
    budget, currency = _budget()
    period, _ = AiBudgetPeriod.objects.get_or_create(
        month=_month(moment), defaults={"budget_minor": budget, "currency": currency}
    )
    if period.budget_minor != budget or period.currency != currency:
        with transaction.atomic():
            AiBudgetPeriod.objects.filter(pk=period.pk).update(budget_minor=budget, currency=currency)
            _apply_level(period.pk)
        period.refresh_from_db()
    return period


def _apply_level(period_id: Any) -> None:
    """Recompute the level from the stored numbers; on a change record the audit entry and the event. Runs in its own
    transaction and locks the row, so concurrent meters change the level once."""
    with transaction.atomic():
        period = AiBudgetPeriod.objects.select_for_update().get(pk=period_id)
        new = level_for(period.spent_minor, period.budget_minor)
        if new == period.level:
            return
        old = period.level
        period.level, period.level_changed_at = new, timezone.now()
        period.save(update_fields=["level", "level_changed_at", "updated_at"])
        share = str(pct(period.spent_minor, period.budget_minor))
        data = {"month": period.month, "from": old, "to": new, "pct": share}
        audit.record(
            actor=None,
            action="ai_budget.level_changed",
            target_type="ai_budget_period",
            target_id=period.month,
            data=data,
        )
        events.emit("ai_budget.level_changed", data)
        logger.warning("ai_budget.level_changed", **data)


# --- Metering -----------------------------------------------------------------------------------------------------


def _record(
    kind: str,
    amount_minor: int,
    *,
    task: str = "",
    model: str = "",
    input_tokens: int = 0,
    output_tokens: int = 0,
    ref: str = "",
    user_id: Any = None,
) -> None:
    with transaction.atomic():
        period = current_period()
        AiCostEntry.objects.create(
            period=period,
            kind=kind,
            task=task,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            amount_minor=amount_minor,
            currency=price_currency(),
            ref=ref,
            user_id=user_id,
        )
        AiBudgetPeriod.objects.filter(pk=period.pk).update(spent_minor=F("spent_minor") + amount_minor)
        _apply_level(period.pk)


def add_cost(kind: str, amount_minor: int, currency: str, ref: str = "") -> None:
    """Add a hosting cost (for example an invoice). `ValueError` for another kind, a negative or non-integer amount,
    a currency other than `AI_PRICE_CURRENCY`, or a reference over 200 characters."""
    if kind != "hosting":
        raise ValueError("Only hosting costs are added by hand; LLM costs are metered automatically.")
    if isinstance(amount_minor, bool) or not isinstance(amount_minor, int) or amount_minor < 0:
        raise ValueError("amount_minor must be a whole number, 0 or more.")
    if currency != price_currency():
        raise ValueError(f"Costs are kept in {price_currency()}; got {currency!r}.")
    if len(ref) > 200:
        raise ValueError("ref must be at most 200 characters.")
    _record("hosting", amount_minor, ref=ref)


def _post_call(task: str, user: Any, result: ai.AIResult) -> None:
    """Meter one finished call. A metering failure is logged and never fails the (already paid for) call."""
    try:
        amount = cost_minor(result.model, result.usage["input_tokens"], result.usage["output_tokens"])
        _record(
            "llm",
            amount,
            task=task,
            model=result.model,
            input_tokens=result.usage["input_tokens"],
            output_tokens=result.usage["output_tokens"],
            user_id=getattr(user, "id", None),
        )
    except Exception:
        logger.exception("ai_budget.metering_failed", task=task, model=result.model)


# --- Policy -------------------------------------------------------------------------------------------------------


class AiPaused(DomainError):
    """The task is not allowed at the current budget level: `503 ai_paused {until, level}`."""

    def __init__(self, until: datetime, level: str) -> None:
        super().__init__(
            "ai_paused",
            f"AI features are paused until {until:%Y-%m-%d} because the monthly AI budget is nearly used up.",
            503,
            {"until": until.strftime("%Y-%m-%dT%H:%M:%SZ"), "level": level},
        )


@dataclass(frozen=True)
class BudgetPolicy:
    level: str
    paused_until: datetime | None  # first day of next month, 00:00 UTC; set while any limit applies

    def allows(self, budget_class: str) -> bool:
        return budget_class in _ALLOWED[self.level]

    def model_override_for(self, task: str) -> str | None:
        """At degrade_2, standard chat-tier tasks run on the small model; everything else keeps its model."""
        if self.level != "degrade_2":
            return None
        budget_class, tier = task_info(task)
        return str(settings.AI_MODEL_DEGRADED_CHAT) if budget_class == "standard" and tier == "chat" else None

    @property
    def hosted_runs_daily_cap(self) -> int | None:
        """Cap per user per day on hosted marketplace runs; None means no extra cap (MKT's own quota applies)."""
        return HOSTED_RUN_CAPS[self.level]

    @property
    def document_regeneration_paused(self) -> bool:
        return self.level in ("degrade_2", "essential_only")


def policy() -> BudgetPolicy:
    now = timezone.now()
    level = current_period(now).level
    return BudgetPolicy(level, None if level in ("normal", "alert") else _next_month_start(now))


def _pre_call(task: str, user: Any) -> dict[str, Any] | None:
    current = policy()
    budget_class, _ = task_info(task)
    if not current.allows(budget_class):
        assert current.paused_until is not None  # noqa: S101 - every level that refuses has an end date
        raise AiPaused(current.paused_until, current.level)
    override = current.model_override_for(task)
    return {"model_override": override} if override else None


def register() -> None:
    """Install the pre-call and post-call hooks on `ai` (called from `PlatformConfig.ready`)."""
    ai.register_pre_call(_pre_call)
    ai.register_post_call(_post_call)


# --- Status and settings ------------------------------------------------------------------------------------------


def status() -> dict[str, Any]:
    """Current month for the admin overview: totals, level, share spent (`pct` is a two-decimal string) and spend by
    task. `hosting_minor` is hosting spend, which has no task."""
    period = current_period()
    llm = AiCostEntry.objects.filter(period=period, kind="llm")
    by_task = [
        {"task": row["task"], "amount_minor": row["total"]}
        for row in llm.values("task").annotate(total=Sum("amount_minor")).order_by("-total", "task")
    ]
    hosting = AiCostEntry.objects.filter(period=period, kind="hosting").aggregate(total=Sum("amount_minor"))["total"]
    return {
        "month": period.month,
        "budget_minor": period.budget_minor,
        "currency": period.currency,
        "spent_minor": period.spent_minor,
        "pct": str(pct(period.spent_minor, period.budget_minor)),
        "level": period.level,
        "budget_unset": period.budget_minor is None,
        "by_task": by_task,
        "hosting_minor": hosting or 0,
    }


def _validate_budget_currency(value: Any) -> None:
    if value is not None and value["currency"] != price_currency():
        raise DomainError(
            "validation_error",
            "Invalid input.",
            400,
            {"fields": {"value": [f"{BUDGET_KEY}: the currency must be {price_currency()} (the AI price currency)."]}},
        )


def register_setting_validator() -> None:
    platform_settings.register_validator(BUDGET_KEY, _validate_budget_currency)


@events.subscribe("settings.changed")
def _on_setting_changed(event: Any) -> None:
    if event.payload.get("key") == BUDGET_KEY:
        current_period()
