"""赔率默认值、特码命中兑付与收益仪表汇总。"""

from __future__ import annotations

import asyncio

from fastapi.testclient import TestClient

from services.lottery import DEFAULT_ODDS, DEFAULT_SETTINGS, clamp_settings
from services.pnl import (
    STATUS_PENDING,
    STATUS_SETTLED,
    apply_settlement,
    build_pending_round,
    compute_cost,
    settle_picks,
    summarize_rounds,
)
from repository import MemoryStore, reset_store


def test_default_odds_is_47():
    assert DEFAULT_ODDS == 47
    assert DEFAULT_SETTINGS["odds"] == 47
    assert clamp_settings({})["odds"] == 47
    assert clamp_settings({"odds": 50})["odds"] == 50
    assert clamp_settings({"odds": 0})["odds"] == 1
    assert clamp_settings({"odds": 9999})["odds"] == 999


def test_settle_hit_formula():
    """命中：兑付 = 金额 × 赔率；净盈亏 = 兑付 − 成本。"""
    picks = [
        {"number": 7, "amount": 10, "role": "primary", "role_label": "主推"},
        {"number": 12, "amount": 20, "role": "secondary", "role_label": "次选"},
        {"number": 25, "amount": 20, "role": "defense", "role_label": "防守"},
    ]
    odds = 47
    cost = compute_cost(picks)
    assert cost == 50

    hit = settle_picks(picks, special_number=12, odds=odds)
    assert hit["hit"] is True
    assert hit["cost"] == 50
    assert hit["payout"] == 20 * 47  # 仅中次选那一注
    assert hit["profit"] == 20 * 47 - 50
    assert [p["hit"] for p in hit["picks"]] == [False, True, False]


def test_settle_eight_flat_pick_hit_at_configured_odds():
    picks = [{"number": n, "amount": 5, "role": "defense"} for n in range(1, 9)]
    hit = settle_picks(picks, special_number=7, odds=47)

    assert hit["cost"] == 40
    assert hit["payout"] == 235
    assert hit["profit"] == 195
    assert sum(p["hit"] for p in hit["picks"]) == 1


def test_settle_heavy_pick_uses_combined_amount_without_double_counting():
    amounts = {26: 15, 39: 15, 17: 10, 37: 10}
    codes = [3, 6, 13, 15, 17, 21, 22, 23, 24, 26, 31, 34, 37, 39, 43, 46]
    picks = [
        {"number": n, "amount": amounts.get(n, 5), "role": "defense"}
        for n in codes
    ]

    hit = settle_picks(picks, special_number=26, odds=47)

    assert hit["cost"] == 110
    assert hit["payout"] == 15 * 47
    assert hit["profit"] == 15 * 47 - 110
    assert sum(p["hit"] for p in hit["picks"]) == 1


def test_settle_miss_formula():
    """未命中：兑付 0，净盈亏 = −成本。"""
    picks = [
        {"number": 1, "amount": 15, "role": "primary"},
        {"number": 2, "amount": 15, "role": "secondary"},
    ]
    miss = settle_picks(picks, special_number=49, odds=47)
    assert miss["hit"] is False
    assert miss["cost"] == 30
    assert miss["payout"] == 0
    assert miss["profit"] == -30


def test_memory_store_adopt_then_settle_roundtrip():
    async def scenario() -> dict:
        reset_store()
        store = MemoryStore()
        pending = build_pending_round(
            user_id=1,
            period=101,
            base_period=100,
            picks=[
                {"number": 8, "amount": 10, "role": "primary", "role_label": "主推"},
                {"number": 19, "amount": 40, "role": "secondary", "role_label": "次选"},
            ],
            odds=47,
            mode="even",
        )
        await store.upsert_recommend_round(pending)
        # 开奖入库触发回填
        await store.add_draw(special_number=8, period=101, draw_date=None)
        rounds = await store.list_recommend_rounds(1)
        return rounds[0]

    row = asyncio.run(scenario())
    assert row["status"] == STATUS_SETTLED
    assert row["hit"] is True
    assert row["special_number"] == 8
    assert row["cost"] == 50
    assert row["payout"] == 10 * 47
    assert row["profit"] == 10 * 47 - 50
    assert row["stake_mode"] == "SIMULATED"


def test_summarize_rounds_cumulative():
    settled_hit = apply_settlement(
        build_pending_round(
            user_id=0,
            period=1,
            base_period=0,
            picks=[{"number": 3, "amount": 10, "role": "primary"}],
            odds=47,
            mode="single",
        ),
        special_number=3,
    )
    settled_hit["id"] = 1
    settled_miss = apply_settlement(
        build_pending_round(
            user_id=0,
            period=2,
            base_period=1,
            picks=[{"number": 4, "amount": 10, "role": "primary"}],
            odds=47,
            mode="single",
        ),
        special_number=9,
    )
    settled_miss["id"] = 2
    pending = build_pending_round(
        user_id=0,
        period=3,
        base_period=2,
        picks=[{"number": 5, "amount": 10, "role": "primary"}],
        odds=47,
        mode="single",
    )
    pending["id"] = 3
    pending["status"] = STATUS_PENDING

    body = summarize_rounds(
        [settled_hit, settled_miss, pending],
        current_odds=47,
        recent_limit=10,
    )
    assert body["odds"] == 47
    assert body["summary"]["settled_rounds"] == 2
    assert body["summary"]["hit_rounds"] == 1
    assert body["summary"]["pending_rounds"] == 1
    assert body["summary"]["hit_rate"] == 0.5
    assert body["summary"]["total_cost"] == 20
    assert body["summary"]["total_payout"] == 10 * 47
    assert body["summary"]["total_profit"] == 10 * 47 - 20
    assert len(body["series"]) == 2
    assert body["series"][-1]["cumulative_profit"] == 10 * 47 - 20
    assert body["recent"][0]["stake_mode"] == "SIMULATED"
    joined = " ".join(body["notes"])
    assert "模拟买入" in joined
    assert "稳赚" not in joined
    assert "非真实投注" in joined

def test_stake_mode_defaults_simulated():
    from services.pnl import STAKE_MODE_SIMULATED, STAKE_MODE_LABELS, normalize_stake_mode

    assert normalize_stake_mode(None) == STAKE_MODE_SIMULATED
    assert normalize_stake_mode("real") == "REAL"
    assert normalize_stake_mode("SKIPPED") == "SKIPPED"
    assert normalize_stake_mode("中文") == STAKE_MODE_SIMULATED
    assert STAKE_MODE_LABELS[STAKE_MODE_SIMULATED] == "模拟买入"
    pending = build_pending_round(
        user_id=0,
        period=9,
        base_period=8,
        picks=[{"number": 1, "amount": 10}],
        odds=47,
        mode="single",
    )
    assert pending["stake_mode"] == STAKE_MODE_SIMULATED
    assert pending["pattern_mode"] == "8码模式"


def test_memory_store_keeps_patterns_independent_and_settles_all():
    async def scenario() -> tuple[int, list[dict]]:
        reset_store()
        store = MemoryStore()
        for index, pattern in enumerate(("6码模式", "8码模式", "12码模式", "16码模式"), 1):
            await store.upsert_recommend_round(
                build_pending_round(
                    user_id=1,
                    period=101,
                    base_period=100,
                    picks=[{"number": index, "amount": 10}],
                    odds=47,
                    mode="ladder",
                    pattern_mode=pattern,
                )
            )

        # 同阵型重新推荐只覆盖自己，不影响同期另外三种阵型。
        await store.upsert_recommend_round(
            build_pending_round(
                user_id=1,
                period=101,
                base_period=100,
                picks=[{"number": 7, "amount": 20}],
                odds=47,
                mode="ladder",
                pattern_mode="6",
            )
        )
        assert len(await store.list_recommend_rounds(1)) == 4
        sixteen = await store.list_recommend_rounds(1, pattern_mode="16", limit=1)
        assert [row["pattern_mode"] for row in sixteen] == ["16码模式"]
        settled = await store.settle_recommend_rounds_for_draw(101, 7)
        return settled, await store.list_recommend_rounds(1)

    settled, rows = asyncio.run(scenario())
    assert settled == 4
    assert len(rows) == 4
    by_pattern = {row["pattern_mode"]: row for row in rows}
    assert by_pattern["6码模式"]["hit"] is True
    assert by_pattern["6码模式"]["payout"] == 20 * 47
    assert by_pattern["8码模式"]["hit"] is False
    assert by_pattern["12码模式"]["profit"] == -10
    assert by_pattern["16码模式"]["status"] == STATUS_SETTLED


def test_pnl_api_defaults_eight_and_filters_supported_patterns(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("AUTH_ENFORCED", "false")
    reset_store()
    from main import app

    with TestClient(app) as client:
        async def seed() -> None:
            from repository import get_store

            store = await get_store()
            for pattern, number in (("6码模式", 7), ("8码模式", 8), ("12码模式", 12)):
                row = build_pending_round(
                    user_id=0,
                    period=501,
                    base_period=500,
                    picks=[{"number": number, "amount": 10}],
                    odds=47,
                    mode="ladder",
                    pattern_mode=pattern,
                )
                if pattern != "12码模式":
                    row = apply_settlement(row, special_number=7)
                await store.upsert_recommend_round(row)

        asyncio.run(seed())
        response = client.get("/api/stats/pnl", params={"pattern": 8, "recent": 20})
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["pattern_mode"] == "8码模式"
        assert body["summary"]["settled_rounds"] == 1
        assert body["summary"]["hit_rounds"] == 0
        assert body["summary"]["total_cost"] == 10
        assert len(body["recent"]) == 1
        assert body["recent"][0]["pattern_label"] == "8码"

        assert "patterns" not in body
        assert body["summary"]["pending_rounds"] == 0

        # 不传筛选参数也只统计8码，旧6/12码快照不混入当前收益。
        all_body = client.get("/api/stats/pnl").json()
        assert all_body["pattern_mode"] == "8码模式"
        assert all_body["summary"]["settled_rounds"] == 1
        assert all_body["summary"]["pending_rounds"] == 0
        assert len(all_body["recent"]) == 1
        assert client.get("/api/stats/pnl", params={"pattern": 6}).status_code == 422
        twelve = client.get("/api/stats/pnl", params={"pattern": 12})
        assert twelve.status_code == 200
        assert twelve.json()["pattern_mode"] == "12码模式"
        assert twelve.json()["summary"]["pending_rounds"] == 1
        assert client.get("/api/stats/pnl", params={"pattern": 16}).status_code == 200
        assert client.get("/api/stats/pnl", params={"pattern": 24}).status_code == 200
        assert client.get("/api/stats/pnl", params={"pattern": 7}).status_code == 422

    reset_store()
