# mypy: ignore-errors
"""ADVS-F01, Core side (ADVS-T15)."""

import pytest

from crowdraise.advisory.tests.helpers import API, client_for
from crowdraise.platform import providers


@pytest.mark.django_db
def test_advs_t15_embeddings_provider(fake_ai):
    assert client_for().get(f"{API}/config").json()["provider_modes"]["embeddings"] == "fake"
    fake_ai.script("/v1/embeddings/embed", {"vectors": [[0.5, 0.5]], "dim": 2, "provider": "fake"})
    assert providers.get("embeddings").embed(["a"]) == [[0.5, 0.5]]
    assert [(c["path"], c["json"]) for _, c in fake_ai.calls] == [("/v1/embeddings/embed", {"texts": ["a"]})]
