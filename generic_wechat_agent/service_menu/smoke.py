from __future__ import annotations

import argparse
import hashlib
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET


def _signed_query(token: str) -> str:
    timestamp = str(int(time.time()))
    nonce = uuid.uuid4().hex
    signature = hashlib.sha1("".join(sorted((token, timestamp, nonce))).encode()).hexdigest()
    return urllib.parse.urlencode({"signature": signature, "timestamp": timestamp, "nonce": nonce})


def _message_xml(follower: str, content: str, message_id: int) -> bytes:
    root = ET.Element("xml")
    for name, value in (
        ("ToUserName", "gh_test_account"),
        ("FromUserName", follower),
        ("CreateTime", str(int(time.time()))),
        ("MsgType", "text"),
        ("Content", content),
        ("MsgId", str(message_id)),
    ):
        ET.SubElement(root, name).text = value
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _post(base_url: str, token: str, follower: str, content: str, message_id: int) -> tuple[str, str]:
    query = _signed_query(token)
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/wechat/callback?{query}",
        data=_message_xml(follower, content, message_id),
        headers={"Content-Type": "application/xml; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            payload = response.read()
    except urllib.error.HTTPError as error:
        raise RuntimeError(f"Callback returned HTTP {error.code}: {error.read().decode(errors='replace')}") from error
    xml = payload.decode("utf-8")
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as error:
        raise RuntimeError(f"Callback did not return XML: {xml}") from error
    content_element = root.find("Content")
    if content_element is None or not content_element.text:
        raise RuntimeError(f"Callback XML has no text reply: {xml}")
    return xml, content_element.text


def main() -> None:
    parser = argparse.ArgumentParser(description="Exercise the live signed Official Account XML callback.")
    parser.add_argument("--base-url", required=True, help="Base URL of the running G4W app")
    args = parser.parse_args()
    token = os.environ.get("G4W_WECHAT_CALLBACK_TOKEN", "")
    if not token:
        parser.error("set G4W_WECHAT_CALLBACK_TOKEN to the token used by the running app")

    sequence = [
        ("follower-a", "visitor help", "1. 营业时间"),
        ("follower-a", "2", "· 预约办理"),
        ("follower-b", "visitor help", "1. 营业时间"),
        ("follower-b", "1", "服务时间为"),
        ("follower-a", "1", "与您确认时间"),
        ("follower-b", "2", "预约方式"),
        ("follower-a", "back", "3. 联系工作人员"),
        ("follower-b", "home", "1. 营业时间"),
        ("follower-a", "1", "服务时间为"),
        ("follower-a", "0", "已退出帮助菜单"),
        ("follower-a", "/help", "可咨询"),
    ]
    for message_id, (follower, text, expected) in enumerate(sequence, 1):
        xml, reply = _post(args.base_url, token, follower, text, message_id)
        print(f"\n{follower} ← {text}\n{xml}")
        if expected not in reply:
            raise RuntimeError(f"Unexpected reply for {follower} / {text!r}: {reply!r}")
    print("\nLive callback smoke passed across entry, branch, answer, independent followers, back, home, exit, and FAQ help.")


if __name__ == "__main__":
    main()
