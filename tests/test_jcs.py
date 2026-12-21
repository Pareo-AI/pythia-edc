"""RFC 8785 (JSON Canonicalization Scheme): the RFC's own vectors, plus the edge cases."""

from __future__ import annotations

import json
import struct

import pytest

from pythia._jcs import canonicalize

# RFC 8785 Appendix B: IEEE 754 bits -> the ECMAScript string JCS must produce.
_NUMBERS = {
    "0000000000000000": "0",
    "8000000000000000": "0",  # minus zero
    "0000000000000001": "5e-324",
    "8000000000000001": "-5e-324",
    "7fefffffffffffff": "1.7976931348623157e+308",
    "ffefffffffffffff": "-1.7976931348623157e+308",
    "4340000000000000": "9007199254740992",
    "c340000000000000": "-9007199254740992",
    "4430000000000000": "295147905179352830000",
    "44b52d02c7e14af5": "9.999999999999997e+22",
    "44b52d02c7e14af6": "1e+23",
    "44b52d02c7e14af7": "1.0000000000000001e+23",
    "444b1ae4d6e2ef4e": "999999999999999700000",
    "444b1ae4d6e2ef4f": "999999999999999900000",
    "444b1ae4d6e2ef50": "1e+21",
    "3eb0c6f7a0b5ed8c": "9.999999999999997e-7",
    "3eb0c6f7a0b5ed8d": "0.000001",
    "41b3de4355555553": "333333333.3333332",
    "41b3de4355555554": "333333333.33333325",
    "41b3de4355555555": "333333333.3333333",
    "41b3de4355555556": "333333333.3333334",
    "41b3de4355555557": "333333333.33333343",
    "becbf647612f3696": "-0.0000033333333333333333",
    "43143ff3c1cb0959": "1424953923781206.2",
}


@pytest.mark.parametrize("bits,expected", sorted(_NUMBERS.items()))
def test_rfc_number_vectors(bits, expected):
    value = struct.unpack(">d", bytes.fromhex(bits))[0]
    assert canonicalize(value).decode() == expected


@pytest.mark.parametrize("bits", ["7fffffffffffffff", "7ff0000000000000", "fff0000000000000"])
def test_nan_and_infinity_are_refused(bits):
    with pytest.raises(ValueError):
        canonicalize(struct.unpack(">d", bytes.fromhex(bits))[0])


def test_rfc_appendix_a_example():
    # RFC 8785 section 3.2.4, the worked example (numbers keep their JSON spelling here).
    source = (
        '{"numbers":[333333333.33333329,1E30,4.50,2e-3,0.000000000000000000000000001],'
        '"string":"\\u20ac$\\u000F\\u000aA\'\\u0042\\u0022\\u005c\\\\\\"/",'
        '"literals":[null,true,false]}'
    )
    expected = (
        '{"literals":[null,true,false],"numbers":[333333333.3333333,1e+30,4.5,0.002,1e-27],'
        '"string":"\u20ac$\\u000f\\nA\'B\\"\\\\\\\\\\"/"}'
    )
    assert canonicalize(json.loads(source)).decode("utf-8") == expected


def test_rfc_section_3_2_3_key_sorting_is_by_utf16_code_units():
    data = {
        "\u20ac": "Euro Sign",
        "\r": "Carriage Return",
        "\ufb33": "Hebrew Letter Dalet With Dagesh",
        "1": "One",
        "\U0001F600": "Emoji: Grinning Face",
        "\u0080": "Control",
        "\u00f6": "Latin Small Letter O With Diaeresis",
    }
    keys = list(json.loads(canonicalize(data)))
    assert keys == ["\r", "1", "\u0080", "\u00f6", "\u20ac", "\U0001F600", "\ufb33"]
    # the emoji (surrogates D83D DE00) sorts before U+FB33, unlike a code point sort
    assert keys.index("\U0001F600") < keys.index("\ufb33")


def test_literals_arrays_and_nesting():
    assert canonicalize({"b": [1, {"d": True, "c": None}], "a": False}) == (
        b'{"a":false,"b":[1,{"c":null,"d":true}]}'
    )
    assert canonicalize([]) == b"[]" and canonicalize({}) == b"{}"


def test_integers_are_numbers_not_decimals():
    assert canonicalize([1, -7, 10**21, 2**53]) == b"[1,-7,1e+21,9007199254740992]"
    assert canonicalize(True) == b"true"  # bool is not 1


@pytest.mark.parametrize(
    "text,expected",
    [
        ('a"b', '"a\\"b"'),
        ("a\\b", '"a\\\\b"'),
        ("\b\f\n\r\t", '"\\b\\f\\n\\r\\t"'),
        ("\x00\x1f", '"\\u0000\\u001f"'),
        ("/", '"/"'),  # solidus is not escaped
        ("\x7f\u2028", '"\x7f\u2028"'),  # DEL and U+2028 stay literal
        ("\u20ac\U0001F600", '"\u20ac\U0001F600"'),  # non-ASCII is emitted as UTF-8
    ],
)
def test_string_escaping(text, expected):
    assert canonicalize(text) == expected.encode("utf-8")


def test_lone_surrogate_and_unsupported_types_are_refused():
    with pytest.raises(ValueError):
        canonicalize("\ud800")
    with pytest.raises(TypeError):
        canonicalize({1: "x"})
    with pytest.raises(TypeError):
        canonicalize({"x": object()})
    with pytest.raises(TypeError):
        canonicalize(b"bytes")
