from __future__ import annotations

import asyncio
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

import repository
from repository import MemoryStore
from services.auth import ROLE_ADMIN, STATUS_APPROVED, hash_password, verify_password
from services.bankroll import InsufficientBankroll


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("SESSION_SECRET", "bankroll-test-secret")
    monkeypatch.setenv("JWT_SECRET", "bankroll-jwt-test-secret")
    monkeypatch.setenv("JWT_EXPIRE_HOURS", "24")
    monkeypatch.delenv("SEED_ADMIN_PHONE", raising=False)
    monkeypatch.delenv("SEED_ADMIN_PASSWORD", raising=False)


@pytest.fixture
def client():
    from main import app

    with TestClient(app) as test_client:
        yield test_client


def login(client: TestClient, phone: str = "13800138000") -> dict[str, str]:
    store = asyncio.run(repository.get_store())
    password_hash, password_salt = hash_password("secret123")
    created = asyncio.run(
        store.create_user(
            phone, password_hash, password_salt, status=STATUS_APPROVED
        )
    )
    assert created is not None
    response = client.post(
        "/api/auth/login", json={"phone": phone, "password": "secret123"}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 86400
    assert body["access_token"].count(".") == 2
    return {"Authorization": f"Bearer {body['access_token']}"}


def test_bankroll_requires_bearer_jwt(client):
    assert client.get("/api/bankroll").status_code == 401
    assert client.get("/api/transactions").status_code == 401
    headers = login(client)
    bad = headers["Authorization"][:-1] + ("x" if headers["Authorization"][-1] != "x" else "y")
    assert client.get("/api/bankroll", headers={"Authorization": bad}).status_code == 401


def test_adjustment_version_and_transaction_ledger(client):
    headers = login(client)
    initial = client.get("/api/bankroll", headers=headers).json()
    assert initial["balance"] == 0
    assert initial["version"] == 0
    assert initial["last_transaction_at"] is None
    assert initial["transactions"] == []

    adjusted = client.post(
        "/api/bankroll",
        headers=headers,
        json={"amount": "100.00", "expected_version": 0},
    )
    assert adjusted.status_code == 200, adjusted.text
    assert adjusted.json()["balance"] == 100
    assert adjusted.json()["version"] == 1

    stale = client.post(
        "/api/bankroll",
        headers=headers,
        json={"amount": "1.00", "expected_version": 0},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "BANKROLL_VERSION_CONFLICT"
    assert stale.json()["error"]["details"]["current_version"] == 1

    deposit = client.post(
        "/api/transactions",
        headers=headers,
        json={"type": "deposit", "amount": "50.25", "note": "充值"},
    )
    assert deposit.status_code == 201, deposit.text
    assert deposit.json()["balance"] == 150.25
    assert deposit.json()["transaction"]["note"] == "充值"

    assert client.post(
        "/api/transactions", headers=headers, json={"type": "bet", "amount": "20.25"}
    ).status_code == 201
    assert client.post(
        "/api/transactions", headers=headers, json={"type": "win", "amount": "40.00"}
    ).status_code == 201
    assert client.post(
        "/api/transactions", headers=headers, json={"type": "withdraw", "amount": "30.00"}
    ).status_code == 201

    summary = client.get("/api/bankroll", headers=headers).json()
    assert summary["balance"] == 140
    assert summary["total_in"] == 90.25
    assert summary["total_out"] == 50.25
    assert summary["version"] == 5
    assert summary["last_transaction_at"] is not None
    assert [row["type"] for row in summary["transactions"]] == [
        "withdraw", "win", "bet", "deposit"
    ]
    listed = client.get("/api/transactions", headers=headers).json()["transactions"]
    assert listed == summary["transactions"]

    insufficient = client.post(
        "/api/transactions", headers=headers, json={"type": "bet", "amount": "141.00"}
    )
    assert insufficient.status_code == 409
    assert insufficient.json()["error"]["code"] == "INSUFFICIENT_BANKROLL"
    assert client.get("/api/bankroll", headers=headers).json()["balance"] == 140


def test_transactions_are_isolated_per_user(client):
    first = login(client)
    client.post(
        "/api/transactions", headers=first, json={"type": "deposit", "amount": 100}
    )
    client.cookies.clear()
    second = login(client, "13900139000")
    assert client.get("/api/bankroll", headers=second).json()["balance"] == 0
    assert client.get("/api/transactions", headers=second).json()["transactions"] == []


def test_seed_admin_is_idempotent_and_uses_password_hash(monkeypatch):
    from main import seed_admin_if_configured

    monkeypatch.setenv("SEED_ADMIN_PHONE", "13800138000")
    monkeypatch.setenv("SEED_ADMIN_PASSWORD", "strong-seed-password")
    store = MemoryStore()
    store.backend = "postgres"
    asyncio.run(seed_admin_if_configured(store))
    asyncio.run(seed_admin_if_configured(store))

    credentials = asyncio.run(store.get_user_credentials("13800138000"))
    assert credentials["role"] == ROLE_ADMIN
    assert credentials["status"] == STATUS_APPROVED
    assert credentials["password_hash"] != "strong-seed-password"
    assert verify_password(
        "strong-seed-password",
        credentials["password_hash"],
        credentials["password_salt"],
    )
    assert len(asyncio.run(store.list_users())) == 1


def test_concurrent_debits_never_make_balance_negative():
    async def scenario():
        store = MemoryStore()
        password_hash, password_salt = hash_password("secret123")
        user = await store.create_user(
            "13800138000", password_hash, password_salt, status=STATUS_APPROVED
        )
        user_id = user["id"]
        await store.create_bankroll_transaction(
            user_id, "deposit", Decimal("100.00"), None
        )
        results = await asyncio.gather(
            *[
                store.create_bankroll_transaction(
                    user_id, "bet", Decimal("-10.00"), None
                )
                for _ in range(20)
            ],
            return_exceptions=True,
        )
        assert sum(not isinstance(result, Exception) for result in results) == 10
        assert sum(isinstance(result, InsufficientBankroll) for result in results) == 10
        summary = await store.get_bankroll_summary(user_id)
        assert summary["balance"] == Decimal("0.00")
        assert summary["version"] == 11
        assert len(summary["transactions"]) == 11

    asyncio.run(scenario())
