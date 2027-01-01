"""ADVS-F03: confidence and routing (ADVS-T42..T45)."""

import random

import pytest

from app.rag.scoring import confidence, route


@pytest.mark.parametrize(
    ("similarities", "expected"),
    [([0.9, 0.8, 0.7, 0.2], 0.870), ([0.6], 0.600), ([0.9, 0.5], 0.840), ([], 0.0)],
)
def test_advs_t42_confidence_worked_examples(similarities: list[float], expected: float) -> None:
    assert confidence(similarities) == expected


def test_advs_t43_confidence_properties() -> None:
    rng = random.Random(43)  # noqa: S311 - test data
    for _ in range(3000):
        values = [rng.choice([0.0, 1.0, rng.random()]) for _ in range(rng.randint(1, 20))]
        result = confidence(values)
        assert 0.0 <= result <= 1.0
        assert 0.7 * max(values) - 0.0005001 <= result <= max(values) + 0.0005001  # rounded to 3 decimals
        assert result == round(result, 3)
        assert result == confidence(rng.sample(values, len(values)))


@pytest.mark.parametrize("raw", [0.7495, 0.7496, 0.75])
def test_advs_t44_the_rounded_value_decides_the_route(raw: float) -> None:
    for similarities in ([raw], [raw, raw], [raw, raw, raw]):
        assert confidence(similarities) == 0.750
        assert route(confidence(similarities)) == "kb"


def test_advs_t44_every_half_rounds_up() -> None:
    for thousandth in range(1000):
        assert confidence([(thousandth * 10 + 5) / 10000]) == pytest.approx((thousandth + 1) / 1000)


def test_advs_t45_route_threshold() -> None:
    assert route(0.749) == "web"
    assert route(0.750) == "kb"
    assert route(0.62, 0.6) == "kb"
