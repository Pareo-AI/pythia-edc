"""The two built-in shapes, checked without an RDF or SHACL engine (pythia._shacl)."""

from __future__ import annotations

import pytest

from pythia import _shacl
from pythia.credential import _shacl_validate
from pythia.errors import CredentialError, TrustError
from pythia.trust import validate_offer


def _failures(offer, **kw):
    with pytest.raises(TrustError) as exc:
        validate_offer(offer, **kw)
    return exc.value.failures


def test_missing_target_is_a_min_count_violation_with_the_old_report_fields():
    (failure,) = _failures({"@id": "offer:abc:1", "assigner": "p"})
    assert failure.constraint == "MinCountConstraintComponent"
    assert failure.result_path == "target"
    assert failure.focus_node == "offer:abc:1"
    assert failure.severity == "Violation"
    assert failure.message == "ODRL offer must have at least one odrl:target"
    assert failure.value is None


def test_report_text_lists_the_failure():
    with pytest.raises(TrustError, match=r"Conforms: False[\s\S]*Result Path: target") as exc:
        validate_offer({"@id": "offer:1"})
    assert "MinCountConstraintComponent" in str(exc.value)


@pytest.mark.parametrize("empty", [None, [], [None], {"@value": None}, [None, {"@value": None}]])
def test_empty_target_values_do_not_count(empty):
    assert _failures({"@id": "o", "target": empty})


@pytest.mark.parametrize("value", ["a", "", {"@id": "x"}, {"@value": "v"}, ["a"], 5, {}])
def test_any_real_target_value_counts(value):
    validate_offer({"@id": "o", "target": value})


@pytest.mark.parametrize("key", ["odrl:target", "http://www.w3.org/ns/odrl/2/target"])
def test_target_by_compact_or_absolute_iri(key):
    validate_offer({"@id": "o", key: "a"})


def test_inline_term_for_the_odrl_target_property_counts():
    validate_offer(
        {"@id": "o", "@context": {"tgt": {"@id": "http://www.w3.org/ns/odrl/2/target"}},
         "tgt": "a"}
    )


def test_a_term_written_before_the_odrl_prefix_exists_does_not_alias_target():
    # JSON-LD expands "odrl:target" where the term is defined; our own odrl prefix comes
    # later in the context list, so this is the IRI "odrl:target", not the ODRL property.
    offer = {"@id": "o", "@context": {"tgt": "odrl:target"}, "tgt": "a"}
    assert _failures(offer)[0].constraint == "MinCountConstraintComponent"


def test_an_inline_context_cannot_remap_target_away():
    offer = {"@id": "o", "@context": {"target": "http://evil.example/other"}, "target": "a"}
    validate_offer(offer)  # our context is applied last, so "target" is still odrl:target
    offer = {"@id": "o", "@context": {"target": None}, "target": "a"}
    validate_offer(offer)


def test_blank_node_id_violates_node_kind():
    failures = _failures({"@id": "_:b1", "target": "a"})
    assert [f.constraint for f in failures] == ["NodeKindConstraintComponent"]
    assert failures[0].value == "b1" and failures[0].message == "Value is not of Node Kind sh:IRI"


def test_non_string_id_violates_node_kind():
    assert _failures({"@id": 5, "target": "a"})[0].constraint == "NodeKindConstraintComponent"


def test_target_param_is_injected_only_when_absent():
    validate_offer({"@id": "o"}, target="asset-1")  # injected
    with pytest.raises(TrustError):  # an explicit but empty target is not replaced
        validate_offer({"@id": "o", "target": None}, target="asset-1")


def test_custom_shape_files_are_refused_clearly():
    with pytest.raises(ValueError, match="custom SHACL shapes are not supported"):
        validate_offer({"@id": "o", "target": "a"}, shape_path="my.ttl")


# ── credentials ───────────────────────────────────────────────────────────────


def _vc_failures(vc):
    with pytest.raises(CredentialError) as exc:
        _shacl_validate(vc)
    return exc.value.failures


def test_credential_needs_issuer_and_subject():
    failures = _vc_failures({"@id": "urn:uuid:1"})
    assert [f.result_path for f in failures] == ["issuer", "credentialSubject"]
    assert {f.constraint for f in failures} == {"MinCountConstraintComponent"}
    assert failures[0].message == "Verifiable Credential must have a non-empty issuer"
    assert failures[0].focus_node == "urn:uuid:1"


def test_credential_with_both_conforms():
    _shacl_validate({"id": "urn:uuid:1", "issuer": "did:key:z1", "credentialSubject": {"id": "x"}})
    _shacl_validate({"issuer": {"id": "did:y"}, "credentialSubject": ["a"]})  # blank focus node


def test_credential_remote_context_is_never_fetched():
    vc = {"@context": "http://127.0.0.1:9/evil", "issuer": "did:x", "credentialSubject": "s"}
    _shacl_validate(vc)  # must neither fetch nor raise


def test_check_functions_return_lists():
    from pythia.credential import _CRED_CONTEXT
    from pythia.trust import _ODRL_CONTEXT

    offer = {"@context": [_ODRL_CONTEXT], "@id": "o", "target": "a"}
    assert _shacl.check_offer(offer) == []
    vc = {"@context": [_CRED_CONTEXT], "issuer": "a", "credentialSubject": "b"}
    assert _shacl.check_credential(vc) == []
