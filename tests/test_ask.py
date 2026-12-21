"""
Unit tests for AskController and rank_assets.

Tests cover:
- Semantic ranking returns correct top hit
- Paraphrase still scores top hit
- min_score filter removes low-confidence results
- Fan-out across multiple catalogs
- AskController returns None when no providers configured
"""

import json
import os
from unittest.mock import AsyncMock, MagicMock

import pytest
from support import FakeServer, Script, json_script

import pythia.ask as ask_mod
from pythia.ask import DEFAULT_MIN_SCORE, AskController, RankedAsset, rank_assets
from pythia.errors import EmbeddingError
from pythia.models import Catalog, CatalogAsset
from pythia.synthesize import Answer

# ── helpers ───────────────────────────────────────────────────────────────────

def _asset(asset_id: str, title: str, description: str = "") -> CatalogAsset:
    raw = {
        "@id": asset_id,
        "title": title,
        "description": description,
        "hasPolicy": [{"@id": f"offer:{asset_id}", "target": asset_id}],
    }
    return CatalogAsset.from_dcat(raw)


def _catalog(*assets: CatalogAsset, provider_id: str = "provider") -> Catalog:
    return Catalog(
        provider_dsp="http://provider:19194/protocol",
        provider_id=provider_id,
        assets=list(assets),
    )


CATALOG = _catalog(
    _asset("co2-2023", "CO2 Emissions 2023",
           "Annual CO2 emissions data for German automotive suppliers"),
    _asset("svhc-report", "SVHC Substance Report",
           "REACH compliance substance data for EU chemicals"),
    _asset("energy-q1", "Energy Consumption Q1",
           "Quarterly energy usage across manufacturing sites"),
    _asset("gdp-macro", "GDP Macroeconomic Data",
           "EU macroeconomic indicators 2023"),
)


# ── rank_assets ────────────────────────────────────────────────────────────────

# The nine tests below need a real embedding model: their thresholds (and the paraphrase
# case) are calibrated to granite-embedding-97m-multilingual-r2. They run when
# PYTHIA_EMBED_BASE_URL points at an OpenAI-compatible server with that model loaded
# (LM Studio) and are skipped otherwise. The fake-endpoint tests further down cover the
# ranking code itself on every run.
live_embeddings = pytest.mark.skipif(
    not os.environ.get("PYTHIA_EMBED_BASE_URL"),
    reason="set PYTHIA_EMBED_BASE_URL to a server with the embedding model loaded",
)


@live_embeddings
def test_top_hit_co2():
    """Direct query hits CO2 asset first."""
    ranked = rank_assets("CO2 emissions German automotive", [CATALOG])
    assert ranked[0].asset.id == "co2-2023"
    assert ranked[0].score > 0.5


@live_embeddings
def test_top_hit_svhc():
    """SVHC chemical query hits substance report first."""
    ranked = rank_assets("quarterly SVHC chemical substance reports", [CATALOG])
    assert ranked[0].asset.id == "svhc-report"
    assert ranked[0].score > 0.5


@live_embeddings
def test_paraphrase_co2():
    """Paraphrase 'greenhouse gas output for car makers' still hits CO2."""
    ranked = rank_assets("greenhouse gas output for car makers in Germany", [CATALOG])
    assert ranked[0].asset.id == "co2-2023"


@live_embeddings
def test_rank_order_descending():
    """Scores are in descending order."""
    ranked = rank_assets("energy manufacturing", [CATALOG])
    scores = [r.score for r in ranked]
    assert scores == sorted(scores, reverse=True)


@live_embeddings
def test_rank_field():
    """rank field is 0-based index."""
    ranked = rank_assets("CO2 emissions", [CATALOG])
    for i, r in enumerate(ranked):
        assert r.rank == i


@live_embeddings
def test_multi_catalog_fan_out():
    """Results span both catalogs; top hit from correct provider."""
    cat2 = _catalog(
        _asset("weather-2023", "Weather Data 2023", "Meteorological readings Germany"),
        provider_id="provider2",
    )
    ranked = rank_assets("CO2 emissions German automotive", [CATALOG, cat2])
    # co2-2023 still wins
    assert ranked[0].asset.id == "co2-2023"
    assert ranked[0].catalog.provider_id == "provider"


def test_empty_catalog():
    """Empty catalog returns empty list."""
    empty = _catalog()
    ranked = rank_assets("anything", [empty])
    assert ranked == []


def test_no_catalogs():
    """No catalogs returns empty list."""
    ranked = rank_assets("anything", [])
    assert ranked == []


@live_embeddings
def test_min_score_threshold_still_separates():
    """DEFAULT_MIN_SCORE must keep on-topic and off-topic queries on opposite sides.

    The 0.82 threshold is calibrated against one embedding model's score
    distribution, not derived from anything: ask.py records off-topic queries at
    0.66-0.79 and on-topic ones at >=0.90. The other rank_assets tests only assert
    ordering and score > 0.5, so a model or sentence-transformers upgrade that
    compressed or shifted the scale would leave them all green while silently
    turning every query into a match (or a miss). This pins the gap itself.
    """
    on_topic = [
        "CO2 emissions German automotive",
        "quarterly SVHC chemical substance reports",
        "greenhouse gas output for car makers in Germany",
        "energy consumption manufacturing sites",
        "EU macroeconomic indicators",
    ]
    off_topic = ["pizza", "weather", "sourdough", "best holiday beaches"]

    worst_on = min(rank_assets(q, [CATALOG])[0].score for q in on_topic)
    best_off = max(rank_assets(q, [CATALOG])[0].score for q in off_topic)

    assert worst_on >= DEFAULT_MIN_SCORE, (
        f"on-topic query scored {worst_on:.4f}, below the {DEFAULT_MIN_SCORE} cutoff: "
        "real matches would be reported as no-match"
    )
    assert best_off < DEFAULT_MIN_SCORE, (
        f"off-topic query scored {best_off:.4f}, at or above the {DEFAULT_MIN_SCORE} cutoff: "
        "unrelated queries would be answered with the nearest dataset"
    )


# ── rank_assets against a fake embeddings endpoint ─────────────────────────────

_CONCEPTS = {
    "emissions": ("co2", "emissions", "greenhouse", "carbon"),
    "automotive": ("automotive", "car", "cars", "makers", "suppliers"),
    "chemicals": ("svhc", "chemical", "chemicals", "substance", "reach"),
    "energy": ("energy", "consumption", "usage", "manufacturing"),
    "macro": ("gdp", "macroeconomic", "indicators"),
}


def _fake_vector(text: str) -> list[float]:
    words = {w.strip(".,").lower() for w in text.split()}
    return [float(len(words & set(group))) for group in _CONCEPTS.values()] + [0.01]


def _embeddings_route(request):
    payload = json.loads(request.body)
    data = [
        {"object": "embedding", "index": i, "embedding": _fake_vector(t)}
        for i, t in enumerate(payload["input"])
    ]
    data.reverse()  # a server may return items in any order: callers must sort by index
    return json_script({"object": "list", "data": data})


@pytest.fixture
def embed_server(monkeypatch):
    with FakeServer(route=_embeddings_route) as srv:
        monkeypatch.setenv("PYTHIA_EMBED_BASE_URL", srv.url + "/v1")
        monkeypatch.delenv("PYTHIA_EMBED_MODEL", raising=False)
        yield srv


def test_fake_endpoint_top_hit_and_order(embed_server):
    ranked = rank_assets("CO2 emissions German automotive", [CATALOG])
    assert ranked[0].asset.id == "co2-2023"
    assert [r.rank for r in ranked] == list(range(len(ranked)))
    scores = [r.score for r in ranked]
    assert scores == sorted(scores, reverse=True)
    assert ranked[0].score == pytest.approx(0.9999, abs=2e-4) or 0.5 < ranked[0].score <= 1.0


def test_fake_endpoint_request_shape(embed_server):
    rank_assets("quarterly SVHC chemical substance reports", [CATALOG])
    (request,) = embed_server.requests
    assert (request.method, request.path) == ("POST", "/v1/embeddings")
    body = json.loads(request.body)
    assert body["model"] == "ibm-granite/granite-embedding-97m-multilingual-r2"
    # the query first, then one text per asset: "<title>. <description>"
    assert body["input"][0] == "quarterly SVHC chemical substance reports"
    assert body["input"][1] == (
        "CO2 Emissions 2023. Annual CO2 emissions data for German automotive suppliers"
    )
    assert len(body["input"]) == 1 + 4


def test_fake_endpoint_svhc_and_multi_catalog(embed_server):
    cat2 = _catalog(
        _asset("weather-2023", "Weather Data 2023", "Meteorological readings Germany"),
        provider_id="provider2",
    )
    ranked = rank_assets("quarterly SVHC chemical substance reports", [CATALOG, cat2])
    assert ranked[0].asset.id == "svhc-report"
    assert {r.catalog.provider_id for r in ranked} == {"provider", "provider2"}


def test_fake_endpoint_skips_assets_without_offers(embed_server):
    no_offer = CatalogAsset.from_dcat({"@id": "x", "title": "CO2 Emissions"})
    ranked = rank_assets("CO2 emissions", [_catalog(no_offer)])
    assert ranked == []
    assert embed_server.requests == []  # nothing to rank, so no request


def test_model_name_from_environment(embed_server, monkeypatch):
    monkeypatch.setenv("PYTHIA_EMBED_MODEL", "my-embedder")
    rank_assets("CO2 emissions", [CATALOG])
    assert json.loads(embed_server.requests[0].body)["model"] == "my-embedder"


def test_no_endpoint_is_a_clear_error(monkeypatch):
    monkeypatch.delenv("PYTHIA_EMBED_BASE_URL", raising=False)
    monkeypatch.delenv("PYTHIA_LLM_BASE_URL", raising=False)
    with pytest.raises(EmbeddingError, match="PYTHIA_EMBED_BASE_URL"):
        rank_assets("CO2 emissions", [CATALOG])


def test_endpoint_error_status_is_embedding_error(monkeypatch):
    with FakeServer(Script(500, {"Content-Length": "4"}, [b"boom"])) as srv:
        monkeypatch.setenv("PYTHIA_EMBED_BASE_URL", srv.url + "/v1")
        with pytest.raises(EmbeddingError, match="HTTP 500"):
            rank_assets("CO2 emissions", [CATALOG])


def test_endpoint_wrong_vector_count_is_embedding_error(monkeypatch):
    with FakeServer(json_script({"data": [{"index": 0, "embedding": [1.0]}]})) as srv:
        monkeypatch.setenv("PYTHIA_EMBED_BASE_URL", srv.url + "/v1")
        with pytest.raises(EmbeddingError, match="1 vectors for 5 texts"):
            rank_assets("CO2 emissions", [CATALOG])


def test_cosine_values():
    from pythia.ask import _cosine

    assert _cosine([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert _cosine([1.0, 0.0], [0.0, 1.0]) == pytest.approx(0.0)
    assert _cosine([1.0, 1.0], [-1.0, -1.0]) == pytest.approx(-1.0)
    assert _cosine([0.0, 0.0], [1.0, 1.0]) == 0.0  # zero vector: no similarity, no crash


# ── AskController ──────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_ask_no_providers():
    """ask() returns None when no providers configured."""
    ds = MagicMock()
    ds.providers = []
    ctrl = AskController(ds)
    result = await ctrl.ask("CO2 data", providers=[], top_k=1, raw=True)
    assert result is None


@pytest.mark.asyncio
async def test_ask_returns_data_on_success():
    """ask() returns bytes when negotiation and fetch succeed."""
    ds = MagicMock()
    ds.providers = [{"dsp": "http://provider:19194/protocol", "id": "provider"}]

    # catalog returns CATALOG
    mock_catalog_ctrl = MagicMock()
    mock_catalog_ctrl.query = AsyncMock(return_value=CATALOG)
    ds.catalog = mock_catalog_ctrl

    ds.negotiate = AsyncMock(return_value="agr-001")
    ds.fetch = AsyncMock(return_value=b'{"value": 42}')

    ctrl = AskController(ds)
    result = await ctrl.ask(
        "CO2 emissions German automotive",
        providers=[{"dsp": "http://provider:19194/protocol", "id": "provider"}],
        top_k=1,
        min_score=0.0,  # exercise negotiate/fetch, not the relevance gate
        raw=True,
    )
    assert result == b'{"value": 42}'
    ds.negotiate.assert_called_once()
    ds.fetch.assert_called_once()


@pytest.mark.asyncio
async def test_ask_falls_back_to_second_candidate():
    """ask() tries next candidate when first negotiation fails."""
    from pythia.errors import NegotiationError

    ds = MagicMock()
    ds.providers = [{"dsp": "http://provider:19194/protocol", "id": "provider"}]

    mock_catalog_ctrl = MagicMock()
    mock_catalog_ctrl.query = AsyncMock(return_value=CATALOG)
    ds.catalog = mock_catalog_ctrl

    # First attempt fails, second succeeds
    ds.negotiate = AsyncMock(side_effect=[
        NegotiationError("TERMINATED", "neg-1"),
        "agr-002",
    ])
    ds.fetch = AsyncMock(return_value=b"fallback data")

    ctrl = AskController(ds)
    result = await ctrl.ask(
        "CO2 emissions German automotive",
        providers=[{"dsp": "http://provider:19194/protocol", "id": "provider"}],
        top_k=2,
        min_score=0.0,  # exercise fallback, not the relevance gate
        raw=True,
    )
    assert result == b"fallback data"
    assert ds.negotiate.call_count == 2


# ── relevance threshold (min_score) ─────────────────────────────────────────────

def _ranked_with_score(score: float) -> list[RankedAsset]:
    asset = _asset("x-asset", "X Asset", "some description")
    cat = _catalog(asset)
    return [RankedAsset(score=score, asset=asset, catalog=cat, rank=0)]


def test_default_min_score_is_calibrated():
    """Default threshold separates granite's compressed on/off-topic score bands."""
    assert DEFAULT_MIN_SCORE == 0.82


@pytest.mark.asyncio
async def test_ask_below_threshold_returns_none(monkeypatch):
    """An off-topic query (top score < min_score) returns None without negotiating."""
    ds = MagicMock()
    ds.catalog = MagicMock()
    ds.catalog.query = AsyncMock(return_value=CATALOG)
    ds.negotiate = AsyncMock()
    ds.fetch = AsyncMock()
    monkeypatch.setattr(ask_mod, "rank_assets", lambda q, cats: _ranked_with_score(0.5))

    ctrl = AskController(ds)
    result = await ctrl.ask(
        "best pizza in Naples", providers=[{"dsp": "d", "id": "p"}], top_k=1, raw=True
    )

    assert result is None
    ds.negotiate.assert_not_called()
    ds.fetch.assert_not_called()


@pytest.mark.asyncio
async def test_ask_render_below_threshold_returns_noted_answer(monkeypatch):
    """Render path (default) returns an Answer with an explanatory note, no fetch,
    when nothing clears the threshold."""
    ds = MagicMock()
    ds.catalog = MagicMock()
    ds.catalog.query = AsyncMock(return_value=CATALOG)
    ds.negotiate = AsyncMock()
    ds.fetch = AsyncMock()
    monkeypatch.setattr(ask_mod, "rank_assets", lambda q, cats: _ranked_with_score(0.5))

    ctrl = AskController(ds)
    result = await ctrl.ask(
        "best pizza in Naples", providers=[{"dsp": "d", "id": "p"}], top_k=1
    )

    assert isinstance(result, Answer)
    assert result.table == []
    assert result.note and "threshold" in result.note
    ds.negotiate.assert_not_called()


@pytest.mark.asyncio
async def test_ask_explicit_min_score_allows_low_match(monkeypatch):
    """An explicit low min_score overrides the default and lets a weak match through."""
    ds = MagicMock()
    ds.catalog = MagicMock()
    ds.catalog.query = AsyncMock(return_value=CATALOG)
    ds.negotiate = AsyncMock(return_value="agr-001")
    ds.fetch = AsyncMock(return_value=b"weak match data")
    monkeypatch.setattr(ask_mod, "rank_assets", lambda q, cats: _ranked_with_score(0.5))

    ctrl = AskController(ds)
    result = await ctrl.ask(
        "loosely related", providers=[{"dsp": "d", "id": "p"}], top_k=1, min_score=0.0, raw=True
    )

    assert result == b"weak match data"
    ds.negotiate.assert_called_once()
