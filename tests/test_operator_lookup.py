"""Tests for automatic operator (carrier) lookup. The network lookup is mocked."""
import importlib
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

AUTH = ("admin", "test-password-123")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "test.db"))
    monkeypatch.setenv("DASHBOARD_USER", AUTH[0])
    monkeypatch.setenv("DASHBOARD_PASSWORD", AUTH[1])
    monkeypatch.setenv("AUTO_OPERATOR_LOOKUP", "true")
    monkeypatch.setenv("BULK_LOOKUP_DELAY_SECONDS", "0")
    import app as app_module
    app_module = importlib.reload(app_module)
    with TestClient(app_module.app) as c:
        c.app_module = app_module
        yield c


def fake_lookup(brands):
    def _lookup(phone):
        brand = brands.get(phone)
        return {"number": phone, "operator": brand, "error": None if brand else "not found"}
    return _lookup


def add(client, phone, name="Test"):
    return client.post("/api/contacts", auth=AUTH,
                       json={"name": name, "phone": phone, "consent": True})


def test_to_e164():
    from operator_lookup import to_e164
    assert to_e164("9876543210") == "+919876543210"
    assert to_e164("+91 98765 43210") == "+919876543210"
    assert to_e164("919876543210") == "+919876543210"


def test_canonical_carrier_aliases(client):
    canon = client.app_module.canonical_carrier
    assert canon("Vodafone Idea") == "Vi"
    assert canon("Reliance Jio") == "Jio"
    assert canon("bharti airtel") == "Airtel"
    assert canon("Unknown Telco") == "Unknown Telco"


def test_add_contact_looks_up_operator(client, monkeypatch):
    monkeypatch.setattr(client.app_module, "lookup_operator", fake_lookup({"+919876543210": "Vodafone Idea"}))
    r = add(client, "9876543210")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["operator"] == "Vi"
    assert body["operator_lookup_at"]
    assert body["operator_lookup"]["source_brand"] == "Vodafone Idea"


def test_failed_lookup_still_saves_contact(client, monkeypatch):
    def boom(_):
        raise OSError("network down")
    monkeypatch.setattr(client.app_module, "lookup_operator", boom)
    r = add(client, "9876543210")
    assert r.status_code == 200, r.text
    assert r.json()["operator"] is None
    assert "network down" in r.json()["operator_lookup"]["error"]


def test_auto_lookup_can_be_disabled(client, monkeypatch):
    monkeypatch.setattr(client.app_module, "AUTO_OPERATOR_LOOKUP", False)
    called = []
    monkeypatch.setattr(client.app_module, "lookup_operator", lambda p: called.append(p))
    r = add(client, "9876543210")
    assert r.status_code == 200 and r.json()["operator_lookup"] is None and not called


def test_lookup_missing_only_checks_consented_without_operator(client, monkeypatch):
    m = client.app_module
    monkeypatch.setattr(m, "AUTO_OPERATOR_LOOKUP", False)
    a = add(client, "9876543210", "A").json()
    b = add(client, "9123456789", "B").json()
    c = add(client, "9000000001", "C").json()
    client.post(f"/api/contacts/{c['id']}/revoke", auth=AUTH)
    monkeypatch.setattr(m, "lookup_operator", fake_lookup({"+919876543210": "Jio"}))
    r = client.post("/api/contacts/lookup-missing", auth=AUTH)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["checked"] == 2 and body["found"] == 1 and body["failed"] == 1
    ops = {x["id"]: x["operator"] for x in client.get("/api/contacts", auth=AUTH).json()}
    assert ops[a["id"]] == "Jio" and ops[b["id"]] is None and ops[c["id"]] is None
    # Second run only retries the one still missing.
    assert client.post("/api/contacts/lookup-missing", auth=AUTH).json()["checked"] == 1


def test_manual_lookup_endpoint(client, monkeypatch):
    monkeypatch.setattr(client.app_module, "AUTO_OPERATOR_LOOKUP", False)
    cid = add(client, "9876543210").json()["id"]
    monkeypatch.setattr(client.app_module, "lookup_operator", fake_lookup({"+919876543210": "Airtel"}))
    r = client.post(f"/api/contacts/{cid}/lookup", auth=AUTH)
    assert r.status_code == 200 and r.json()["operator"] == "Airtel"


# --- Operator routing: request format + service number ------------------------

import json as _json


class FakeResp:
    def __init__(self, status=201, payload=None):
        self.status_code = status
        self._p = payload or {"id": "gw-1", "state": "Pending"}
        self.text = _json.dumps(self._p)

    def json(self):
        return self._p


@pytest.fixture
def routed(client, tmp_path, monkeypatch):
    """Point the directory at a CSV with real (test) service numbers filled in."""
    csv_path = tmp_path / "ops.csv"
    csv_path.write_text(
        "carrier,aliases,request_format,service_number\n"
        "Jio,Reliance Jio,{num},12345\n"
        "Vi,Vodafone Idea,CEL {num},67890\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(client.app_module, "DIRECTORY_PATH", csv_path)
    return client


def test_directory_carries_routing(client):
    d = {x["carrier"]: x for x in client.app_module.directory()}
    assert d["Jio"]["request_format"] == "{num}"
    assert d["Vi"]["request_format"] == "CEL {num}"
    assert d["MTNL"]["service_number"] == ""  # left unconfigured on purpose


def test_build_operator_request(routed):
    msg, svc = routed.app_module.build_operator_request("Vi", "+919876543210")
    assert msg == "CEL 919876543210" and svc == "67890"


def test_build_request_blocks_placeholder(client):
    # The shipped CSV has <...> placeholders, so sending must be refused.
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        client.app_module.build_operator_request("Jio", "+919876543210")


def test_location_request_blocked_without_consent(routed, monkeypatch):
    monkeypatch.setattr(routed.app_module, "AUTO_OPERATOR_LOOKUP", False)
    cid = add(routed, "9876543210").json()["id"]
    routed.post(f"/api/contacts/{cid}/revoke", auth=AUTH)
    r = routed.post(f"/api/contacts/{cid}/location-request", auth=AUTH, json={"confirm": True})
    assert r.status_code == 403


def test_location_request_needs_confirm(routed, monkeypatch):
    monkeypatch.setattr(routed.app_module, "lookup_operator", fake_lookup({"+919876543210": "Jio"}))
    cid = add(routed, "9876543210").json()["id"]
    r = routed.post(f"/api/contacts/{cid}/location-request", auth=AUTH, json={"confirm": False})
    assert r.status_code == 400


def test_location_request_sends_to_service_number(routed, monkeypatch):
    monkeypatch.setattr(routed.app_module, "lookup_operator", fake_lookup({"+919876543210": "Vodafone Idea"}))
    cid = add(routed, "9876543210").json()["id"]  # auto lookup stores carrier "Vi"
    captured = {}

    def fake_gateway(method, path, **kw):
        captured["path"] = path
        captured["body"] = kw.get("json")
        return FakeResp()

    monkeypatch.setattr(routed.app_module, "gateway_request", fake_gateway)
    r = routed.post(f"/api/contacts/{cid}/location-request", auth=AUTH, json={"confirm": True})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["carrier"] == "Vi"
    assert body["request_text"] == "CEL 919876543210"
    assert body["service_number"] == "67890"
    assert captured["path"] == "messages"
    assert captured["body"]["phoneNumbers"] == ["67890"]
    assert captured["body"]["textMessage"]["text"] == "CEL 919876543210"
    # Recorded transparently as an outgoing message to the service number.
    msgs = routed.get("/api/messages", auth=AUTH).json()
    assert any(m["phone"] == "67890" and m["message"] == "CEL 919876543210"
               and m["direction"] == "outgoing" for m in msgs)


# --- WhatsApp intake + Supabase settings -------------------------------------

def test_whatsapp_inbound_valid_stores_contact_no_auto_locate(client, monkeypatch):
    m = client.app_module
    monkeypatch.setattr(m, "lookup_operator", fake_lookup({"+919876543210": "Jio"}))
    acks = []
    monkeypatch.setattr(m, "wa_send", lambda to, text: acks.append((to, text)))
    # Guarantee no SMS / location request goes out as a side effect of intake.
    def no_send(*a, **k):
        raise AssertionError("intake must not send any SMS")
    monkeypatch.setattr(m, "gateway_request", no_send)

    r = client.post("/api/whatsapp/inbound", json={"from_wa": "15550001@c.us", "text": "9876543210"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["valid"] and body["phone"] == "+919876543210" and body["operator"] == "Jio"

    contacts = client.get("/api/contacts", auth=AUTH).json()
    c = next(x for x in contacts if x["phone"] == "+919876543210")
    assert c["consent"] == 0 and c["source"] == "whatsapp" and c["operator"] == "Jio"

    inbound = client.get("/api/whatsapp/inbound", auth=AUTH).json()
    assert inbound and inbound[0]["valid"] == 1 and inbound[0]["parsed_phone"] == "+919876543210"
    assert acks and acks[0][0] == "15550001@c.us" and "+919876543210" in acks[0][1]


def test_whatsapp_inbound_invalid_number(client, monkeypatch):
    acks = []
    monkeypatch.setattr(client.app_module, "wa_send", lambda to, text: acks.append((to, text)))
    r = client.post("/api/whatsapp/inbound", json={"from_wa": "x@c.us", "text": "not a number"})
    assert r.status_code == 200
    body = r.json()
    assert not body["valid"] and body["phone"] is None and body["contact_id"] is None
    assert client.get("/api/contacts", auth=AUTH).json() == []
    assert acks and "valid" in acks[0][1].lower()


def test_whatsapp_inbound_token_enforced(client, monkeypatch):
    m = client.app_module
    monkeypatch.setattr(m, "lookup_operator", fake_lookup({"+919876543210": "Jio"}))
    monkeypatch.setattr(m, "wa_send", lambda *a, **k: None)
    m.set_setting("whatsapp_webhook_token", "secret")
    bad = client.post("/api/whatsapp/inbound", json={"from_wa": "x", "text": "9876543210"},
                      headers={"X-Token": "wrong"})
    assert bad.status_code == 401
    ok = client.post("/api/whatsapp/inbound", json={"from_wa": "x", "text": "9876543210"},
                     headers={"X-Token": "secret"})
    assert ok.status_code == 200 and ok.json()["valid"]


def test_settings_roundtrip_masks_secrets(client):
    client.post("/api/settings", auth=AUTH, json={
        "supabase_url": "https://demo.supabase.co", "supabase_service_key": "super-secret"})
    s = client.get("/api/settings", auth=AUTH).json()
    assert s["supabase_url"] == "https://demo.supabase.co"
    assert s["supabase_service_key"] == "set"      # masked, never echoed back
    assert s["supabase_enabled"] is True


def test_supabase_insert_skipped_when_unconfigured(client, monkeypatch):
    called = []
    monkeypatch.setattr(client.app_module.requests, "post", lambda *a, **k: called.append(a))
    client.app_module.supabase_insert("contacts", {"phone": "+919876543210"})
    assert called == []   # no Supabase configured -> no outbound call
