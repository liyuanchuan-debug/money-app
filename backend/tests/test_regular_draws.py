"""平码补录：解析、特码交叉校验与两种存储的 upsert 语义。"""

import asyncio
from datetime import date

from repository import MemoryStore
from services.regular_draws import (
    parse_regular_lines,
    resolve_regular_records,
    validate_regular_numbers,
)

SAMPLE = "358期 2026-12-24: 23,47,46,20,02,44 + 11"


def test_validate_regular_numbers_for_quick_entry():
    assert validate_regular_numbers([23, 47, 46, 20, 2, 44], 11) is None
    assert "6 个" in validate_regular_numbers([1, 2, 3], 11)
    assert "1–49" in validate_regular_numbers([1, 2, 3, 4, 5, 50], 11)
    assert "重复" in validate_regular_numbers([1, 1, 2, 3, 4, 5], 11)
    assert "特码" in validate_regular_numbers([1, 2, 3, 4, 5, 11], 11)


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
    payloads, errors, fixes = resolve_regular_records(plan.records, draws)
    assert not errors and not fixes
    assert payloads[0]["special_number"] == 11

    _, errors, _ = resolve_regular_records(plan.records, {})
    assert "特码" in errors[0].message

    mismatched = {358: {"period": 358, "special_number": 12, "draw_date": date(2026, 12, 24)}}
    _, errors, _ = resolve_regular_records(plan.records, mismatched)
    assert "特码不一致" in errors[0].message


def test_resolve_date_mismatch_blocks_by_default_and_autofixes_when_enabled():
    plan = parse_regular_lines(SAMPLE)
    draws = {358: {"period": 358, "special_number": 11, "draw_date": date(2026, 12, 23)}}

    payloads, errors, fixes = resolve_regular_records(plan.records, draws)
    assert not payloads and not fixes
    assert "日期不一致" in errors[0].message

    payloads, errors, fixes = resolve_regular_records(
        plan.records, draws, auto_fix_date=True
    )
    assert not errors
    assert payloads[0]["draw_date"] == date(2026, 12, 24)
    assert fixes == [
        {"period": 358, "old_date": date(2026, 12, 23), "new_date": date(2026, 12, 24)}
    ]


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


def test_update_draw_date_shift_chain_and_conflict():
    asyncio.run(_update_draw_date_shift_chain_and_conflict())


async def _update_draw_date_shift_chain_and_conflict():
    store = MemoryStore()
    await store.add_draw(special_number=5, period=100, draw_date=date(2026, 1, 1))
    await store.add_draw(special_number=6, period=101, draw_date=date(2026, 1, 2))
    await store.add_draw(special_number=7, period=102, draw_date=date(2026, 1, 4))

    # 与生产用法一致：按期号倒序 +1 天，目标日期由下一行让出
    await store.update_draw_date(101, date(2026, 1, 3))
    await store.update_draw_date(100, date(2026, 1, 2))
    draws = {int(row["period"]): row for row in await store.list_draws()}
    assert draws[100]["draw_date"] == date(2026, 1, 2)
    assert draws[101]["draw_date"] == date(2026, 1, 3)
    assert draws[100]["special_number"] == 5

    # 目标日期被未涉及的期号占用 → 明确报错，不静默覆盖
    try:
        await store.update_draw_date(102, date(2026, 1, 2))
    except ValueError as exc:
        assert "100" in str(exc)
    else:
        raise AssertionError("日期冲突应当抛 ValueError")

    try:
        await store.update_draw_date(999, date(2026, 1, 9))
    except ValueError as exc:
        assert "不存在" in str(exc)
    else:
        raise AssertionError("不存在的期号应当抛 ValueError")
