"""Bounded, authenticated parsing primitives for WeChat callbacks.

The platform's callback signature is SHA-1 over the lexicographically sorted
token, timestamp, and nonce with no separators.  This module deliberately
keeps signature validation and XML parsing independent of an ASGI framework.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import re
import time
import xml.etree.ElementTree as ET
from typing import Any


_HEX_SHA1 = re.compile(r"[0-9a-f]{40}\Z")
_DECIMAL = re.compile(r"[0-9]{1,20}\Z")
_FORBIDDEN_DECLARATION = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_XML_ENCODING = re.compile(
    r"\A\ufeff?<\?xml\s+[^?]*?\bencoding\s*=\s*(['\"])([^'\"]+)\1",
    re.IGNORECASE,
)


class ProtocolError(ValueError):
    """A callback did not satisfy the bounded wire protocol."""


def verify_signature(
    token: str,
    timestamp: str | int,
    nonce: str,
    signature: str,
    *,
    max_age_seconds: float | None = 300,
    now: float | None = None,
) -> bool:
    """Return whether a WeChat signature is valid and its timestamp is fresh.

    The raw timestamp string is used in the SHA-1 input (so leading zeroes are
    not normalized).  Freshness is checked separately using its integer
    value.  ``max_age_seconds=None`` disables only the freshness check.
    Invalid callback values return ``False``; invalid local configuration
    raises ``ValueError``.
    """

    if max_age_seconds is not None:
        try:
            age_limit = float(max_age_seconds)
        except (TypeError, ValueError) as exc:
            raise ValueError("max_age_seconds must be a finite non-negative number or None") from exc
        if not math.isfinite(age_limit) or age_limit < 0:
            raise ValueError("max_age_seconds must be a finite non-negative number or None")
    else:
        age_limit = None

    if not isinstance(token, str) or not token or len(token) > 1024:
        return False
    if isinstance(timestamp, bool) or not isinstance(timestamp, (str, int)):
        return False
    timestamp_text = str(timestamp)
    if not _DECIMAL.fullmatch(timestamp_text):
        return False
    if not isinstance(nonce, str) or not nonce or len(nonce) > 1024:
        return False
    if not isinstance(signature, str) or not _HEX_SHA1.fullmatch(signature):
        return False

    if age_limit is not None:
        current_time = time.time() if now is None else now
        try:
            current_time = float(current_time)
        except (TypeError, ValueError) as exc:
            raise ValueError("now must be a finite timestamp") from exc
        if not math.isfinite(current_time):
            raise ValueError("now must be a finite timestamp")
        if abs(current_time - int(timestamp_text)) > age_limit:
            return False

    try:
        canonical = "".join(sorted((token, timestamp_text, nonce)))
        expected = hashlib.sha1(canonical.encode("utf-8", errors="strict")).hexdigest()
    except UnicodeError:
        return False
    return hmac.compare_digest(expected, signature)


def parse_xml(
    body: bytes | bytearray | memoryview,
    *,
    max_bytes: int = 1_048_576,
    max_depth: int = 64,
    max_nodes: int = 10_000,
) -> dict[str, str]:
    """Parse a bounded UTF-8 ``<xml>`` callback into direct child fields.

    DTD and entity declarations are rejected before invoking the XML parser,
    preventing both external entity access and internal entity expansion.
    Namespace-qualified names, duplicate top-level fields, excessive tree
    depth, and oversized inputs are rejected instead of being interpreted
    ambiguously by handlers.
    """

    _positive_limit("max_bytes", max_bytes)
    _positive_limit("max_depth", max_depth)
    _positive_limit("max_nodes", max_nodes)
    if not isinstance(body, (bytes, bytearray, memoryview)):
        raise ProtocolError("XML body must be bytes")
    raw = bytes(body)
    if not raw:
        raise ProtocolError("XML body is empty")
    if len(raw) > max_bytes:
        raise ProtocolError("XML body exceeds configured size limit")
    try:
        text = raw.decode("utf-8-sig", errors="strict")
    except UnicodeDecodeError as exc:
        raise ProtocolError("XML body must be valid UTF-8") from exc

    declaration = _XML_ENCODING.match(text)
    if declaration and declaration.group(2).lower().replace("_", "-") not in {"utf-8", "utf8"}:
        raise ProtocolError("XML declaration must use UTF-8")
    if _FORBIDDEN_DECLARATION.search(text):
        raise ProtocolError("DTD and entity declarations are forbidden")

    try:
        root = ET.fromstring(text)
    except (ET.ParseError, ValueError) as exc:
        raise ProtocolError("malformed XML callback") from exc
    if root.tag != "xml":
        raise ProtocolError("XML callback root must be <xml>")

    nodes = 0
    stack: list[tuple[ET.Element, int]] = [(root, 1)]
    while stack:
        element, depth = stack.pop()
        nodes += 1
        if nodes > max_nodes:
            raise ProtocolError("XML callback contains too many nodes")
        if depth > max_depth:
            raise ProtocolError("XML callback nesting exceeds configured limit")
        if not isinstance(element.tag, str) or ":" in element.tag or element.tag.startswith("{"):
            raise ProtocolError("XML namespaces are not supported")
        stack.extend((child, depth + 1) for child in element)

    fields: dict[str, str] = {}
    for child in root:
        name = child.tag
        if name in fields:
            raise ProtocolError(f"duplicate XML field: {name}")
        # Platform message extensions sometimes contain nested elements.  A
        # deterministic text concatenation preserves their textual payload;
        # handlers still receive only authenticated, parsed data.
        fields[name] = "".join(child.itertext())
    return fields


def _positive_limit(name: str, value: Any) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")
