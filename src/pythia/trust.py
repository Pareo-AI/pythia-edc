"""Gaia-X trust slice: SHACL validation of ODRL policy offers.

The shape (``shapes/odrl_offer.ttl``) is fixed, so it is checked directly by
:mod:`pythia._shacl`; no RDF or SHACL engine is involved.
"""

from __future__ import annotations

from ._shacl import check_offer, report_text
from .errors import TrustError

_ODRL_CONTEXT = {
    "odrl": "http://www.w3.org/ns/odrl/2/",
    "target": "odrl:target",
    "assigner": "odrl:assigner",
    "assignee": "odrl:assignee",
    "permission": "odrl:permission",
    "prohibition": "odrl:prohibition",
    "obligation": "odrl:obligation",
}


def validate_offer(offer: dict, shape_path: str | None = None, target: str | None = None) -> None:
    """Raise ``TrustError`` unless the offer is a named node with at least one ``odrl:target``.

    ``shape_path`` is no longer supported: validating against an arbitrary shape file
    needs a full SHACL engine. Passing one raises ``ValueError``.
    """
    if shape_path is not None:
        raise ValueError(
            "custom SHACL shapes are not supported: pythia checks its one built-in "
            "offer shape without a SHACL engine"
        )

    doc = dict(offer)

    # Validate against a self-contained local context only. The offer comes from
    # the provider's catalog (attacker-controlled), so we MUST NOT let a JSON-LD
    # processor dereference remote string @contexts: doing so is an SSRF/DoS vector
    # and lets a hostile context remap ODRL terms to slip a non-conformant offer
    # past the shape. Drop remote string contexts and supply _ODRL_CONTEXT ourselves;
    # inline dict contexts carry no network dependency, so keep them. Mirrors
    # credential.py:_shacl_validate.
    existing_ctx = doc.get("@context")
    inline_ctxs = [c for c in _as_list(existing_ctx) if isinstance(c, dict)]
    doc["@context"] = [*inline_ctxs, _ODRL_CONTEXT]

    doc["@type"] = "odrl:Offer"

    if "@id" not in doc:
        raise TrustError("ODRL offer is missing @id (must be a named IRI, not a blank node)")

    if target is not None and "target" not in doc:
        doc["target"] = target

    failures = check_offer(doc)
    if failures:
        raise TrustError(
            f"Offer failed SHACL validation: {report_text(failures).strip()}",
            failures=failures,
        )


def _as_list(value: object) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]
