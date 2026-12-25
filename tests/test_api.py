"""The HTTP API end to end, on the offline rule-based model."""

from __future__ import annotations

import re
import unicodedata

import pytest
from fastapi.testclient import TestClient

from agent_harness.api import create_app

OBJECTIVE = "Check payment-api and create an incident if it is down"


@pytest.fixture
def client(make_service):
    with TestClient(create_app(make_service())) as client:
        yield client


def start(client, objective=OBJECTIVE, **body):
    response = client.post("/runs", json={"objective": objective, **body})
    assert response.status_code == 202
    assert response.headers["location"] == f"/runs/{response.json()['id']}"
    return client.get(f"/runs/{response.json()['id']}", params={"wait": 10}).json()


def decide(client, run, decision):
    approval = run["pending_approvals"][0]["id"]
    return client.post(
        f"/runs/{run['id']}/approvals/{approval}",
        json={"decision": decision, "decided_by": "alice"},
    )


@pytest.mark.parametrize(("decision", "incidents"), [("approve", 1), ("reject", 0)])
def test_approval_flow(client, decision, incidents):
    run = start(client)
    assert run["status"] == "awaiting_approval"
    assert client.get("/incidents").json() == []

    assert decide(client, run, decision).status_code == 200
    done = client.get(f"/runs/{run['id']}", params={"wait": 10}).json()
    assert done["status"] == "completed"
    assert len(client.get("/incidents").json()) == incidents

    other = "reject" if decision == "approve" else "approve"
    assert decide(client, run, other).status_code == 409
    trace = client.get(f"/runs/{run['id']}/trace").json()
    assert [e["type"] for e in trace][-1] == "run.finished"
    roles = [m["role"] for m in client.get(f"/runs/{run['id']}/messages").json()]
    assert roles == ["user", "assistant", "tool", "assistant", "tool", "assistant"]


def test_limits_can_be_lowered_per_run(client):
    run = start(client, limits={"max_steps": 1})
    assert (run["status"], run["stop_reason"]) == ("limit_exceeded", "max_steps")


def test_cancel(client):
    run = start(client)
    assert client.post(f"/runs/{run['id']}/cancel").json()["status"] == "cancelled"
    assert client.get("/runs", params={"status": "cancelled"}).json()[0]["id"] == run["id"]
    assert client.post(f"/runs/{run['id']}/cancel").status_code == 200

    finished = start(client, "What is the severity policy?")
    assert client.post(f"/runs/{finished['id']}/cancel").status_code == 409


def test_invalid_requests(client):
    assert client.post("/runs", json={"objective": ""}).status_code == 422
    assert client.post("/runs", json={"objective": "ok go", "extra": 1}).status_code == 422
    assert client.get("/runs/run_missing").status_code == 404
    assert client.get("/runs/run_missing/trace").status_code == 404


def test_health_reports_the_limits_of_a_run(make_service):
    with TestClient(create_app(make_service(max_steps=7))) as client:
        limits = client.get("/health").json()["limits"]
        assert limits == {"max_steps": 7, "max_seconds": 180, "max_tool_calls": 20}
        assert start(client)["limits"] == limits


def test_api_key(make_service):
    with TestClient(create_app(make_service(api_key="secret"))) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/runs").status_code == 401
        assert client.get("/runs", headers={"X-API-Key": "wrong"}).status_code == 401
        assert client.get("/runs", headers={"X-API-Key": "secret"}).status_code == 200


def test_web_page_is_served_with_a_strict_policy(make_service):
    # Without a key: the page itself holds no data and asks for the key.
    with TestClient(create_app(make_service(api_key="secret"))) as client:
        page = client.get("/")
        assert page.status_code == 200
        policy = page.headers["content-security-policy"]
        assert "default-src 'self'" in policy
        assert "frame-ancestors 'none'" in policy
        assert "unsafe-inline" not in policy
        for asset in re.findall(r'(?:src|href)="(/web/[^"]+)"', page.text):
            assert client.get(asset).status_code == 200, asset


def test_api_docs_load_nothing_from_other_sites(client):
    page = client.get("/docs")
    assert page.status_code == 200
    assets = re.findall(r'(?:src|href)="([^"]+)"', page.text)
    assert len(assets) == 3
    for asset in assets:
        assert asset.startswith("/web/"), asset
        assert client.get(asset).status_code == 200, asset


@pytest.mark.parametrize(
    "objective",
    [
        "Kiểm tra payment-api, nếu đang down thì tạo incident",
        unicodedata.normalize("NFD", "Kiểm tra payment-api rồi mở sự cố"),
    ],
)
def test_offline_model_understands_vietnamese_incident_requests(client, objective):
    assert start(client, objective)["status"] == "awaiting_approval"


def test_empty_provider_key_is_reported_clearly(make_service):
    with TestClient(create_app(make_service(llm_provider="gemini", gemini_api_key=""))) as client:
        run = start(client)
    assert (run["status"], run["stop_reason"]) == ("failed", "llm_error")
    assert run["error"] == "GEMINI_API_KEY is not set."
