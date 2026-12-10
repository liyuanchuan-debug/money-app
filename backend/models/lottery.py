from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from services.lottery import (
    AMOUNT_UNIT_MAX,
    AMOUNT_UNIT_MIN,
    AVOID_COLD_DAYS_MAX,
    AVOID_COLD_DAYS_MIN,
    LATTICE_WINDOW_MAX,
    LATTICE_WINDOW_MIN,
    MAX_OUTSIDE_RECENT_ZODIACS_MAX,
    MAX_OUTSIDE_RECENT_ZODIACS_MIN,
    MAX_PICK_ZODIACS_MAX,
    MAX_PICK_ZODIACS_MIN,
    MODE_PATTERN,
    NUMBER_MAX,
    NUMBER_MIN,
    ODDS_MAX,
    ODDS_MIN,
    PICK_COUNT_MAX,
    PICK_COUNT_MIN,
    PICK_SAMPLING_PATTERN,
    PICK_STRATEGY_PATTERN,
    RECENT_ZODIAC_LIMIT_MAX,
    RECENT_ZODIAC_LIMIT_MIN,
    ROLE_WEIGHT_MAX,
    ROLE_WEIGHT_MIN,
    SOFT_WEIGHT_MAX,
    SOFT_WEIGHT_MIN,
    STALE_PERIODS_MAX,
    STALE_PERIODS_MIN,
    TOTAL_AMOUNT_MAX,
    TOTAL_AMOUNT_MIN,
    TREND_BIAS_PATTERN,
    TREND_WINDOW_MAX,
    TREND_WINDOW_MIN,
    WAVE_ALLOC_PATTERN,
)


class SettingsOut(BaseModel):
    small_max: int
    normal_max: int
    # 预算真值：所有模式都从它取预算
    total_amount: int
    # 金额最小单位（注码粒度：所有模式下各注金额必须是它的正整数倍）
    amount_unit: int
    # 只读派生（deprecated）：最大投注换单位后按注数均分再 × unit，不是输入真值
    bet_unit: int
    mode: str
    pick_count: int
    # 档位尖刀：10 / 15 / 20；只在 mode=ladder 时决定第一注主攻金额
    stake_top: int = 10
    # 特码兑付倍数（用户设定；默认 47）
    odds: float
    # 避开重肖：True=候选池排除最新同肖；默认 False
    exclude_repeat_zodiac: bool
    # 连续两期同号/同肖：True=本期预测剔除该生肖整组；默认 True
    exclude_streak2: bool = True
    # 逆向博弈叠加：True=引擎票上重排 10/5/3 并微调换号；默认 True
    reverse_game_enabled: bool = True
    # 近期生肖规则：True=启用核心集 + 肖外配额；默认 True
    restrict_recent_zodiacs: bool
    # 近期生肖核心集个数（1..12）；默认 6
    recent_zodiac_limit: int
    # 核心集外最多允许几个号（0=硬收窄池；默认 2）
    max_outside_recent_zodiacs: int
    # 单票生肖跨度：True=本期预测码最多覆盖 max_pick_zodiacs 个生肖；默认 True
    restrict_pick_zodiacs: bool
    # 单票最多几个不重复生肖（1..12）；默认 4
    max_pick_zodiacs: int
    # 上期出过的号（重号）是否保留在候选池：True=不避开、只降权（默认）
    include_repeat_number: bool
    # 三类软降权权重（0..1；1.0 = 不降权）
    repeat_number_weight: float
    repeat_zodiac_weight: float
    # 冷号口径：样本内最近 N 期未出现过即降权
    stale_periods: int
    stale_weight: float
    # 预测波动线 + 号码点阵（参与选号）
    lattice_enabled: bool
    lattice_window: int
    # 角色金额配额（均注模式）：主推 : 次选 : 防守，默认 3:2:1
    role_w_primary: float
    role_w_secondary: float
    role_w_defense: float
    # 近期走势加权：英文枚举 neutral|hot|cold|mid
    trend_bias: str
    # 近窗期数；0=全部样本
    trend_window: int
    # 避冷权重：True=距上次出现超过 avoid_cold_days 天的号权重递减、金额递减；默认 True
    avoid_cold_enabled: bool
    # 避冷阈值（自然日）：距上次出现 ≤ 该值不惩罚；默认 60，范围 1..999
    avoid_cold_days: int
    # 选号策略：wave_round|score_top
    pick_strategy: str
    # 波动桶注数分配：balanced=非空桶均分（默认）；drain=旧逐桶取满
    wave_alloc: str
    # 桶内取号方式：seeded_random=期号种子随机加权抽样（默认）；ranked=旧确定性按名次
    pick_sampling: str
    score_w_focus: float
    score_w_mid: float
    score_w_omit: float
    score_w_diff: float
    # 只读派生字段：恒等于 normal_max + 1，不接受外部写入
    big_min: int


class SettingsPatch(BaseModel):
    small_max: int | None = Field(default=None, ge=0, le=NUMBER_MAX)
    normal_max: int | None = Field(default=None, ge=0, le=NUMBER_MAX)
    total_amount: int | None = Field(
        default=None, ge=TOTAL_AMOUNT_MIN, le=TOTAL_AMOUNT_MAX
    )
    amount_unit: int | None = Field(
        default=None, ge=AMOUNT_UNIT_MIN, le=AMOUNT_UNIT_MAX
    )
    # 已降级为派生值：这里**仍然接收**（向后兼容老调用方，避免 422），但不会生效/落库
    bet_unit: int | None = Field(
        default=None, ge=1, le=10000, description="只读派生值，接收但忽略"
    )
    pick_count: int | None = Field(
        default=None, ge=PICK_COUNT_MIN, le=PICK_COUNT_MAX
    )
    odds: float | None = Field(
        default=None,
        ge=ODDS_MIN,
        le=ODDS_MAX,
        description="特码兑付倍数（用户设定，默认 47）",
    )
    mode: str | None = Field(default=None, pattern=MODE_PATTERN)
    stake_top: int | None = Field(
        default=None, description="档位尖刀金额，只允许 10 / 15 / 20"
    )
    exclude_repeat_zodiac: bool | None = Field(
        default=None, description="True=避开最新一期同肖；默认 False"
    )
    exclude_streak2: bool | None = Field(
        default=None,
        description="True=最近两期已同号/同肖则本期剔除该生肖整组；默认 True",
    )
    reverse_game_enabled: bool | None = Field(
        default=None,
        description="True=逆向博弈叠加：引擎票上重排档位/微调换号；默认 True",
    )
    restrict_recent_zodiacs: bool | None = Field(
        default=None,
        description="True=启用近期生肖核心集 + 肖外配额；默认 True",
    )
    recent_zodiac_limit: int | None = Field(
        default=None,
        ge=RECENT_ZODIAC_LIMIT_MIN,
        le=RECENT_ZODIAC_LIMIT_MAX,
        description="近期生肖核心集个数（1..12）；默认 6",
    )
    max_outside_recent_zodiacs: int | None = Field(
        default=None,
        ge=MAX_OUTSIDE_RECENT_ZODIACS_MIN,
        le=MAX_OUTSIDE_RECENT_ZODIACS_MAX,
        description="核心集外最多允许几个号（0=硬收窄池；默认 2）",
    )
    restrict_pick_zodiacs: bool | None = Field(
        default=None,
        description="True=单票最多覆盖 max_pick_zodiacs 个生肖；默认 True",
    )
    max_pick_zodiacs: int | None = Field(
        default=None,
        ge=MAX_PICK_ZODIACS_MIN,
        le=MAX_PICK_ZODIACS_MAX,
        description="单票最多几个不重复生肖（1..12）；默认 4",
    )
    include_repeat_number: bool | None = Field(
        default=None,
        description="True=上期出过的号保留在候选池（只降权、不避开）；默认 True",
    )
    repeat_number_weight: float | None = Field(
        default=None,
        ge=SOFT_WEIGHT_MIN,
        le=SOFT_WEIGHT_MAX,
        description="重号（上期特码本身）降权系数，默认 0.5；1.0=不降权",
    )
    repeat_zodiac_weight: float | None = Field(
        default=None,
        ge=SOFT_WEIGHT_MIN,
        le=SOFT_WEIGHT_MAX,
        description="同肖（与上期同肖、非重号）降权系数，默认 0.8；1.0=不降权",
    )
    stale_periods: int | None = Field(
        default=None,
        ge=STALE_PERIODS_MIN,
        le=STALE_PERIODS_MAX,
        description="冷号口径：样本内最近 N 期未出现过即算冷号，默认 60",
    )
    stale_weight: float | None = Field(
        default=None,
        ge=SOFT_WEIGHT_MIN,
        le=SOFT_WEIGHT_MAX,
        description="冷号降权系数，默认 0.3；1.0=不降权",
    )
    lattice_enabled: bool | None = Field(
        default=None,
        description="True=启用预测波动线号码点阵（带内优先取号）；默认 True",
    )
    lattice_window: int | None = Field(
        default=None,
        ge=LATTICE_WINDOW_MIN,
        le=LATTICE_WINDOW_MAX,
        description="预测波动线的取样期数（0=本池全部），默认 30",
    )
    role_w_primary: float | None = Field(
        default=None,
        ge=ROLE_WEIGHT_MIN,
        le=ROLE_WEIGHT_MAX,
        description="均注模式下主推组的金额配额权重，默认 3",
    )
    role_w_secondary: float | None = Field(
        default=None,
        ge=ROLE_WEIGHT_MIN,
        le=ROLE_WEIGHT_MAX,
        description="均注模式下次选组的金额配额权重，默认 2",
    )
    role_w_defense: float | None = Field(
        default=None,
        ge=ROLE_WEIGHT_MIN,
        le=ROLE_WEIGHT_MAX,
        description="均注模式下防守组的金额配额权重，默认 1（配额最低）",
    )
    trend_bias: str | None = Field(default=None, pattern=TREND_BIAS_PATTERN)
    trend_window: int | None = Field(
        default=None, ge=TREND_WINDOW_MIN, le=TREND_WINDOW_MAX
    )
    avoid_cold_enabled: bool | None = Field(
        default=None, description="True=开启避冷权重（距上次出现越久金额越低）；默认 True"
    )
    avoid_cold_days: int | None = Field(
        default=None,
        ge=AVOID_COLD_DAYS_MIN,
        le=AVOID_COLD_DAYS_MAX,
        description="避冷阈值（自然日），默认 60",
    )
    pick_strategy: str | None = Field(
        default=None,
        pattern=PICK_STRATEGY_PATTERN,
        description="wave_round=波动轮取；score_top=打分Top-N对照Δ",
    )
    wave_alloc: str | None = Field(
        default=None,
        pattern=WAVE_ALLOC_PATTERN,
        description=(
            "波动桶注数分配：balanced=非空波动桶均分（默认，防「一坨」）；"
            "drain=旧行为（按小→常→大逐桶取满，号码会挤在同一连续区段）"
        ),
    )
    pick_sampling: str | None = Field(
        default=None,
        pattern=PICK_SAMPLING_PATTERN,
        description=(
            "桶内取号方式：seeded_random=期号种子随机加权抽样（默认，同期可复现）；"
            "ranked=旧行为（按池内确定性名次取号）"
        ),
    )
    score_w_focus: float | None = Field(default=None, ge=-5, le=5)
    score_w_mid: float | None = Field(default=None, ge=-5, le=5)
    score_w_omit: float | None = Field(default=None, ge=-5, le=5)
    score_w_diff: float | None = Field(default=None, ge=-5, le=5)
    # 注意：不声明 big_min，PUT 时请求体里的 big_min 会被 Pydantic 忽略


class HistoryRecordOut(BaseModel):
    """历史序列中的一期（数据源 = 开奖总表 draws）。

    兼容旧前端：``number`` 仍是字段名，值取 ``draws.special_number``；
    另附上 ``draw_date`` / ``period`` 便于展示真实期号与日期。
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    number: int
    created_at: datetime
    draw_date: date | None = None
    period: int | None = None
    wave_type: str | None = None
    wave_label: str | None = None
    diff: int | None = None


class RecommendRequest(BaseModel):
    mode: str | None = Field(default=None, pattern=MODE_PATTERN)
    number: int | None = Field(
        default=None, ge=NUMBER_MIN, le=NUMBER_MAX, description="临时指定最新号，不落库"
    )
    # 临场预览用的覆盖项（不落库）：留空则用当前用户的配置
    total_amount: int | None = Field(
        default=None, ge=TOTAL_AMOUNT_MIN, le=TOTAL_AMOUNT_MAX
    )
    amount_unit: int | None = Field(
        default=None, ge=AMOUNT_UNIT_MIN, le=AMOUNT_UNIT_MAX
    )
    # 临场注数（不落库）：波浪买入法页直接改注数；落库默认仍走 settings.pick_count
    bet_count: int | None = Field(
        default=None,
        ge=PICK_COUNT_MIN,
        le=PICK_COUNT_MAX,
        description="临场注数覆盖；写入 settings.pick_count 仅本请求生效",
    )
    # 随机分配的重掷种子：不传时由「期」+ 参数确定性派生（同期重算结果一致）
    amount_seed: int | str | None = Field(
        default=None, description="random 模式的重掷种子（小整数 / 字符串）"
    )
    # 桶内抽样换批：0/缺省 = 同期默认样本；≥1 = 显式换一批号码（不落库）
    pick_seed: int | None = Field(
        default=None,
        ge=0,
        le=10_000,
        description="seeded_random 换批序号；0/缺省保持同期默认同号",
    )
    # 走势加权临场预览（不落库）
    trend_bias: str | None = Field(default=None, pattern=TREND_BIAS_PATTERN)
    trend_window: int | None = Field(
        default=None, ge=TREND_WINDOW_MIN, le=TREND_WINDOW_MAX
    )
    stake_top: int | None = Field(
        default=None, description="临场尖刀金额，只允许 10 / 15 / 20；不落库"
    )
    # 双极轮动支持 8 / 12 / 16 / 24 码；历史 6 码快照仍可由 PnL 结算。
    pattern_mode: str | None = Field(
        default="8码模式",
        pattern=r"^(8|12|16|24)(码(模式)?)?$",
        description="推荐阵型：8、12、16 或 24 码",
    )
    # 选号策略：polar 两极轮动 / aggro 激进活跃 / baseline 当前引擎
    strategy: str | None = Field(
        default=None,
        pattern=r"^(polar|aggro|baseline)$",
        description="选号策略：polar(默认ROI最高) / aggro(命中率高) / baseline(保守)",
    )
