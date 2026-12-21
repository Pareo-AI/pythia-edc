"""RFC 8785 JSON Canonicalization Scheme (JCS), standard library only.

``canonicalize(value) -> bytes``. Numbers use the ECMAScript ``Number::toString``
format on the IEEE 754 double; object keys sort by UTF-16 code units; strings are
escaped the way ``JSON.stringify`` does it. NaN, infinities, lone surrogates and
non-JSON types are refused with ``ValueError`` / ``TypeError``.
"""

from __future__ import annotations

import json
from decimal import Decimal

_MAX_SAFE_INTEGER_DIGITS = 21


def canonicalize(value: object) -> bytes:
    return _encode(value).encode("utf-8")


def _encode(value: object) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return _string(value)
    if isinstance(value, (int, float)):
        return _number(float(value))
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(_encode(v) for v in value) + "]"
    if isinstance(value, dict):
        for key in value:
            if not isinstance(key, str):
                raise TypeError(f"object keys must be strings, got {type(key).__name__}")
        ordered = sorted(value, key=lambda k: k.encode("utf-16-be", "surrogatepass"))
        return "{" + ",".join(f"{_string(k)}:{_encode(value[k])}" for k in ordered) + "}"
    raise TypeError(f"cannot canonicalize {type(value).__name__}")


def _string(text: str) -> str:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise ValueError("lone surrogate in string") from exc
    # json.dumps with ensure_ascii=False escapes exactly: quote, backslash, \b \f \n \r \t
    # and the other control characters below U+0020 as lowercase \u00xx. That is the
    # JSON.stringify set RFC 8785 section 3.2.2.2 asks for.
    return json.dumps(text, ensure_ascii=False)


def _number(x: float) -> str:
    """ECMAScript Number::toString (ECMA-262 7.1.12.1) for a finite double."""
    if x != x or x in (float("inf"), float("-inf")):
        raise ValueError("NaN and Infinity cannot be canonicalized")
    if x == 0:
        return "0"
    sign = "-" if x < 0 else ""
    # repr() is the shortest digit string that round-trips, the same digits ECMAScript picks.
    _, digits, exponent = Decimal(repr(abs(x))).as_tuple()
    s = "".join(map(str, digits)).rstrip("0")
    exponent = int(exponent) + len(digits) - len(s)  # exponent of the last kept digit
    k = len(s)
    n = k + exponent  # value = 0.s * 10**n
    if k <= n <= 21:
        body = s + "0" * (n - k)
    elif 0 < n <= 21:
        body = s[:n] + "." + s[n:]
    elif -6 < n <= 0:
        body = "0." + "0" * (-n) + s
    else:
        e = n - 1
        mantissa = s if k == 1 else s[0] + "." + s[1:]
        body = f"{mantissa}e{'+' if e >= 0 else '-'}{abs(e)}"
    return sign + body
