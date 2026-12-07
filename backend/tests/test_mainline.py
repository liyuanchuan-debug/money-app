from __future__ import annotations

import asyncio
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from repository import MemoryStore
from services.mainline import generate_8_codes


SAMPLE_OMISSION = {
    1: 85, 2: 3, 3: 15, 4: 127, 5: 21, 6: 12, 7: 18, 8: 42,
    9: 78, 10: 60, 11: 64, 12: 104, 13: 8, 14: 1, 15: 34,
    16: 88, 17: 37, 18: 58, 19: 55, 20: 20, 21: 36, 22: 5,
    23: 14, 24: 6, 25: 45, 26: 10, 27: 0, 28: 46, 29: 150,
    30: 79, 31: 26, 32: 56, 33: 67, 34: 29, 35: 70, 36: 48,
    37: 125, 38: 22, 39: 107, 40: 50, 41: 19, 42: 2, 43: 7,
    44: 11, 45: 13, 46: 30, 47: 17, 48: 25, 49: 76,
}


@pytest.fixture(autouse=True)
def test_env(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("AUTH_ENFORCED", "false")


@pytest.fixture
def client():
    from main import app

    with TestClient(app) as test_client:
        yield test_client


def install_store(monkeypatch, draws: list[dict]) -> MemoryStore:
    from routers import lottery as lottery_router

    store = MemoryStore()
    asyncio.run(store.import_draws(draws))

    async def fake_get_store():
        return store

    monkeypatch.setattr(lottery_router, "get_store", fake_get_store)
    return store


def test_generate_8_codes_matches_provided_sample_and_is_deterministic():
    result = generate_8_codes(SAMPLE_OMISSION, last_win_num=27)

    # 37 与 27 同尾、39 与 27 同肖，因此优先于遗漏更大的其他极寒号。
    assert result == {
        "active_pool": [3, 6, 13, 22, 23, 24],
        "extreme_pool": [37, 39],
        "final_8_codes": [3, 6, 13, 22, 23, 24, 37, 39],
    }
    assert generate_8_codes(SAMPLE_OMISSION, 27) == result
    assert all(not 40 <= SAMPLE_OMISSION[n] < 80 for n in result["final_8_codes"])


def test_generate_8_codes_respects_active_group_boundaries():
    days = {number: 40 for number in range(1, 50)}
    days.update({
        1: 80, 2: 90, 3: 0, 4: 5, 5: 15, 6: 16, 7: 25,
        8: 26, 9: 39, 10: 4, 11: 12,
    })

    result = generate_8_codes(days)

    assert result["active_pool"] == [3, 4, 5, 6, 10, 11]
    assert result["extreme_pool"] == [1, 2]
    assert 8 not in result["final_8_codes"]  # 已有足够活跃号，不额外消耗补位温号
    assert all(not 40 <= days[n] < 80 for n in result["final_8_codes"])


def test_generate_8_codes_shares_warm_fallback_without_duplicates():
    days = {number: 79 for number in range(1, 50)}
    days.update({1: 100, 2: 5, 3: 6, 4: 7, 5: 8, 6: 26, 7: 27, 8: 28, 9: 29})

    result = generate_8_codes(days)

    assert result == {
        "active_pool": [2, 3, 4, 5, 7, 8],
        "extreme_pool": [1, 6],
        "final_8_codes": [1, 2, 3, 4, 5, 6, 7, 8],
    }
    assert len(set(result["final_8_codes"])) == 8


def test_generate_8_codes_rejects_instead_of_using_dead_water_or_duplicates():
    days = {number: 40 for number in range(1, 50)}
    days.update({1: 80, 2: 3, 3: 26})

    with pytest.raises(ValueError, match="合法号码不足 8 个"):
        generate_8_codes(days)


def test_mainline_endpoint_returns_three_fields_without_calling_old_engine(client, monkeypatch):
    base = date(2026, 6, 20)
    specials = [27, 3, 6, 13, 22, 24, 2, 5, 7, 14, 20, 26]
    install_store(monkeypatch, [
        {
            "period": len(specials) - index,
            "draw_date": base - timedelta(days=index * 5),
            "special_number": number,
        }
        for index, number in enumerate(specials)
    ])

    def old_engine_must_not_run(**kwargs):
        raise AssertionError("主线买入法不应调用旧五铁律引擎")

    monkeypatch.setattr(
        "services.rule_engine.generate_recommendation", old_engine_must_not_run
    )
    response = client.post("/api/mainline/generate")

    assert response.status_code == 200
    assert response.json() == {
        "active_pool": [3, 6, 13, 22, 24, 27],
        "extreme_pool": [2, 5],
        "final_8_codes": [2, 3, 5, 6, 13, 22, 24, 27],
    }


def test_mainline_endpoint_rejects_empty_history(client, monkeypatch):
    install_store(monkeypatch, [])

    response = client.post("/api/mainline/generate")

    assert response.status_code == 400
    assert "暂无开奖记录" in response.json()["detail"]
