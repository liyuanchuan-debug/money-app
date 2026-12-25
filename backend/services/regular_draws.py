"""平码（正码）补录：解析「期号 + 日期 + 6 个平码 + 特码」的粘贴文本。

设计约定（与 ``services.mark_six`` 的特码导入同一套口径）：
- 单行失败只记入 ``errors``（带行号与原文），合法行照常入库；
- 特码 / 日期以 ``draws`` 表为准：文本里写了就与 ``draws`` 交叉校验，
  没写就自动取 ``draws`` 的值，避免同一张票在两个地方各存一份真相；
- 平码固定 6 个、1–49、互不重复，且不得包含当期特码。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

PERIOD_RE = re.compile(r"(?P<period>\d{1,4})\s*期")
DATE_RE = re.compile(
    r"(?P<year>\d{4})\s*[-/年.]\s*(?P<month>\d{1,2})\s*[-/月.]\s*(?P<day>\d{1,2})\s*日?"
)
SPECIAL_SPLIT_RE = re.compile(r"[+＋]")
NUMBER_RE = re.compile(r"\d{1,2}")


@dataclass
class ParsedRegular:
    line: int
    text: str
    period: int
    numbers: list[int]
    draw_date: date | None = None
    special_number: int | None = None


@dataclass
class RegularParseError:
    line: int
    text: str
    message: str


@dataclass
class RegularImportPlan:
    """解析结果：可入库的记录 + 逐行错误。"""

    records: list[ParsedRegular] = field(default_factory=list)
    errors: list[RegularParseError] = field(default_factory=list)


def validate_regular_numbers(numbers: list[int], special_number: int) -> str | None:
    """快捷录入时的平码校验：6 个、1–49、不重复、不含特码。返回错误文案或 None。"""

    if len(numbers) != 6:
        return f"平码需要正好 6 个号码，当前 {len(numbers)} 个"
    if any(not isinstance(n, int) or n < 1 or n > 49 for n in numbers):
        return "平码必须是 1–49 之间的整数"
    if len(set(numbers)) != 6:
        return "平码内部有重复号码"
    if special_number in numbers:
        return "特码不能同时出现在平码里"
    return None


def _parse_date(raw: str) -> date | None:
    match = DATE_RE.search(raw)
    if match is None:
        return None
    try:
        return date(
            int(match.group("year")), int(match.group("month")), int(match.group("day"))
        )
    except ValueError:
        return None


def parse_regular_lines(text: str) -> RegularImportPlan:
    """逐行解析批量粘贴文本；空行与 ``#`` 开头的行直接跳过。"""

    plan = RegularImportPlan()
    for index, raw_line in enumerate((text or "").splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue

        period_match = PERIOD_RE.search(line)
        if period_match is None:
            plan.errors.append(
                RegularParseError(index, line, "缺少期号（格式如「358期」）")
            )
            continue
        period = int(period_match.group("period"))

        draw_date = _parse_date(line)
        date_match = DATE_RE.search(line)

        # 特码：「+」右侧的第一个号码；不写则由 draws 表补齐
        parts = SPECIAL_SPLIT_RE.split(line, maxsplit=1)
        numbers_area = parts[0]
        special_number: int | None = None
        if len(parts) == 2:
            special_tokens = NUMBER_RE.findall(parts[1])
            if not special_tokens:
                plan.errors.append(
                    RegularParseError(index, line, "「+」后面缺少特码")
                )
                continue
            special_number = int(special_tokens[0])

        # 平码区：剔掉期号与日期后剩下的数字
        area = PERIOD_RE.sub(" ", numbers_area, count=1)
        if date_match is not None:
            area = area.replace(date_match.group(0), " ", 1)
        numbers = [int(token) for token in NUMBER_RE.findall(area)]

        if len(numbers) != 6:
            plan.errors.append(
                RegularParseError(
                    index, line, f"平码需要正好 6 个号码，当前解析到 {len(numbers)} 个"
                )
            )
            continue
        if any(n < 1 or n > 49 for n in numbers):
            plan.errors.append(RegularParseError(index, line, "平码必须在 1–49 之间"))
            continue
        if len(set(numbers)) != 6:
            plan.errors.append(RegularParseError(index, line, "平码内部有重复号码"))
            continue
        if special_number is not None:
            if not 1 <= special_number <= 49:
                plan.errors.append(
                    RegularParseError(index, line, "特码必须在 1–49 之间")
                )
                continue
            if special_number in numbers:
                plan.errors.append(
                    RegularParseError(index, line, "特码不能同时出现在平码里")
                )
                continue
        if DATE_RE.search(line) is not None and draw_date is None:
            plan.errors.append(RegularParseError(index, line, "日期无法识别"))
            continue

        plan.records.append(
            ParsedRegular(
                line=index,
                text=line,
                period=period,
                numbers=numbers,
                draw_date=draw_date,
                special_number=special_number,
            )
        )
    return plan


def resolve_regular_records(
    records: list[ParsedRegular],
    draws_by_period: dict[int, dict],
    auto_fix_date: bool = False,
) -> tuple[list[dict], list[RegularParseError], list[dict]]:
    """用 ``draws`` 表补齐 / 校验特码与日期。

    - 特码不一致、期号不存在：永远拦截（这两类是真正的数据冲突）；
    - 日期不一致：``auto_fix_date=True`` 时以文本为准，产出一条 ``date_fixes``
      （由调用方回写 ``draws.draw_date``），不再打断导入；为 False 时按错误处理。
    """

    payloads: list[dict] = []
    errors: list[RegularParseError] = []
    date_fixes: list[dict] = []
    for record in records:
        draw = draws_by_period.get(record.period)
        if draw is None:
            errors.append(
                RegularParseError(
                    record.line,
                    record.text,
                    f"第 {record.period} 期还没有特码记录，请先在「开奖号录入」登记特码",
                )
            )
            continue

        actual_special = int(draw["special_number"])
        if record.special_number is not None and record.special_number != actual_special:
            errors.append(
                RegularParseError(
                    record.line,
                    record.text,
                    f"特码不一致：文本是 {record.special_number:02d}，"
                    f"特码表第 {record.period} 期是 {actual_special:02d}",
                )
            )
            continue

        actual_date = draw["draw_date"]
        target_date = actual_date
        if record.draw_date is not None and record.draw_date != actual_date:
            if not auto_fix_date:
                errors.append(
                    RegularParseError(
                        record.line,
                        record.text,
                        f"日期不一致：文本是 {record.draw_date}，特码表是 {actual_date}",
                    )
                )
                continue
            target_date = record.draw_date
            date_fixes.append(
                {
                    "period": record.period,
                    "old_date": actual_date,
                    "new_date": record.draw_date,
                }
            )

        payloads.append(
            {
                "period": record.period,
                "draw_date": target_date,
                "numbers": list(record.numbers),
                "special_number": actual_special,
            }
        )
    return payloads, errors, date_fixes
