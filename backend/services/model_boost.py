"""引擎票补码器：把 8 码票补到 12 码。

## 做法

用**分箱贝叶斯**（binned naive Bayes）给 49 个号打分：每期开奖后，把「该期 49 个号 ×
11 个特征」的命中情况累加进分箱表；下一期用历史分箱概率的 log-odds 求和排序，给 12 码
模式提供补码候选。零手调业务参数（只有平滑强度），无随机数、无未来数据。

11 个特征（全部是开奖前可见的）：号码自身遗漏、近 10/30/60 期出现次数、生肖遗漏、
尾数遗漏、区段遗漏、是否上期重号、与上期差值、是否与上期同肖、是否深冷（漏 ≥90）。

## 口径

补码号仍受引擎「21–69 天死水号绝对禁选」约束（过滤在 rule_engine 里做）。
216 期走步回测：8 码 23.61% → 补码 12 码 29.17%（原生 12 码 30.09%），
即与原生 12 码在噪声内相同，属于「换一组号码」，不承诺提高命中率。
"""

from __future__ import annotations

import math
from collections import Counter, deque
from datetime import date
from typing import Any, Iterable, Mapping, Sequence

from services.mark_six import zodiac_of

NUMBER_MIN, NUMBER_MAX = 1, 49
NUMS: tuple[int, ...] = tuple(range(NUMBER_MIN, NUMBER_MAX + 1))
# 训练窗：覆盖 12 生肖轮 + 3 倍遗漏，同时保持 O(N×49) 单次遍历的响应速度
TRAIN_WINDOW = 160
# 向基准概率（1/49）收缩的强度，避免小样本分箱爆表
SMOOTH = 10.0
FEATURES = (
    "omit", "c10", "c30", "c60", "zgap", "tgap", "sgap",
    "repeat", "adiff", "same_an", "deep",
)


def _bin_omit(value: int) -> str:
    for limit, tag in ((0, "0"), (1, "1"), (2, "2"), (5, "3-5"), (10, "6-10"),
                       (20, "11-20"), (40, "21-40"), (69, "41-69")):
        if value <= limit:
            return tag
    return "70+"


def _bin_cnt(value: int, limits: Sequence[int]) -> str:
    for limit in limits:
        if value <= limit:
            return str(limit)
    return f"{limits[-1]}+"


def _seg(number: int) -> int:
    return 0 if number <= 16 else (1 if number <= 33 else 2)


def _rows_of(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    items = [
        {
            "period": int(row["period"]),
            "special": int(row["special_number"]),
            "date": str(row["draw_date"])[:10],
        }
        for row in rows
    ]
    items.sort(key=lambda item: (item["date"], item["period"]))
    return items


def next_scores(rows: Sequence[Mapping[str, Any]]) -> dict[int, float]:
    """返回「下一期」49 个号的模型分数；历史不足时返回空字典。"""
    items = _rows_of(rows)
    if len(items) < 40:
        return {}

    # 生肖映射按各期自己的参照日算（农历年轮转只在边界影响，逐期算最稳）
    animal_at: dict[int, dict[int, str]] = {}
    for index, item in enumerate(items):
        ref = date.fromisoformat(item["date"])
        animal_at[index] = {n: (zodiac_of(n, ref) or "?") for n in NUMS}

    counts: dict[str, dict[str, tuple[int, int]]] = {name: {} for name in FEATURES}
    total_hits = 0
    total_samples = 0
    count_from = max(0, len(items) - TRAIN_WINDOW)

    last_pos_num: dict[int, int] = {}
    last_pos_animal: dict[str, int] = {}
    last_pos_tail: dict[int, int] = {}
    last_pos_seg: dict[int, int] = {}
    recent10: deque[int] = deque(maxlen=10)
    recent30: deque[int] = deque(maxlen=30)
    recent60: deque[int] = deque(maxlen=60)
    c10: Counter[int] = Counter()
    c30: Counter[int] = Counter()
    c60: Counter[int] = Counter()

    def features(index: int, animals: Mapping[int, str]) -> dict[int, dict[str, str]]:
        last = items[index - 1]["special"] if index > 0 else None
        out: dict[int, dict[str, str]] = {}
        for number in NUMS:
            animal = animals[number]
            omit = index - last_pos_num[number] if number in last_pos_num else 999
            out[number] = {
                "omit": _bin_omit(omit),
                "c10": _bin_cnt(c10.get(number, 0), (0, 1, 2)),
                "c30": _bin_cnt(c30.get(number, 0), (0, 1, 2, 3)),
                "c60": _bin_cnt(c60.get(number, 0), (1, 3, 5)),
                "zgap": _bin_omit(index - last_pos_animal[animal]
                                  if animal in last_pos_animal else 999),
                "tgap": _bin_omit(index - last_pos_tail[number % 10]
                                  if (number % 10) in last_pos_tail else 999),
                "sgap": _bin_omit(index - last_pos_seg[_seg(number)]
                                  if _seg(number) in last_pos_seg else 999),
                "repeat": "1" if number == last else "0",
                "adiff": _bin_cnt(abs(number - last) if last is not None else 99, (1, 2, 5, 10)),
                "same_an": "1" if last is not None and animal == animals[last] else "0",
                "deep": "1" if omit >= 90 else "0",
            }
        return out

    for index, item in enumerate(items):
        animals = animal_at[index]
        feats = features(index, animals)
        if index >= count_from:
            hit_number = item["special"]
            for number in NUMS:
                for name, bucket in feats[number].items():
                    hits, seen = counts[name].get(bucket, (0, 0))
                    counts[name][bucket] = (hits + (1 if number == hit_number else 0), seen + 1)
            total_hits += 1
            total_samples += len(NUMS)

        hit = item["special"]
        last_pos_num[hit] = index
        last_pos_animal[animals[hit]] = index
        last_pos_tail[hit % 10] = index
        last_pos_seg[_seg(hit)] = index
        recent10.append(hit)
        recent30.append(hit)
        recent60.append(hit)
        c10 = Counter(recent10)
        c30 = Counter(recent30)
        c60 = Counter(recent60)

    base = (total_hits / total_samples) if total_samples else 1 / len(NUMS)
    feats = features(len(items), animal_at[len(items) - 1])
    scores: dict[int, float] = {}
    for number in NUMS:
        value = 0.0
        for name, bucket in feats[number].items():
            hits, seen = counts[name].get(bucket, (0, 0))
            prob = (hits + SMOOTH * base) / (seen + SMOOTH)
            prob = min(max(prob, 1e-6), 1 - 1e-6)
            value += math.log(prob / (1 - prob))  # naive Bayes：log-odds 累加
        scores[number] = value
    return scores


def candidates(
    rows: Sequence[Mapping[str, Any]],
    need: int = 16,
    exclude: Iterable[int] = (),
) -> list[int]:
    """按模型分数从高到低返回 ``need`` 个号码（已排除 ``exclude``）。"""
    scores = next_scores(rows)
    if not scores:
        return []
    skip = {int(n) for n in exclude}
    ordered = sorted(NUMS, key=lambda n: (-scores[n], n))
    return [n for n in ordered if n not in skip][: int(need)]


__all__ = ["FEATURES", "TRAIN_WINDOW", "candidates", "next_scores"]
