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
