from email.message import Message
from pathlib import Path
import urllib.request

import pytest

from G4W.core.config import Config
from G4W.wechat import media
from G4W.wechat.media import AttachmentStore, extract_attachments
from G4W.wechat.weixin import WeixinChannel


class _Response:
    def __init__(self, data: bytes, content_type: str = "application/octet-stream"):
        self.data = data
        self.headers = Message()
        self.headers["Content-Type"] = content_type
        self.read_size = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, size=-1):
        self.read_size = size
        return self.data if size < 0 else self.data[:size]


class _Opener:
    def __init__(self, response):
        self.response = response
        self.urls = []

    def open(self, request, timeout):
        self.urls.append(request.full_url)
        return self.response


def test_file_only_weixin_event_normalizes_type_4_attachment_and_skips_malformed_items(tmp_path):
    channel = WeixinChannel(Config(state_dir=tmp_path / "state"))
    normalized = channel.normalize(
        {
            "from_user_id": "sender-1",
            "message_id": "file-event-1",
            "context_token": "context-1",
            "item_list": [
                None,
                {"type": "invalid", "file_item": {"file_name": "bad.pdf"}},
                {"type": 4, "file_item": "invalid"},
                {
                    "type": "4",
                    "file_item": {
                        "file_name": "report.pdf",
                        "len": "123",
                        "media": {
                            "encrypt_query_param": "query/value +1",
                            "encrypt_type": 0,
                            "filekey": "file-key-1",
                        },
                    },
                },
            ],
        },
        "account-1",
        persist=False,
    )

    assert normalized is not None
    assert normalized["text"] == ""
    assert normalized["messageId"] == "file-event-1"
    assert normalized["attachments"] == [
        {
            "kind": "file",
            "itemType": 4,
            "index": 3,
            "fileName": "report.pdf",
            "sizeBytes": 123,
            "directUrls": [],
            "mediaRef": {
                "encryptQueryParam": "query/value +1",
                "aesKey": "",
                "aesKeyHex": "",
                "encryptType": 0,
                "fileKey": "file-key-1",
            },
        }
    ]


def test_extract_attachments_keeps_supported_image_video_and_file_shapes():
    attachments = extract_attachments(
        [
            {"type": 2, "image_item": {"url": "https://cdn.example/image.png"}},
            {"type": 4, "fileItem": {"file_name": "report.pdf"}},
            {"type": 5, "video_item": {"video_size": "456"}},
        ]
    )

    assert [item["kind"] for item in attachments] == ["image", "file", "video"]
    assert attachments[0]["directUrls"] == ["https://cdn.example/image.png"]
    assert attachments[1]["fileName"] == "report.pdf"
    assert attachments[2]["sizeBytes"] == 456


def test_media_reference_download_uses_configured_cdn_endpoint_and_encoded_query(monkeypatch, tmp_path):
    response = _Response(b"%PDF-content", "application/pdf")
    opener = _Opener(response)
    monkeypatch.setattr(media.urllib.request, "build_opener", lambda *_handlers: opener)
    store = AttachmentStore(tmp_path / "state", "https://cdn.example/c2c")

    data, content_type = store._download(
        {
            "mediaRef": {
                "encryptQueryParam": "query/value +1",
                "fileKey": "file/key-1",
                "encryptType": 0,
            }
        }
    )

    assert data == b"%PDF-content"
    assert content_type == "application/pdf"
    assert opener.urls == [
        "https://cdn.example/c2c/download?encrypted_query_param=query%2Fvalue%20%2B1",
    ]


def test_download_rejects_cross_origin_direct_urls_without_opening_them(monkeypatch, tmp_path):
    opener = _Opener(_Response(b"unexpected"))
    monkeypatch.setattr(media.urllib.request, "build_opener", lambda *_handlers: opener)
    store = AttachmentStore(tmp_path / "state", "https://cdn.example/c2c")

    with pytest.raises(RuntimeError, match="outside the configured WeChat CDN origin"):
        store._download({"directUrls": ["https://attacker.example/file.pdf"]})

    assert opener.urls == []


def test_redirect_handler_rejects_cross_origin_target():
    handler = media._SameOriginRedirectHandler(("https", "cdn.example", 443))
    request = urllib.request.Request("https://cdn.example/c2c/download")

    with pytest.raises(ValueError, match="redirect is outside the configured WeChat CDN origin"):
        handler.redirect_request(
            request,
            None,
            302,
            "Found",
            Message(),
            "https://attacker.example/file.pdf",
        )


def test_download_reads_only_one_byte_over_the_attachment_limit(monkeypatch, tmp_path):
    monkeypatch.setattr(media, "MAX_ATTACHMENT_BYTES", 10)
    response = _Response(b"x" * 11)
    opener = _Opener(response)
    monkeypatch.setattr(media.urllib.request, "build_opener", lambda *_handlers: opener)
    store = AttachmentStore(tmp_path / "state", "https://cdn.example/c2c")

    with pytest.raises(RuntimeError, match="exceeds the 10-byte download limit"):
        store._download({"directUrls": ["https://cdn.example/files/large.bin"]})

    assert response.read_size == 11


def test_persist_rejects_inbox_symlink_that_resolves_outside_state_dir(tmp_path, monkeypatch):
    state_dir = tmp_path / "state"
    state_dir.mkdir()
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    (state_dir / "inbox").symlink_to(outside_dir, target_is_directory=True)
    store = AttachmentStore(state_dir, "https://cdn.example/c2c")
    monkeypatch.setattr(store, "_download", lambda _attachment: (b"contents", "text/plain"))

    with pytest.raises(ValueError, match="inbox resolves outside the configured state directory"):
        store.persist({"kind": "file", "fileName": "notes.txt"}, "message-1", "2026-12-20T00:00:00+00:00")

    assert list(outside_dir.iterdir()) == []


def test_persist_saves_downloaded_file_under_date_scoped_inbox(tmp_path, monkeypatch):
    state_dir = tmp_path / "state"
    store = AttachmentStore(state_dir, "https://cdn.example/c2c")
    monkeypatch.setattr(store, "_download", lambda _attachment: (b"file contents", "text/plain"))

    saved = store.persist(
        {"kind": "file", "fileName": "notes.txt"},
        "message-1",
        "2026-12-20T00:00:00+00:00",
    )

    saved_path = Path(saved["absolutePath"])
    assert saved["relativePath"] == "inbox/2026-12-20/notes.txt"
    assert saved_path.is_relative_to(state_dir.resolve())
    assert saved_path.read_bytes() == b"file contents"
