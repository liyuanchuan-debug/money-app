"""平码补录：解析、特码交叉校验与两种存储的 upsert 语义。"""

import asyncio
from datetime import date

from repository import MemoryStore
from services.regular_draws import parse_regular_lines, resolve_regular_records

SAMPLE = "358期 2026-12-24: 23,47,46,20,02,44 + 11"


def test_parse_sample_line():
    plan = parse_regular_lines(SAMPLE)
    assert not plan.errors
    record = plan.records[0]
    assert record.period == 358
    assert record.draw_date == date(2026, 12, 24)
    assert record.numbers == [23, 47, 46, 20, 2, 44]
    assert record.special_number == 11


def test_parse_accepts_chinese_separators_and_missing_special():
    plan = parse_regular_lines("358期 2026年12月24日：23，47、46 20 02 44")
    assert not plan.errors
    assert plan.records[0].numbers == [23, 47, 46, 20, 2, 44]
    assert plan.records[0].special_number is None
    assert plan.records[0].draw_date == date(2026, 12, 24)


def test_parse_rejects_bad_lines_but_keeps_good_ones():
    plan = parse_regular_lines(
        "\n".join(
            [
                SAMPLE,
                "没有期号的一行",
                "359期 01,02,03 + 04",  # 平码不足 6 个
                "360期 01,01,02,03,04,05 + 06",  # 平码重复
                "361期 01,02,03,04,05,50 + 06",  # 越界
                "362期 01,02,03,04,05,06 + 06",  # 特码与平码重复
            ]
        )
    )
    assert len(plan.records) == 1
    assert len(plan.errors) == 5


def test_resolve_requires_existing_special_and_matches_values():
    plan = parse_regular_lines(SAMPLE)
    draws = {358: {"period": 358, "special_number": 11, "draw_date": date(2026, 12, 24)}}
    payloads, errors = resolve_regular_records(plan.records, draws)
    assert not errors
    assert payloads[0]["special_number"] == 11

    _, errors = resolve_regular_records(plan.records, {})
    assert "特码" in errors[0].message

    mismatched = {358: {"period": 358, "special_number": 12, "draw_date": date(2026, 12, 24)}}
    _, errors = resolve_regular_records(plan.records, mismatched)
    assert "特码不一致" in errors[0].message


def test_memory_store_upsert_and_delete():
    # 仓库没有 pytest-asyncio 插件，用 asyncio.run 包一层同步执行
    asyncio.run(_memory_store_upsert_and_delete())


async def _memory_store_upsert_and_delete():
    store = MemoryStore()
    await store.add_draw(special_number=11, period=358, draw_date=date(2026, 12, 24))
    payload = {
        "period": 358,
        "draw_date": date(2026, 12, 24),
        "numbers": [23, 47, 46, 20, 2, 44],
        "special_number": 11,
    }
    first = await store.import_regular_draws([payload])
    assert first == {"imported": 1, "updated": 0, "skipped": 0}

    second = await store.import_regular_draws(
        [{**payload, "numbers": [1, 2, 3, 4, 5, 6]}]
    )
    assert second == {"imported": 0, "updated": 1, "skipped": 0}

    skipped = await store.import_regular_draws([payload], replace_existing=False)
    assert skipped["skipped"] == 1

    rows = await store.list_regular_draws()
    assert len(rows) == 1
    assert rows[0]["numbers"] == [1, 2, 3, 4, 5, 6]

    assert await store.delete_regular_draw(rows[0]["id"]) == 1
    assert await store.list_regular_draws() == []
