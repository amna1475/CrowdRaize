"""Term catalogue and validators (NEGO-F04). Import-safe: no models. `validate_value` is shared by F09 and F12."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from crowdraise.platform.errors import DomainError

SUPPORTED_CURRENCIES = ("USD",)
INSTRUMENTS = ("equity", "safe", "convertible_note", "revenue_share")
US_STATE_CODES = frozenset(
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR "
    "PA RI SC SD TN TX UT VT VA WA WV WI WY".split()
)
US_STATE_NAMES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky",
    "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
    "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina", "ND": "North Dakota",
    "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island",
    "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont",
    "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}  # fmt: skip
MAX_MONEY = 1_000_000_000_000
DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class _Invalid(ValueError):
    """A value that breaks its key's rule; `validate_value` turns it into `422 term_invalid`."""


def _decimal(value: Any) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, int | float | str | Decimal):
        raise _Invalid("Must be a number.")
    text = str(value).strip()
    if len(text) > 30:
        raise _Invalid("Must be a number.")
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise _Invalid("Must be a number.") from None
    if not number.is_finite():
        raise _Invalid("Must be a finite number.")
    return number


def _int_range(low: int, high: int) -> Callable[[Any], int]:
    def check(value: Any) -> int:
        number = _decimal(value)
        if number != number.to_integral_value():
            raise _Invalid("Must be a whole number.")
        result = int(number)
        if not low <= result <= high:
            raise _Invalid(f"Must be between {low:,} and {high:,}.")
        return result

    return check


def _pct(*, low_open: bool = True, high_open: bool = False, high: int = 100, low: int = 0) -> Callable[[Any], str]:
    def check(value: Any) -> str:
        number = _decimal(value)
        if number != number.quantize(Decimal("0.01")):
            raise _Invalid("Use at most 2 decimal places.")
        below = number <= low if low_open else number < low
        above = number >= high if high_open else number > high
        if below or above:
            left, right = ("(" if low_open else "["), (")" if high_open else "]")
            raise _Invalid(f"Must be in {left}{low}, {high}{right}.")
        return f"{number.quantize(Decimal('0.01')):.2f}"

    return check


def _choice(*options: str) -> Callable[[Any], str]:
    def check(value: Any) -> str:
        if not isinstance(value, str) or value not in options:
            raise _Invalid(f"Must be one of: {', '.join(options)}.")
        return value

    return check


def _currency(value: Any) -> str:
    if not isinstance(value, str) or value not in SUPPORTED_CURRENCIES:
        raise _Invalid(f"Must be one of: {', '.join(SUPPORTED_CURRENCIES)}.")
    return value


def _bool(value: Any) -> bool:
    if not isinstance(value, bool):
        raise _Invalid("Must be true or false.")
    return value


def _text(low: int, high: int) -> Callable[[Any], str]:
    def check(value: Any) -> str:
        if not isinstance(value, str) or not low <= len(value.strip()) <= high or len(value) > high:
            raise _Invalid(f"Must be {low} to {high} characters.")
        return value.strip()

    return check


def _state(value: Any) -> str:
    if not isinstance(value, str) or value.upper() not in US_STATE_CODES:
        raise _Invalid("Must be a US state or DC code such as DE or NY.")
    return value.upper()


def _date(value: Any) -> str:
    if not isinstance(value, str) or not DATE_PATTERN.fullmatch(value):
        raise _Invalid("Dates use the form YYYY-MM-DD.")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise _Invalid("Not a real calendar date.") from None
    return value


def _rows(
    fields: dict[str, Callable[[Any], Any]], optional: frozenset[str] = frozenset()
) -> Callable[[Any], list[dict[str, Any]]]:
    """A list of 1 to 24 entries with contiguous `seq` and non-decreasing `due_date`."""

    def check(value: Any) -> list[dict[str, Any]]:
        if not isinstance(value, list) or not 1 <= len(value) <= 24:
            raise _Invalid("Must be a list of 1 to 24 entries.")
        rows: list[dict[str, Any]] = []
        for index, raw in enumerate(value, start=1):
            if not isinstance(raw, dict) or set(raw) - set(fields) or set(fields) - optional - set(raw):
                raise _Invalid(f"Entry {index} must have exactly the fields: {', '.join(fields)}.")
            row: dict[str, Any] = {}
            for name, validator in fields.items():
                try:
                    row[name] = validator(raw[name]) if name in raw else ""
                except _Invalid as exc:
                    raise _Invalid(f"Entry {index} {name}: {exc}") from None
            if row["seq"] != index:
                raise _Invalid(f"Entry {index} must have seq {index} (1, 2, 3 in order).")
            if rows and row["due_date"] < rows[-1]["due_date"]:
                raise _Invalid(f"Entry {index} is dated before the previous entry.")
            rows.append(row)
        return rows

    return check


_phase_fields: dict[str, Callable[[Any], Any]] = {
    "seq": _int_range(1, 24),
    "amount": _int_range(1, MAX_MONEY),
    "due_date": _date,
}
_milestone_fields: dict[str, Callable[[Any], Any]] = {
    "seq": _int_range(1, 24),
    "title": _text(1, 120),
    "description": _text(0, 500),
    "release_amount": _int_range(1, MAX_MONEY),
    "due_date": _date,
}


def _other_terms(value: Any) -> list[str]:
    if not isinstance(value, list) or not 1 <= len(value) <= 20:
        raise _Invalid("Must be a list of 1 to 20 entries.")
    return [_text(1, 500)(item) for item in value]


@dataclass(frozen=True)
class TermSpec:
    label: str
    validator: Callable[[Any], Any]
    numeric: bool = False  # may carry a private position (NEGO-F06)


_TERM_LIST: tuple[tuple[str, TermSpec], ...] = (
    ("instrument", TermSpec("Instrument", _choice(*INSTRUMENTS))),
    ("investment_amount", TermSpec("Investment amount", _int_range(1, MAX_MONEY), numeric=True)),
    ("currency", TermSpec("Currency", _currency)),
    ("pre_money_valuation", TermSpec("Pre-money valuation", _int_range(1, 2**62), numeric=True)),
    ("equity_pct", TermSpec("Equity offered", _pct(), numeric=True)),
    ("valuation_cap", TermSpec("Valuation cap", _int_range(1, 2**62), numeric=True)),
    ("discount_pct", TermSpec("Discount", _pct(high_open=True), numeric=True)),
    ("profit_share_pct", TermSpec("Profit share", _pct(), numeric=True)),
    ("funding_mode", TermSpec("Funding mode", _choice("lump_sum", "phased"))),
    ("funding_phases", TermSpec("Funding phases", _rows(_phase_fields))),
    ("milestones", TermSpec("Milestones", _rows(_milestone_fields, frozenset({"description"})))),
    ("distribution_frequency", TermSpec("Distribution frequency", _choice("monthly", "quarterly", "annually"))),
    ("distribution_ratio_pct", TermSpec("Distribution ratio", _pct(), numeric=True)),
    ("board_seat", TermSpec("Board seat", _bool)),
    ("information_rights", TermSpec("Information rights", _bool)),
    ("pro_rata_rights", TermSpec("Pro rata rights", _bool)),
    ("liquidation_preference", TermSpec("Liquidation preference", _pct(low_open=False, high=10))),
    ("vesting", TermSpec("Vesting", _text(1, 500))),
    ("cooling_off_days", TermSpec("Cooling-off period (days)", _int_range(0, 60), numeric=True)),
    ("governing_law", TermSpec("Governing law", _state)),
    ("other_terms", TermSpec("Other terms", _other_terms)),
)
TERM_SPECS: dict[str, TermSpec] = dict(_TERM_LIST)
TERM_KEYS: tuple[str, ...] = tuple(TERM_SPECS)  # canonical order
NUMERIC_KEYS = tuple(key for key, spec in TERM_SPECS.items() if spec.numeric)

_COMMON = (
    "instrument",
    "investment_amount",
    "currency",
    "funding_mode",
    "funding_phases",
    "milestones",
    "cooling_off_days",
    "governing_law",
)
DEFAULT_TEMPLATE_TERMS: dict[str, tuple[str, ...]] = {
    "common": tuple(_COMMON),
    "equity": (
        "pre_money_valuation",
        "equity_pct",
        "board_seat",
        "information_rights",
        "pro_rata_rights",
        "liquidation_preference",
        "vesting",
        # DIST-F01: optional; an equity contract pays distributions only when both are signed.
        "distribution_frequency",
        "distribution_ratio_pct",
    ),
    "safe": ("valuation_cap", "discount_pct", "pro_rata_rights"),
    "convertible_note": ("valuation_cap", "discount_pct", "information_rights"),
    "revenue_share": ("profit_share_pct", "distribution_frequency", "distribution_ratio_pct", "information_rights"),
}


def validate_value(key: str, value: Any) -> Any:
    """The normalised value for `key` (decimals as 2 dp strings, money as integers), or `422 term_invalid`."""
    spec = TERM_SPECS[key]
    try:
        return spec.validator(value)
    except _Invalid as exc:
        raise DomainError(
            "term_invalid", "The term value is not valid.", 422, {"fields": {"value": [str(exc)]}}
        ) from None


def ordered(keys: set[str] | frozenset[str] | tuple[str, ...]) -> list[str]:
    return [key for key in TERM_KEYS if key in keys]


# --- change hooks -----------------------------------------------------------------------------------------------------

ChangeHook = Callable[[Any, Any, str, "dict[str, Any] | None"], None]
_hooks: list[ChangeHook] = []


def register_change_hook(fn: ChangeHook) -> None:
    """Hook `fn(deal, term, kind, previous)`, run inside the transaction.

    Kinds: created, value_changed, removed, confirmed, agreed.
    """
    if fn not in _hooks:
        _hooks.append(fn)


def run_hooks(deal: Any, term: Any, kind: str, previous: dict[str, Any] | None) -> None:
    for hook in _hooks:
        hook(deal, term, kind, previous)
