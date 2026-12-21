"""The two SHACL checks Pythia runs, written directly (no RDF or SHACL engine).

Pythia validates exactly two shapes, both fixed and shipped in ``pythia/shapes/``:

* ``odrl:OfferShape``: the offer is a named IRI node (``sh:nodeKind sh:IRI``) and has at
  least one ``odrl:target``.
* ``cred:VerifiableCredentialShape``: the credential has at least one ``cred:issuer`` and
  at least one ``cred:credentialSubject``.

The data side is a JSON-LD document that the caller has already reduced to a local
context (remote ``@context`` strings are dropped before this point, so nothing here ever
fetches anything). Only the JSON-LD features those checks need are implemented: inline
term definitions, compact IRIs and absolute IRIs for property keys. A property counts
when its value is not ``null``, not an empty list and not a ``{"@value": null}``.

A custom shape file is **not** supported: running arbitrary SHACL needs a full RDF and
SHACL engine, which Pythia does not carry.
"""

from __future__ import annotations

from .errors import TrustFailure

SHACL_NS = "http://www.w3.org/ns/shacl#"
ODRL_TARGET = "http://www.w3.org/ns/odrl/2/target"
CRED_ISSUER = "https://www.w3.org/2018/credentials#issuer"
CRED_SUBJECT = "https://www.w3.org/2018/credentials#credentialSubject"

_MIN_COUNT = "MinCountConstraintComponent"
_NODE_KIND = "NodeKindConstraintComponent"


def _term_iri(definition: object) -> str | None:
    if isinstance(definition, str):
        return definition
    if isinstance(definition, dict) and isinstance(definition.get("@id"), str):
        return definition["@id"]
    return None


def _expand_compact(value: str, own: dict[str, str | None], prior: dict[str, str | None],
                    depth: int = 0) -> str:
    """Expand ``prefix:suffix`` once. A prefix counts when this context defines it or an
    earlier one did (JSON-LD expands a definition where it is written, so a later context
    cannot supply the prefix of an earlier definition)."""
    prefix, sep, rest = value.partition(":")
    if not sep or rest.startswith("//") or depth > 8:
        return value
    if own.get(prefix):
        return _expand_compact(own[prefix], own, prior, depth + 1) + rest  # type: ignore[arg-type]
    if prior.get(prefix):
        return f"{prior[prefix]}{rest}"
    return value


def _terms(contexts: object) -> dict[str, str | None]:
    """Merge context dicts in order; later definitions win, ``null`` removes a term.
    Each definition is expanded against the context it is written in and the ones before."""
    merged: dict[str, str | None] = {}
    for ctx in contexts if isinstance(contexts, list) else [contexts]:
        if not isinstance(ctx, dict):
            continue
        own = {
            key: _term_iri(definition)
            for key, definition in ctx.items()
            if not key.startswith("@") and definition is not None
        }
        for key, definition in ctx.items():
            if key.startswith("@"):
                continue
            iri = own.get(key)
            merged[key] = None if definition is None or iri is None else _expand_compact(
                iri, own, merged
            )
    return merged


def _expand(key: str, terms: dict[str, str | None]) -> str | None:
    if key.startswith("@"):
        return None
    if key in terms:
        return terms[key]
    return _expand_compact(key, {}, terms)


def _has_value(value: object) -> bool:
    if value is None:
        return False
    if isinstance(value, list):
        return any(_has_value(v) for v in value)
    if isinstance(value, dict) and "@value" in value:
        return value["@value"] is not None
    return True


def _count(doc: dict, iri: str) -> int:
    terms = _terms(doc.get("@context"))
    total = 0
    for key, value in doc.items():
        if _expand(key, terms) != iri:
            continue
        total += sum(1 for v in value if _has_value(v)) if isinstance(value, list) else int(
            _has_value(value)
        )
    return total


def _bnode_label(node: str) -> str:
    """How a blank node reads in a report: without its ``_:`` prefix."""
    return node[2:] if node.startswith("_:") else node


def _focus(doc: dict) -> str:
    node = doc.get("@id")
    return _bnode_label(node) if isinstance(node, str) else "b0"


def _min_count(doc: dict, iri: str, path: str, message: str) -> TrustFailure | None:
    if _count(doc, iri) >= 1:
        return None
    return TrustFailure(
        message=message,
        focus_node=_localname(_focus(doc)),
        result_path=path,
        value=None,
        constraint=_MIN_COUNT,
        severity="Violation",
    )


def check_offer(doc: dict) -> list[TrustFailure]:
    """Failures of ``odrl:OfferShape`` for an offer document (empty list: it conforms)."""
    failures: list[TrustFailure] = []
    node = doc.get("@id")
    if not isinstance(node, str) or node.startswith("_:"):
        failures.append(
            TrustFailure(
                message="Value is not of Node Kind sh:IRI",
                focus_node=_localname(_focus(doc)),
                result_path=None,
                value=None if node is None else _bnode_label(str(node)),
                constraint=_NODE_KIND,
                severity="Violation",
            )
        )
    missing = _min_count(
        doc, ODRL_TARGET, "target", "ODRL offer must have at least one odrl:target"
    )
    if missing is not None:
        failures.append(missing)
    return failures


def check_credential(doc: dict) -> list[TrustFailure]:
    """Failures of ``cred:VerifiableCredentialShape`` (empty list: it conforms)."""
    checks = (
        (CRED_ISSUER, "issuer", "Verifiable Credential must have a non-empty issuer"),
        (CRED_SUBJECT, "credentialSubject", "Verifiable Credential must have a credentialSubject"),
    )
    found = (_min_count(doc, iri, path, message) for iri, path, message in checks)
    return [f for f in found if f is not None]


def report_text(failures: list[TrustFailure]) -> str:
    """A validation report in the layout the SHACL engine used (same facts, same order)."""
    lines = ["Validation Report", "Conforms: False", f"Results ({len(failures)}):"]
    for f in failures:
        lines.append(
            f"Constraint Violation in {f.constraint} ({SHACL_NS}{f.constraint}):"
        )
        lines.append("\tSeverity: sh:Violation")
        lines.append(f"\tFocus Node: {f.focus_node}")
        if f.value is not None:
            lines.append(f"\tValue Node: {f.value}")
        if f.result_path is not None:
            lines.append(f"\tResult Path: {f.result_path}")
        lines.append(f"\tMessage: {f.message}")
    return "\n".join(lines)


def _localname(iri: str) -> str:
    for sep in ("#", "/"):
        if sep in iri:
            return iri.rsplit(sep, 1)[-1]
    return iri
