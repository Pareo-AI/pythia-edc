"""Unit tests for the models — no EDC required."""

from pythia.models import (
    Catalog,
    CatalogAsset,
    EDRToken,
    NegotiationState,
    TransferState,
)

# ── CatalogAsset.from_dcat ─────────────────────────────────────────────────────

def test_catalog_asset_from_dcat_basic():
    dataset = {
        "@id": "asset-co2-2023",
        "title": "CO2 Emissions Report",
        "description": "Annual CO2 data for German automotive suppliers",
        "hasPolicy": [
            {"@id": "offer:abc:asset-co2-2023", "assigner": "provider", "target": "asset-co2-2023"}
        ],
    }
    asset = CatalogAsset.from_dcat(dataset)
    assert asset.id == "asset-co2-2023"
    assert asset.title == "CO2 Emissions Report"
    assert len(asset.offers) == 1
    assert asset.offers[0].id == "offer:abc:asset-co2-2023"


def test_catalog_asset_single_policy_not_list():
    """hasPolicy may be a dict instead of list."""
    dataset = {
        "@id": "asset-1",
        "hasPolicy": {"@id": "offer:1", "target": "asset-1"},
    }
    asset = CatalogAsset.from_dcat(dataset)
    assert len(asset.offers) == 1


def test_catalog_asset_no_policy():
    dataset = {"@id": "asset-no-offer"}
    asset = CatalogAsset.from_dcat(dataset)
    assert asset.offers == []


def test_catalog_first_offer():
    catalog = Catalog(
        provider_dsp="http://provider:9194/protocol",
        provider_id="provider",
        assets=[
            CatalogAsset.from_dcat({
                "@id": "asset-1",
                "title": "First",
                "hasPolicy": [{"@id": "offer-1", "target": "asset-1"}],
            })
        ],
    )
    result = catalog.first_offer
    assert result is not None
    asset, offer = result
    assert asset.id == "asset-1"
    assert offer.id == "offer-1"


# ── NegotiationState ───────────────────────────────────────────────────────────

def test_negotiation_state_finalized():
    s = NegotiationState(**{"@id": "neg-1"}, state="FINALIZED", contract_agreement_id="agr-1")
    assert s.is_finalized
    assert not s.is_failed
    assert s.is_terminal


def test_negotiation_state_terminated():
    s = NegotiationState(**{"@id": "neg-1"}, state="TERMINATED")
    assert s.is_failed
    assert s.is_terminal
    assert not s.is_finalized


def test_negotiation_state_strips_namespace():
    s = NegotiationState(
        **{"@id": "neg-1"},
        state="https://w3id.org/edc/v0.0.1/ns/FINALIZED",
    )
    assert s.state == "FINALIZED"


def test_negotiation_state_transient():
    for state in ["REQUESTED", "AGREED", "VERIFIED"]:
        s = NegotiationState(**{"@id": "neg-1"}, state=state)
        assert not s.is_terminal


# ── TransferState ──────────────────────────────────────────────────────────────

def test_transfer_state_started():
    s = TransferState(**{"@id": "t-1"}, state="STARTED")
    assert s.is_started
    assert not s.is_failed


def test_transfer_state_terminated():
    s = TransferState(**{"@id": "t-1"}, state="TERMINATED")
    assert s.is_failed
    assert not s.is_started


# ── EDRToken ───────────────────────────────────────────────────────────────────

def test_edr_token_headers():
    token = EDRToken(
        endpoint="http://localhost:19291/public",
        authorization="eyJhbGci.test.token",
    )
    assert token.headers == {"Authorization": "eyJhbGci.test.token"}


# ── validation, aliases and dumps (plain dataclasses replaced pydantic) ────────

import json  # noqa: E402

import pytest  # noqa: E402

from pythia.models import PolicyOffer, ValidationError  # noqa: E402


def test_models_accept_alias_or_field_name():
    assert PolicyOffer(**{"@id": "o1"}).id == "o1"
    assert PolicyOffer(id="o1").id == "o1"
    assert CatalogAsset(id="a").offers == []


def test_alias_wins_over_field_name_and_unknown_keys_are_ignored():
    offer = PolicyOffer(**{"@id": "alias"}, id="name", surprise=1)
    assert offer.id == "alias"


@pytest.mark.parametrize(
    "build",
    [
        lambda: PolicyOffer(),  # id required
        lambda: PolicyOffer(**{"@id": 5}),
        lambda: PolicyOffer(**{"@id": None}),
        lambda: PolicyOffer(**{"@id": "o"}, assigner={"@id": "x"}),
        lambda: PolicyOffer(**{"@id": "o"}, raw=[]),
        lambda: CatalogAsset(**{"@id": "a"}, keywords=["ok", 1]),
        lambda: CatalogAsset(**{"@id": "a"}, keywords="not-a-list"),
        lambda: CatalogAsset(**{"@id": "a"}, title=3),
        lambda: CatalogAsset(**{"@id": "a"}, offers=["not-an-offer"]),
        lambda: Catalog(provider_dsp="d"),
        lambda: NegotiationState(**{"@id": "n"}),  # state required
        lambda: NegotiationState(**{"@id": "n"}, state=7),
        lambda: TransferState(**{"@id": "t"}, state=None),
        lambda: EDRToken(endpoint="e"),
        lambda: EDRToken(endpoint="e", authorization=1),
    ],
)
def test_bad_input_is_rejected_with_a_value_error(build):
    with pytest.raises(ValidationError):
        build()
    assert issubclass(ValidationError, ValueError)


def test_from_dcat_rejects_a_catalog_whose_fields_have_the_wrong_shape():
    with pytest.raises(ValidationError):
        CatalogAsset.from_dcat({"@id": "a", "title": {"@value": "x"}})
    with pytest.raises(ValidationError):
        CatalogAsset.from_dcat({"@id": "a", "keyword": [1]})


def test_state_is_normalised_in_every_spelling():
    for raw in ("finalized", "FINALIZED", "https://w3id.org/edc/v0.0.1/ns/finalized"):
        assert NegotiationState(**{"@id": "n"}, state=raw).state == "FINALIZED"


def test_nested_dicts_become_models():
    catalog = Catalog(
        provider_dsp="d",
        provider_id="p",
        assets=[{"@id": "a", "offers": [{"@id": "o", "target": "a"}]}],
    )
    assert catalog.assets[0].offers[0].target == "a"
    assert isinstance(catalog.assets[0].offers[0], PolicyOffer)


def test_model_dump_by_alias_and_json_leave_out_raw():
    asset = CatalogAsset.from_dcat(
        {"@id": "a", "title": "T", "hasPolicy": [{"@id": "o", "assigner": "p", "target": "a"}]}
    )
    dump = asset.model_dump(by_alias=True)
    assert dump["@id"] == "a" and "id" not in dump
    assert dump["offers"] == [{"@id": "o", "assigner": "p", "target": "a"}]  # no "raw"
    assert asset.model_dump()["id"] == "a"
    assert json.loads(asset.model_dump_json(by_alias=True)) == dump
    assert asset.offers[0].raw["@id"] == "o"  # still on the object


def test_model_validate_round_trips():
    original = NegotiationState(**{"@id": "n1"}, state="agreed", contract_agreement_id="c")
    again = NegotiationState.model_validate(original.model_dump(by_alias=True))
    assert again == original
    with pytest.raises(ValidationError):
        NegotiationState.model_validate("nope")  # type: ignore[arg-type]


def test_edr_defaults():
    token = EDRToken(endpoint="e", authorization="a")
    assert token.auth_type == "bearer" and token.endpoint_type is None
