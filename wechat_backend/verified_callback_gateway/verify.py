"""Deterministic high-signal protocol and encryption checks."""

from __future__ import annotations

import argparse
import base64
import hashlib
import random
from .crypto import RecipientMismatch, WeChatCrypto
from .protocol import ProtocolError, parse_xml, verify_signature


def run(seed: int, cases: int) -> None:
    if cases < 1:
        raise ValueError("cases must be at least one")
    randomizer = random.Random(seed)
    token = "verify-token"
    recipient = "gh_verified_gateway"
    aes_key = base64.b64encode(bytes(randomizer.randrange(256) for _ in range(32))).decode(
        "ascii"
    ).rstrip("=")
    crypto = WeChatCrypto(aes_key, recipient)
    now = 1_900_000_000

    for case in range(cases):
        timestamp = str(now + case % 3)
        nonce = f"nonce-{randomizer.getrandbits(96):024x}"
        signature = _signature((token, timestamp, nonce))
        if not verify_signature(
            token, timestamp, nonce, signature, max_age_seconds=5, now=now
        ):
            raise AssertionError(f"valid signature rejected in case {case}")
        if verify_signature(
            token, str(now - 6), nonce, _signature((token, str(now - 6), nonce)),
            max_age_seconds=5, now=now,
        ):
            raise AssertionError("stale signature was accepted")

        size = randomizer.randrange(0, 4096)
        payload = bytes(randomizer.randrange(256) for _ in range(size))
        if crypto.decrypt(crypto.encrypt(payload)) != payload:
            raise AssertionError(f"AES framing round-trip failed in case {case}")

    valid_xml = b"<xml><MsgType>text</MsgType><Content><![CDATA[  a < b  ]]></Content></xml>"
    if parse_xml(valid_xml)["Content"] != "  a < b  ":
        raise AssertionError("CDATA XML parsing failed")
    for unsafe in (
        b"<!DOCTYPE xml [<!ENTITY x SYSTEM 'file:///etc/passwd'>]><xml><x>&x;</x></xml>",
        b"<xml><MsgType>a</MsgType><MsgType>b</MsgType></xml>",
    ):
        try:
            parse_xml(unsafe)
        except ProtocolError:
            pass
        else:
            raise AssertionError("unsafe or ambiguous XML was accepted")
    try:
        WeChatCrypto(aes_key, "another-recipient").decrypt(crypto.encrypt(b"message"))
    except RecipientMismatch:
        pass
    else:
        raise AssertionError("recipient mismatch was accepted")

    print(f"verified {cases} deterministic protocol and AES cases (seed={seed})")


def _signature(fields: tuple[str, ...]) -> str:
    return hashlib.sha1("".join(sorted(fields)).encode("utf-8")).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=239)
    parser.add_argument("--cases", type=int, default=1000)
    args = parser.parse_args()
    run(args.seed, args.cases)


if __name__ == "__main__":
    main()
