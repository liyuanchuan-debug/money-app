"""前瞻（期外）验证账本 —— 开奖前冻结预测，开奖后诚实计分。

本模块是**唯一**能证明「策略到底有没有用」的验证口径：预测在开奖之前冻结，
之后只允许「读」，不允许改；改一条冻结记录，哈希链立刻能查出来。它与
``scripts/max_fit_analysis.py`` 那类**样本内 / 回看**分析互补 —— 后者永远可以
事后挑选，前者不能。

口径铁律（违反即为缺陷）：

- **落库 / 存储的枚举一律英文码**（``PRODUCTION_ENGINE`` / ``UNIFORM`` /
  ``FIT_ONLY`` / ``LIVE``）；汉字只出现在人类可读的 ``*_label`` 与提示文案。
- **只看已开奖的前缀**：冻结第 ``P`` 期时，策略只允许看到
  ``period < P`` 的开奖；``available_length`` 就是它实际看到的期数
  （= 前缀长度 = ``period_index``），目标期**从不出现在**输入里。这是
  「无前视 / 无未来函数」的可核对凭证。
- **不做事后补冻**：目标期一旦已开奖，冻结一律硬报错 —— 宁可拒绝，也不编造
  一条「其实当时没预测过」的记录。
- **只写英文的存储字段**，且**不改动线上推荐路径**：``services.lottery`` /
  ``routers/*`` / ``main.py`` 一律不得 import 本模块（有回归测试守着）。
  依赖方向是单向的：本模块 → ``services.lottery``，绝不反向。
- **数据不足就说数据不足**：未开奖的期只报 ``pending``，绝不提前计分；
  引擎只输出 top-k，就明说 ``mean_rank`` / ``log_loss`` / ``brier`` 不适用
  （``null``），不拿 0 或编造的排序冒充。
- **一个开奖周期只冻结一期**：同一份已开奖前缀只能产出一个预测，所以一次冻结
  多期只会把**同一注重复登记**（线上引擎是确定性的，选号逐字相同）。这类行由
  ``prediction_digest`` 结构性地识别，冻结时写死 ``independent=false`` 与
  ``duplicate_of_period``；计分时被排除出**有效独立样本**
  （``effective_independent_rows``）—— 二项检验 / 最小可检测 Δ / 判定只按
  有效独立样本计算，绝不把「同一注下注 k 次」当成 k 条证据。
- 统计只针对「本账本已冻结的 N 期」，不升格为任何全量 / 市场结论。
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, MutableMapping, Sequence

from services import analytics as A
from services.lottery import (
    NUMBER_MAX,
    NUMBER_MIN,
    ROLE_ORDER,
    allocate_amounts,
    assign_roles,
    clamp_settings,
    effective_pick_count,
    recommend,
)

# --------------------------------------------------------------------------- #
# 常量 / 路径
# --------------------------------------------------------------------------- #
BACKEND_ROOT = Path(__file__).resolve().parents[1]
NUMBER_COUNT = NUMBER_MAX - NUMBER_MIN + 1  # 49

LEDGER_VERSION = 1
# 链的起点（第一条记录的 prev_hash）；与仓库 / 版本绑定，改了就是另一个协议
GENESIS_HASH = hashlib.sha256(b"wave-money/forward-ledger/v1/genesis").hexdigest()

DEFAULT_LEDGER_PATH = BACKEND_ROOT / "forward_ledger" / "ledger.json"
DEFAULT_SETTINGS_SNAPSHOT_PATH = BACKEND_ROOT / "forward_ledger" / "production_settings.json"

# 策略 id（英文枚举，落库 / 传输用英文码）
STRATEGY_PRODUCTION = "PRODUCTION_ENGINE"
STRATEGY_UNIFORM = "UNIFORM"
STRATEGY_FIT_DEMO = "FIT_ONLY_MARKOV_1"
# 波动法预登记主变体（= services.wave_study.PRIMARY_VARIANT_ID，``engine_component|w30|neutral``）：
# 样本内评估窗 180 期命中 48 次（26.67%），网格冠军 51 次（28.33%），均未通过合法显著性。
# 把它放进前瞻账本，就是为了看这条 26.67% 会向 20.41% 的随机基线回归，还是稳住。
STRATEGY_WAVE = "WAVE_PREREGISTERED"
# 线上实际票面：两极猎庄 8 码（aggro）+ 连升趋势 / 同尾 / 避热肖软约束。
# 它冻结的就是用户真实在打的票，因此它的前瞻命中率才是「这套系统行不行」的直接证据。
STRATEGY_HUNTER = "POLAR_HUNTER_8"
# 三维温度方案 C：与正式票同期冻结、同期结算的影子票；不参与推荐与真实出票。
STRATEGY_TEMPERATURE_C = "TEMPERATURE_C_8"
# 1.5× 向上反弹限池影子票：只在「上一步下跌 ≥15 点」的 1.5× 期出票，其余期不登记。
# 依据：151 个 1.5× 期里 47 个向上区间期，S3 票 7 中 → 限池 14 中、净 +487 → +2432；
# 但 McNemar p≈0.07 且属 11 个维度里挑出来的，未过显著线，所以只做影子记录。
STRATEGY_HUNTER_UP_BAND = "POLAR_HUNTER_8_UP_BAND"
STRATEGY_LABELS: dict[str, str] = {
    STRATEGY_PRODUCTION: "线上推荐引擎（仓库默认 / 生产已存配置）",
    STRATEGY_UNIFORM: "均匀随机对照（定义随机基线本身）",
    STRATEGY_FIT_DEMO: "仅拟合演示（不是预测）",
    STRATEGY_WAVE: "波动法预登记主变体（engine_component|w30|neutral）",
    STRATEGY_HUNTER: "两极猎庄 8 码（aggro / 线上实际票面）",
    STRATEGY_TEMPERATURE_C: "三维温度方案 C 影子票（8 码 / 非正式引擎）",
    STRATEGY_HUNTER_UP_BAND: "1.5× 向上反弹限池影子票（仅下跌≥15 点期）",
}
# 每次冻结默认写入的策略 id（顺序 = 落盘顺序；FIT_ONLY 演示行可用 --no-fit-demo 关闭）
ALL_STRATEGIES: tuple[str, ...] = (
    STRATEGY_PRODUCTION,
    STRATEGY_UNIFORM,
    STRATEGY_FIT_DEMO,
    STRATEGY_WAVE,
)

# CLI 允许的策略别名（英文码 / 白话短名都收；落库一律用 STRATEGY_* 英文码）
STRATEGY_ALIASES: dict[str, str] = {
    "production": STRATEGY_PRODUCTION,
    "production_engine": STRATEGY_PRODUCTION,
    "uniform": STRATEGY_UNIFORM,
    "fit": STRATEGY_FIT_DEMO,
    "fit_only": STRATEGY_FIT_DEMO,
    "fit_only_markov_1": STRATEGY_FIT_DEMO,
    "wave": STRATEGY_WAVE,
    "wave_preregistered": STRATEGY_WAVE,
    "hunter": STRATEGY_HUNTER,
    "hunter8": STRATEGY_HUNTER,
    "polar_hunter_8": STRATEGY_HUNTER,
    "temperature_c": STRATEGY_TEMPERATURE_C,
    "temperature_c_8": STRATEGY_TEMPERATURE_C,
    "tempc": STRATEGY_TEMPERATURE_C,
    "up_band": STRATEGY_HUNTER_UP_BAND,
    "hunter_up_band": STRATEGY_HUNTER_UP_BAND,
    "polar_hunter_8_up_band": STRATEGY_HUNTER_UP_BAND,
}

# 诚实标记：LIVE = 线上真实路径；FIT_ONLY = 样本内拟合演示（与 max_fit 同码）
FIT_ROLE_LIVE = "LIVE"
FIT_ROLE_FIT_ONLY = "FIT_ONLY"

# 均匀对照的抽样种子盐：只与期号有关，与开奖数据无关（可复现且不可事后调参）
UNIFORM_SEED_SALT = "wave-money/forward-ledger/uniform/v1"

# 均匀参考值（1..49）
UNIFORM_MEAN_RANK = (NUMBER_COUNT + 1) / 2.0  # 25.0
UNIFORM_LOG_LOSS = math.log(NUMBER_COUNT)  # ln 49
UNIFORM_BRIER = (1.0 / NUMBER_COUNT) * (1.0 - 1.0 / NUMBER_COUNT)  # (1/49)(1−1/49)

# 默认计分显著性 / 功效（与 services.analytics 同一套口径）
DEFAULT_ALPHA = 0.05
DEFAULT_POWER = 0.8

# --------------------------------------------------------------------------- #
# 独立性与证据强度（全部为英文枚举：落盘 / 传输用，汉字只在展示文案里）
# --------------------------------------------------------------------------- #
# ``prediction_digest`` 的盐：语义 = hash(策略 + 选号 + 注码 + 产生它的配置)。
# 同一策略下两条记录若摘要相同，就是**同一个预测**被登记了两次 —— 因为同一份
# 已开奖前缀只能产出一个预测（线上引擎确定性），所以只有开奖后才有新信息。
PREDICTION_DIGEST_SALT = "wave-money/forward-ledger/prediction/v1"

# 证据状态：样本量不足时**不给** p 值 / 判定，而不是给一个凑数的 p 值
EVIDENCE_STATUS_NO_SCORED_ROWS = "NO_SCORED_ROWS"  # 还没有已开奖的冻结期
EVIDENCE_STATUS_SINGLE_ROW = "SINGLE_INDEPENDENT_ROW"  # 只有 1 条有效独立预测
EVIDENCE_STATUS_OK = "OK"  # >= 2 条有效独立预测，可以算二项检验

# 独立性标记的来源（派生字段，不落盘）
DIGEST_SOURCE_STORED = "STORED"  # 记录里存了 prediction_digest（新记录）
DIGEST_SOURCE_DERIVED = "DERIVED"  # 老记录没有该字段，按同一规则现算

# 被排除出有效独立样本的原因（英文枚举）
EXCLUDE_REASON_DUPLICATE = "DUPLICATE_PREDICTION"


class LedgerError(Exception):
    """账本层错误（数据不足 / 期号非法 / 文件损坏……）。"""


class ImmutabilityError(LedgerError):
    """试图覆盖 / 追加一条已存在期号的记录 —— 账本是 append-only，禁止改写。"""


class LookAheadError(LedgerError):
    """试图冻结一个**已经开奖**的期 —— 那是事后补冻，等同于编造预测。"""


# --------------------------------------------------------------------------- #
# 规范化 / 摘要 / 哈希
# --------------------------------------------------------------------------- #
def _stringify_keys(value: Any) -> Any:
    """递归把所有字典键转成字符串。

    必须做这一步：``json.dumps`` 会把 int 键写成字符串，而 ``sort_keys`` 对
    int 键按数值排、对读回后的字符串键按字典序排 —— 两者顺序不同，会让
    「同一份记录写盘再读回」算出**不同的 record_hash**（真实踩过的坑）。
    先统一成字符串键，序列化就对「内存对象 / JSON 往返」幂等。
    """
    if isinstance(value, Mapping):
        return {str(key): _stringify_keys(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_stringify_keys(item) for item in value]
    return value


def canonical_json(payload: Any) -> str:
    """稳定序列化：键统一为字符串、键排序、无多余空白 —— 保证同一份数据恒得同一个摘要。"""
    return json.dumps(
        _stringify_keys(payload), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_draws(path: str | Path) -> list[dict[str, Any]]:
    """读开奖数据并按 ``(draw_date, period)`` **升序**返回规范行。

    与 ``scripts/fit_capacity_analysis.load_draws`` 同源口径（同一份数据 → 同一序列）。
    非法特码 / 重复期号直接报错，不静默跳过（账本的输入必须唯一确定）。
    """
    file = Path(path)
    if not file.exists():
        raise LedgerError(
            f"开奖数据文件不存在：{file}（backend/data/* 被 .gitignore 忽略，需本地准备）"
        )
    raw = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise LedgerError(f"开奖数据顶层必须是数组：{file}")
    rows: list[dict[str, Any]] = []
    seen: set[int] = set()
    for row in raw:
        try:
            period = int(row["period"])
            number = int(row["special_number"])
            draw_date = str(row["draw_date"])
        except (KeyError, TypeError, ValueError) as exc:  # pragma: no cover - 防脏数据
            raise LedgerError(f"开奖行缺少 period / draw_date / special_number：{row!r}") from exc
        if not NUMBER_MIN <= number <= NUMBER_MAX:
            raise LedgerError(f"特码越界（第 {period} 期）：{number}")
        if period in seen:
            raise LedgerError(f"期号重复：{period}")
        seen.add(period)
        rows.append(
            {"period": period, "draw_date": draw_date, "special_number": number}
        )
    rows.sort(key=lambda item: (item["draw_date"], item["period"]))
    return rows


def load_ledger(path: str | Path = DEFAULT_LEDGER_PATH) -> dict[str, Any]:
    """读账本；文件不存在时返回一个空账本（首次冻结会创建它）。"""
    file = Path(path)
    if not file.exists():
        return {"version": LEDGER_VERSION, "genesis_hash": GENESIS_HASH, "records": []}
    ledger = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(ledger, dict):
        raise LedgerError(f"账本顶层必须是对象：{file}")
    if int(ledger.get("version", 0)) != LEDGER_VERSION:
        raise LedgerError(
            f"账本版本不支持：{ledger.get('version')!r}（本工具只认识 {LEDGER_VERSION}）"
        )
    if ledger.get("genesis_hash") != GENESIS_HASH:
        raise LedgerError("账本 genesis_hash 与本协议不一致（可能来自另一条链）")
    if not isinstance(ledger.get("records"), list):
        raise LedgerError("账本缺少 records 数组")
    return ledger


def dump_ledger(ledger: Mapping[str, Any], path: str | Path = DEFAULT_LEDGER_PATH) -> Path:
    """原子写账本（先写 ``.tmp`` 再 replace），避免半截文件。"""
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_suffix(file.suffix + ".tmp")
    tmp.write_text(
        json.dumps(dict(ledger), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    tmp.replace(file)
    return file


def load_settings_snapshot(path: str | Path = DEFAULT_SETTINGS_SNAPSHOT_PATH) -> dict[str, Any]:
    """读已提交的「生产生效配置」快照（``{"settings": {...}}``）。"""
    file = Path(path)
    if not file.exists():
        raise LedgerError(
            f"生产配置快照不存在：{file}（可用 --settings-json 显式指定，"
            "或用 --from-store 从线上库读取当前生效配置）"
        )
    payload = json.loads(file.read_text(encoding="utf-8"))
    settings = payload.get("settings") if isinstance(payload, dict) else None
    if not isinstance(settings, dict):
        raise LedgerError(f"配置快照缺少 settings 对象：{file}")
    return settings


def available_rows(
    available_last_period: int, draws: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """按「期号 <= 截止期」取可用前缀（与冻结时的口径一致，不依赖文件位置）。

    用「期号截止」而不是「取前 N 行」：这样即使之后把更早的历史补进文件，
    也不会让已冻结记录的摘要失效（补更早期号会让「前 N 行」整体错位）。
    """
    cutoff = int(available_last_period)
    rows = [
        {
            "period": int(draw["period"]),
            "draw_date": str(draw["draw_date"]),
            "special_number": int(draw["special_number"]),
        }
        for draw in draws
        if int(draw["period"]) <= cutoff
    ]
    rows.sort(key=lambda item: (item["draw_date"], item["period"]))
    return rows


def available_digest(available: Sequence[Mapping[str, Any]]) -> str:
    """可用前缀的摘要：只覆盖「策略看到的开奖」，不含配置。"""
    payload = [
        [int(row["period"]), str(row["draw_date"]), int(row["special_number"])]
        for row in available
    ]
    return sha256_hex(canonical_json(payload))


def data_digest(
    available: Sequence[Mapping[str, Any]],
    settings: Mapping[str, Any],
    strategy_ids: Iterable[str],
) -> str:
    """``data_digest``：预测所依据的**全部输入**的摘要（开奖前缀 + 生效配置 + 策略集合）。"""
    payload = {
        "available_draws": [
            [int(row["period"]), str(row["draw_date"]), int(row["special_number"])]
            for row in available
        ],
        "settings": dict(settings),
        "strategy_ids": sorted(str(value) for value in strategy_ids),
    }
    return sha256_hex(canonical_json(payload))


def compute_record_hash(record: Mapping[str, Any], prev_hash: str) -> str:
    """重算一条记录的 ``record_hash``：覆盖除自身外的**全部**字段 + 上一条的哈希。"""
    payload = {key: value for key, value in record.items() if key != "record_hash"}
    payload["prev_hash"] = str(prev_hash)
    return sha256_hex(canonical_json(payload))


def prediction_digest(
    strategy: str,
    picks: Sequence[int],
    amounts: Sequence[int],
    settings: Mapping[str, Any] | None,
) -> str:
    """一个预测的稳定摘要：**策略 + 选号 + 注码 + 产生它的配置**。

    用途：让「同一注重复登记」可以被**结构性**检测（而不是靠肉眼看选号像不像）。
    刻意**不含期号 / 开奖结果**：同一注在不同期登记必须得到同一个摘要 ——
    这正是判重的前提；若把期号算进去，重复登记就永远检测不出来。
    """
    payload = {
        "salt": PREDICTION_DIGEST_SALT,
        "strategy": str(strategy),
        "picks": [int(number) for number in picks],
        "amounts": [int(value) for value in amounts],
        "settings": dict(settings or {}),
    }
    return sha256_hex(canonical_json(payload))


def entry_prediction_digest(
    entry: Mapping[str, Any], settings: Mapping[str, Any] | None
) -> str:
    """按策略条目现算 ``prediction_digest``（老记录没有该字段时用它补齐）。"""
    return prediction_digest(
        str(entry["strategy"]),
        entry.get("picks") or [],
        entry.get("amounts") or [],
        settings or {},
    )


def independence_report(ledger: Mapping[str, Any]) -> dict[str, Any]:
    """按账本顺序推导「每条记录 × 每个策略」的独立性标记（纯函数，不改账本）。

    规则（同一策略内比较）：

    - ``prediction_digest`` 首次出现 → ``independent=True`` / ``duplicate_of_period=None``；
    - 再次出现 → ``independent=False`` / ``duplicate_of_period`` = 首次出现的期号。

    向后兼容：记录里**存了** ``prediction_digest`` 就用存的（新冻结的记录），
    没存就按完全相同的规则**现算**（``digest_source=DERIVED``）。因此历史记录
    一个字都不用改，哈希链与链根自然保持不变。
    """
    seen: dict[str, dict[str, int]] = {}
    by_period: dict[int, dict[str, dict[str, Any]]] = {}
    for record in ledger.get("records") or []:
        period = int(record["period"])
        settings = record.get("settings") or {}
        entries: dict[str, dict[str, Any]] = {}
        for entry in record.get("strategies") or []:
            sid = str(entry["strategy"])
            stored = entry.get("prediction_digest")
            digest = str(stored) if stored else entry_prediction_digest(entry, settings)
            first = seen.setdefault(sid, {}).get(digest)
            if first is None:
                seen[sid][digest] = period
                independent = True
                duplicate_of_period: int | None = None
            else:
                independent = False
                duplicate_of_period = int(first)
            entries[sid] = {
                "strategy": sid,
                "period": period,
                "prediction_digest": digest,
                "independent": independent,
                "duplicate_of_period": duplicate_of_period,
                "digest_source": DIGEST_SOURCE_STORED if stored else DIGEST_SOURCE_DERIVED,
            }
        # 同一期可能有多条记录（append-only 追加新策略）→ 合并策略条目，而不是覆盖
        by_period.setdefault(period, {}).update(entries)
    return {"by_period": by_period, "first_seen": seen}


def select_effective_rows(
    rows: Sequence[Mapping[str, Any]],
) -> tuple[list[Mapping[str, Any]], list[dict[str, Any]]]:
    """把已计分行拆成「有效独立样本」与「被排除的重复登记」两部分。

    去重口径：``prediction_digest`` 在**已计分行内**首次出现的那条保留，
    其余逐字相同者排除（``reason`` = ``DUPLICATE_PREDICTION``），并记下它重复的是哪一期。
    没有摘要字段的行用一个按期号唯一的键兜底，等价于「视为独立」（不静默丢数据）。
    """
    kept: list[Mapping[str, Any]] = []
    excluded: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    for row in rows:
        digest = str(row.get("prediction_digest") or f"PERIOD:{row.get('period')}")
        first = seen.get(digest)
        if first is None:
            seen[digest] = int(row["period"])
            kept.append(row)
        else:
            excluded.append(
                {
                    "period": int(row["period"]),
                    "strategy": str(row.get("strategy")),
                    "actual": row.get("actual"),
                    "hit": bool(row.get("hit")),
                    "prediction_digest": digest,
                    "duplicate_of_period": int(first),
                    "reason": EXCLUDE_REASON_DUPLICATE,
                }
            )
    return kept, excluded


# --------------------------------------------------------------------------- #
# 策略：线上引擎 / 均匀对照 / 仅拟合演示
# --------------------------------------------------------------------------- #
def _uniform_deck(period: int, salt: str = UNIFORM_SEED_SALT) -> list[int]:
    """确定性「均匀随机」的 1..49 全排列：种子只来自期号，与开奖结果无关。"""
    seed = int(sha256_hex(f"{salt}|{int(period)}")[:16], 16)
    deck = list(range(NUMBER_MIN, NUMBER_MAX + 1))
    random.Random(seed).shuffle(deck)
    return deck


def _matched_amounts(
    cfg: Mapping[str, Any], count: int, seed: Any = None
) -> list[int]:
    """对照策略的注码：与线上引擎**同一份预算口径**，但角色权重退化为等权。

    这样线上引擎与对照策略的 ``budget`` / ``amount_unit`` / 注数完全一致，
    差别只来自「选号」本身，而不是预算规模。
    """
    roles = assign_roles(max(1, int(count)))
    return [
        int(value)
        for value in allocate_amounts(
            str(cfg["mode"]),
            roles,
            int(cfg["total_amount"]),
            amount_unit=int(cfg["amount_unit"]),
            seed=seed,
            role_weights={role: 1.0 for role in ROLE_ORDER},
        )
    ]


def production_strategy(
    available: Sequence[Mapping[str, Any]],
    settings: Mapping[str, Any],
    period: int,
) -> dict[str, Any]:
    """冻结**线上推荐引擎**在给定前缀下的实际输出（与 ``/api/recommend`` 同参数同口径）。"""
    cfg = clamp_settings(dict(settings))
    specials = [int(row["special_number"]) for row in available]
    dates = [str(row["draw_date"]) for row in available]
    if len(specials) < 2:
        raise LedgerError("历史不足两期，无法生成线上引擎推荐（无上一期波动可算）")

    outcome = recommend(
        latest=specials[-1],
        previous=specials[-2],
        # ``recommend`` 的契约是「最新在前」（见 services.lottery 文档）；
        # 本模块内部一律按升序前缀，所以这里显式翻转。
        history_numbers=list(reversed(specials)),
        history_dates=list(reversed(dates)),
        settings=cfg,
        mode=str(cfg["mode"]),
        period=int(period),
    )
    picks = [int(pick["number"]) for pick in outcome["picks"]]
    amounts = [int(pick["amount"]) for pick in outcome["picks"]]
    return {
        "strategy": STRATEGY_PRODUCTION,
        "label": STRATEGY_LABELS[STRATEGY_PRODUCTION],
        "fit_role": FIT_ROLE_LIVE,
        "available_length": len(specials),
        "pick_count": len(picks),
        "picks": picks,
        "amounts": amounts,
        "staked_total": int(outcome["staked_total"]),
        "odds": float(cfg["odds"]),
        "budget": int(cfg["total_amount"]),
        "mode": str(cfg["mode"]),
        # 引擎只输出 top-k，没有 1..49 完整排序 / 概率向量 → 密度指标不适用
        "ranking": None,
        "probabilities": None,
        "notes": [
            "线上引擎只输出 top-k 选号，不提供 1..49 完整排序 / 概率向量；"
            "本行的 mean_rank / log_loss / brier 记为 null（不适用），"
            "只用 hit_rate 与盈亏同均匀基线对照。",
        ],
    }


def uniform_strategy(
    period: int, settings: Mapping[str, Any], pick_count: int
) -> dict[str, Any]:
    """均匀随机对照（定义随机基线本身）：确定性抽样，与线上引擎同一份预算。"""
    cfg = clamp_settings(dict(settings))
    count = max(1, min(NUMBER_COUNT, int(pick_count)))
    deck = _uniform_deck(int(period))
    picks = deck[:count]
    amounts = _matched_amounts(cfg, count, seed=f"{UNIFORM_SEED_SALT}|amounts|{int(period)}")
    notes: list[str] = []
    if len(amounts) < len(picks):
        notes.append(
            f"预算 {cfg['total_amount']} 元 / 单位 {cfg['amount_unit']} 元不足以覆盖 "
            f"{len(picks)} 注，本对照只按可覆盖的 {len(amounts)} 注入账。"
        )
        picks = picks[: len(amounts)]
    probabilities = {number: 1.0 / NUMBER_COUNT for number in range(NUMBER_MIN, NUMBER_MAX + 1)}
    return {
        "strategy": STRATEGY_UNIFORM,
        "label": STRATEGY_LABELS[STRATEGY_UNIFORM],
        "fit_role": FIT_ROLE_LIVE,
        "available_length": None,  # 回填：均匀对照不读任何开奖数据
        "pick_count": len(picks),
        "picks": picks,
        "amounts": amounts,
        "staked_total": int(sum(amounts)),
        "odds": float(cfg["odds"]),
        "budget": int(cfg["total_amount"]),
        "mode": str(cfg["mode"]),
        "ranking": list(deck),
        "probabilities": probabilities,
        "notes": [
            "均匀随机对照：1..49 上的确定性全排列（种子只来自期号，与开奖结果无关），"
            "取前 k 个作为选号。它是「随机基线」的定义本身 —— 与它比较才算匹配口径，"
            "与教科书常数比较则可能因 k / 预算不同而不可比。",
        ],
    }


def fit_only_strategy(
    available: Sequence[Mapping[str, Any]],
    settings: Mapping[str, Any],
    pick_count: int,
) -> dict[str, Any]:
    """仅拟合演示控制行（``FIT_ONLY``）：严格 ``series[:index]``，目标期从不进入拟合。"""
    from services import max_fit as MF  # 局部导入：只有这一条演示行需要它

    cfg = clamp_settings(dict(settings))
    series = [int(row["special_number"]) for row in available]
    prediction = MF.predict_walk_forward(
        MF.MODEL_MARKOV_1, series, len(series), max(1, int(pick_count))
    )
    picks = [int(number) for number in prediction["picks"]]
    amounts = _matched_amounts(cfg, len(picks))
    return {
        "strategy": STRATEGY_FIT_DEMO,
        "label": STRATEGY_LABELS[STRATEGY_FIT_DEMO],
        "fit_role": MF.FIT_ROLE,  # "FIT_ONLY"
        "available_length": len(series),
        "pick_count": len(picks),
        "picks": picks,
        "amounts": amounts,
        "staked_total": int(sum(amounts)),
        "odds": float(cfg["odds"]),
        "budget": int(cfg["total_amount"]),
        "mode": str(cfg["mode"]),
        "ranking": [int(number) for number in prediction["ranking"]],
        "probabilities": {
            int(number): float(value)
            for number, value in prediction["probabilities"].items()
        },
        "disclaimer": MF.DISCLAIMER,
        "notes": [
            "这是 max_fit 样本内拟合演示模型（MARKOV_1）的严格样本外输出，"
            "标为 FIT_ONLY：它的样本外表现预计与均匀基线不可区分，绝不允许进入线上推荐路径。",
        ],
    }


def wave_preregistered_variant() -> dict[str, Any]:
    """取回研究模块里**预登记的主变体**定义（不在这里重写变体网格）。"""
    from services import wave_study as WS  # 局部导入：只有波动法这一条策略需要它

    for variant in WS.variant_grid():
        if variant["variant_id"] == WS.PRIMARY_VARIANT_ID:
            return dict(variant)
    raise LedgerError(
        f"wave_study 的变体网格里找不到预登记主变体 {WS.PRIMARY_VARIANT_ID}"
    )


def wave_preregistered_strategy(
    available: Sequence[Mapping[str, Any]],
    settings: Mapping[str, Any],
    pick_count: int,
) -> dict[str, Any]:
    """波动法预登记主变体的**前瞻**输出（严格只读 ``available`` 前缀）。

    复用 ``services.wave_study.wave_step`` —— 研究自己的函数，波动 / 点阵数学一个字都不
    重写。窗口（w30）与波段阈值（``small_max=10`` / ``normal_max=30``）都取研究预登记块
    里的固定值，**与线上配置无关**：这才叫「预登记的那一条」，而不是事后在网格里挑。

    前置历史口径与研究一致：研究在 210 期里跳过最早 30 期（warmup=30）、在最后 180 期
    上评估；本记录冻结第 280 期时，可用前缀是第 70…279 期共 210 期，变体看到的就是
    这 210 期（``available_length = 210``），恰好对应研究评估窗里的「位置 210」。
    """
    from services import wave_study as WS

    cfg = clamp_settings(dict(settings))
    series = [int(row["special_number"]) for row in available]
    if len(series) < 2:
        raise LedgerError("历史不足两期，无法生成波动法预登记预测（波动带需要至少两期）")
    variant = wave_preregistered_variant()
    position = len(series)
    # wave_step 的契约是「目标期已经在序列里、但只允许看 numbers[:position]」。前瞻冻结时
    # 目标期还没开奖，所以补一个**从不被读取**的占位值（取前缀最后一位）：
    #   * dist_engine.component_logweights_at → _context 只取 numbers[:target_index]；
    #   * dist_engine.order_from_probabilities 只用 position 作平手键，不读 numbers[position]。
    # 因此占位值取什么都不影响排序 / 概率 —— 测试里用多个占位值断言过这一点。
    placeholder = series[-1]
    step = WS.wave_step(
        [*series, placeholder], position, variant, k=max(1, int(pick_count))
    )
    picks = [int(number) for number in step["picks"]]
    amounts = _matched_amounts(cfg, len(picks))
    if len(amounts) < len(picks):
        picks = picks[: len(amounts)]
    return {
        "strategy": STRATEGY_WAVE,
        "label": STRATEGY_LABELS[STRATEGY_WAVE],
        "fit_role": FIT_ROLE_LIVE,
        "available_length": len(series),
        "pick_count": len(picks),
        "picks": picks,
        "amounts": amounts,
        "staked_total": int(sum(amounts)),
        "odds": float(cfg["odds"]),
        "budget": int(cfg["total_amount"]),
        "mode": str(cfg["mode"]),
        "ranking": [int(number) for number in step["ranking"]],
        "probabilities": {
            int(number): float(value) for number, value in step["probabilities"].items()
        },
        # 变体身份写死在记录里（英文码），便于核对「冻结的确实是预登记那一条」
        "variant": {
            "variant_id": str(variant["variant_id"]),
            "definition": str(variant["definition"]),
            "window": int(variant["window"]),
            "bias": str(variant["bias"]),
            "param": variant.get("param"),
            "band_thresholds": {
                "small_max": int(WS.WAVE_SMALL_MAX),
                "normal_max": int(WS.WAVE_NORMAL_MAX),
            },
            "warmup": int(WS.WAVE_WARMUP),
            "k": int(WS.WAVE_K),
            "preregistered": True,
            "source": "services.wave_study.PRIMARY_VARIANT_ID",
        },
        "notes": [
            "波动法预登记主变体（engine_component|w30|neutral）：本行是它在开奖前对目标期的"
            "前瞻输出，严格只读可用前缀；窗口 / 波段阈值取研究预登记块（w30 / small_max=10 / "
            "normal_max=30），与线上配置无关。",
            "它的样本内成绩只有 26.67%（主变体 48/180），网格冠军 28.33%（51/180）——"
            "前瞻账本要看的正是这条数字会不会向 20.41%（10/49）回归。",
            "波动法只做样本内诚实评估，禁止进入线上推荐路径；本行仅用于命中率对照。",
        ],
    }


# --------------------------------------------------------------------------- #
# 线上实际票面（两极猎庄 8 码）
# --------------------------------------------------------------------------- #
def _temperature_c_ticket(
    result: Mapping[str, Any],
    available: Sequence[Mapping[str, Any]],
    missing_days: Mapping[int, int],
    zodiac_map: Mapping[int, str],
    previous_numbers: Sequence[int],
) -> list[dict[str, Any]]:
    """方案 C 影子票：软选号 + 重炮温度排序，正式 ``result`` 不被修改。

    活跃池只在原遗漏优先级内部按区间+尾数温度排序；极寒池把「区间、尾数均 <0.75」
    的双冷号降级但不删除；重炮只在原合格候选内重排，加注额与倍数制度不变。
    """
    from services import rule_engine as RE
    from services.mainline import QuantLotterySelector
    from services.strategies import AGGRO

    ranges = ((1, 12), (13, 24), (25, 36), (37, 49))
    recent = list(available)[-30:]
    range_counts = Counter()
    tail_counts = Counter()
    for row in recent:
        number = int(row["special_number"])
        tail_counts[number % 10] += 1
        for index, (lo, hi) in enumerate(ranges):
            if lo <= number <= hi:
                range_counts[index] += 1
                break
    tail_sizes = {tail: sum(1 for n in range(1, 50) if n % 10 == tail) for tail in range(10)}
    range_heat: dict[int, float] = {}
    tail_norm: dict[int, float] = {}
    for number in range(1, 50):
        index = next(i for i, (lo, hi) in enumerate(ranges) if lo <= number <= hi)
        lo, hi = ranges[index]
        expected_range = len(recent) * (hi - lo + 1) / 49
        expected_tail = len(recent) * tail_sizes[number % 10] / 49
        range_heat[number] = range_counts[index] / expected_range if expected_range else 1.0
        tail_norm[number] = tail_counts[number % 10] / expected_tail if expected_tail else 1.0

    def score(number: int) -> float:
        return range_heat[number] + tail_norm[number]

    def double_cold(number: int) -> bool:
        return range_heat[number] < 0.75 and tail_norm[number] < 0.75

    selector = QuantLotterySelector(
        missing_days,
        int(result["latest"]) if result.get("latest") is not None else int(available[-1]["special_number"]),
        tail_heat=None,
        strategy=AGGRO,
        trend_cap=result.get("trend_cap"),
        tail_avoid=result.get("tail_avoid"),
        avoid_numbers=set(result.get("hot_zodiac_numbers") or []),
    )
    active = [n for n in range(1, 50) if 0 <= missing_days[n] <= 20]
    warm = [n for n in range(1, 50) if missing_days[n] >= 70]
    active.sort(key=lambda n: (
        selector._trend_penalty(n), selector._active_order(n)[0], -score(n), n))
    warm.sort(key=lambda n: (selector._trend_penalty(n), double_cold(n), n))

    active_pool = active[:5]
    warm_pool = warm[:3]
    used = set(active_pool + warm_pool)
    for number in active[5:] + warm[3:]:
        if len(active_pool) + len(warm_pool) >= 8:
            break
        if number not in used:
            active_pool.append(number)
            used.add(number)
    selection = {
        "final_codes": sorted(active_pool + warm_pool),
        "active_pool": sorted(active_pool),
        "warm_pool": sorted(warm_pool),
        "extreme_pool": [],
    }
    if len(selection["final_codes"]) != 8 or any(
        21 <= missing_days[n] <= 69 for n in selection["final_codes"]
    ):
        raise LedgerError("方案 C 影子票未满足 8 码或 21–69 天禁区约束")

    codes = {str(p["code"]) for p in result.get("detected_patterns", [])}
    heavy_limit = RE.HEAVY_MODE_QUOTAS[8] * (2 if "P3" in codes else 1)
    if not codes:
        heavy_limit = max(1, heavy_limit // 2)
    eligible = RE._select_heavy_picks(
        selection=selection,
        missing_days=dict(missing_days),
        latest_number=int(available[-1]["special_number"]),
        previous_numbers=list(previous_numbers),
        zodiac_map=dict(zodiac_map),
        limit=8,
    )
    ranked = list(enumerate(eligible))
    ranked.sort(key=lambda item: (
        double_cold(int(item[1]["number"])), -score(int(item[1]["number"])), item[0]))
    heavy = {int(p["number"]): int(p["add_amount"]) for _, p in ranked[:heavy_limit]}

    multiplier = float(result.get("multiplier") or 0)
    blocked = bool(result.get("blocked"))
    picks = []
    for number in selection["final_codes"]:
        omit = int(missing_days[number])
        base = 6 if omit >= 60 else 5 if 5 <= omit <= 15 else 3
        raw_add = heavy.get(number, 0)
        if blocked or multiplier == 0:
            base = add = 0
        else:
            add = int(raw_add * multiplier) if multiplier > 1 else raw_add
            if 1.4 <= multiplier < 4.5:
                base = 5 if base >= 6 else 3
                add = max(0, int(round(add * 0.5)))
        picks.append({"number": number, "amount": base + add})
    return picks


def _up_band_ticket(
    result: Mapping[str, Any],
    specials: Sequence[int],
    missing_days: Mapping[int, int],
    zodiac_map: Mapping[int, str],
    previous_numbers: Sequence[int],
    tail_heat: Mapping[int, int],
    band: tuple[int, int],
) -> tuple[list[int], list[int]] | None:
    """1.5× 向上反弹限池影子票：S3 分层取号 + 区间硬限，金额口径与生产 1.5× 一致。

    凑不满 8 码返回 None，由调用方回退本期生产票（与回测口径一致）。
    """
    from services import rule_engine as RE
    from services.half_stake import select_trend_hot_tail
    from services.mainline import QuantLotterySelector
    from services.strategies import AGGRO

    latest = int(specials[-1])
    selector = QuantLotterySelector(
        dict(missing_days),
        latest,
        tail_heat=dict(tail_heat),
        strategy=AGGRO,
        trend_cap=result.get("trend_cap"),
        tail_avoid=result.get("tail_avoid"),
        avoid_numbers=set(result.get("hot_zodiac_numbers") or []),
    )
    selection = select_trend_hot_tail(
        missing_days,
        latest,
        list(previous_numbers),
        tail_heat,
        selector,
        result,
        band=band,
    )
    if selection is None:
        return None

    codes = {str(p["code"]) for p in result.get("detected_patterns", [])}
    heavy_limit = RE.HEAVY_MODE_QUOTAS[8] * (2 if "P3" in codes else 1)
    if not codes:
        heavy_limit = max(1, heavy_limit // 2)
    eligible = RE._select_heavy_picks(
        selection=selection,
        missing_days=dict(missing_days),
        latest_number=latest,
        previous_numbers=list(previous_numbers),
        zodiac_map=dict(zodiac_map),
        limit=heavy_limit,
    )
    heavy = {int(p["number"]): int(p["add_amount"]) for p in eligible}

    multiplier = float(result.get("multiplier") or 0)
    picks: list[int] = []
    amounts: list[int] = []
    for number in selection["final_codes"]:
        omit = int(missing_days[int(number)])
        base = 6 if omit >= 60 else 5 if 5 <= omit <= 15 else 3
        raw_add = heavy.get(int(number), 0)
        # 生产口径：先按 multiplier 放大加注，1.5× 档再把加注减半、基础注降一档
        base = 5 if base >= 6 else 3
        amount = base + max(0, int(round(raw_add * multiplier * 0.5)))
        picks.append(int(number))
        amounts.append(int(amount))
    return picks, amounts


def hunter_strategy(
    available: Sequence[Mapping[str, Any]],
    settings: Mapping[str, Any],
    period: int,
    *,
    temperature_c: bool = False,
    up_band: bool = False,
) -> dict[str, Any] | None:
    """冻结**用户真实在打的票**：两极猎庄 8 码（aggro，软约束全开）。

    与 ``/api/recommend`` 走同一个 ``rule_engine.generate_recommendation``，
    遗漏 / 生肖 / 近 10 期 / 上期开前 omit 全部只由 ``available`` 前缀算出，
    目标期从不出现在输入里。

    执行口径：系统建议空仓的期 ``amounts`` 记为 0（票面照常入账、命中率照常统计），
    所以 ``net_pnl`` 反映的是「严格按建议执行」的真实收支，而不是每期都打。
    ``temperature_c=True`` 时改为方案 C 影子票；``up_band=True`` 时改为「1.5×
    向上反弹限池」影子票 —— 只在下跌 ≥15 点的 1.5× 期适用，其余期返回 None
    （不登记该策略，避免把不适用的期混进命中率）。两者都不影响正式票。
    """
    from services import rule_engine as RE
    from services.mark_six import zodiac_label, zodiac_of

    cfg = clamp_settings(dict(settings))
    rows = list(available)
    if len(rows) < 2:
        raise LedgerError("历史不足两期，无法生成 8 码票面（遗漏天数需要至少两期）")

    specials = [int(row["special_number"]) for row in rows]
    dates = [date.fromisoformat(str(row["draw_date"])[:10]) for row in rows]
    n = len(specials)
    ref = dates[-1]

    last_seen: dict[int, date] = {}
    for number, draw_date in zip(specials, dates):
        # 升序遍历：后出现的覆盖先出现的 → 留下的是**最近一次**开出日期
        last_seen[number] = draw_date
    oldest = dates[0]
    missing_days: dict[int, int] = {}
    for number in range(NUMBER_MIN, NUMBER_MAX + 1):
        last = last_seen.get(number)
        missing_days[number] = (
            max(0, (ref - last).days) if last is not None else (ref - oldest).days + 1
        )

    prev_number_opening_omit = 9999
    for index in range(n - 2, -1, -1):
        if specials[index] == specials[-1]:
            prev_number_opening_omit = (ref - dates[index]).days
            break

    prev_opening_omits: list[int] = []
    for back in range(1, min(n, 6)):
        index = n - 1 - back
        omit = 9999
        for older in range(index - 1, -1, -1):
            if specials[older] == specials[index]:
                omit = (dates[index] - dates[older]).days
                break
        prev_opening_omits.append(omit)

    newest_first = list(reversed(specials))
    tail_heat: dict[int, int] = {}
    for number in newest_first[:30]:
        tail_heat[number % 10] = tail_heat.get(number % 10, 0) + 1

    zodiac_map: dict[int, str] = {}
    for number in range(NUMBER_MIN, NUMBER_MAX + 1):
        animal = zodiac_of(number, ref)
        if animal:
            zodiac_map[number] = zodiac_label(animal)

    result = RE.generate_recommendation(
        latest_number=specials[-1],
        missing_days=missing_days,
        zodiac_map=zodiac_map,
        previous_numbers=newest_first[1:11],
        recent_specials=newest_first[1:31],
        pattern_mode="8码模式",
        target_period=int(period),
        tail_heat=tail_heat,
        strategy="aggro",
        prev_number_opening_omit=prev_number_opening_omit,
        prev_opening_omits=prev_opening_omits,
    )
    if temperature_c:
        shadow = _temperature_c_ticket(
            result,
            rows,
            missing_days,
            zodiac_map,
            newest_first[1:11],
        )
        picks = [int(pick["number"]) for pick in shadow]
        amounts = [int(pick["amount"]) for pick in shadow]
    elif up_band:
        step = specials[-1] - specials[-2]
        multiplier = float(result.get("multiplier") or 0)
        # 只定义在 1.5× 档：其它档（5× / 空仓 / 未达阈值）不是这条规则的适用域
        if step > -15 or bool(result.get("blocked")) or not (1.4 <= multiplier < 4.5):
            return None
        band = (18, 49) if step <= -25 else (25, 49)
        shadow = _up_band_ticket(
            result,
            specials,
            missing_days,
            zodiac_map,
            newest_first[1:11],
            tail_heat,
            band,
        )
        if shadow is None:
            picks = [int(pick["number"]) for pick in result["picks"]]
            amounts = [int(pick["amount"]) for pick in result["picks"]]
        else:
            picks, amounts = shadow
    else:
        picks = [int(pick["number"]) for pick in result["picks"]]
        amounts = [int(pick["amount"]) for pick in result["picks"]]
    advice = str(result.get("bet_advice") or "skip")
    if advice != "bet":
        # 建议空仓：票面入账但不计投入，net_pnl = 真实执行口径
        amounts = [0 for _ in amounts]
    strategy_id = (
        STRATEGY_TEMPERATURE_C if temperature_c
        else STRATEGY_HUNTER_UP_BAND if up_band
        else STRATEGY_HUNTER
    )
    band_note = []
    if up_band:
        band_note = [
            "1.5× 向上反弹限池影子票：S3 分层选号（热尾3 + 方向 + 5活跃/3极寒）的候选池"
            f"额外硬限在上一步下跌后的反弹区间内，本期区间 {band[0]:02d}–{band[1]:02d}；"
            "凑不满 8 码时回退本期生产票。不进入 /api/recommend，不替换正式引擎。",
            "口径说明：151 个 1.5× 期回测中 47 个向上区间期，生产票 7 中 → 限池 14 中，"
            "净 +487 → +2432；但 McNemar p≈0.07 且属多维度挑选，未过显著线，故只做影子记录。",
        ]
    return {
        "strategy": strategy_id,
        "label": STRATEGY_LABELS[strategy_id],
        "fit_role": FIT_ROLE_LIVE,
        "available_length": n,
        "pick_count": len(picks),
        "picks": picks,
        "amounts": amounts,
        "staked_total": int(sum(amounts)),
        "odds": float(cfg["odds"]),
        "budget": int(cfg["total_amount"]),
        "mode": "8码模式",
        "ranking": None,
        "probabilities": None,
        "bet_advice": advice,
        "bet_advice_label": str(result.get("bet_advice_label") or ""),
        "notes": [
            "两极猎庄 8 码（aggro）+ 连升趋势 / 同尾 / 避热肖软约束，"
            "选号由 services.rule_engine 确定性生成，与 /api/recommend 同口径。",
            f"本期执行建议：{result.get('bet_advice_label') or '未知'}"
            f"（{result.get('bet_advice_reason') or ''}）",
            "建议空仓的期 amounts 记为 0：命中率照常统计，投入不计入，净盈亏即真实执行口径。",
            "引擎只输出 top-k，不提供 1..49 完整排序 / 概率向量，"
            "故 mean_rank / log_loss / brier 为 null（不适用）。",
            *( [
                "方案 C 前向影子票：活跃池仅在原遗漏优先级内部按区间+尾数温度排序；"
                "极寒池双冷降级但不删除；重炮只在原合格候选内重排。"
                "不进入 /api/recommend，不替换正式引擎，加注额与 5×/1.5× 制度不变。"
            ] if temperature_c else []),
            *band_note,
        ],
    }


def temperature_c_strategy(
    available: Sequence[Mapping[str, Any]],
    settings: Mapping[str, Any],
    period: int,
) -> dict[str, Any]:
    """三维温度方案 C：独立前向影子票，绝不改写正式猎人票。"""
    entry = hunter_strategy(available, settings, period, temperature_c=True)
    assert entry is not None  # 方案 C 没有适用域限制，任何可用前缀都会出票
    return entry


def up_band_strategy(
    available: Sequence[Mapping[str, Any]],
    settings: Mapping[str, Any],
    period: int,
) -> dict[str, Any] | None:
    """1.5× 向上反弹限池：只在不适用期之外登记，不适用时返回 None。"""
    return hunter_strategy(available, settings, period, up_band=True)


# --------------------------------------------------------------------------- #
# 冻结（append-only）
# --------------------------------------------------------------------------- #
def _planned_strategy_ids(
    strategies: Iterable[str] | None, include_fit_demo: bool
) -> list[str]:
    """本次冻结会写入哪些策略 id（顺序 = 落盘顺序）。

    ``strategies=None`` → 默认全部（线上引擎 / 均匀对照 / 可选 FIT_ONLY / 波动法预登记）；
    显式传入时按给定顺序只写这些 —— 追加新策略到「已冻结但未开奖」的期时用它。
    """
    if strategies is not None:
        return [str(value) for value in strategies]
    ids = [STRATEGY_PRODUCTION, STRATEGY_UNIFORM]
    if include_fit_demo:
        ids.append(STRATEGY_FIT_DEMO)
    ids.append(STRATEGY_WAVE)
    return ids


def _strategy_entries(
    available: Sequence[Mapping[str, Any]],
    settings: Mapping[str, Any],
    period: int,
    pick_count: int,
    include_fit_demo: bool,
    strategies: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    cfg = clamp_settings(dict(settings))
    count = effective_pick_count(str(cfg["mode"]), int(pick_count))
    entries: list[dict[str, Any]] = []
    for sid in _planned_strategy_ids(strategies, bool(include_fit_demo)):
        if sid == STRATEGY_PRODUCTION:
            entries.append(production_strategy(available, cfg, period))
        elif sid == STRATEGY_UNIFORM:
            entry = uniform_strategy(period, cfg, count)
            # 均匀对照不读开奖，available_length 用前缀长度补齐（与其它策略同口径可比）
            entry["available_length"] = len(available)
            entries.append(entry)
        elif sid == STRATEGY_FIT_DEMO:
            entries.append(fit_only_strategy(available, cfg, count))
        elif sid == STRATEGY_WAVE:
            entries.append(wave_preregistered_strategy(available, cfg, count))
        elif sid == STRATEGY_HUNTER:
            entries.append(hunter_strategy(available, cfg, period))
        elif sid == STRATEGY_TEMPERATURE_C:
            entries.append(temperature_c_strategy(available, cfg, period))
        elif sid == STRATEGY_HUNTER_UP_BAND:
            entry = up_band_strategy(available, cfg, period)
            # 非向上反弹 1.5× 期不登记：命中率只统计规则真正适用的期
            if entry is not None:
                entries.append(entry)
        else:
            raise LedgerError(f"未知策略 id：{sid}")
    return entries


def build_record(
    *,
    period: int,
    draws: Sequence[Mapping[str, Any]],
    settings: Mapping[str, Any],
    pick_count: int,
    include_fit_demo: bool = True,
    prev_hash: str = GENESIS_HASH,
    frozen_at: str | None = None,
    seen_predictions: MutableMapping[str, dict[str, int]] | None = None,
    strategies: Iterable[str] | None = None,
) -> dict[str, Any]:
    """构造一条冻结记录（不改账本）。目标期必须晚于全部已开奖期。

    ``strategies``：显式指定要写入的策略 id 序列（``None`` = 默认全部）。用于
    「向一个已冻结但还没开奖的期**追加一条新策略**」—— 那正是波动法预登记变体入账
    的方式：老记录一字不改，只 append 一条只含新策略的新记录。

    ``seen_predictions``：``{策略 id: {prediction_digest: 首次出现的期号}}`` 的
    活映射（由 :func:`freeze_periods` 从已有账本播种并逐条更新）。传入时本函数会
    为每个策略条目写死 ``prediction_digest`` / ``independent`` / ``duplicate_of_period``；
    不传则视为「此前没有任何记录」（单条构造，全部算独立预测）。
    """
    target = int(period)
    available = sorted(
        (
            {
                "period": int(draw["period"]),
                "draw_date": str(draw["draw_date"]),
                "special_number": int(draw["special_number"]),
            }
            for draw in draws
        ),
        key=lambda item: (item["draw_date"], item["period"]),
    )
    if not available:
        raise LedgerError("开奖数据为空，无法冻结任何期（策略无历史可用）")
    last_available = max(int(row["period"]) for row in available)
    if target <= last_available:
        raise LookAheadError(
            f"第 {target} 期已开奖（可用前缀已到第 {last_available} 期）："
            "禁止事后补冻 —— 那等于编造一条当时并不存在的预测。"
        )
    cfg = clamp_settings(dict(settings))
    entries = _strategy_entries(
        available,
        cfg,
        target,
        int(pick_count),
        bool(include_fit_demo),
        strategies,
    )
    if not entries:
        raise LedgerError(
            f"第 {target} 期没有任何可登记的策略条目（指定的策略本期均不适用，如"
            "「向上反弹限池」只在上一步下跌 ≥15 点的 1.5× 期出票）"
        )
    # 结构性判重：同一策略下 prediction_digest 首次出现 = 独立预测，重复出现 = 同一注重复登记
    seen = seen_predictions if seen_predictions is not None else {}
    duplicates: list[dict[str, Any]] = []
    for entry in entries:
        sid = str(entry["strategy"])
        digest = prediction_digest(sid, entry["picks"], entry["amounts"], cfg)
        first = seen.setdefault(sid, {}).get(digest)
        entry["prediction_digest"] = digest
        if first is None:
            seen[sid][digest] = target
            entry["independent"] = True
            entry["duplicate_of_period"] = None
        else:
            entry["independent"] = False
            entry["duplicate_of_period"] = int(first)
            duplicates.append(
                {
                    "strategy": sid,
                    "prediction_digest": digest,
                    "duplicate_of_period": int(first),
                }
            )
    available_length = len(available)
    strategy_ids = [str(entry["strategy"]) for entry in entries]
    record: dict[str, Any] = {
        "period": target,
        "frozen_at": frozen_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        # period_index = 该期在「按时间升序的序列」里的下标 = 策略实际看到的期数
        "period_index": available_length,
        "available_length": available_length,
        "available_first_period": int(min(row["period"] for row in available)),
        "available_last_period": last_available,
        "available_digest": available_digest(available),
        "data_digest": data_digest(available, cfg, strategy_ids),
        "settings": cfg,
        "strategies": entries,
        "prev_hash": str(prev_hash),
        "notes": [
            "本记录在开奖前冻结：available_length = period_index = 策略实际看到的期数，"
            "目标期从不出现在输入里（无前视）。",
            f"可用前缀：第 {int(min(row['period'] for row in available))}…{last_available} 期，"
            f"共 {available_length} 期。",
            "冻结后不可改写；任何事后改动都会被 hash 链与 data_digest 查出。",
        ],
    }
    # 三中三冻结（平码中 ≥3，赔率 600、单注 5 元）：取主策略票面金额最高的前 3 号。
    # 独立观察项，不参与 entries / data_digest / 任何选号或金额逻辑。
    _t3_pairs: list[tuple[int, int]] = []
    for _entry in entries:
        _picks = list(_entry.get("picks") or [])
        _amts = list(_entry.get("amounts") or [])
        if len(_picks) >= 3 and len(_amts) == len(_picks):
            _t3_pairs = sorted(
                ((int(n), int(a)) for n, a in zip(_picks, _amts)),
                key=lambda t: -t[1],
            )[:3]
            break
    if len(_t3_pairs) == 3:
        record["three3"] = {
            "numbers": [n for n, _ in _t3_pairs],
            "unit": 5,
            "odds": 600,
            "cost": 5,
        }

    if duplicates:
        record["notes"].append(
            f"本记录含 {len(duplicates)} 条重复预测（同一策略下与更早期次逐字相同的选号）："
            "已标记 independent=false / duplicate_of_period，计分时不计入有效独立样本。"
        )
    record["record_hash"] = compute_record_hash(record, record["prev_hash"])
    return record


def freeze_periods(
    ledger: Mapping[str, Any],
    draws: Sequence[Mapping[str, Any]],
    periods: Iterable[int],
    *,
    settings: Mapping[str, Any],
    pick_count: int | None = None,
    include_fit_demo: bool = True,
    frozen_at: str | None = None,
    strategies: Iterable[str] | None = None,
) -> dict[str, Any]:
    """冻结若干**尚未开奖**的期，返回追加后的新账本（不改原对象）。

    硬性拒绝（抛错，绝不静默覆盖）：

    - 目标期已开奖 → :class:`LookAheadError`（禁止事后补冻）；
    - 目标期的 ``(期号, 策略)`` 已有记录 → :class:`ImmutabilityError`（append-only）。

    判重口径是 ``(期号, 策略)`` 而不是「期号」：这样可以在**不改动历史记录**的前提下，
    向一个已冻结但还没开奖的期追加一条**只含新策略**的新记录（波动法预登记变体就是这么
    入账的）；但同一策略在同一期绝不允许登记第二次 —— 同一份已开奖前缀只能产出一个预测，
    重复登记只是把同一注下注两次。

    一次传入多期**不会**报错，但会逐期与更早的预测比对：与更早期次**逐字相同**
    的选号会被标记 ``independent=false`` / ``duplicate_of_period``（见
    :func:`prediction_digest`）—— 因为同一份已开奖前缀只能产出一个预测，
    重复登记只是在把同一注下注 k 次，不增加有效独立样本。调用方（CLI）必须
    把这件事**大声**告诉用户；规范做法是一个开奖周期只冻结一期。
    """
    if not draws:
        raise LedgerError("开奖数据为空，无法冻结")
    drawn_periods = {int(draw["period"]) for draw in draws}
    latest_drawn = max(drawn_periods)
    existing_pairs = {
        (int(record["period"]), str(entry["strategy"]))
        for record in ledger.get("records") or []
        for entry in record.get("strategies") or []
    }
    targets = sorted({int(value) for value in periods})
    if not targets:
        raise LedgerError("未指定任何要冻结的期号")
    planned = _planned_strategy_ids(strategies, bool(include_fit_demo))

    for target in targets:
        if target <= latest_drawn:
            raise LookAheadError(
                f"第 {target} 期已开奖（最新已开奖第 {latest_drawn} 期）："
                "禁止事后补冻，只能冻结尚未开奖的期。"
            )
        clashes = [sid for sid in planned if (target, sid) in existing_pairs]
        if clashes:
            raise ImmutabilityError(
                f"第 {target} 期已有这些策略的冻结记录：{clashes}。账本是 append-only："
                "既禁止覆盖，也禁止对同一 (期号, 策略) 重复登记 —— 同一份已开奖前缀"
                "只能产出一个预测，重复登记只是把同一注下注两次，不增加有效独立样本。"
            )

    cfg = clamp_settings(dict(settings))
    count = int(pick_count) if pick_count is not None else int(cfg["pick_count"])
    records = list(ledger.get("records") or [])
    prev_hash = str(records[-1]["record_hash"]) if records else GENESIS_HASH
    # 从已有账本播种「已出现过的预测」：新记录才能被判出「同一注重复登记」。
    # 老记录没有 prediction_digest 字段 → 现算（不改历史记录，链不受影响）。
    seen_predictions = {
        sid: dict(digests)
        for sid, digests in independence_report(ledger)["first_seen"].items()
    }
    for target in targets:
        record = build_record(
            period=target,
            draws=draws,
            settings=cfg,
            pick_count=count,
            include_fit_demo=include_fit_demo,
            prev_hash=prev_hash,
            frozen_at=frozen_at,
            seen_predictions=seen_predictions,
            strategies=strategies,
        )
        records.append(record)
        prev_hash = str(record["record_hash"])
    return {**dict(ledger), "version": LEDGER_VERSION, "records": records}


def next_undrawn_periods(
    draws: Sequence[Mapping[str, Any]],
    count: int,
    *,
    skip_periods: Iterable[int] = (),
) -> list[int]:
    """最新已开奖期之后、且**尚未冻结**的 ``count`` 个期号（按连续期号推进）。

    ``skip_periods``（CLI 传账本里已有的期号）会被跳过。必须这样做，否则
    「每期开奖后再冻结下一期」的规范流程会在下一次调用时撞上「已冻结但还没开奖的
    281 期」而直接报错 —— 那会把用户逼回「一次冻结多期」的老路。
    想显式重冻某个已存在的期号请用 ``--period``（仍然会被 append-only 拒绝）。
    """
    if not draws:
        raise LedgerError("开奖数据为空")
    latest = max(int(draw["period"]) for draw in draws)
    skip = {int(value) for value in skip_periods}
    wanted = max(1, int(count))
    periods: list[int] = []
    candidate = latest
    while len(periods) < wanted:
        candidate += 1
        if candidate not in skip:
            periods.append(candidate)
    return periods


# --------------------------------------------------------------------------- #
# 校验（哈希链 + 数据摘要）
# --------------------------------------------------------------------------- #
def verify_ledger(
    ledger: Mapping[str, Any], draws: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """逐条重算 ``record_hash`` 与 ``data_digest``，返回结构化校验结果。

    两类发现分开报：

    - ``chain_problems``（硬失败）：记录被改写 / 链断裂 / 无前视凭证被破坏；
    - ``data_drift``（提示）：该期的可用前缀与**当前**开奖表已不一致 —— 通常是
      后来纠正 / 补录了历史开奖。账本记录没改，链仍然完整，只是它当时看到的数据
      已经变了。``ok`` 只看链，所以日常纠正不会把账本判死。
    """
    problems: list[str] = []
    chain_problems: list[str] = []
    data_drift: list[str] = []
    if int(ledger.get("version", 0)) != LEDGER_VERSION:
        problems.append(f"账本版本不是 {LEDGER_VERSION}：{ledger.get('version')!r}")
        chain_problems.append(problems[-1])
    if ledger.get("genesis_hash") != GENESIS_HASH:
        problems.append("genesis_hash 与本协议不一致")
        chain_problems.append(problems[-1])

    records = list(ledger.get("records") or [])
    expected_prev = GENESIS_HASH
    details: list[dict[str, Any]] = []
    # 按账本顺序推导的独立性标记（老记录按同一规则现算）—— 用来核对存了标记的记录
    derived_flags = independence_report(ledger)["by_period"]
    for index, record in enumerate(records):
        record_problems: list[str] = []
        record_drift: list[str] = []
        period = int(record.get("period", -1))
        if str(record.get("prev_hash")) != expected_prev:
            record_problems.append("prev_hash 与上一条 record_hash 不一致（链断裂）")
        recomputed = compute_record_hash(record, str(record.get("prev_hash")))
        if str(record.get("record_hash")) != recomputed:
            record_problems.append("record_hash 重算不一致（记录内容被改写）")
        try:
            available = available_rows(int(record["available_last_period"]), draws)
            if len(available) != int(record["available_length"]):
                record_drift.append(
                    f"可用前缀期数不符：账本记 {record['available_length']}，"
                    f"按截止期重算得 {len(available)}（后续补录 / 删除过开奖）"
                )
            if int(record["available_length"]) != int(record["period_index"]):
                record_problems.append("available_length != period_index（无前视凭证被破坏）")
            if available_digest(available) != str(record["available_digest"]):
                record_drift.append("available_digest 重算不一致（当期之后开奖被修正过）")
            if data_digest(
                available,
                record["settings"],
                [str(entry["strategy"]) for entry in record["strategies"]],
            ) != str(record["data_digest"]):
                record_drift.append("data_digest 重算不一致（开奖前缀或配置被修正过）")
            leaked = [int(row["period"]) for row in available if int(row["period"]) >= period]
            if leaked:
                record_problems.append(
                    f"可用前缀包含目标期或更晚的期：{leaked}（前视 / 无未来函数被破坏）"
                )
            for entry in record["strategies"]:
                if entry.get("available_length") not in (None, int(record["available_length"])):
                    record_problems.append(
                        f"策略 {entry.get('strategy')} 的 available_length 与记录不一致"
                    )
            # 预测摘要 / 独立性标记：只核对**存了** 这些字段的记录（新格式）；
            # 历史记录没有这些字段 → 跳过（向后兼容，不改写历史）
            flags = derived_flags.get(period, {})
            for entry in record["strategies"]:
                sid = str(entry.get("strategy"))
                stored_digest = entry.get("prediction_digest")
                if stored_digest:
                    recomputed_digest = entry_prediction_digest(entry, record.get("settings"))
                    if str(stored_digest) != recomputed_digest:
                        record_problems.append(
                            f"策略 {sid} 的 prediction_digest 与选号 / 注码 / 配置不一致"
                            "（预测摘要被改写）"
                        )
                    flag = flags.get(sid) or {}
                    if "independent" in entry and (
                        bool(entry["independent"]) != bool(flag.get("independent"))
                        or entry.get("duplicate_of_period") != flag.get("duplicate_of_period")
                    ):
                        record_problems.append(
                            f"策略 {sid} 的 independent / duplicate_of_period 与按账本"
                            "顺序推导的结果不一致（独立性标记被改写）"
                        )
        except (KeyError, TypeError, ValueError) as exc:
            record_problems.append(f"重算失败：{exc!r}")

        details.append(
            {
                "period": period,
                "record_hash": record.get("record_hash"),
                "ok": not record_problems,
                "problems": [*record_problems, *record_drift],
                "chain_problems": record_problems,
                "data_drift": record_drift,
            }
        )
        problems.extend(f"第 {period} 期：{text}" for text in record_problems)
        problems.extend(f"第 {period} 期：{text}" for text in record_drift)
        chain_problems.extend(f"第 {period} 期：{text}" for text in record_problems)
        data_drift.extend(f"第 {period} 期：{text}" for text in record_drift)
        expected_prev = str(record.get("record_hash"))

    return {
        "ok": not chain_problems,
        "data_status": "OK" if not data_drift else "DRIFT",
        "chain_problems": chain_problems,
        "data_drift": data_drift,
        "version": ledger.get("version"),
        "genesis_hash": GENESIS_HASH,
        "records": len(records),
        "chain_root": expected_prev,
        "problems": problems,
        "details": details,
        "note": (
            "verify 只重算哈希与摘要：链根 / 记录内容 / 开奖前缀 / 配置，任何一处"
            "被事后改动都会在此暴露。"
        ),
    }


# --------------------------------------------------------------------------- #
# 计分
# --------------------------------------------------------------------------- #
def log_loss(probabilities: Mapping[Any, float] | None, actual: int) -> float | None:
    """多分类对数损失 ``−ln p(actual)``（均匀参考 = ln 49）。无概率向量时返回 None。"""
    if not probabilities:
        return None
    value = float(probabilities.get(int(actual), probabilities.get(str(int(actual)), 0.0)))
    if value <= 0.0:
        return None
    return -math.log(value)


def brier_score(probabilities: Mapping[Any, float] | None, actual: int) -> float | None:
    """逐类平均口径的多分类 Brier（均匀参考 = (1/49)(1−1/49)）。"""
    if not probabilities:
        return None
    target = int(actual)
    total = 0.0
    for number in range(NUMBER_MIN, NUMBER_MAX + 1):
        value = float(
            probabilities.get(number, probabilities.get(str(number), 0.0))
        )
        expected = 1.0 if number == target else 0.0
        total += (value - expected) ** 2
    return total / NUMBER_COUNT


def score_entry(entry: Mapping[str, Any], actual: int) -> dict[str, Any]:
    """把一条冻结策略输出与真实开奖比对，产出逐期明细。"""
    picks = [int(number) for number in entry["picks"]]
    amounts = [int(value) for value in entry.get("amounts") or []]
    target = int(actual)
    hit = target in picks
    payout = 0.0
    if hit:
        position = picks.index(target)
        amount = amounts[position] if position < len(amounts) else 0
        payout = float(amount) * float(entry["odds"])
    ranking = entry.get("ranking")
    rank: int | None = None
    if ranking:
        order = [int(number) for number in ranking]
        if target in order:
            rank = order.index(target) + 1
    probabilities = entry.get("probabilities")
    spend = int(entry.get("staked_total") or sum(amounts))
    return {
        "strategy": str(entry["strategy"]),
        "pick_count": int(entry.get("pick_count") or len(picks)),
        "hit": bool(hit),
        "rank": rank,
        "log_loss": log_loss(probabilities, target),
        "brier": brier_score(probabilities, target),
        "spend": spend,
        "return": payout,
        "pnl": payout - spend,
    }


def score_three3(
    ledger: Mapping[str, Any],
    regulars: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """按平码结算账本里的 three3 冻结项（只读，不写回账本）。

    规则：平码 6 个里命中 ≥3 个即中，回 unit × odds（默认 5 元 × 600）。
    与特码票面完全独立，不参与 entries 计分。

    历史期（three3 字段上线前冻结的记录）没有该项，但票面 picks / amounts 已冻结，
    按与冻结时**完全相同**的规则（金额最高的前 3 号）回推，保证口径一致；
    回推期数单独计入 ``derived``，不与真正冻结的期混为一谈。
    """
    by_period: dict[int, set[int]] = {}
    for r in regulars:
        nums = r.get("numbers")
        if nums is None:
            continue
        if isinstance(nums, str):
            nums = [int(x) for x in nums.replace("[", " ").replace("]", " ")
                    .replace("{", " ").replace("}", " ").replace(",", " ").split() if x.isdigit()]
        try:
            by_period[int(r["period"])] = {int(x) for x in list(nums)[:6]}
        except (TypeError, ValueError):
            continue
    cost = pay = 0
    derived = 0
    wins: list[dict[str, Any]] = []
    n = 0
    for rec in ledger.get("records", []):
        t3 = rec.get("three3")
        is_derived = False
        if not isinstance(t3, Mapping):
            t3 = _derive_three3(rec)
            if t3 is None:
                continue
            is_derived = True
        reg = by_period.get(int(rec.get("period", -1)))
        if not reg or len(reg) < 6:
            continue
        nums = [int(x) for x in (t3.get("numbers") or [])]
        if len(nums) < 3:
            continue
        n += 1
        if is_derived:
            derived += 1
        cost += int(t3.get("cost") or 5)
        hit = len(set(nums) & reg)
        if hit >= 3:
            p = int(t3.get("unit") or 5) * int(t3.get("odds") or 600)
            pay += p
            wins.append({"period": int(rec["period"]), "numbers": nums, "hit": hit, "payout": p})
    return {
        "settled": n,
        "derived": derived,
        "hits": len(wins),
        "hit_rate": (len(wins) / n) if n else None,
        "cost": cost,
        "payout": pay,
        "profit": pay - cost,
        "roi": ((pay - cost) / cost) if cost else None,
        "win_periods": wins,
    }


def _derive_three3(record: Mapping[str, Any]) -> dict[str, Any] | None:
    """历史期回推：取该条记录首个够 3 个号的策略票面里金额最高的前 3 号。

    与 :func:`build_record` 冻结 three3 的规则逐字一致；只读派生，不写回账本。
    """
    for entry in record.get("strategies") or []:
        picks = list(entry.get("picks") or [])
        amounts = list(entry.get("amounts") or [])
        if len(picks) < 3 or len(amounts) != len(picks):
            continue
        pairs = sorted(
            ((int(num), int(amount)) for num, amount in zip(picks, amounts)),
            key=lambda pair: -pair[1],
        )[:3]
        return {"numbers": [num for num, _ in pairs], "unit": 5, "odds": 600, "cost": 5}
    return None


def _mean(values: Sequence[float]) -> float | None:
    return (sum(values) / len(values)) if values else None


def _strategy_baseline(rows: Sequence[Mapping[str, Any]]) -> float:
    """该策略的均匀基线命中率 = k/49（k 取该策略自己的注数）。"""
    if not rows:
        return 0.0
    return sum(int(row["pick_count"]) / NUMBER_COUNT for row in rows) / len(rows)


def summarize_entries(
    rows: Sequence[Mapping[str, Any]],
    pending: int,
    *,
    frozen_rows: int | None = None,
    alpha: float = DEFAULT_ALPHA,
    power: float = DEFAULT_POWER,
) -> dict[str, Any]:
    """把一个策略的逐期明细汇成指标块（含均匀参考、二项检验、样本量需求）。

    样本量口径（关键）：

    - ``scored_rows`` = 已计分的**行数**（含重复登记）—— 只用于展示；
    - ``effective_independent_rows`` = 已计分行里 ``prediction_digest`` 去重后的条数
      —— **二项检验 / 命中率 delta / 最小可检测 Δ / 判定全部按它算**；
    - 重复登记的行按 ``DUPLICATE_PREDICTION`` 排除，逐条列在 ``excluded_duplicates``
      里（可见、有理由，绝不静默折叠进统计）；
    - 有效独立样本 < 2 时**不给** p 值 / 判定（``evidence_status`` 说明原因），
      宁可说数据不足，也不给一个用错样本量算出来的 p 值。

    注意：``total_spend`` / ``total_return`` / ``net_pnl`` 记的是**全部已计分行**的
    真实收支（重复登记也是真金白银下注）；去重口径的收支另记在 ``independent_*``。
    """
    scored_rows = len(rows)
    effective_rows, excluded = select_effective_rows(rows)
    effective = len(effective_rows)
    hits = sum(1 for row in effective_rows if row["hit"])
    hit_rate = (hits / effective) if effective else None
    baseline = _strategy_baseline(effective_rows) if effective_rows else None
    ranks = [float(row["rank"]) for row in effective_rows if row["rank"] is not None]
    losses = [float(row["log_loss"]) for row in effective_rows if row["log_loss"] is not None]
    briers = [float(row["brier"]) for row in effective_rows if row["brier"] is not None]
    total_spend = float(sum(int(row["spend"]) for row in rows))
    total_return = float(sum(float(row["return"]) for row in rows))
    independent_spend = float(sum(int(row["spend"]) for row in effective_rows))
    independent_return = float(sum(float(row["return"]) for row in effective_rows))

    if not scored_rows:
        evidence_status = EVIDENCE_STATUS_NO_SCORED_ROWS
    elif effective < 2:
        evidence_status = EVIDENCE_STATUS_SINGLE_ROW
    else:
        evidence_status = EVIDENCE_STATUS_OK

    p_greater: float | None = None
    p_two_sided: float | None = None
    power_block: dict[str, Any] | None = None
    verdict: dict[str, Any] | None = None
    if effective >= 2 and baseline is not None:
        p_greater = A.binomial_tail_p(hits, effective, baseline, alternative="greater")
        p_two_sided = A.binomial_tail_p(hits, effective, baseline, alternative="two-sided")
        power_block = A.minimum_detectable_delta(
            effective, baseline, alpha=alpha, power=power
        )
        difference = (hit_rate - baseline) if hit_rate is not None else None
        standard_error = math.sqrt(baseline * (1.0 - baseline) / effective)
        verdict = A.backtest_verdict_payload(
            evaluated=effective,
            hit_rate=hit_rate,
            baseline=baseline,
            difference=difference,
            standard_error=standard_error,
        )

    notes: list[str] = []
    if excluded:
        notes.append(
            f"有效独立样本 {effective} 条（已计分 {scored_rows} 条）：另 {len(excluded)} 条"
            "与更早的预测逐字相同，按 DUPLICATE_PREDICTION 排除，不计入二项检验 / "
            "最小可检测 delta —— 同一注重复登记不增加统计功效，"
            f"把已计分的 {scored_rows} 当成样本量会高估证据。"
        )
    if evidence_status == EVIDENCE_STATUS_SINGLE_ROW:
        notes.append(
            "只有 1 条有效独立预测：只报观测值（命中率 / 排名 / 收支），"
            "不给 p 值、不给判定 —— 单条观测无法区分随机与优势。"
        )
    elif evidence_status == EVIDENCE_STATUS_NO_SCORED_ROWS:
        notes.append("尚无已开奖的冻结期：全部记 pending，不给 p 值、不给判定。")

    return {
        # --- 样本量三件套（frozen_rows 含待开奖；inference 用 effective_independent_rows）---
        "frozen_rows": int(
            frozen_rows if frozen_rows is not None else scored_rows + int(pending)
        ),
        "scored_rows": scored_rows,
        "effective_independent_rows": effective,
        "inference_sample_size": effective,
        # 兼容字段：evaluated = 已计分行数（**不是**推断样本量）
        "evaluated": scored_rows,
        "pending": int(pending),
        "excluded_duplicates": excluded,
        "evidence_status": evidence_status,
        "hits": hits,
        "hit_rate": hit_rate,
        "mean_rank": _mean(ranks),
        "log_loss": _mean(losses),
        "brier": _mean(briers),
        "total_spend": total_spend,
        "total_return": total_return,
        "net_pnl": total_return - total_spend,
        "independent_spend": independent_spend,
        "independent_return": independent_return,
        "independent_net_pnl": independent_return - independent_spend,
        "baseline_hit_rate": baseline,
        "uniform_reference": {
            "hit_rate": (baseline if baseline is not None else None),
            "mean_rank": UNIFORM_MEAN_RANK,
            "log_loss": UNIFORM_LOG_LOSS,
            "brier": UNIFORM_BRIER,
        },
        # 去重口径 vs 全行口径：两套都给出，避免「把重复当证据」
        "all_rows": {
            "scored_rows": scored_rows,
            "hits": sum(1 for row in rows if row["hit"]),
            "hit_rate": (sum(1 for row in rows if row["hit"]) / scored_rows)
            if scored_rows
            else None,
            "mean_rank": _mean(
                [float(row["rank"]) for row in rows if row["rank"] is not None]
            ),
            "log_loss": _mean(
                [float(row["log_loss"]) for row in rows if row["log_loss"] is not None]
            ),
            "brier": _mean(
                [float(row["brier"]) for row in rows if row["brier"] is not None]
            ),
            "total_spend": total_spend,
            "total_return": total_return,
            "net_pnl": total_return - total_spend,
        },
        "notes": notes,
        "binomial_p_greater": p_greater,
        "binomial_p_two_sided": p_two_sided,
        "power": power_block,
        "verdict": verdict,
        "rows": [dict(row) for row in rows],
    }


def score_ledger(
    ledger: Mapping[str, Any],
    draws: Sequence[Mapping[str, Any]],
    *,
    alpha: float = DEFAULT_ALPHA,
    power: float = DEFAULT_POWER,
) -> dict[str, Any]:
    """对**已开奖**的冻结记录计分；未开奖的期一律记 ``pending``，绝不提前计分。

    每个策略块都会给出 ``frozen_rows`` / ``scored_rows`` / ``effective_independent_rows``
    三个样本量：**推断（二项检验 / delta / 判定）只用 effective_independent_rows**，
    重复登记的预测逐条列在 ``excluded_duplicates``。
    """
    drawn = {int(draw["period"]): int(draw["special_number"]) for draw in draws}
    records = list(ledger.get("records") or [])
    # 独立性标记：新记录用冻结时写死的，历史记录按同一规则现算（不改历史）
    flags_by_period = independence_report(ledger)["by_period"]
    buckets: dict[str, list[dict[str, Any]]] = {}
    pending: dict[str, int] = {}
    frozen: dict[str, int] = {}
    scored_periods: list[int] = []
    pending_periods: list[int] = []

    for record in records:
        period = int(record["period"])
        actual = drawn.get(period)
        flags = flags_by_period.get(period, {})
        for entry in record["strategies"]:
            sid = str(entry["strategy"])
            buckets.setdefault(sid, [])
            pending.setdefault(sid, 0)
            frozen[sid] = frozen.get(sid, 0) + 1
        if actual is None:
            pending_periods.append(period)
            for entry in record["strategies"]:
                pending[str(entry["strategy"])] += 1
            continue
        scored_periods.append(period)
        for entry in record["strategies"]:
            sid = str(entry["strategy"])
            row = score_entry(entry, actual)
            row["period"] = period
            row["actual"] = actual
            flag = flags.get(sid) or {}
            row["prediction_digest"] = str(
                flag.get("prediction_digest")
                or entry_prediction_digest(entry, record.get("settings"))
            )
            row["independent"] = bool(flag.get("independent", True))
            row["duplicate_of_period"] = flag.get("duplicate_of_period")
            row["digest_source"] = str(flag.get("digest_source", DIGEST_SOURCE_DERIVED))
            buckets[sid].append(row)

    strategies: dict[str, Any] = {}
    for sid, rows in buckets.items():
        block = summarize_entries(
            rows,
            pending.get(sid, 0),
            frozen_rows=frozen.get(sid, len(rows) + pending.get(sid, 0)),
            alpha=alpha,
            power=power,
        )
        block["label"] = STRATEGY_LABELS.get(sid, sid)
        strategies[sid] = block

    all_flags = [flag for entries in flags_by_period.values() for flag in entries.values()]
    independent_frozen = sum(1 for flag in all_flags if flag["independent"])
    return {
        "scope": f"本账本已冻结 {len(records)} 期",
        "records": len(records),
        # 同一期可能有多条记录（追加新策略）→ 去重，避免期号重复出现
        "scored_periods": sorted(set(scored_periods)),
        "pending_periods": sorted(set(pending_periods)),
        "drawn_periods": sorted(drawn),
        "strategies": strategies,
        # 账本级样本量：冻结条目（策略×期）里有几条是独立预测、几条是重复登记
        "frozen_rows_total": len(all_flags),
        "independent_rows_frozen": independent_frozen,
        "duplicate_rows_frozen": len(all_flags) - independent_frozen,
        "effective_independent_rows_total": sum(
            block["effective_independent_rows"] for block in strategies.values()
        ),
        "data_status": A.DATA_STATUS_OK if records else A.DATA_STATUS_INSUFFICIENT,
        "data_status_label": (
            A.DATA_STATUS_LABELS[A.DATA_STATUS_OK]
            if records
            else A.DATA_STATUS_LABELS[A.DATA_STATUS_INSUFFICIENT]
        ),
        "notes": [
            "只对已开奖的冻结期计分；未开奖的期记为 pending，绝不用「还没发生」的结果计分。",
            "均匀参考：命中 k/49、平均排名 25.0、log-loss ln 49、Brier (1/49)(1−1/49)；"
            "k 取该策略自己的注数。",
            "样本量口径：二项检验 / 命中率 delta / 最小可检测 delta / 判定只按"
            " effective_independent_rows（prediction_digest 去重后的有效独立样本）计算；"
            "重复登记的行按 DUPLICATE_PREDICTION 排除并逐条列出。",
            "统计只针对本账本已冻结的期，不升格为任何全量 / 市场结论。",
        ],
    }


def status_payload(
    ledger: Mapping[str, Any], draws: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    """进度 + 当前判定 + 完整性：冻结 / 待开奖 / 已计分各多少期。"""
    verification = verify_ledger(ledger, draws)
    scoring = score_ledger(ledger, draws)
    primary = scoring["strategies"].get(STRATEGY_PRODUCTION) or {}
    return {
        **scoring,
        "integrity_ok": verification["ok"],
        "chain_root": verification["chain_root"],
        "integrity_problems": verification["chain_problems"],
        # 开奖被事后纠正过：链仍完整，只是当时看到的前缀与现在不一致
        "data_status": verification["data_status"],
        "data_drift": verification["data_drift"],
        # 真实样本量：raw（冻结条目）vs 有效独立（去重后）—— 让用户随时看到真数字
        "frozen_rows_by_strategy": {
            sid: block["frozen_rows"] for sid, block in scoring["strategies"].items()
        },
        "scored_rows_by_strategy": {
            sid: block["scored_rows"] for sid, block in scoring["strategies"].items()
        },
        "effective_independent_rows_by_strategy": {
            sid: block["effective_independent_rows"]
            for sid, block in scoring["strategies"].items()
        },
        "excluded_duplicates_total": sum(
            len(block["excluded_duplicates"]) for block in scoring["strategies"].values()
        ),
        "verdict": primary.get("verdict"),
        "minimum_detectable_delta": (primary.get("power") or {}).get(
            "minimum_detectable_delta"
        ),
        "required_draws": (primary.get("power") or {}).get("required_draws"),
    }


# --------------------------------------------------------------------------- #
# 回归 / 进度追踪（波动法预登记变体：数字在向基线回归，还是稳住？）
# --------------------------------------------------------------------------- #
CONFIDENCE_LEVEL = 0.95
# 波动法预登记变体的**样本内**成绩（来自 services/wave_study 的预登记评估窗；见
# scripts/wave_dedicated.py study 输出）：主变体 48/180，同网格 max 零分布冠军 51/180。
WAVE_IN_SAMPLE_EVALUATED = 180
WAVE_IN_SAMPLE_PRIMARY_HITS = 48
WAVE_IN_SAMPLE_BEST_HITS = 51
WAVE_IN_SAMPLE_PRIMARY_LABEL = "预登记主变体 engine_component|w30|neutral"
WAVE_IN_SAMPLE_BEST_LABEL = "同网格 max 零分布冠军（合法 p=0.1493，未过显著性）"
# 噪声投影 / 所需期数的默认台阶（0 = 现状；165 = 研究给出的「还要再攒约 5.4 个月」）
WAVE_PROJECTION_HORIZONS: tuple[int, ...] = (0, 165, 355, 1000, 5000)


def hit_rate_confidence_interval(
    hits: int, trials: int, *, confidence: float = CONFIDENCE_LEVEL
) -> dict[str, Any] | None:
    """命中率的置信区间：Wald 正态近似 + Wilson 得分区间（两个都报）。

    Wald：``p̂ ± z·sqrt(p̂(1−p̂)/n)``；小样本 / ``p̂`` 贴边时 Wilson 更稳。``n = 0``
    返回 ``None``（不给 ``[0, 0]`` 这种假区间冒充结论）；``n >= 1`` 且 ``hits = 0``
    时 Wald 会退化成 ``[0, 0]`` —— 这正是必须同时给 Wilson 的原因。
    """
    from statistics import NormalDist

    count = int(trials)
    if count <= 0:
        return None
    hit_count = min(max(0, int(hits)), count)
    rate = hit_count / count
    level = float(confidence)
    z = NormalDist().inv_cdf(1.0 - (1.0 - level) / 2.0)
    standard_error = math.sqrt(max(rate * (1.0 - rate), 0.0) / count)
    wald = {"low": rate - z * standard_error, "high": rate + z * standard_error}
    denominator = 1.0 + z * z / count
    center = (rate + z * z / (2.0 * count)) / denominator
    half = (
        z
        * math.sqrt(
            max(rate * (1.0 - rate) / count + z * z / (4.0 * count * count), 0.0)
        )
        / denominator
    )
    wilson = {"low": center - half, "high": center + half}
    return {
        "level": level,
        "z": z,
        "hits": hit_count,
        "trials": count,
        "hit_rate": rate,
        "standard_error": standard_error,
        "wald": wald,
        "wilson": wilson,
    }


def wave_noise_projection(
    evaluated: int,
    hits: int,
    *,
    horizons: Sequence[int] = WAVE_PROJECTION_HORIZONS,
    label: str = "",
) -> dict[str, Any]:
    """「如果这条成绩是噪声」的累计命中率投影（复用 ``wave_study.regression_path``）。

    ``cumulative_rate_if_noise = (hits + M·p0) / (evaluated + M)``：观测到的偏离会被
    逐步稀释回基线 ``p0 = 10/49``。若真有优势，它才会稳在观测值附近不再回归。
    """
    from services import wave_study as WS

    regression = WS.regression_path(
        int(evaluated), int(hits), horizons=tuple(int(value) for value in horizons)
    )
    return {
        "label": label,
        "baseline_rate": float(WS.WAVE_BASELINE_RATE),
        "evaluated": int(evaluated),
        "hits": int(hits),
        "observed_rate": (int(hits) / int(evaluated)) if int(evaluated) > 0 else None,
        "rows": list(regression.get("rows") or []),
        "reused_function": "services.wave_study.regression_path",
        "data_status": regression.get("data_status"),
        "data_status_label": regression.get("data_status_label"),
    }


def wave_draws_needed(
    evaluated: int,
    hits: int,
    *,
    extra_draws_per_day: float = 1.0,
) -> dict[str, Any]:
    """「要多少期才能定论」的算术（复用 ``wave_study.power_and_verdict``，含每步公式）。

    ``targets`` 里每一步都带 ``arithmetic``（两比例公式逐项展开），所以「+6.26pp → 345 期」
    这类数字不是拍脑袋，而是可以直接核对的一行算术。
    """
    from services import wave_study as WS

    power = WS.power_and_verdict(
        int(evaluated), int(hits), extra_per_day=float(extra_draws_per_day)
    )
    return {
        **power,
        "reused_function": "services.wave_study.power_and_verdict",
    }


def regression_payload(
    ledger: Mapping[str, Any],
    draws: Sequence[Mapping[str, Any]],
    *,
    alpha: float = DEFAULT_ALPHA,
    power: float = DEFAULT_POWER,
    confidence: float = CONFIDENCE_LEVEL,
    horizons: Sequence[int] = WAVE_PROJECTION_HORIZONS,
) -> dict[str, Any]:
    """回归 / 进度追踪：波动法预登记变体是在向基线回归，还是稳住？

    口径与 :func:`score_ledger` 完全一致（**pending 绝不参与统计**；推断只用
    ``effective_independent_rows``）；额外给出每策略的命中率置信区间、与基线的差值及其
    标准误、Holm 校正后的 p，以及波动法专属的「噪声投影 + 所需期数」。
    """
    from services import wave_study as WS

    verification = verify_ledger(ledger, draws)
    scoring = score_ledger(ledger, draws, alpha=alpha, power=power)
    baseline = float(WS.WAVE_BASELINE_RATE)  # 10/49 = 0.2040816...

    strategies: dict[str, Any] = {}
    pvalue_sids: list[str] = []
    pvalues: list[float] = []
    for sid, block in scoring["strategies"].items():
        trials = int(block["effective_independent_rows"])
        hits = int(block["hits"])
        baseline_rate = block["baseline_hit_rate"]
        difference = (
            (float(block["hit_rate"]) - float(baseline_rate))
            if block["hit_rate"] is not None and baseline_rate is not None
            else None
        )
        standard_error = (
            math.sqrt(float(baseline_rate) * (1.0 - float(baseline_rate)) / trials)
            if trials > 0 and baseline_rate is not None
            else None
        )
        strategies[sid] = {
            "label": block.get("label"),
            "frozen_rows": int(block["frozen_rows"]),
            "scored_rows": int(block["scored_rows"]),
            "effective_independent_rows": trials,
            "pending": int(block["pending"]),
            "excluded_duplicates": len(block["excluded_duplicates"]),
            "hits": hits,
            "hit_rate": block["hit_rate"],
            "confidence_interval": hit_rate_confidence_interval(
                hits, trials, confidence=confidence
            ),
            "baseline_hit_rate": baseline_rate,
            "difference_vs_baseline": difference,
            "difference_standard_error": standard_error,
            "difference_in_standard_errors": (
                (difference / standard_error)
                if difference is not None and standard_error
                else None
            ),
            "binomial_p_greater": block["binomial_p_greater"],
            "binomial_p_two_sided": block["binomial_p_two_sided"],
            "minimum_detectable_delta": (block.get("power") or {}).get(
                "minimum_detectable_delta"
            ),
            "evidence_status": block["evidence_status"],
        }
        if block["binomial_p_greater"] is not None:
            pvalue_sids.append(sid)
            pvalues.append(float(block["binomial_p_greater"]))

    holm = A.holm_adjusted_p(pvalues, alpha=float(alpha))
    for index, sid in enumerate(pvalue_sids):
        adjusted = float(holm["adjusted"][index])
        strategies[sid]["p_holm_adjusted"] = adjusted
        strategies[sid]["survives_holm"] = bool(adjusted <= float(alpha))

    wave = strategies.get(STRATEGY_WAVE) or {}
    wave_trials = int(wave.get("effective_independent_rows") or 0)
    wave_hits = int(wave.get("hits") or 0)

    wave_block = {
        "strategy": STRATEGY_WAVE,
        "variant_id": WS.PRIMARY_VARIANT_ID,
        "baseline_hit_rate": baseline,
        "in_sample": {
            "evaluated": WAVE_IN_SAMPLE_EVALUATED,
            "primary": {
                "label": WAVE_IN_SAMPLE_PRIMARY_LABEL,
                "hits": WAVE_IN_SAMPLE_PRIMARY_HITS,
                "hit_rate": WAVE_IN_SAMPLE_PRIMARY_HITS / WAVE_IN_SAMPLE_EVALUATED,
            },
            "best_variant": {
                "label": WAVE_IN_SAMPLE_BEST_LABEL,
                "hits": WAVE_IN_SAMPLE_BEST_HITS,
                "hit_rate": WAVE_IN_SAMPLE_BEST_HITS / WAVE_IN_SAMPLE_EVALUATED,
            },
            "note": (
                "样本内成绩来自 services/wave_study 的预登记评估窗（210 期里跳过最早 30 期、"
                "在最后 180 期上评估）：主变体 26.67%（48 次），网格冠军 28.33%（51 次）。"
                "两者都没通过合法尺度（同网格 max 零分布 p=0.1493 / Holm），所以本账本要盯的"
                "就是它们会不会向 20.41%（10/49）回归。"
            ),
        },
        "ledger": wave,
        "noise_projection": {
            "in_sample_primary": wave_noise_projection(
                WAVE_IN_SAMPLE_EVALUATED,
                WAVE_IN_SAMPLE_PRIMARY_HITS,
                horizons=horizons,
                label="若 26.67%（主变体）是噪声",
            ),
            "in_sample_best_variant": wave_noise_projection(
                WAVE_IN_SAMPLE_EVALUATED,
                WAVE_IN_SAMPLE_BEST_HITS,
                horizons=horizons,
                label="若 28.33%（网格冠军）是噪声",
            ),
            "ledger": (
                wave_noise_projection(
                    wave_trials,
                    wave_hits,
                    horizons=horizons,
                    label="若本账本已计分成绩是噪声",
                )
                if wave_trials > 0
                else None
            ),
        },
        "draws_needed": wave_draws_needed(
            WAVE_IN_SAMPLE_EVALUATED, WAVE_IN_SAMPLE_PRIMARY_HITS
        ),
        "evidence_note": (
            "什么才算证据：累计已计分（有效独立）期数追上「所需期数」台阶，并且命中率仍"
            "显著高于 10/49。在那之前，无论多少期命中高低，都只能报 noise —— pending 期"
            "永远不参与统计。"
        ),
    }

    return {
        "scope": scoring["scope"],
        "records": scoring["records"],
        "scored_periods": scoring["scored_periods"],
        "pending_periods": scoring["pending_periods"],
        "integrity_ok": verification["ok"],
        "chain_root": verification["chain_root"],
        "integrity_problems": verification["problems"],
        "baseline_hit_rate": baseline,
        "alpha": float(alpha),
        "power": float(power),
        "confidence_level": float(confidence),
        "strategies": strategies,
        "holm": {
            "family_size": len(pvalues),
            "alpha": float(alpha),
            "bonferroni_threshold": holm["bonferroni_threshold"],
            "min_p_adjusted": (min(holm["adjusted"]) if holm["adjusted"] else None),
            "survivor_count": int(holm["significant_count"]),
            "tested_strategies": list(pvalue_sids),
            "reused_function": "services.analytics.holm_adjusted_p",
        },
        "wave": wave_block,
        "notes": [
            "只统计已开奖的冻结期；未开奖的期一律 pending，绝不参与任何统计"
            "（命中 / 置信区间 / p 值）。",
            "推断只用 effective_independent_rows（prediction_digest 去重后的有效独立样本）；"
            "重复登记的行按 DUPLICATE_PREDICTION 排除。",
            "p 值复用 services.analytics.binomial_tail_p，Holm 校正复用 holm_adjusted_p，"
            "所需期数 / 噪声投影复用 services.wave_study 的功效助手 —— 不另起一套算法。",
            "统计只针对本账本已冻结的期，不升格为任何全量 / 市场结论。",
        ],
    }
