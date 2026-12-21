"""Models for Eclipse EDC Management API v3 responses (plain dataclasses, no packages).

Each model validates its input on construction and raises :class:`ValidationError`
(a ``ValueError``) on bad input: wrong type, missing required field. Models accept the
JSON-LD alias (``"@id"``) or the field name (``id``), ignore unknown keys, and offer
``model_validate`` / ``model_dump`` / ``model_dump_json`` with the old names and output.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, fields
from typing import Any

# ── JSON-LD context helpers ────────────────────────────────────────────────────

EDC_NAMESPACE = "https://w3id.org/edc/v0.0.1/ns/"
EDC_CONTEXT = {"@vocab": EDC_NAMESPACE}
PROTOCOL = "dataspace-protocol-http:2025-1"

ODRL_CONTEXT = "http://www.w3.org/ns/odrl.jsonld"


def _edc(key: str) -> str:
    """Qualify a key with the EDC namespace for JSON-LD parsing."""
    return f"{EDC_NAMESPACE}{key}"


# ── validation helpers ─────────────────────────────────────────────────────────


class ValidationError(ValueError):
    """A model was built from input of the wrong shape."""


_MISSING: Any = object()


def _take(data: dict, name: str, alias: str | None = None) -> Any:
    """Pop a field by alias first, then by name; ``_MISSING`` when absent."""
    if alias is not None and alias in data:
        return data.pop(alias)
    return data.pop(name, _MISSING)


def _str(model: str, name: str, value: Any, *, required: bool = False) -> str | None:
    if value is _MISSING or (value is None and not required):
        if required:
            raise ValidationError(f"{model}.{name}: field required")
        return None
    if not isinstance(value, str):
        raise ValidationError(f"{model}.{name}: expected a string, got {type(value).__name__}")
    return value


def _str_list(model: str, name: str, value: Any) -> list[str]:
    if value is _MISSING:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValidationError(f"{model}.{name}: expected a list, got {type(value).__name__}")
    for item in value:
        if not isinstance(item, str):
            raise ValidationError(f"{model}.{name}: expected strings, got {type(item).__name__}")
    return list(value)


def _models(model: str, name: str, value: Any, cls: type) -> list:
    if value is _MISSING:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValidationError(f"{model}.{name}: expected a list, got {type(value).__name__}")
    out = []
    for item in value:
        if isinstance(item, cls):
            out.append(item)
        elif isinstance(item, dict):
            out.append(cls(**item))
        else:
            raise ValidationError(f"{model}.{name}: expected {cls.__name__} or dict")
    return out


def _state(model: str, value: Any) -> str:
    """Strip the EDC namespace prefix if present and upper-case the state."""
    if not isinstance(value, str):
        raise ValidationError(f"{model}.state: expected a string, got {type(value).__name__}")
    return value.replace(EDC_NAMESPACE, "").upper()


class _Model:
    """Shared ``model_*`` helpers. ``_ALIASES`` maps field name to JSON alias,
    ``_EXCLUDE`` lists fields left out of dumps."""

    _ALIASES: dict[str, str] = {}
    _EXCLUDE: frozenset[str] = frozenset()

    @classmethod
    def model_validate(cls, obj: dict) -> Any:
        if not isinstance(obj, dict):
            raise ValidationError(f"{cls.__name__}: expected a dict, got {type(obj).__name__}")
        if not all(isinstance(k, str) for k in obj):
            raise ValidationError(f"{cls.__name__}: keys must be strings")
        return cls(**obj)  # type: ignore[call-arg]

    def model_dump(self, *, by_alias: bool = False) -> dict:
        out: dict = {}
        for f in fields(self):  # type: ignore[arg-type]
            if f.name in self._EXCLUDE:
                continue
            value = getattr(self, f.name)
            if isinstance(value, list):
                value = [v.model_dump(by_alias=by_alias) if isinstance(v, _Model) else v
                         for v in value]
            key = self._ALIASES.get(f.name, f.name) if by_alias else f.name
            out[key] = value
        return out

    def model_dump_json(self, *, by_alias: bool = False) -> str:
        return json.dumps(self.model_dump(by_alias=by_alias), separators=(",", ":"))


# ── Catalog models ─────────────────────────────────────────────────────────────

@dataclass(init=False)
class PolicyOffer(_Model):
    """An ODRL offer extracted from a catalog dataset."""
    id: str
    assigner: str | None = None
    target: str | None = None
    raw: dict = field(default_factory=dict)

    _ALIASES = {"id": "@id"}
    _EXCLUDE = frozenset({"raw"})

    def __init__(self, **data: Any) -> None:
        n = "PolicyOffer"
        self.id = _str(n, "id", _take(data, "id", "@id"), required=True)  # type: ignore[assignment]
        self.assigner = _str(n, "assigner", _take(data, "assigner"))
        self.target = _str(n, "target", _take(data, "target"))
        raw = _take(data, "raw")
        if raw is _MISSING:
            raw = {}
        if not isinstance(raw, dict):
            raise ValidationError(f"{n}.raw: expected a dict, got {type(raw).__name__}")
        self.raw = raw


@dataclass(init=False)
class CatalogAsset(_Model):
    """A single asset/dataset from an EDC catalog."""
    id: str
    title: str | None = None
    description: str | None = None
    keywords: list[str] = field(default_factory=list)
    content_type: str | None = None
    offers: list[PolicyOffer] = field(default_factory=list)

    _ALIASES = {"id": "@id"}

    def __init__(self, **data: Any) -> None:
        n = "CatalogAsset"
        self.id = _str(n, "id", _take(data, "id", "@id"), required=True)  # type: ignore[assignment]
        self.title = _str(n, "title", _take(data, "title"))
        self.description = _str(n, "description", _take(data, "description"))
        self.keywords = _str_list(n, "keywords", _take(data, "keywords"))
        self.content_type = _str(n, "content_type", _take(data, "content_type"))
        self.offers = _models(n, "offers", _take(data, "offers"), PolicyOffer)

    @classmethod
    def from_dcat(cls, dataset: dict) -> CatalogAsset:
        """Parse a DCAT dataset entry from an EDC catalog response."""
        offers: list[PolicyOffer] = []
        raw_offers = dataset.get("hasPolicy", [])
        if isinstance(raw_offers, dict):
            raw_offers = [raw_offers]
        for offer in raw_offers:
            offers.append(PolicyOffer(
                **{"@id": offer.get("@id", "")},
                assigner=offer.get("assigner") or offer.get(f"{EDC_NAMESPACE}assigner"),
                target=(
                    offer.get("target")
                    or offer.get(f"{EDC_NAMESPACE}target")
                    or dataset.get("@id")
                ),
                raw=offer,
            ))

        # Extract DCT fields (may be plain, EDC-prefixed, or DCT-namespaced)
        # EDC uses edc:name for the asset name in DCAT responses
        title = (
            dataset.get("title")
            or dataset.get("name")
            or dataset.get("edc:name")
            or dataset.get(f"{EDC_NAMESPACE}name")
            or dataset.get("dct:title")
            or dataset.get("http://purl.org/dc/terms/title")
        )
        description = (
            dataset.get("description")
            or dataset.get("edc:description")
            or dataset.get(f"{EDC_NAMESPACE}description")
            or dataset.get("dct:description")
            or dataset.get("http://purl.org/dc/terms/description")
        )
        keywords_raw = (
            dataset.get("keyword")
            or dataset.get("dcat:keyword")
            or []
        )
        if isinstance(keywords_raw, str):
            keywords_raw = [keywords_raw]
        content_type = (
            dataset.get("mediaType")
            or dataset.get("dcat:mediaType")
        )

        return cls(
            **{"@id": dataset.get("@id", "")},
            title=title,
            description=description,
            keywords=keywords_raw,
            content_type=content_type,
            offers=offers,
        )


@dataclass(init=False)
class Catalog(_Model):
    """Parsed EDC catalog from a single provider."""
    provider_dsp: str
    provider_id: str
    assets: list[CatalogAsset] = field(default_factory=list)

    def __init__(self, **data: Any) -> None:
        n = "Catalog"
        self.provider_dsp = _str(  # type: ignore[assignment]
            n, "provider_dsp", _take(data, "provider_dsp"), required=True
        )
        self.provider_id = _str(  # type: ignore[assignment]
            n, "provider_id", _take(data, "provider_id"), required=True
        )
        self.assets = _models(n, "assets", _take(data, "assets"), CatalogAsset)

    @property
    def first_offer(self) -> tuple[CatalogAsset, PolicyOffer] | None:
        """Return (asset, offer) for first asset with any offer."""
        for asset in self.assets:
            if asset.offers:
                return asset, asset.offers[0]
        return None


def negotiation_policy(offer: PolicyOffer, provider_id: str, asset_id: str) -> dict:
    """Build the ODRL policy dict to negotiate an offer with.

    ``DataSpace.negotiate()``'s default policy (built from just ``offer_id``/
    ``asset_id`` when ``policy`` is omitted) omits the offer's own permission/
    prohibition/obligation. A provider compares the agreement's policy against the
    catalog offer's and terminates the negotiation when they differ ("Policy in the
    contract agreement is not equal to the one in the contract offer"), so any
    provider whose offer is not an empty allow-all needs its own raw policy passed
    through instead of the default.
    """
    return {
        "@context": ODRL_CONTEXT,
        "assigner": provider_id,
        "target": asset_id,
        **offer.raw,
    }


# ── Negotiation models ─────────────────────────────────────────────────────────

@dataclass(init=False)
class NegotiationState(_Model):
    """State of a contract negotiation."""
    id: str
    state: str
    contract_agreement_id: str | None = None

    _ALIASES = {"id": "@id"}

    def __init__(self, **data: Any) -> None:
        n = "NegotiationState"
        self.id = _str(n, "id", _take(data, "id", "@id"), required=True)  # type: ignore[assignment]
        self.state = _state(n, _take(data, "state"))
        self.contract_agreement_id = _str(
            n, "contract_agreement_id", _take(data, "contract_agreement_id")
        )

    @property
    def is_terminal(self) -> bool:
        return self.state in ("FINALIZED", "TERMINATED", "ERROR")

    @property
    def is_finalized(self) -> bool:
        return self.state == "FINALIZED"

    @property
    def is_failed(self) -> bool:
        return self.state in ("TERMINATED", "ERROR")


# ── Transfer models ────────────────────────────────────────────────────────────

@dataclass(init=False)
class TransferState(_Model):
    """State of a transfer process."""
    id: str
    state: str

    _ALIASES = {"id": "@id"}

    def __init__(self, **data: Any) -> None:
        n = "TransferState"
        self.id = _str(n, "id", _take(data, "id", "@id"), required=True)  # type: ignore[assignment]
        self.state = _state(n, _take(data, "state"))

    @property
    def is_started(self) -> bool:
        return self.state == "STARTED"

    @property
    def is_failed(self) -> bool:
        return self.state in ("TERMINATED", "ERROR")


# ── EDR token ─────────────────────────────────────────────────────────────────

@dataclass(init=False)
class EDRToken(_Model):
    """Endpoint Data Reference - token to retrieve data from provider."""
    endpoint: str
    authorization: str
    auth_type: str = "bearer"
    endpoint_type: str | None = None

    def __init__(self, **data: Any) -> None:
        n = "EDRToken"
        self.endpoint = _str(  # type: ignore[assignment]
            n, "endpoint", _take(data, "endpoint"), required=True
        )
        self.authorization = _str(  # type: ignore[assignment]
            n, "authorization", _take(data, "authorization"), required=True
        )
        auth_type = _take(data, "auth_type")
        self.auth_type = "bearer" if auth_type is _MISSING else _str(  # type: ignore[assignment]
            n, "auth_type", auth_type, required=True
        )
        self.endpoint_type = _str(n, "endpoint_type", _take(data, "endpoint_type"))

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": self.authorization}
