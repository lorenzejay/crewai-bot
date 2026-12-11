import base64
import hashlib
import hmac
import time

from crewai_bot import imessage

SECRET = "whsec_" + base64.b64encode(b"test-secret-key-32-bytes-long!!!").decode()


def signed_headers(body: bytes, *, ts: int | None = None, secret: str = SECRET) -> dict:
    ts = int(time.time()) if ts is None else ts
    key = base64.b64decode(secret.removeprefix("whsec_"))
    sig = base64.b64encode(
        hmac.new(key, f"msg_1.{ts}.".encode() + body, hashlib.sha256).digest()
    )
    return {
        "webhook-id": "msg_1",
        "webhook-timestamp": str(ts),
        "webhook-signature": f"v1,{sig.decode()}",
    }


def test_valid_signature_passes():
    body = b'{"event_type":"message.received"}'
    assert imessage.verify(SECRET, body, signed_headers(body))


def test_tampered_body_fails():
    body = b'{"event_type":"message.received"}'
    assert not imessage.verify(SECRET, body + b" ", signed_headers(body))


def test_wrong_secret_fails():
    body = b"{}"
    other = "whsec_" + base64.b64encode(b"another-secret-key-32-bytes-ok!!").decode()
    assert not imessage.verify(SECRET, body, signed_headers(body, secret=other))


def test_replayed_old_delivery_fails():
    body = b"{}"
    assert not imessage.verify(
        SECRET, body, signed_headers(body, ts=int(time.time()) - 600)
    )


def test_missing_headers_fail():
    assert not imessage.verify(SECRET, b"{}", {})


def test_parse_inbound_text():
    event = {
        "event_type": "message.received",
        "data": {
            "direction": "inbound",
            "id": "m1",
            "chat": {"id": "c1"},
            "sender_handle": {"handle": "+15550000000"},
            "parts": [
                {"type": "text", "value": "hello"},
                {"type": "image", "value": "x"},
            ],
        },
    }
    assert imessage.parse_inbound(event) == {
        "chat_id": "c1",
        "sender": "+15550000000",
        "message_id": "m1",
        "text": "hello",
    }


def test_outbound_and_empty_messages_are_ignored():
    assert (
        imessage.parse_inbound(
            {"event_type": "message.received", "data": {"direction": "outbound"}}
        )
        is None
    )
    assert (
        imessage.parse_inbound(
            {
                "event_type": "message.received",
                "data": {"direction": "inbound", "parts": []},
            }
        )
        is None
    )


def test_dev_handles_only_prefixed_texts():
    dev = {"only_prefix": "dev:"}
    assert imessage.route("dev: check my PRs", dev) == "check my PRs"
    assert imessage.route("  DEV:hi", dev) == "hi"
    assert imessage.route("check my PRs", dev) is None
    assert imessage.route("dev:", dev) is None  # nothing left to answer


def test_prod_skips_dev_texts():
    prod = {"ignore_prefix": "dev:"}
    assert imessage.route("dev: check my PRs", prod) is None
    assert imessage.route("check my PRs", prod) == "check my PRs"
    assert imessage.route("devops question", prod) == "devops question"


def test_no_prefixes_handles_everything():
    assert imessage.route("anything", {}) == "anything"
