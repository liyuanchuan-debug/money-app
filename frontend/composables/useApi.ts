import { withApiCache } from '~/utils/apiCache'

export interface LotterySettings {
  small_max: number
  normal_max: number
  /** 最大投注金额：**唯一的预算真值**，所有模式都从它取预算 */
  total_amount: number
  /** 金额最小单位（注码粒度）：所有模式下各注金额必须是它的正整数倍（默认 5） */
  amount_unit: number
  /** 只读派生（deprecated）：均分后再向下对齐到 amount_unit；不可写 */
  bet_unit: number
  mode: string
  pick_count: number
  /** 档位尖刀金额：10 / 15 / 20 */
  stake_top?: number
  /** 特码兑付倍数（用户设定；默认 47，不是收益承诺） */
  odds: number
  /** 避开重肖：true=候选池排除最新同肖；默认 false */
  exclude_repeat_zodiac: boolean
  /**
   * 连续两期同号/同肖：true=本期预测剔除该生肖整组（默认 true）。
   * 例：46→34 同肖已连两期 → 10/22/34/46 不进本期预测号。
   */
  exclude_streak2: boolean
  /**
   * 逆向博弈叠加：true=引擎票上按温号/预字/事不过三重排 10/5/3（默认 true）。
   * 样本内档位偏好，不承诺命中率。
   */
  reverse_game_enabled: boolean
  /**
   * 近期生肖规则：true=启用核心集（最新 N 肖）+ 肖外配额；默认 true。
   */
  restrict_recent_zodiacs: boolean
  /** 近期生肖核心集个数（1..12）；默认 6 */
  recent_zodiac_limit: number
  /** 核心集外最多允许几个号（0=硬收窄池；默认 2） */
  max_outside_recent_zodiacs: number
  /** 单票生肖跨度：true=本期预测码最多覆盖 max_pick_zodiacs 个生肖；默认 true */
  restrict_pick_zodiacs: boolean
  /** 单票最多几个不重复生肖（1..12）；默认 4 */
  max_pick_zodiacs: number
  /**
   * 上期出过的号（重号）是否保留在候选池：true=不避开、只降权（默认）。
   * false 才是旧的「排除上期特码本身」。
   */
  include_repeat_number: boolean
  /** 重号（上期特码本身）降权系数：0..1，1.0=不降权；默认 0.5 */
  repeat_number_weight: number
  /** 同肖（与上期同肖、非重号）降权系数：默认 0.8 */
  repeat_zodiac_weight: number
  /** 冷号口径：样本内最近 N 期未出现过即算冷号；默认 60（按**期数**，不是自然日） */
  stale_periods: number
  /** 冷号降权系数：默认 0.3 */
  stale_weight: number
  /** 预测波动线 + 号码点阵：true=带内优先取号（默认 false） */
  lattice_enabled: boolean
  /** 预测波动线取样期数（0=本池全部）；默认 30 */
  lattice_window: number
  /**
   * 特码拐点支撑/压力偏好：true=把特码当走势找局部高低点，抽样抬权（默认 true）。
   * 只改相对权重，不硬塞、不承诺命中率。
   */
  pivot_prefer_enabled: boolean
  /** 拐点左右各看几期（1..5）；默认 1=三期 K 线转向 */
  pivot_span: number
  /** 只在最近多少期内找拐点并抬权（10..100）；默认 60 */
  pivot_lookback: number
  /** 均注模式角色配额：主推组权重；默认 3 */
  role_w_primary: number
  /** 均注模式角色配额：次选组权重；默认 2 */
  role_w_secondary: number
  /** 均注模式角色配额：防守组权重；默认 1（配额最低） */
  role_w_defense: number
  /**
   * 近期走势加权：neutral|hot|cold|mid。
   * 已停用为选择权重：读取侧恒按 neutral 选号；键仍可保存，仅影响走势分布参考展示。
   */
  trend_bias: TrendBias
  /** 近窗期数；0=全部样本；默认 20；仅影响走势分布参考展示 */
  trend_window: number
  /**
   * 避冷加权：True=距上次出现超过 avoid_cold_days 天的号权重递减、金额递减；
   * 默认 True（旧后端缺字段时同样按开启处理）。
   */
  avoid_cold_enabled: boolean
  /** 避冷阈值（自然日）：距上次出现 ≤ 该值不惩罚；默认 60，范围 1..999 */
  avoid_cold_days: number
  /**
   * 选号策略：wave_round=波动轮取（默认）；score_top=打分 Top-N（样本内对照Δ）。
   * 不是「提高命中率」承诺。
   */
  pick_strategy?: 'wave_round' | 'score_top'
  /**
   * 波动桶注数分配（仅作用于点阵关闭的波动轮取路径）：
   * balanced=非空波动桶均分 + 桶内最远点优先（默认，避免号码挤在同一连续区段）；
   * drain=旧行为（按小→常→大逐桶取满）。
   * 只改下注形状，不改命中概率 / 期望值。
   */
  wave_alloc?: 'balanced' | 'drain'
  /**
   * 桶内取号方式（英文枚举）：
   * seeded_random=期号种子随机加权抽样（默认，同一期可复现）；
   * ranked=旧口径（按池内确定性名次取号）。
   * 只改「抽哪些号」，不改命中概率 / 期望值（任意 10 个不同号命中率恒为 10/49）。
   */
  pick_sampling?: 'seeded_random' | 'ranked'
  score_w_focus?: number
  score_w_mid?: number
  score_w_omit?: number
  score_w_diff?: number
  /** 只读派生字段：恒为 normal_max + 1 */
  big_min: number
}

/** PUT /api/settings 的**可写**字段（bet_unit / big_min 是只读派生值，不在此列） */
export interface LotterySettingsPatch {
  small_max?: number
  normal_max?: number
  total_amount?: number
  amount_unit?: number
  mode?: ChipMode
  pick_count?: number
  /** 档位尖刀金额：10 / 15 / 20 */
  stake_top?: number
  odds?: number
  exclude_repeat_zodiac?: boolean
  exclude_streak2?: boolean
  reverse_game_enabled?: boolean
  restrict_recent_zodiacs?: boolean
  recent_zodiac_limit?: number
  max_outside_recent_zodiacs?: number
  restrict_pick_zodiacs?: boolean
  max_pick_zodiacs?: number
  include_repeat_number?: boolean
  repeat_number_weight?: number
  repeat_zodiac_weight?: number
  stale_periods?: number
  stale_weight?: number
  lattice_enabled?: boolean
  lattice_window?: number
  pivot_prefer_enabled?: boolean
  pivot_span?: number
  pivot_lookback?: number
  /** 均注模式角色配额：主推 : 次选 : 防守（默认 3:2:1，防守最低） */
  role_w_primary?: number
  role_w_secondary?: number
  role_w_defense?: number
  trend_bias?: TrendBias
  trend_window?: number
  avoid_cold_enabled?: boolean
  avoid_cold_days?: number
  pick_strategy?: 'wave_round' | 'score_top'
  wave_alloc?: 'balanced' | 'drain'
  pick_sampling?: 'seeded_random' | 'ranked'
  score_w_focus?: number
  score_w_mid?: number
  score_w_omit?: number
  score_w_diff?: number
}

export interface Pick {
  number: number
  diff: number
  wave_type: 'small' | 'normal' | 'big'
  wave_label: string
  role: 'primary' | 'secondary' | 'defense'
  role_label: string
  amount: number
  /** 基础平推固定5元；重炮额外加注后，amount 为两者合计。 */
  base_amount?: number
  add_amount?: number
  heavy_label?: '' | '绝杀主攻' | '极寒接力' | '同尾奇兵' | '明牌妖王'
  /** AI 给这一注的推荐理由（可选） */
  reason?: string
  /** 连升三期软约束：该号大于最新值、已降权但仍入选，需手动确认 */
  trend_warn?: boolean
  /** 避热肖软约束：该号属于近10期最热生肖、已降权但仍入选 */
  hot_zodiac_warn?: boolean
  is_repeat_zodiac: boolean
  /** 上期出过的号（重号）：不避开、只降权，命中时前端标「重号」 */
  is_repeat_number?: boolean
  /** 是否落在「最新 N 肖」核心集之外（近期生肖规则关闭时恒 false） */
  is_outside_recent_zodiac?: boolean
  /** 冷号：本池样本内最近 stale_periods 期没出现过（降权，不排除） */
  is_stale?: boolean
  /** 本池样本内距最近一次出现的**期数**（0=最新一期就是它；null=样本内从未出现） */
  periods_since_last?: number | null
  /** 三类软降权相乘后的权重（1.0=未降权） */
  soft_weight?: number
  /** 降权原因：repeat_number | repeat_zodiac | stale */
  soft_reasons?: string[]
  /** 该注是否被软降权压低金额 */
  soft_penalized?: boolean
  /** 号码点阵权重：1.0=落在预测波动带内；带外按距离衰减 */
  lattice_weight?: number
  /** 该注是否落在预测波动带内 */
  in_lattice_band?: boolean
  /** 是否特码序列上的局部高低点（支撑或压力） */
  is_price_pivot?: boolean
  /** 局部低点（支撑） */
  is_pivot_support?: boolean
  /** 局部高点（压力） */
  is_pivot_resistance?: boolean
  /** 拐点抽样抬权倍数（关闭偏好时恒 1） */
  pivot_weight?: number
  /** 逆向博弈标签英文码：preview | ultra_hot | ultra_cold | warm_blind | active_cold | other */
  reverse_tag?: string
  reverse_tag_label?: string
  /**
   * 号码 → 生肖的固定映射（英文码 + 汉字标签），随农历年（春节）轮转。
   * 与 `latest_zodiac` 指向同一组号码（农历年只决定这一组叫什么名字）。
   * null = 后端拿不到开奖参照日 / 参照日不在已知农历年表内 —— 不猜年份，前端照实留空。
   */
  zodiac?: string | null
  zodiac_label?: string | null
  /** 近窗内出现次数（走势加权依据） */
  trend_count?: number
  trend_note?: string
  /**
   * 距本池样本内最近一次出现的自然日数（后端 compute_days_since_last）。
   * null = 本池样本内从未出现（按最冷处理，不编造天数）。
   */
  days_since_last?: number | null
  /** 该注是否被避冷加权压低（只降不升；关闭避冷时恒为 false） */
  avoid_cold_penalized?: boolean
  /** 避冷加权（1.0=不惩罚；越久越低；样本内未出现为 0） */
  avoid_cold_weight?: number
}

export interface TrendNumberStat {
  number: number
  count: number
  rate: number
  diff?: number
  /**
   * 近窗 count=0 时附带：距样本内最近一次出现的自然日数。
   * null = 本池样本内从未出现（前端写「样本内未出现」，勿编造）。
   */
  days_since_last?: number | null
}

export interface TrendWaveRoles {
  type: string
  label: string
  primary: TrendNumberStat[]
  secondary: TrendNumberStat[]
  defense: TrendNumberStat[]
}

export interface TrendDistributions {
  window: number
  used_window: number
  bias: TrendBias | string
  bias_label: string
  rule: string
  waves: Record<string, TrendWaveRoles>
}

/** 角色配额的三个分组（与后端 ``ROLE_ORDER`` 一致：主推 / 次选 / 防守） */
type RoleQuotaKey = 'primary' | 'secondary' | 'defense'

export interface HeavyPick {
  number: number
  label: '绝杀主攻' | '极寒接力' | '同尾奇兵' | '明牌妖王'
  zodiac: string
  base_amount: number
  add_amount: number
  amount: number
  reason: string
}

export interface RecommendResult {
  /**
   * 出票状态（英文枚举）：
   * - `ok` = 正常出票；
   * - `no_ticket` = **零注**：预算连 1 个注码单位都覆盖不了（例如最大投注金额 50 元、
   *   金额最小单位 100 元），此时后端不再抛 500，而是如实返回零注 + 原因，
   *   `picks` 为空、`staked_total` 为 0。
   *
   * 老后端不返回该字段（视为 `ok`）。展示时请配合 `reason_message`，不要自己重算预算口径。
   */
  status?: 'ok' | 'no_ticket'
  /** `no_ticket` 时的机器可读原因码（英文枚举，如 `BUDGET_TOO_SMALL_FOR_ONE_UNIT`）；正常出票为 `null` */
  reason_code?: string | null
  /** `no_ticket` 时的中文说明（正常出票为 `null`），可直接展示给用户 */
  reason_message?: string | null
  /** 换批序号：0=首屏默认样本；点生成后累加 */
  pick_seed?: number
  /** AI 盘面判定（顺热期/极寒期/能量透支变盘期） */
  market_judgment?: string
  /** AI 逆向逻辑简述（一句话说明主攻为什么选这个） */
  logic_brief?: string
  /** 同肖优选对比（同肖出现 2 注时，后端逐条解释落选/入选原因） */
  same_zodiac_comparison?: string[]
  /** AI 生成实际尝试次数（含铁律校验重试） */
  ai_attempts?: number
  /** AI 生成过程中被铁律校验拦截的违规记录（如有） */
  ai_violations?: string[]
  /** 完整提示词（系统规则 + 本期数据），供一键复制手动喂给 AI 复核 */
  ai_context?: string
  /** 连黑提醒（只告警不拦功能）：连续未命中超过 3 把时给出建议解冻时间 */
  fuse_alert?: { streak: number; unlock_at: string } | null
  /** 最新 6 肖（最近 6 期开奖去重后的生肖种群，AI 输入数据） */
  zodiac_6_recent?: Array<{
    animal: string
    code: string
    numbers: number[]
    trigger_number?: number
  }>
  /** 极寒号（>80天未出现的号码 + 遗漏天数，AI 输入数据） */
  extreme_cold?: Array<{ number: number; days: number }>
  latest: number
  latest_zodiac: number[]
  /**
   * 「最新同肖」这一组的生肖（与 `latest_zodiac` 恒为同一组号码）；
   * null = 农历年未知（参照日缺失或不在已知表内）。
   */
  latest_zodiac_code?: string | null
  latest_zodiac_label?: string | null
  /** 生肖口径溯源：参照日 = 本池最新一期开奖日（YYYY-MM-DD）与其农历年；未知时 null */
  zodiac_date?: string | null
  zodiac_year?: number | null
  previous: number | null
  prev_wave: { number: number; diff: number; type: string; label: string } | null
  settings: LotterySettings
  mode: string
  mode_label: string
  /** 双极轮动阵型：8码 / 12码 / 16码 / 24码 */
  pattern_mode?: string
  pattern_label?: string
  final_codes?: number[]
  active_pool?: number[]
  warm_pool?: number[]
  extreme_pool?: number[]
  banned_codes?: number[]
  heavy_picks?: HeavyPick[]
  heavy_copy_text?: string
  /** 当前选号策略：polar / aggro / baseline（生产默认 aggro） */
  strategy?: string
  strategy_display?: string
  /** 后端检测到的庄家手法（8 种） */
  detected_patterns?: Array<{
    code: string
    name: string
    description: string
    multiplier: number
    hit_rate: number
    roi: number
  }>
  /** 建议加注倍数（0 = 空仓，5 = 极加注） */
  multiplier?: number
  /** 三档决策："5× 极加注" / "空仓（强制拦截）" / "1× 标准注" 等 —— 后端新字段 */
  action?: string
  /** 状态徽章："🔥 MAX BULL" / "🛑 BLOCK" / "⭐ LIGHT BULL" 等 —— 后端新字段 */
  badge?: string
  /** 徽章颜色：emerald / amber / red / neutral —— 后端新字段 */
  badge_color?: string
  /** 是否建议拦截（系统强制空仓场景） */
  blocked?: boolean
  /** 拦截原因（中文，直接展示给用户） */
  block_reason?: string
  /** 实盘执行建议：bet = 建议执行，skip = 建议跳过 */
  bet_advice?: string
  /** 执行建议标签（"建议执行" / "建议跳过"） */
  bet_advice_label?: string
  /** 执行建议依据（中文说明） */
  bet_advice_reason?: string
  /** 连升三期趋势软约束是否触发 */
  trend_flag?: boolean
  /** 趋势分界值：大于该值的号码已被降权 */
  trend_cap?: number | null
  /** 趋势提示文案（含手动确认提醒） */
  trend_note?: string
  /** 避热肖：近10期最热生肖名称 */
  hot_zodiac_label?: string
  /** 避热肖：该生肖对应的号码（已降权） */
  hot_zodiac_numbers?: number[]
  /** 避热肖提示文案 */
  hot_zodiac_note?: string
  /** 同尾降权：上期尾数（该尾号码已降权） */
  tail_avoid?: number | null
  /** 本期阵型及各档位号码（老后端可能缺该字段） */
  formation?: {
    pattern_mode: string
    pattern: string
    tiers: Record<string, { amount: number; count: number; numbers: number[] }>
  }
  /** 选号策略（英文枚举 `wave_round` | `score_top`）；只增不改，老后端可能缺该字段 */
  pick_strategy?: string
  /** `pick_strategy` 的中文名（如「波动轮取（旧）」） */
  pick_strategy_label?: string
  /**
   * 角色配额（主推 / 次选 / 防守）本次的资金分配摘要。
   * `applied=false` 表示本次预算没有余量可分配（刚好等于「每注最低 × 注数」），
   * 三组金额不会有差异 —— 这是如实披露，不是分配失败。
   */
  role_quota?: {
    mode: string
    applied: boolean
    /** 三个分组的权重 */
    weights: Record<RoleQuotaKey, number>
    /** 三个分组的中文名 */
    labels: Record<RoleQuotaKey, string>
    /** 三个分组实际分到的金额合计 */
    totals: Record<RoleQuotaKey, number>
    /** 三个分组实际拿到的注数 */
    counts: Record<RoleQuotaKey, number>
  }
  /** 派生展示（deprecated）：均分后向下对齐到 amount_unit */
  bet_unit: number
  total_amount: number
  /** 本次分配使用的金额最小单位（注码粒度） */
  amount_unit: number
  /** 实际分配到各注的合计（避冷加权压低后可能 < total_amount） */
  staked_total?: number
  /**
   * 出现热度硬排除（已停用）：`applied` 恒为 false，不再因近窗未出现而剔除号码。
   * 字段保留仅为兼容旧前端。
   */
  heat_absent?: {
    window: number
    applied: boolean
    excluded_count: number
    excluded_numbers: number[]
  }
  /** 避冷加权本次生效摘要（只增不改；penalized_picks=0 表示未压低任何注） */
  avoid_cold?: {
    enabled: boolean
    /** 避冷阈值（自然日） */
    days: number
    /** 保本金额 = 1 个金额最小单位 */
    cap_amount: number
    penalized_picks: number
    budget_total: number
    /** 被避冷省下、未再分配的金额 */
    reduced_total: number
  }
  /** 三类软降权（重号 / 同肖 / 冷号）本次生效摘要（只增不改） */
  soft_weights?: {
    repeat_number_weight: number
    repeat_zodiac_weight: number
    stale_periods: number
    stale_weight: number
    /** 每注最低金额（元） */
    min_bet_amount: number
    penalized_picks: number
    /** 被软降权省下、未再分配的金额 */
    reduced_total: number
    repeat_number_picks: number[]
    repeat_zodiac_picks: number[]
    stale_picks: number[]
  }
  /** 预测波动线 + 号码点阵（参与选号：带内优先） */
  lattice?: {
    enabled: boolean
    window: number
    /** 预测波动线：中心=中位数、带宽=P25~P75；样本不足两对差值为 null */
    band: {
      window: number
      used_window: number
      samples: number
      center: number
      center_number: number
      low: number
      high: number
      wave_type: 'small' | 'normal' | 'big'
      wave_label: string
      small_max: number
      normal_max: number
      rule: string
    } | null
    /** 带内取号的主要波动桶；无预测时为 null */
    primary_wave?: 'small' | 'normal' | 'big' | null
    primary_wave_label?: string | null
    /** 1..49 号码点阵 */
    numbers: Array<{
      number: number
      diff: number
      wave_type: 'small' | 'normal' | 'big'
      wave_label: string
      lattice_weight: number
      in_band: boolean
      is_latest: boolean
    }>
    /** 本池 walk-forward：实开落在当时预测带的命中统计 */
    hit_stats?: LatticeBandHitStatsPayload | null
  }
  /**
   * 逆向博弈叠加摘要（默认开；开启后重排 10/5/3）。
   * direction: follow | reverse；不承诺命中率。
   */
  reverse_game?: {
    enabled: boolean
    applied: boolean
    direction: 'follow' | 'reverse' | string | null
    direction_label: string | null
    zodiac_streak?: number
    hot_zodiac_group?: number | null
    /** 近窗高频旺肖 */
    wang_zodiac?: boolean
    wang_zodiac_group?: number | null
    wang_hits?: number
    /** 宏观：hot=热盘最新N肖 / cold=冷盘非最新N肖 / mixed */
    macro_zone?: 'hot' | 'cold' | 'mixed' | string
    macro_zone_label?: string | null
    macro_streak?: number
    /** 定盘：hot=顺热 | cold=顺冷 */
    prefer_zone?: 'hot' | 'cold' | string
    prefer_label?: string | null
    hot_zodiac_groups?: number[]
    preview_numbers?: number[]
    tip_numbers?: number[]
    mid_numbers?: number[]
    defense_numbers?: number[]
    /** 本期防守号（原号或同肖号），仅 3 元 */
    repeat_guard_number?: number | null
    /** repeat_number=防重号 | repeat_zodiac=防重肖 | cold_relay=极寒接力 */
    prev_guard_kind?: 'repeat_number' | 'repeat_zodiac' | 'cold_relay' | string | null
    prev_guard_label?: string | null
    /** 上期原号开出前是否极寒破局（遗漏>80） */
    cold_break?: boolean
    /** 从最新期往前连续极寒开出期数 */
    cold_streak?: number
    /** 连续 3 期极寒 → 强制顺热变盘 */
    cold_triple?: boolean
    /** 连三变盘时锁定的 10 元活跃号 */
    hot_tip_lock?: number[]
    /** 遗漏>120 降到 3 元的极品极寒 */
    shatter_cold_number?: number | null
    latest_pre_omit_days?: number | null
    /** 同肖次级极寒（80-100），进 5 元中坚或 3 元防守 */
    cold_relay_number?: number | null
    /** 次级极寒实际档位金额：5 或 3 */
    cold_relay_amount?: number | null
    /** 换批序号：0=首屏默认样本；点生成后累加 */
    pick_batch?: number
    zodiac_count?: number
    zodiac_cap?: number
    same_zodiac_peak?: number
    same_zodiac_max?: number
    dead_slot_count?: number
    dead_slot_max?: number
    /** 上期生肖组；(n-1)%12 */
    prev_zodiac_group?: number | null
    prev_zodiac_max?: number
    prev_zodiac_count?: number
    /** 若选防重肖，则为该同肖号；选防重号时为 null */
    same_zodiac_cold_partner?: number | null
    comeback_number?: number | null
    replaced_numbers?: number[]
    tier_counts?: { tip10: number; mid5: number; def3: number }
    rule?: string
  }
  /**
   * 特码拐点支撑/压力摘要（抽样偏好；scores 不回传）。
   * 支撑 = 局部低点，压力 = 局部高点；只抬权重，不硬塞。
   */
  price_pivots?: {
    enabled: boolean
    span: number
    /** 近窗回看期数（默认 60）；更早拐点不优先 */
    lookback: number
    sample_size: number
    support: Array<{ number: number; count: number; periods_ago?: number }>
    resistance: Array<{ number: number; count: number; periods_ago?: number }>
    preferred_numbers: number[]
    boost: number
    recency_boost?: number
    rule: string
  }
  /**
   * 三中三：从本期预测带内选 3 组、每组 3 个号（纯展示）。
   * status 英文枚举：ok | insufficient | disabled；汉字只在 status_label / note。
   */
  triple_sets?: {
    status: 'ok' | 'insufficient' | 'disabled' | string
    status_label: string
    band_count: number
    /** 带内不足 9 个号时组间允许复用 */
    reuse: boolean
    sets: Array<{
      index: number
      numbers: number[]
    }>
    note: string
  }
  focus_order: Array<{ type: string; label: string }>
  picks: Pick[]
  missing_waves: Array<{ type: string; label: string; note: string }>
  notes: string[]
  copy_text: string
  trend_window?: number
  trend_bias?: TrendBias | string
  trend_bias_label?: string
  number_frequency?: TrendNumberStat[]
  trend_distributions?: TrendDistributions
  /** 本次推荐按模拟买入自动采用后的快照摘要（假设号码预览时没有） */
  adopted_round?: {
    id?: number
    period: number
    pattern_mode?: string
    pattern_label?: string
    status: string
    /** 英文枚举：SIMULATED | REAL | SKIPPED（当前默认 SIMULATED） */
    stake_mode?: string
    cost: number
    odds: number
    hit?: boolean | null
    payout?: number
    profit?: number | null
  }
}

/**
 * 出票单（选号工具）—— 字段与后端 ``services/pick_ticket.py`` 的 ``ROW_FIELDS`` 一一对应。
 *
 * **这一层交付什么**：纪律与花费控制、号码卫生标记、覆盖透明、留痕复现、
 * 以及诚实的风险披露。它**不**交付「更容易中奖」：``claim`` 恒为 ``NO_EDGE``，
 * 任何地方都不许把这些号码包装成预测结果。
 */
export interface TicketPick {
  number: number
  /** 该注实际投注金额（元）：恒为 amount_unit 的正整数倍且 ≥ 每注最低金额 */
  amount: number
  /** 英文枚举 primary | secondary | defense */
  role: 'primary' | 'secondary' | 'defense' | null
  role_label: string | null
  /** 英文枚举 small | normal | big */
  wave_type: 'small' | 'normal' | 'big' | null
  wave_label: string | null
  /** |本期号 − 上期号| */
  diff: number | null
  zodiac: string | null
  zodiac_label: string | null
  trend_count: number
  days_since_last: number | null
  periods_since_last: number | null
  is_repeat_number: boolean
  is_repeat_zodiac: boolean
  is_stale: boolean
  /** 三类软降权相乘后的权重（1.0 = 未降权） */
  soft_weight: number
  /** 英文枚举 repeat_number | repeat_zodiac | stale */
  soft_reasons: string[]
  soft_penalized: boolean
  /** 这一注的金额是否**确实**被压低（受每注最低金额保护时会是 false） */
  amount_reduced: boolean
  lattice_weight: number
  in_lattice_band: boolean
  avoid_cold_penalized: boolean
  avoid_cold_weight: number
}

/** 出票单预算块：`staked + unspent === requested`，省下的钱**不补给**其它注 */
export interface TicketBudget {
  requested: number
  staked: number
  unspent: number
  currency: string
  /** 注码粒度（元） */
  amount_unit: number
  min_bet_amount: number
  per_pick_min_respected: boolean
  within_budget: boolean
  note: string
}

/** 覆盖报告：本票覆盖了 49 个号里的哪些、分布在哪些桶 */
export interface TicketCoverage {
  numbers: number[]
  covered_count: number
  total_numbers: number
  uncovered_count: number
  candidate_pool_size: number
  candidate_pool_numbers: number[]
  excluded_numbers: number[]
  picks_within_candidate_pool: number[]
  candidate_pool_note: string
  zodiac: Array<{ group: number; code: string | null; label: string | null; count: number }>
  big_small: { big_min: number; big: number; small: number }
  odd_even: { odd: number; even: number }
  tail_digit: Array<{ digit: number; count: number }>
}

/** 样本内走步回测摘要（只描述本池已导入的样本，不升格为任何全量结论） */
export interface TicketInSample {
  data_status: string
  hits: number
  evaluated: number
  hit_rate: number | null
  random_baseline_hit_rate: number | null
  p_value: number | null
  /** 英文枚举 ok | noise | insufficient … */
  verdict: string
  verdict_label: string
  verdict_text: string
  within_noise: boolean
  power: Record<string, unknown> | null
  max_dry_streak_periods: number
  max_dry_streak_end_period: number | null
  note: string
}

/** 诚实页脚：真实期望值 + 随机基线 + 本票结果分布（这一块是**功能**，不是免责声明） */
export interface TicketHonest {
  /** 机器可读标记，恒为 'NO_EDGE'：任何下游层都不得把它当预测包装 */
  claim: string
  claim_label: string
  odds: number
  odds_note: string
  /** 每投注 100 元的期望盈亏（本游戏 = −4.0816） */
  ev_per_100: number
  ev_note: string
  expected_return: number
  expected_loss_for_this_ticket: number
  stake_total: number
  /** 随机基线 = 注数 / 49 */
  baseline_hit_rate: number | null
  baseline_note: string
  hit_distribution: {
    kind: string
    p_zero_hits: number | null
    p_at_least_one_hit: number | null
    note: string
  }
  in_sample: TicketInSample
}

/** 一张完整的出票单（`POST /api/pick/ticket` 返回体） */
export interface PickTicket {
  ticket_version: number
  /** 恒为 'NO_EDGE' */
  claim: string
  claim_label: string
  /**
   * 出票状态（英文枚举）：
   * - `ok` = 正常出票；
   * - `no_ticket` = **零注**：预算连 1 个注码单位都覆盖不了，本次不出票
   *   （`picks` 为空、`budget.staked = 0`）。后端不再抛 500，而是如实返回原因。
   *
   * 老后端不返回该字段（视为 `ok`）。
   */
  status?: 'ok' | 'no_ticket'
  /** `no_ticket` 时的机器可读原因码（英文枚举，如 `BUDGET_TOO_SMALL_FOR_ONE_UNIT`）；正常出票为 `null` */
  reason_code?: string | null
  /** `no_ticket` 时的中文说明（正常出票为 `null`），可直接展示给用户 */
  reason_message?: string | null
  scope: string
  data: {
    data_status: string
    draws_used: number
    latest_number: number
    latest_period: number | null
    latest_draw_date: string
    previous_number: number | null
    target_period: number
    target_period_note: string
  }
  /** 英文枚举 engine_picks | engine_ranking */
  selection: string
  selection_label: string
  seed: {
    value: number | string | null
    key: string
    batch: number
    reproducible: boolean
    note: string
  }
  mode: string
  mode_label: string
  settings: Record<string, unknown> & { odds: number; amount_unit: number }
  focus_order: Array<{ type: string; label: string }>
  prev_wave: { number: number; diff: number; type: string; label: string } | null
  picks: TicketPick[]
  amounts: number[]
  budget: TicketBudget
  coverage: TicketCoverage
  honest: TicketHonest
  notes: string[]
  ranking_size?: number
  /** 内容摘要（sha256 前 32 位）：同 seed + 同数据 + 同设置 ⇒ 同一个 id */
  ticket_id: string
  /** 可直接粘贴到任何地方的纯文本出票单 */
  ticket_text: string
}

/** `POST /api/pick/ticket` 请求体：出票形状 + 号码卫生开关（都不落库） */
export interface PickTicketPayload {
  budget?: number
  pick_count?: number
  mode?: ChipMode
  seed?: number | string
  include_repeat_number?: boolean
  exclude_repeat_zodiac?: boolean
  stale_weight?: number
  lattice_enabled?: boolean
}

/** `POST /api/pick/simulate` 返回体：等概率假设下的结果分布与期望亏损 */
export interface TicketSimulation {
  claim: string
  periods: number
  orders: number
  stake_total: number
  odds: number
  hit_rate_per_period: number | null
  p_at_least_one_hit_period: number
  p_no_hit_in_periods: number
  hit_periods_mean: number
  hit_periods_sd: number
  expected_staked: number
  expected_profit: number
  expected_loss: number
  profit_sd: number
  profit_p05: number
  profit_p95: number
  p_profit_positive_normal_approx: number | null
  per_pick: Array<{ number: number; amount: number; profit_if_hit: number }>
  net_positive_picks: number
  note: string
}

/** 前瞻验证账本状态（账本模块不可用时 `available=false` + `reason`） */
export interface LedgerStatus {
  available: boolean
  reason?: string | null
  ledger_path?: string | null
  records?: number
  scored_periods?: number[]
  pending_periods?: number[]
  integrity_ok?: boolean
  chain_root?: string
  verdict?: unknown
  note?: string
}

/** 逐期冻结明细里的一条策略输出（票面 / 建议 / 命中） */
export interface LedgerRecordStrategy {
  strategy: string
  label: string
  pick_count: number
  picks: number[]
  amounts: number[]
  bet_advice?: string | null
  bet_advice_label?: string | null
  /** 未开奖时为空：账本只对已开奖的期计分 */
  hit?: boolean | null
  spend?: number | null
  return?: number | null
}

/** 逐期冻结明细（GET /api/pick/ledger/records） */
export interface LedgerRecord {
  period: number
  frozen_at?: string | null
  actual?: number | null
  scored: boolean
  strategies: LedgerRecordStrategy[]
}

export interface LedgerRecordsResult {
  available: boolean
  reason?: string | null
  records: LedgerRecord[]
}

/** 精准算号（实验）单条候选：固定规则的落点，不参与投注 */
export interface PrecisionSignal {
  rule: string
  /** 细分标识（如「急涨整吐」「急涨半吐」），缺省时按 rule 显示 */
  tag?: string
  number: number
  reason: string
  hit?: boolean | null
}

export interface PrecisionRecord {
  period: number
  actual?: number | null
  signals: PrecisionSignal[]
}

export interface PrecisionResult {
  next_period: number | null
  signals: PrecisionSignal[]
  stats: {
    periods: number
    period_hits: number
    period_rate: number | null
    rules: Array<{ rule: string; attempts: number; hits: number; rate: number | null }>
  }
  recent: PrecisionRecord[]
  rules: { repeat_window: number; min_step: number; step_lookback: number; match_tolerance: number }
}

/** 规律信号扫描：50 条结构性规律的候选号 + 全量普查效力；只作人工参考 */
export interface SignalScanStats {
  n: number
  hits: number
  rate: number
  base: number
  lift: number
  z: number
}

export interface SignalScanItem {
  key: string
  label: string
  family: string
  numbers: number[]
  in_ticket: boolean[]
  tier: 'positive' | 'neutral' | 'negative'
  /** 是否进入综合分（样本 ≥50 且确认正收益） */
  scored: boolean
  stats: SignalScanStats | null
}

export interface SignalScanNumber {
  number: number
  gap: number
  score: number
  signals: string[]
  in_ticket: boolean
}

export interface SignalScanForwardRecord {
  period: number
  numbers: number[]
  actual: number | null
  hit: boolean | null
  settled: boolean
}

export interface SignalScanForward {
  periods: number
  hits: number
  rate: number | null
  base: number
  lift: number | null
  z: number | null
  pending: number
  empty: number
  recent: SignalScanForwardRecord[]
}

export interface SignalScanResult {
  data_status: 'OK' | 'INSUFFICIENT'
  target_period: number
  signals: SignalScanItem[]
  numbers: SignalScanNumber[]
  /** 全池综合前 5 */
  top: SignalScanNumber[]
  /** 排除 21–69 死区后的综合前 3 */
  top_nodead: SignalScanNumber[]
  counts: {
    total: number
    triggered: number
    scored: number
    positive: number
    negative: number
  }
  /** 前向记账：每期冻结综合前 3，开奖后自动结算 */
  forward?: SignalScanForward
  caveat: string
}

/** 本期变化层：和上期比变了什么（档位 / 票面 / 信号 / 连开链）；只读 */
export interface TicketDeltaResult {
  status: 'OK' | 'INSUFFICIENT'
  target_period: number
  stake: {
    now: '5x' | '1.5x' | 'skip'
    prev: '5x' | '1.5x' | 'skip'
    label_now: string
    label_prev: string
    changed: boolean
  }
  ticket: {
    added: number[]
    removed: number[]
    kept: number
    size: number
  }
  signals: {
    now: number
    prev: number
    fresh: string[]
    gone: string[]
  }
  band: {
    now: 'active' | 'dead' | 'cold'
    label: string
    streak: number
    switched: boolean
    run_start: number | null
    gap: number
  }
  note: string
}

/** 票面号码连推期数：当前票面的号连续出现了多少期（含本期）；只读展示 */
export interface TicketStreakResult {
  target_period: number | null
  streaks: Record<string, number>
  max: number
  lookback: number
  note: string
}

/** 单挑号（手动摇号）：一路收敛打分选出的唯一号码，只作人工参考 */
export interface SinglePickCandidate {
  number: number
  score: number
  sources: string[]
  rules: string[]
  omission: number | null
}

export interface SinglePickRecord {
  period: number
  number: number | null
  score: number
  sources: string[]
  candidates: SinglePickCandidate[]
  band: [number, number] | null
  pullback: string[]
  actual: number | null
  settled: boolean
  hit: boolean | null
  frozen_at?: string
  already?: boolean
}

export interface SinglePickResult {
  next_period: number | null
  picked: SinglePickRecord | null
  preview: {
    number: number | null
    score: number
    sources: string[]
    candidates: SinglePickCandidate[]
    band: [number, number] | null
    pullback: string[]
    step?: number
    note?: string
  } | null
  stats: {
    periods: number
    hits: number
    rate: number | null
    baseline: number
    pending: number
  }
  recent: SinglePickRecord[]
}

/** 人工加号位：人手动填的号（不进入系统票面，只记账） */
export interface ManualSlotEntry {
  number: number
  amount: number
  note?: string
}

export interface ManualSlotRecord {
  period: number
  base_period?: number | null
  frozen_at?: string
  entries: ManualSlotEntry[]
  total: number
  actual: number | null
  settled: boolean
  hit: boolean | null
  hits: string[]
  payout: number | null
  net: number | null
  already?: boolean
}

export interface ManualSlotsResult {
  next_period: number | null
  picked: ManualSlotRecord | null
  stats: {
    periods: number
    codes: number
    hits: number
    rate: number | null
    baseline: number
    stake: number
    payout: number
    net: number
    roi: number | null
    period_hits: number
    pending: number
  }
  recent: ManualSlotRecord[]
  limits: {
    max_slots: number
    main_amount: number
    backup_amount: number
    total_max: number
    odds: number
  }
}

/** `POST /api/pick/freeze` 回执（append-only 冻结，冻结后不可改写） */
export interface FreezeResult {
  ok: boolean
  period: number
  record_hash: string
  prev_hash: string
  available_length: number
  period_index: number
  strategies: string[]
  records_total: number
  ledger_path: string
  note: string
}

/**
 * 筹码模式。取值必须与后端 ``services/lottery.py`` 的 ``MODE_EVEN`` /
 * ``MODE_WEIGHTED`` / ``MODE_SINGLE`` / ``MODE_RANDOM`` 一致
 * （``PUT /api/settings`` 与 ``POST /api/recommend`` 都按 `^(even|weighted|single|random)$` 校验）。
 */
export type ChipMode = 'even' | 'weighted' | 'single' | 'random' | 'ladder'

/** 走势加权偏好；与后端 TREND_BIAS_* 一致 */
export type TrendBias = 'neutral' | 'hot' | 'cold' | 'mid'

export interface ChipModeOption {
  value: ChipMode
  label: string
}

export interface TrendBiasOption {
  value: TrendBias
  label: string
}

/**
 * 波动桶注数分配；与后端 ``WAVE_ALLOC_*`` 一致。
 * - ``balanced``（默认）：非空波动桶均分注数 + 桶内「离已选号码最远优先」；
 * - ``drain``（旧）：按小→常→大逐桶取满，号码容易挤在同一个连续区段。
 * 只改下注形状，不改命中概率 / 期望值（任意 10 个不同号命中率恒为 10/49）。
 */
export type WaveAlloc = 'balanced' | 'drain'

export interface WaveAllocOption {
  value: WaveAlloc
  label: string
}

/** 波动桶注数分配取值表（设置页持久化）；默认 balanced */
export const WAVE_ALLOC_OPTIONS: WaveAllocOption[] = [
  { value: 'balanced', label: '均衡分散' },
  { value: 'drain', label: '逐桶取满（旧）' },
]

/**
 * 桶内取号方式；与后端 ``PICK_SAMPLING_*`` 一致。
 * - ``seeded_random``（默认）：在 balanced 配额内按点阵概率做**期号种子随机**
 *   加权抽样（同一期 + 同一组设置 → 逐字节一致；换期 → 换样本）；
 * - ``ranked``（旧）：按池内确定性名次取号，供历史审计快照复现。
 * 只改「抽哪些号」，不改命中概率 / 期望值。
 */
export type PickSampling = 'seeded_random' | 'ranked'

export interface PickSamplingOption {
  value: PickSampling
  label: string
}

/** 桶内取号方式取值表（设置页持久化）；默认 seeded_random */
export const PICK_SAMPLING_OPTIONS: PickSamplingOption[] = [
  { value: 'seeded_random', label: '种子随机' },
  { value: 'ranked', label: '按名次（旧）' },
]

/**
 * 筹码模式的唯一取值表（默认值在「设置」页持久化，临场切换在「波浪买入法」页）。
 * 只放 value + 汉字 label，两个页面共用同一份，避免取值漂移。
 */
export const CHIP_MODE_OPTIONS: ChipModeOption[] = [
  { value: 'even', label: '均注' },
  { value: 'weighted', label: '侧重' },
  { value: 'single', label: '单挑' },
  { value: 'random', label: '随机分配' },
  { value: 'ladder', label: '档位' },
]

/**
 * 均注金额预览（与后端 ``distribute_units_by_role`` 同源）：
 * 1）每注保底 1 个单位（= 每注最低金额），预算覆盖不了的尾注不输出；
 * 2）余量按**角色**权重分给 主推 / 次选 / 防守 三组，组内再均分。
 *
 * ``weights`` 缺省或三项相同 = 旧的严格均分（与 ``_distribute_units_even`` 一致）：
 * 例：total=50 / unit=5 / count=6 → ``[10, 10, 10, 10, 5, 5]``。
 */
export function previewEvenAmounts(
  total: number,
  count: number,
  unit: number,
  weights?: { primary: number, secondary: number, defense: number },
): number[] {
  const u = Math.max(1, Math.floor(Number(unit) || 1))
  const n = Math.max(1, Math.floor(Number(count) || 1))
  const unitsTotal = Math.floor(Math.max(0, Number(total) || 0) / u)
  if (unitsTotal <= 0) return []
  const noteCount = Math.min(n, unitsTotal)

  const w = weights ?? {
    primary: ROLE_WEIGHT_PRIMARY_DEFAULT,
    secondary: ROLE_WEIGHT_SECONDARY_DEFAULT,
    defense: ROLE_WEIGHT_DEFENSE_DEFAULT,
  }
  const uniform = w.primary === w.secondary && w.secondary === w.defense
  if (uniform) {
    return evenUnits(unitsTotal, noteCount).map(part => part * u)
  }

  // 角色顺位与后端 assign_roles 一致：首位主推，其后「次选 → 防守」交替
  const roles: string[] = Array.from({ length: noteCount }, (_, i) =>
    i === 0 ? 'primary' : i % 2 === 1 ? 'secondary' : 'defense',
  )
  const groupOrder: string[] = []
  const members: Record<string, number[]> = {}
  roles.forEach((role, index) => {
    if (!members[role]) {
      members[role] = []
      groupOrder.push(role)
    }
    members[role].push(index)
  })

  const extra = unitsTotal - noteCount
  const groupWeights = groupOrder.map(
    role => Math.max(0, (w as Record<string, number>)[role] ?? ROLE_WEIGHT_MIN),
  )
  const totalWeight = groupWeights.reduce((sum, value) => sum + value, 0)

  let shares: number[]
  if (totalWeight <= 0) {
    shares = evenUnits(extra, groupOrder.length)
  }
  else {
    const quotas = groupWeights.map(weight => (extra * weight) / totalWeight)
    shares = quotas.map(quota => Math.floor(quota))
    let leftover = extra - shares.reduce((sum, value) => sum + value, 0)
    const order = quotas
      .map((quota, i) => ({ i, frac: quota - Math.floor(quota) }))
      .sort((a, b) => (b.frac - a.frac) || (a.i - b.i))
    for (const { i } of order) {
      if (leftover <= 0) break
      shares[i] += 1
      leftover -= 1
    }
  }

  const noteUnits = Array.from({ length: noteCount }, () => 1)
  groupOrder.forEach((role, groupIndex) => {
    const group = members[role]
    const parts = evenUnits(group.length + shares[groupIndex], group.length)
    group.forEach((noteIndex, i) => {
      noteUnits[noteIndex] = parts[i]
    })
  })
  return noteUnits.map(part => part * u)
}

/** 把 ``units`` 个筹码尽量均分到 ``count`` 注；余数逐个补给前 rem 注（后端同源） */
function evenUnits(units: number, count: number): number[] {
  const noteCount = Math.min(Math.max(0, count), Math.max(0, units))
  if (noteCount <= 0) return []
  const base = Math.floor(units / noteCount)
  const rem = units % noteCount
  return Array.from({ length: noteCount }, (_, i) => base + (i < rem ? 1 : 0))
}

/** 走势加权取值表（已停用为选择权重；仅影响走势分布参考展示）；默认 neutral */
export const TREND_BIAS_OPTIONS: TrendBiasOption[] = [
  { value: 'neutral', label: '不加权' },
  { value: 'hot', label: '热号（仅展示）' },
  { value: 'mid', label: '中频（仅展示）' },
  { value: 'cold', label: '冷号（仅展示）' },
]

/** 走势近窗档位（0 = 全部）；含近 20 期（本池 6 注对照常用档） */
export const TREND_WINDOW_OPTIONS = [
  { value: 20, label: '近 20 期' },
  { value: 30, label: '近 30 期' },
  { value: 60, label: '近 60 期' },
  { value: 100, label: '近 100 期' },
  { value: 0, label: '全部样本' },
] as const
/** 近期走势近窗默认档（与后端 DEFAULT_TREND_WINDOW 对齐） */
export const TREND_WINDOW_DEFAULT = 100

/* ---------------------------------------------------------------------- */
/* 避冷加权（冷号排后 + 金额封顶，只降不升）                                */
/* ---------------------------------------------------------------------- */
/**
 * 避冷加权：与「近期走势加权」是**两个独立维度**（可同时生效）——
 *   1）冷号排后：距上次出现超过阈值的号（含样本内从未出现）排到候选队列末尾；
 *   2）金额封顶：权重随天数递减，金额最多给「保本金额」（1 个金额最小单位）。
 * 取值 / 口径与后端 ``services/lottery.py`` 的 ``avoid_cold_weight`` /
 * ``is_avoid_cold_number`` 同源；这里的汉字只用于展示，不参与任何落库判定。
 * 这是样本内偏好，不是概率，也不承诺提高命中率或收益。
 */
export const AVOID_COLD_LABEL = '避冷加权'
/** 避冷阈值默认值（自然日） */
export const AVOID_COLD_DEFAULT_DAYS = 60
export const AVOID_COLD_DAYS_MIN = 1
export const AVOID_COLD_DAYS_MAX = 999
/** 与后端 DEFAULT_AVOID_COLD_ENABLED 对齐：默认关闭 */
export const AVOID_COLD_DEFAULT_ENABLED = false

/** 避冷加权展示文案（0 = 样本内从未出现 → 金额归 0；勿写成概率） */
export function avoidColdWeightText(weight: number | null | undefined): string {
  if (weight == null || !Number.isFinite(weight)) return '—'
  if (weight >= 1) return '不降权'
  if (weight <= 0) return '样本内未出现 · 金额归 0'
  return `权重 ${Math.round(weight * 100)}%`
}

/** 距上次出现展示文案：null = 本池样本内从未出现（不编造天数） */
export function avoidColdDaysText(days: number | null | undefined): string {
  if (days == null || !Number.isFinite(days)) return '样本内未出现'
  return `${Math.trunc(days)} 天前`
}

/* ---------------------------------------------------------------------- */
/* 三类软降权（重号 / 同肖 / 按期数冷号，只降权不排除） + 预测波动线点阵      */
/* ---------------------------------------------------------------------- */
/**
 * 与后端 ``services/lottery.py`` 的 ``soft_penalty_weight`` / ``predict_wave_band``
 * 同源。这里是**展示用**取值表与常量，汉字段只用于文案，不参与落库判定。
 * 口径：本池样本内偏好，不是概率，也不承诺提高命中率。
 */
export const SOFT_WEIGHT_MIN = 0
export const SOFT_WEIGHT_MAX = 1
/** 重号（上期特码本身）降权系数默认值 */
export const REPEAT_NUMBER_WEIGHT_DEFAULT = 0.5
/** 同肖（与上期同肖、非重号）降权系数默认值 */
export const REPEAT_ZODIAC_WEIGHT_DEFAULT = 0.8
/** 冷号口径：最近 N 期未出现过（按**期数**，不是自然日） */
export const STALE_PERIODS_DEFAULT = 60
export const STALE_PERIODS_MIN = 1
export const STALE_PERIODS_MAX = 999
/** 冷号降权系数默认值 */
export const STALE_WEIGHT_DEFAULT = 0.3
/** 近期生肖规则：默认开启；核心集 = 最新 N 肖（默认 6），肖外最多 M 个（默认 2） */
export const RESTRICT_RECENT_ZODIACS_DEFAULT = false
export const RECENT_ZODIAC_LIMIT_DEFAULT = 6
export const RECENT_ZODIAC_LIMIT_MIN = 1
export const RECENT_ZODIAC_LIMIT_MAX = 12
export const MAX_OUTSIDE_RECENT_ZODIACS_DEFAULT = 2
export const MAX_OUTSIDE_RECENT_ZODIACS_MIN = 0
export const MAX_OUTSIDE_RECENT_ZODIACS_MAX = 10
/** 单票生肖跨度：默认开启，最多 4 个不重复生肖 */
export const RESTRICT_PICK_ZODIACS_DEFAULT = true
export const MAX_PICK_ZODIACS_DEFAULT = 4
export const MAX_PICK_ZODIACS_MIN = 1
export const MAX_PICK_ZODIACS_MAX = 12
/** 每注最低金额（元）：所有模式下每一注的实际金额都不得低于它 */
export const MIN_BET_AMOUNT = 5
/** 最大投注金额上下限（元） */
export const TOTAL_AMOUNT_MIN = 5
export const TOTAL_AMOUNT_MAX = 100
/** 金额最小单位（注码粒度）上下限与步长：按 5 元一档（与后端 AMOUNT_UNIT_* 对齐） */
export const AMOUNT_UNIT_MIN = 5
export const AMOUNT_UNIT_MAX = 10000
export const AMOUNT_UNIT_STEP = 5

/**
 * 角色金额配额（均注模式）：主推 : 次选 : 防守。
 * 先给每注保底 1 个注码单位（= 每注最低金额），余量按角色权重分给三组，组内再均分；
 * 三项取相同值即回到「严格均分」。与后端 DEFAULT_ROLE_WEIGHT_* / ROLE_WEIGHT_SETTING_KEYS 对齐。
 */
export const ROLE_WEIGHT_PRIMARY_DEFAULT = 3
export const ROLE_WEIGHT_SECONDARY_DEFAULT = 2
export const ROLE_WEIGHT_DEFENSE_DEFAULT = 1
export const ROLE_WEIGHT_MIN = 0
export const ROLE_WEIGHT_MAX = 10
/** 角色顺序（展示用；与后端 ROLE_ORDER 一致） */
export const ROLE_ORDER = ['primary', 'secondary', 'defense'] as const
/**
 * 号码角色展示映射（value 英文码，label 汉字）。
 * 命名带 ``PICK_`` 前缀：``useAuth.ts`` 已有同名的账号角色映射 `ROLE_LABELS`，
 * Nuxt 自动导入会静默覆盖（后者生效），导致这里展示成「普通用户 / 管理员」。
 */
export const PICK_ROLE_LABELS: Record<string, string> = {
  primary: '主推',
  secondary: '次选',
  defense: '防守',
}
/** 角色配额档位（设置页点选；1:1:1 = 严格均分） */
export const ROLE_WEIGHT_PRESETS = [
  { value: '3:2:1', label: '3 : 2 : 1', primary: 3, secondary: 2, defense: 1, note: '主推重、防守最低（默认）' },
  { value: '2:1:1', label: '2 : 1 : 1', primary: 2, secondary: 1, defense: 1, note: '只加重主推' },
  { value: '1:1:1', label: '1 : 1 : 1', primary: 1, secondary: 1, defense: 1, note: '严格均分（旧行为）' },
] as const
/** 预测波动线取样期数默认值 / 范围（0 = 本池全部） */
export const LATTICE_WINDOW_DEFAULT = 100
export const LATTICE_WINDOW_MIN = 0
export const LATTICE_WINDOW_MAX = 500

/** 特码拐点左右跨度 / 近窗回看默认与范围（与后端对齐） */
export const PIVOT_PREFER_DEFAULT = true
export const PIVOT_SPAN_DEFAULT = 1
export const PIVOT_SPAN_MIN = 1
export const PIVOT_SPAN_MAX = 5
export const PIVOT_LOOKBACK_DEFAULT = 60
export const PIVOT_LOOKBACK_MIN = 10
export const PIVOT_LOOKBACK_MAX = 100

/** 权重档位（设置页点选；1.0 = 不降权） */
export const SOFT_WEIGHT_OPTIONS = [
  { value: 1, label: '不降权' },
  { value: 0.8, label: '八折' },
  { value: 0.5, label: '五折' },
  { value: 0.3, label: '三折' },
] as const

/** 三类降权标记的展示文案（value 英文码，label 汉字） */
export const SOFT_REASON_LABELS: Record<string, string> = {
  repeat_number: '重号',
  repeat_zodiac: '同肖',
  stale: '冷号',
}

/** 软降权权重展示文案 */
export function softWeightText(weight: number | null | undefined): string {
  if (weight == null || !Number.isFinite(weight)) return '—'
  if (weight >= 1) return '不降权'
  return `权重 ${Math.round(weight * 100)}%`
}

/** 距上次出现的**期数**文案（null = 本池样本内从未出现） */
export function periodsSinceLastText(periods: number | null | undefined): string {
  if (periods == null || !Number.isFinite(periods)) return '样本内未出现'
  if (periods <= 0) return '上期'
  return `${Math.trunc(periods)} 期前`
}

/* ---------------------------------------------------------------------- */
/* 开奖总表（每期只保留特码）                                               */
/* ---------------------------------------------------------------------- */
export interface DrawItem {
  id: number
  draw_date: string
  period: number
  special_number: number
  /** 生肖英文码（HORSE / RAT …）；后端可能只给中文标签，故一律按可选处理 */
  zodiac?: string | null
  /** 生肖中文标签（马 / 鼠 …） */
  zodiac_label?: string | null
}

/** 预测带 walk-forward 命中统计（recommend.lattice.hit_stats / 录入回执 / hit-rate） */
export interface LatticeBandHitLatest {
  target_index: number
  period: number | null
  anchor: number
  actual: number
  diff: number
  hit: boolean
  low: number
  high: number
}

export interface LatticeBandHitStatsPayload {
  scope: string
  data_status: 'OK' | 'INSUFFICIENT' | string
  sample_size: number
  evaluated: number
  hits: number
  misses: number
  hit_rate: number | null
  lattice_window: number
  rule: string
  latest?: LatticeBandHitLatest | null
  recent?: LatticeBandHitLatest[]
}

export interface LatticeHitRate extends LatticeBandHitStatsPayload {
  ok: boolean
  code: string
  message: string
}

/** GET /api/stats/pnl：已采用推荐快照的逐期明细（picks 即该期生成的号码） */
export interface PnlPickSnapshot {
  number: number
  amount?: number
  role?: string
  [key: string]: unknown
}

export interface PnlRoundRow {
  period: number
  pattern_mode?: string
  pattern_label?: string
  picks?: PnlPickSnapshot[]
  hit?: boolean | null
  [key: string]: unknown
}

export interface PnlSummary {
  recent?: PnlRoundRow[]
  pattern_mode?: string | null
  pattern_label?: string
  patterns?: Array<{
    pattern_mode: string
    pattern_label: string
    total_cost: number
    total_payout: number
    total_profit: number
    settled_rounds: number
    hit_rounds: number
    miss_rounds: number
    hit_rate: number | null
    pending_rounds: number
  }>
  [key: string]: unknown
}

/**
 * GET /api/lattice/replay：回放某一期「当时」的预测波动带 */
export interface LatticeReplay {
  ok: boolean
  code: string
  message: string
  target_period: number
  target_date?: string | null
  target_index: number
  anchor_period?: number | null
  anchor_date?: string | null
  replay: {
    target_index: number
    anchor: number
    actual: number
    diff: number
    hit: boolean
    band_from: number
    band_to: number
    band: {
      window: number
      used_window: number
      samples: number
      center: number
      center_number: number
      low: number
      high: number
      wave_type: 'small' | 'normal' | 'big'
      wave_label: string
      small_max: number
      normal_max: number
      rule: string
    }
    rule: string
  } | null
}

/**
 * GET /api/draws/next-period 的返回体：快捷录入表单的预填值。
 * 期号 / 日期的推导口径与 ``add_draw`` 的缺省值同源（期号 = max(period)+1、
 * 日期 = 今天 UTC+8），所以前端直接用服务端的建议值即可，不必自己在浏览器里算。
 * 本池还没有开奖记录时 ``has_draws`` 为 false，``suggested_period`` 为 1。
 */
export interface NextPeriod {
  suggested_period: number
  /** YYYY-MM-DD（Asia/Shanghai 口径） */
  suggested_draw_date: string
  timezone: string
  has_draws: boolean
  latest_draw: DrawItem | null
}

/**
 * POST /api/draws/quick 的请求体。
 * period / draw_date 留空（null / undefined / 空串）时由后端自动补全：
 * period → max(period) + 1；draw_date → 今天。
 * 同一 period 重复提交后端按 upsert 处理（用于修正录错的期号）。
 */
export interface QuickDrawPayload {
  period?: number | null
  draw_date?: string | null
  special_number: number
  /** 可选：同期 6 个平码，与特码一起入库 */
  regular_numbers?: number[]
}

/** POST /api/draws/{id}/correct 请求体 */
export interface DrawCorrectPayload {
  special_number: number
  draw_date?: string | null
}

/** 快捷录入回执：开奖对象 + 预测带命中即时统计 */
export interface DrawQuickResult extends DrawItem {
  lattice_band?: LatticeBandHitStatsPayload | null
}

/** 纠正开奖回执：含新旧特码与重算条数 */
export interface DrawCorrectResult {
  draw: DrawItem
  action: string
  action_label: string
  period: number
  old_special_number: number
  new_special_number: number
  old_draw_date: string
  new_draw_date: string
  resettled_rounds: number
  correction_id?: number | null
  lattice_band?: LatticeBandHitStatsPayload | null
}

export interface DrawImportError {
  line: number
  text: string
  message: string
}

export interface DrawImportResult {
  imported: number
  skipped: number
  warnings: string[]
  errors: DrawImportError[]
  lattice_band?: LatticeBandHitStatsPayload | null
}

/* ---------------------------------------------------------------------- */
/* 平码（正码）补录：每期 6 个平码，特码 / 日期以 draws 为准                */
/* ---------------------------------------------------------------------- */
export interface RegularDrawItem {
  id: number
  period: number
  draw_date: string
  numbers: number[]
  special_number: number
}

export interface RegularImportError {
  line: number
  text: string
  message: string
}

export interface RegularDateFix {
  period: number
  old_date: string
  new_date: string
}

export interface RegularImportResult {
  imported: number
  skipped: number
  errors: RegularImportError[]
  /** 日期自动校准回执：特码一致但日期不一致时，以文本为准回写特码表 */
  date_fixes: RegularDateFix[]
  saved: RegularDrawItem[]
}

/* ---------------------------------------------------------------------- */
/* 连肖票面：6 个平码 + 特码的生肖集合，独立回测与自动结算                  */
/* ---------------------------------------------------------------------- */
export interface ChainStats {
  periods: number
  hits: number
  hit_rate: number | null
  total_stake: number
  total_payout: number
  total_profit: number
  roi: number | null
  max_losing_streak: number
  max_drawdown: number
}

export interface ChainTicketSignal {
  kind: 'no_streak3' | 'heat8_total' | 'triple_density'
  active: boolean
  label: string
  value: number
  threshold: number
  unit: string
  rule: string
  reason: string
}

export interface ChainTicket {
  chain_size: 4 | 5
  title: string
  strategy: string
  zodiacs: string[]
  anchor_number: number | null
  anchor_zodiac: string | null
  condition_triggered: boolean | null
  signal: ChainTicketSignal
  contains_horse: boolean
  odds: number
  stake: number
  potential_payout: number
  potential_profit: number
  copy_text: string
  stats_all: ChainStats
  stats_signal: ChainStats
}

export interface ChainSignal {
  active: boolean
  label: string
  average_zodiac_count: number | null
  threshold: number
  recent_set_sizes: number[]
  recent_special_zodiacs: string[]
  special3_distinct: boolean
  auxiliary_label: string
  reason: string
}

export interface ChainSettledBet {
  chain_size: 4 | 5
  zodiacs: string[]
  contains_horse: boolean
  odds: number
  hit: boolean
  signal_active: boolean
  stake: number
  payout: number
  profit: number
  theoretical_payout: number
  theoretical_profit: number
}

export interface ChainZodiacCount {
  zodiac: string
  count: number
}

export interface ChainSettledResult {
  period: number
  draw_date: string
  regular_numbers: number[]
  special_number: number
  actual_zodiacs: string[]
  actual_zodiac_counts: ChainZodiacCount[]
  bets: ChainSettledBet[]
}

export interface ChainTripleDensity {
  window: number
  threshold: number
  count: number
  blocked: boolean
  sample_periods: number
  events: Array<{ period: number; zodiacs: string[] }>
  label: string
  reason: string
}

export interface ChainReport {
  target_period: number
  latest: {
    period: number
    draw_date: string
    regular_numbers: number[]
    special_number: number
    actual_zodiacs: string[]
    actual_zodiac_counts: ChainZodiacCount[]
  } | null
  stake: number
  signal: ChainSignal
  triple_density: ChainTripleDensity
  tickets: ChainTicket[]
  recent_results: ChainSettledResult[]
  sample: {
    draws: number
    regular_draws: number
    complete_periods: number
    settled_periods: number
    anchor_min_history: number
    five_min_history: number
  }
  disclaimer: string
}

/* ---------------------------------------------------------------------- */
/* 生肖表（农历年口径的 49 号码关联表，只读）                                */
/* ---------------------------------------------------------------------- */
export interface ZodiacGroup {
  code: string
  label: string | null
  numbers: number[]
}

export interface ZodiacNumberItem {
  number: number
  zodiac: string | null
  zodiac_label: string | null
}

export interface ZodiacTable {
  date: string
  lunar_year: number
  starts_on: string
  animal_of_01: string
  animal_of_01_label: string | null
  zodiacs: ZodiacGroup[]
  numbers: ZodiacNumberItem[]
}

export interface ZodiacYear {
  lunar_year: number
  starts_on: string
  animal_of_01: string
  animal_of_01_label: string | null
}

export interface ZodiacYearNumber {
  lunar_year: number
  number: number
  zodiac: string
  zodiac_label: string | null
}

/* ---------------------------------------------------------------------- */
/* 认证与权限（RBAC）                                                       */
/* ---------------------------------------------------------------------- */
/**
 * 角色 / 状态枚举：**英文口径与后端 services/auth.py 完全一致**。
 * 落库与判定只用这里的英文值；汉字一律走接口返回的 `*_label` 或前端的展示映射表。
 */
export const ROLE_USER = 'USER'
export const ROLE_VIP = 'VIP'
export const ROLE_ADMIN = 'ADMIN'

/** 角色层级：数值越大权限越高。ADMIN 同时满足 VIP / USER 的要求。 */
export const ROLE_RANK: Record<string, number> = {
  [ROLE_USER]: 1,
  [ROLE_VIP]: 2,
  [ROLE_ADMIN]: 3,
}

export const STATUS_PENDING = 'PENDING'
export const STATUS_APPROVED = 'APPROVED'
export const STATUS_REJECTED = 'REJECTED'
export const STATUS_DISABLED = 'DISABLED'

/** 落库 / 判定用的英文枚举 */
export type Role = 'USER' | 'VIP' | 'ADMIN'
export type UserStatus = 'PENDING' | 'APPROVED' | 'REJECTED' | 'DISABLED'

/** GET /api/auth/config —— 公开接口，前端据此决定是否上锁 */
export interface AuthConfig {
  auth_enforced: boolean
  roles: string[]
  statuses: string[]
}

/**
 * 用户信息（`GET /api/auth/me`、`GET /api/admin/users` 返回体同形）。
 * 判定一律读英文 `role` / `status`；`role_label` / `status_label` 只用于展示。
 */
export interface AuthUser {
  id: number
  phone: string
  role: string
  role_label: string
  status: string
  status_label: string
  created_at: string | null
  approved_at: string | null
  last_login_at: string | null
}

/** `GET /api/auth/me` 在 UserOut 之上多带一个灰度开关 */
export interface AuthMe extends AuthUser {
  auth_enforced: boolean
}

export interface LoginResult {
  ok: boolean
  user: AuthUser
}

/**
 * `POST /api/auth/register` 回执。
 * 后端**刻意**不区分「新号」与「已注册」——所以这里也没有 status / created 字段，
 * 前端不许自己推断手机号是否已存在。
 */
export interface RegisterResult {
  ok: boolean
  message: string
}

export interface MarketTrendPoint {
  period: number
  draw_date: string
  special_number: number
}

export interface MarketNumberStat {
  number: number
  current_omission: number
  average_omission: number | null
  deviation: number | null
  seen: boolean
  appearances: number
}

export interface MarketZoneStat {
  key: string
  label: string
  start: number
  end: number
  count: number
  is_pressure: boolean
  is_support: boolean
}

export interface MarketZodiacStat {
  zodiac: string
  zodiac_label: string
  recent_10: number
  recent_30: number
  max_omission: number | null
  max_omission_lower_bound: boolean
}

export interface MarketTailStat {
  tail: number
  recent_30: number
  max_omission: number
  max_omission_lower_bound: boolean
}

export interface MarketSameTail {
  latest_number: number
  tail: number
  numbers: number[]
}

export interface MarketOverview {
  scope: string
  sample_size: number
  data_status: 'OK' | 'INSUFFICIENT'
  data_status_label: string
  trend: MarketTrendPoint[]
  numbers: MarketNumberStat[]
  zones: MarketZoneStat[]
  zodiacs: MarketZodiacStat[]
  tails: MarketTailStat[]
  same_tail: MarketSameTail | null
  trend_window: { requested: number, used: number }
  zone_window: { requested: number, used: number }
  zodiac_windows: number[]
  tail_window: { requested: number, used: number }
  notes: string[]
}

export function useApi() {
  const config = useRuntimeConfig()
  const baseURL = config.public.apiBase as string

  /**
   * SSR 专用的「带请求上下文的 fetch」。
   *
   * 会话是浏览器与后端之间的 HttpOnly Cookie；服务端渲染时那次 `/api/*` 请求是
   * **服务器自己发的**，浏览器不会替它带 Cookie（`credentials: 'include'` 只管浏览器）。
   * 所以 SSR 阶段必须换用 `useRequestFetch()` 返回的 fetch —— 它绑定当前 h3 event，
   * 会把浏览器送来的 `cookie` 头一并转发给后端。浏览器端返回 null，交回
   * `credentials: 'include'` 自己带，行为与改动前完全一致。
   *
   * 为什么在这里（`useApi()` 调用时）捕获一次，而不是在 `apiFetch` 里现取：
   * `useRequestFetch()` 依赖当前 Nuxt 实例的 `ssrContext.event`，**只能在 setup /
   * 请求上下文里调用**。`apiFetch` 完全可能在 setup 之外被调用（事件回调、
   * `watch` / `setInterval` 回调、`useAsyncData` 的 handler 等），那时再调就取不到了。
   * 在 `useApi()` 时把实例钉住，之后无论从哪个回调里调 `apiFetch` 都能用上。
   *
   * 拿不到请求上下文（例如 `useApi()` 本身就在 setup 之外被调用、或静态渲染）
   * 时静默回退到普通 `$fetch`：只是这一次没有登录态，绝不抛错、也绝不改变调用方
   * 能观察到的行为（`$fetch` 的异常照旧向上抛）。
   */
  let requestFetch: typeof $fetch | null = null
  if (!import.meta.client) {
    try {
      requestFetch = useRequestFetch() as unknown as typeof $fetch
    } catch {
      requestFetch = null
    }
  }

  async function apiFetch<T>(path: string, options: Parameters<typeof $fetch>[1] = {}) {
    // 签名 / 返回类型 / 异常行为均不变：SSR 用带上下文的 fetch，浏览器用 $fetch。
    // 外层 withApiCache：同 key in-flight 合并 + 只读短缓存；写成功后按前缀失效。
    return withApiCache(path, options, () => {
      const fetcher = requestFetch ?? $fetch
      return fetcher<T>(path, {
        baseURL,
        // 会话是后端下发的 HttpOnly Cookie：不带 credentials 的话登录「看起来成功」，
        // 但后续每个请求仍是匿名。放在 ...options 之前，调用方显式传值时仍可覆盖。
        credentials: 'include',
        ...options,
      })
    })
  }

  return {
    baseURL,
    apiFetch,

    health: () => apiFetch<{ status: string }>('/api/health'),

    getSettings: () => apiFetch<LotterySettings>('/api/settings'),

    updateSettings: (patch: LotterySettingsPatch) =>
      apiFetch<LotterySettings>('/api/settings', {
        method: 'PUT',
        body: patch,
      }),

    /**
     * 生成候选号码。
     * - ``mode``：临场切换筹码模式（不写默认值）；
     * - ``bet_count``：临场注数（1–10，不落库；覆盖 settings.pick_count）；
     * - ``amount_seed``：随机分配的**重掷种子**（不传时后端按「期」+ 参数确定性派生，
     *   所以同一期重复请求结果一致；传了才得到另一份分配）；
     * - ``pick_seed``：号码抽样换批序号（0/不传 = 同期默认样本；≥1 = 换一批号）；
     * - ``total_amount`` / ``amount_unit``：临场试算覆盖项（可选，不落库）；
     * - ``trend_bias`` / ``trend_window``：走势加权临场预览（可选，不落库）。
     */
    recommend: (
      options: {
        mode?: ChipMode
        number?: number
        bet_count?: number
        amount_seed?: number | string
        pick_seed?: number
        total_amount?: number
        amount_unit?: number
        trend_bias?: TrendBias
        trend_window?: number
        stake_top?: number
        /** 双极轮动阵型：8 / 12 / 16 / 24（也接受「24码模式」写法） */
        pattern_mode?: string
      } = {},
    ) =>
      apiFetch<RecommendResult>('/api/recommend', {
        method: 'POST',
        body: options,
      }),

    /**
     * 回放某一期当时的预测波动带（严格无未来函数）。
     * offset=1 = 最近已开奖那一期（「上一期 / 昨天」）；也可传 period 指定期号。
     */
    latticeReplay: (options: { period?: number, offset?: number } = {}) => {
      const query: Record<string, number> = {}
      if (options.period != null) query.period = options.period
      else query.offset = options.offset ?? 1
      return apiFetch<LatticeReplay>('/api/lattice/replay', { query })
    },

    /** 本池预测带 walk-forward 命中率（录入后自动随 draws 变化，无需落库） */
    latticeHitRate: (recentLimit = 20) =>
      apiFetch<LatticeHitRate>('/api/lattice/hit-rate', {
        query: { recent_limit: recentLimit },
      }),

    /** 49码六维量化看盘：只读样本统计，不参与选号 */
    marketOverview: (limit = 200, trendLimit = 35) =>
      apiFetch<MarketOverview>('/api/stats/market-overview', {
        query: { limit, trend_limit: trendLimit },
      }),

    /** 收益仪表：可按阵型筛选，响应同时包含四阵型对比 */
    pnl: (recent = 100, pattern?: string | null) =>
      apiFetch<PnlSummary>('/api/stats/pnl', {
        query: { recent, ...(pattern ? { pattern } : {}) },
      }),

    /* ---------------- 出票单（选号工具） ---------------- */

    /**
     * 生成一张出票单。**不是预测接口**：它做的是花费控制、号码卫生、覆盖透明与留痕。
     *
     * 同 ``seed`` + 同数据 + 同设置 ⇒ 后端逐字节复现同一张票；
     * 不传 ``seed`` = 采用生产引擎的既定名次，传了 = 在引擎候选排序里滑动一个窗口
     * （前端「换一批」）。两者期望值完全相同。
     */
    pickTicket: (payload: PickTicketPayload = {}) =>
      apiFetch<PickTicket>('/api/pick/ticket', {
        method: 'POST',
        body: payload,
      }),

    /** 按一张票据的形状给出诚实的结果分布与期望亏损（等概率假设，不是历史预测） */
    pickSimulate: (ticket: PickTicket, periods = 208) =>
      apiFetch<TicketSimulation>('/api/pick/simulate', {
        method: 'POST',
        body: { ticket, periods },
      }),

    /** 前瞻验证账本的进度 / 完整性 / 当前判定；账本模块缺失时 available=false */
    pickLedger: () => apiFetch<LedgerStatus>('/api/pick/ledger'),

    /** 逐期冻结明细（票面 / 建议 / 实开 / 命中）；只读 */
    pickLedgerRecords: () =>
      apiFetch<LedgerRecordsResult>('/api/pick/ledger/records'),

    /** 精准算号（实验）：固定规则的下一期候选 + 前向统计；不参与投注 */
    precision: () => apiFetch<PrecisionResult>('/api/pick/precision'),

    /** 规律信号扫描：50 条规律的候选号 + 普查效力；只读、不参与选号 */
    signalScan: () => apiFetch<SignalScanResult>('/api/pick/signals'),

    /** 票面号码连推期数：连续出现在票面多少期（含本期）；只读、不参与选号 */
    ticketStreak: () => apiFetch<TicketStreakResult>('/api/pick/streak'),

    /** 本期变化层：档位切换 / 票面换号 / 信号新增消失 / 连开链变化；只读 */
    ticketDelta: () => apiFetch<TicketDeltaResult>('/api/pick/delta'),

    /** 单挑号：本期是否已摇定 + 未摇时的预览 + 前向命中统计；只读 */
    singlePick: () => apiFetch<SinglePickResult>('/api/pick/single'),

    /** 摇一次单挑号：每期只能摇一次，后端幂等（重复调用返回同一结果） */
    shakeSinglePick: () =>
      apiFetch<SinglePickRecord>('/api/pick/single/shake', { method: 'POST' }),

    /** 人工加号位：本期已保存的号 + 按号统计的长期表现；只读 */
    manualSlots: () => apiFetch<ManualSlotsResult>('/api/pick/manual'),

    /** 保存本期人工号（每期一次，重复提交返回已有记录） */
    saveManualSlots: (entries: ManualSlotEntry[]) =>
      apiFetch<ManualSlotRecord>('/api/pick/manual', {
        method: 'POST',
        body: { entries },
      }),

    /** 清空本期未结算的人工号（开奖前可重填） */
    resetManualSlots: () =>
      apiFetch<{ reset: boolean }>('/api/pick/manual', { method: 'DELETE' }),

    /**
     * 把出票单冻结进前瞻验证账本（开奖前冻结、开奖后诚实计分）。
     * 账本不可用时后端返回 501（调用方按「暂不可用」降级，出票流程不受影响）。
     */
    pickFreeze: (ticket: PickTicket, includeFitDemo = false) =>
      apiFetch<FreezeResult>('/api/pick/freeze', {
        method: 'POST',
        body: { ticket, include_fit_demo: includeFitDemo },
      }),

    // 开奖总表（整期批量导入，落库只保留特码）
    importDraws: (text: string, replaceExisting = true) =>
      apiFetch<DrawImportResult>('/api/draws/import', {
        method: 'POST',
        body: { text, replace_existing: replaceExisting },
      }),

    listDraws: (limit?: number, offset?: number) =>
      apiFetch<DrawItem[]>('/api/draws', {
        query: {
          ...(limit ? { limit } : {}),
          ...(offset ? { offset } : {}),
        },
      }),

    /**
     * 平码（正码）补录：批量粘贴「358期 2026-12-24: 23,47,46,20,02,44 + 11」。
     * 期号必须已存在于特码表；同期重复提交默认覆盖该期平码。
     */
    importRegular: (text: string, replaceExisting = true) =>
      apiFetch<RegularImportResult>('/api/regular/import', {
        method: 'POST',
        body: { text, replace_existing: replaceExisting },
      }),

    listRegular: (limit = 100, offset = 0) =>
      apiFetch<RegularDrawItem[]>('/api/regular', { query: { limit, offset } }),

    deleteRegular: (id: number) =>
      apiFetch<{ deleted: number }>(`/api/regular/${id}`, { method: 'DELETE' }),

    /** 连肖票面、触发信号与逐期自动结算；不读写特码 8 码票面 */
    chainReport: () => apiFetch<ChainReport>('/api/chain'),

    latestDraw: () => apiFetch<DrawItem | null>('/api/draws/latest'),

    /**
     * 下一期的建议期号 / 日期（录入页预填用）。
     * 与 POST /api/draws/quick 的缺省口径同源：期号 = max(period)+1、日期 = 今天 UTC+8。
     */
    nextPeriod: () => apiFetch<NextPeriod>('/api/draws/next-period'),

    /**
     * 单号录入（开奖号录入页专用）。
     * period / draw_date 留空即交给后端自动补全；同 period 重复提交 = upsert（修正录错）。
     */
    quickAddDraw: (payload: QuickDrawPayload) =>
      apiFetch<DrawQuickResult>('/api/draws/quick', {
        method: 'POST',
        body: {
          ...(payload.period ? { period: payload.period } : {}),
          ...(payload.draw_date ? { draw_date: payload.draw_date } : {}),
          special_number: payload.special_number,
          ...(payload.regular_numbers?.length
            ? { regular_numbers: payload.regular_numbers }
            : {}),
        },
      }),

    /**
     * 纠正已保存开奖：覆盖特码（可改日期），并重算该期采用快照盈亏。
     * 回执含新旧特码与 resettled_rounds。
     */
    correctDraw: (drawId: number, payload: DrawCorrectPayload) =>
      apiFetch<DrawCorrectResult>(`/api/draws/${drawId}/correct`, {
        method: 'POST',
        body: {
          special_number: payload.special_number,
          ...(payload.draw_date ? { draw_date: payload.draw_date } : {}),
        },
      }),

    deleteDraw: (id: number) =>
      apiFetch<{ deleted: number }>(`/api/draws/${id}`, { method: 'DELETE' }),

    clearDraws: () =>
      apiFetch<{ deleted: number }>('/api/draws', { method: 'DELETE' }),

    // 生肖表（农历年口径的 49 号码关联表，只读）
    zodiacTable: (date?: string) =>
      apiFetch<ZodiacTable>('/api/zodiac/table', {
        query: date ? { date } : undefined,
      }),

    zodiacYears: () => apiFetch<ZodiacYear[]>('/api/zodiac/years'),

    zodiacYearNumbers: (lunarYear: number) =>
      apiFetch<ZodiacYearNumber[]>(`/api/zodiac/years/${lunarYear}/numbers`),

    /* ---------------- 认证（会话走 HttpOnly Cookie，见 apiFetch 的 credentials） ---------------- */

    /** 公开配置：灰度开关 + 角色 / 状态枚举来源 */
    authConfig: () => apiFetch<AuthConfig>('/api/auth/config'),

    /**
     * 提交注册申请。**恒返回 200 + 同一句话**（不暴露手机号是否已注册），
     * 所以前端不许拿返回值判断「这个号是不是已经有过」。
     */
    authRegister: (payload: { phone: string; password: string }) =>
      apiFetch<RegisterResult>('/api/auth/register', {
        method: 'POST',
        body: payload,
      }),

    /** 登录成功会下发会话 Cookie；失败 401（口令错）/ 403（账号状态问题） */
    authLogin: (payload: { phone: string; password: string }) =>
      apiFetch<LoginResult>('/api/auth/login', {
        method: 'POST',
        body: payload,
      }),

    /** 当前登录用户；未登录 → 401（这是正常状态，调用方按「已登出」处理） */
    authMe: () => apiFetch<AuthMe>('/api/auth/me'),

    /** 登出（幂等：未登录调用同样 200） */
    authLogout: () => apiFetch<{ ok: boolean }>('/api/auth/logout', { method: 'POST' }),

    /* ---------------- 管理后台（仅 ADMIN） ---------------- */

    /** 用户列表（最新注册在前）；status 留空 = 全部。取值见 AuthConfig.statuses */
    adminListUsers: (status?: string) =>
      apiFetch<AuthUser[]>('/api/admin/users', {
        query: status ? { status } : undefined,
      }),

    /** 审批通过（任意状态 → APPROVED，幂等） */
    adminApproveUser: (phone: string) =>
      apiFetch<AuthUser>(`/api/admin/users/${encodeURIComponent(phone)}/approve`, {
        method: 'POST',
      }),

    /** 拒绝注册申请（任意状态 → REJECTED，幂等） */
    adminRejectUser: (phone: string) =>
      apiFetch<AuthUser>(`/api/admin/users/${encodeURIComponent(phone)}/reject`, {
        method: 'POST',
      }),

    /** 变更角色（USER / VIP / ADMIN），受「防管理员自我锁死」护栏约束（可能 409） */
    adminSetUserRole: (phone: string, role: Role | string) =>
      apiFetch<AuthUser>(`/api/admin/users/${encodeURIComponent(phone)}/role`, {
        method: 'POST',
        body: { role },
      }),

    /** 通用状态变更（PENDING / APPROVED / REJECTED / DISABLED），同样可能 409 */
    adminSetUserStatus: (phone: string, status: UserStatus | string) =>
      apiFetch<AuthUser>(`/api/admin/users/${encodeURIComponent(phone)}/status`, {
        method: 'POST',
        body: { status },
      }),
  }
}
