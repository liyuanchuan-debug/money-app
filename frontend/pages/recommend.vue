﻿﻿﻿<script setup lang="ts">
import type { DrawItem } from '~/composables/useApi'
import {
  CHIP_MODE_OPTIONS,
  MIN_BET_AMOUNT,
  SOFT_REASON_LABELS,
  TOTAL_AMOUNT_MAX,
  TREND_WINDOW_DEFAULT,
  TREND_WINDOW_OPTIONS,
  avoidColdDaysText,
  avoidColdWeightText,
  periodsSinceLastText,
  type ChipMode,
  type Pick,
  type RecommendResult,
  type TrendNumberStat,
  type TrendWaveRoles,
} from '~/composables/useApi'
import { normalizeDraws, periodText, scopeLabel, zodiacText } from '~/composables/useDraws'
import { STATS_SAMPLE_LIMIT_OPTIONS } from '~/composables/useStats'
import { displayPeriodText } from '~/utils/periodDisplay'
import { omissionPeriods, omissionZone } from '~/utils/specialOmission'
import { buildTicketCheck } from '~/utils/ticketCheck'
import {
  formatBandHitRate,
  latticeBandHitStats,
  maxReplayOffset,
  replayWaveBandAt,
} from '~/utils/predictWaveBand'

definePageMeta({ role: 'VIP' })

/**
 * 波浪买入法（财富密码）—— 只读消费 POST /api/recommend 的结果，展示层归一化。
 *
 * 写入语义（重要）：
 *   - 默认筹码模式 / 默认注数**只在设置页持久化**；
 *   - 本页的筹码模式、注数切换是**临时预览**：只影响本页这一次查看，绝不写回设置
 *     （本页从不调用 PUT /api/settings）。
 *   - 走势偏好加权已停用：本页不再提供热号/冷号旋钮；走势取样窗只改「走势分布参考」展示。
 *
 * 口径：本页所有数字都只描述「本池已导入」的开奖记录，样本不足就说「数据不足」。
 * 走势分布 = 近窗经验频率，不是真实概率，也不承诺提高命中率。
 * 采用快照当前为**模拟买入**：按生成号码与设定赔率试算，非真实投注记录。
 */
const api = useApi()

/** 本页一次读取的期数上限（与其他页共用同一口径）；只用于展示样本口径文案 */
const SAMPLE_LIMIT = 200
/** 临场注数范围（与后端 PICK_COUNT_MIN/MAX 一致） */
const BET_COUNT_MIN = 1
const BET_COUNT_MAX = 10

/** 临时预览用的筹码模式：初值仍来自设置页保存的默认值 */
const mode = ref<ChipMode>('ladder')
/** 选号策略：只保留 aggro（polar 两极轮动 / baseline 保守稳打 已下线） */
type StrategyMode = 'aggro'
const strategyMode = ref<StrategyMode>('aggro')
/** 双极轮动覆盖阵型：8 / 12 / 16 / 24 码，每注5元。 */
type PatternMode = '8' | '12' | '16' | '24'
const patternMode = ref<PatternMode>('8')
const patternOptions: Array<{ value: PatternMode; label: string }> = [
  { value: '8', label: '8码 · 狙击' },
  { value: '12', label: '12码 · 引擎+补4' },
  { value: '16', label: '16码 · 大网' },
  { value: '24', label: '24码 · 复式' },
]
/** 临时预览：注数（档位 / 逆向 2-3-4 默认 9，可改；其它模式同样跟本页控件） */
const betCount = ref(9)
/** 档位尖刀：10 / 15 / 20，只影响第一注主攻（默认 10） */
const stakeTop = ref<10 | 15 | 20>(10)
const stakeTopOptions = [10, 15, 20] as const
/** 走势分布参考取样窗（仅展示；不改选号；本页切换不写库） */
const trendWindow = ref(TREND_WINDOW_DEFAULT)
const activeWaveTab = ref<'small' | 'normal' | 'big'>('small')
/** 下方「走势分布参考」大区块默认折叠，避免与卡片内同角色参考号重复刷屏 */
const trendDistExpanded = ref(false)
const copied = ref(false)
/** 最近一次复制来源，用于对应按钮显示「已复制」 */
const copiedSource = ref<'ticket' | 'heavy' | 'ai' | ''>('')
const copyError = ref('')
const generateHit = useHitPulse()
const copyHit = useHitPulse()

function clampBetCount(value: unknown): number {
  const n = typeof value === 'number' ? value : Number(value)
  if (!Number.isFinite(n)) return BET_COUNT_MIN
  return Math.min(BET_COUNT_MAX, Math.max(BET_COUNT_MIN, Math.round(n)))
}

function nudgeBetCount(delta: number) {
  betCount.value = clampBetCount(betCount.value + delta)
}

function onBetCountInput(event: Event) {
  const raw = (event.target as HTMLInputElement).value
  betCount.value = clampBetCount(raw === '' ? BET_COUNT_MIN : Number(raw))
}

/**
 * 随机分配的重掷计数：0 表示用「期」+ 参数派生的确定性种子（同一期重算结果一致）。
 * 点「重新随机」后 +1，作为显式的 amount_seed 发给后端换取另一份分配。
 */
const rerollCount = ref(0)
const amountSeed = computed(() =>
  mode.value === 'random' && rerollCount.value > 0 ? rerollCount.value : undefined)

/**
 * 号码换批计数：0 = 同期默认样本（首屏自动生成）；点「生成财富密码」后 +1 换一批号。
 * 改注数 / 模式时归零，回到该结构下的默认样本。
 */
const pickRerollCount = ref(0)
const generating = ref(false)

/**
 * 设置与样本口径互不依赖，并行拉取；推荐结果依赖 mode（来自设置），必须等设置回来。
 * 远端 DB 下串行会把本页 SSR 拉到 settings+draws+recommend 三趟 RTT 之和。
 */
const [{ data: settings }, { data: rawDraws }] = await Promise.all([
  useAsyncData('settings', () => api.getSettings()),
  useAsyncData<DrawItem[]>('draws-sample', () => api.listDraws(SAMPLE_LIMIT, 0)),
])
// 尾数 / 差值连开检验要尽量长的历史（页面主样本只取 200 期），单独懒加载全量
const { data: patternDraws } = await useAsyncData<DrawItem[]>(
  'draws-pattern',
  () => api.listDraws(500, 0),
  { lazy: true },
)
// 平码（只读）：让「最新开奖号」能把 6 个平码与特码并排展示（特码在最右）
const { data: regularRows } = await useAsyncData(
  'regular-draws',
  () => api.listRegular(500, 0),
  { lazy: true },
)
const regularByPeriod = computed(
  () => new Map((regularRows.value ?? []).map(row => [row.period, row.numbers])),
)
const latestRegularNumbers = computed(() => {
  const latest = normalizeDraws(rawDraws.value)[0]
  if (!latest) return []
  return regularByPeriod.value.get(latest.period) ?? []
})
/**
 * 最新特码开出时的遗漏分区：只用于给最新大球上色 + 标注区间，
 * 不参与选号、不改金额、不影响任何统计口径。
 */
const latestSpecialOmission = computed(() => {
  const list = normalizeDraws(rawDraws.value)
  const latest = list[0]
  if (!latest) return null
  return omissionPeriods(list, latest.special_number)
})
const latestOmissionZone = computed(() => {
  const value = latestSpecialOmission.value
  return value == null ? null : omissionZone(value)
})
// 临场尖刀初值跟设置页已保存的 stake_top；缺省 / 非法回退产品默认 10
if (settings.value?.stake_top === 10 || settings.value?.stake_top === 15 || settings.value?.stake_top === 20) {
  stakeTop.value = settings.value.stake_top
} else {
  stakeTop.value = 10
}
// 临场注数：其它模式跟设置；档位 / 逆向 2-3-4 强制 9（覆盖库内旧默认 6/8）
if (typeof settings.value?.pick_count === 'number') {
  betCount.value = clampBetCount(settings.value.pick_count)
}
if (mode.value === 'ladder') {
  betCount.value = 9
}
if (typeof settings.value?.trend_window === 'number') {
  trendWindow.value = settings.value.trend_window
}

/** 热度网格生肖：农历年映射与本池最新一期开奖日同源（只读表，不写库） */
const zodiacTableDate = computed(
  () => normalizeDraws(rawDraws.value)[0]?.draw_date ?? '',
)
const { data: heatZodiacTable } = await useAsyncData(
  () => `recommend-heat-zodiac-${zodiacTableDate.value}`,
  () =>
    zodiacTableDate.value
      ? api.zodiacTable(zodiacTableDate.value)
      : Promise.resolve(null),
  { watch: [zodiacTableDate] },
)

/** 各期已生成的财富密码（点阵回放要高亮的 6 个号） */
const { data: pnlSnapshot } = await useAsyncData('recommend-pnl-picks', () =>
  api.pnl(100).catch(() => null),
)
/** 累计模拟盈亏（已结算的采用快照）：口径来自 GET /api/stats/pnl 的 summary */
const pnlSummary = computed(() => {
  const summary = (pnlSnapshot.value as { summary?: Record<string, number | null> } | null)?.summary
  if (!summary) return null
  return {
    totalCost: Number(summary.total_cost ?? 0),
    totalPayout: Number(summary.total_payout ?? 0),
    totalProfit: Number(summary.total_profit ?? 0),
    hitRate: summary.hit_rate == null ? null : Number(summary.hit_rate),
    settled: Number(summary.settled_rounds ?? 0),
  }
})

function percentText(value: number | null): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return `${(value * 100).toFixed(1)}%`
}

/** 精准算号（实验）：只展示候选与历史命中，不参与投注金额 */
const { data: precisionData } = await useAsyncData('recommend-precision', () =>
  api.precision().catch(() => null),
)

/**
 * 规律信号扫描（只看不做）：50 条结构性规律的候选号 + 全量普查效力。
 * 综合分只让「样本 ≥50 且确认正收益」的信号参与，且只有前 3 名有走步信息量
 * （top8 已退化到随机 1.06×）；不参与选号、不改金额、不影响倍数。
 */
const { data: signalScan } = await useAsyncData('recommend-signal-scan', () =>
  api.signalScan().catch(() => null),
)
const scanCounts = computed(() => signalScan.value?.counts ?? null)
const scanTop3 = computed(() => signalScan.value?.top_nodead ?? [])
const scanTop5 = computed(() => signalScan.value?.top ?? [])
const scanNumbers = computed(() => signalScan.value?.numbers ?? [])
const scanSignalList = computed(() => signalScan.value?.signals ?? [])
const scanForward = computed(() => signalScan.value?.forward ?? null)
const scanShowNegative = ref(false)
const scanVisibleSignals = computed(() =>
  scanSignalList.value.filter(item => scanShowNegative.value || item.tier !== 'negative'),
)
const scanNegativeCount = computed(() =>
  scanSignalList.value.filter(item => item.tier === 'negative').length,
)
const scanMaxScore = computed(() => {
  const values = scanNumbers.value.map(row => row.score)
  return values.length ? Math.max(...values, 0.01) : 0.01
})

function scanBarWidth(score: number): string {
  if (!score) return '0%'
  return `${Math.max(2, Math.min(100, Math.round((score / scanMaxScore.value) * 100)))}%`
}

/**
 * 票面号码的连推期数：该号连续出现在票面多少期（含本期）。
 * 后端从最新一期往前重算票面，只读展示，不参与选号、不改金额。
 */
const { data: streakData } = await useAsyncData('recommend-ticket-streak', () =>
  api.ticketStreak().catch(() => null),
)
const streakMap = computed<Record<string, number>>(() => streakData.value?.streaks ?? {})
function streakOf(number: number | string): number {
  return Number(streakMap.value[String(number)] ?? 1)
}

/** 本期变化层：只看「和上期比变了什么」，不预测；只读展示 */
const { data: deltaData } = await useAsyncData('recommend-ticket-delta', () =>
  api.ticketDelta().catch(() => null),
)

/**
 * 前瞻账本：三中三累计结算与「上期票面」同源接口不可用时的兜底票面，都读它。
 */
const { data: ledgerRecords } = await useAsyncData('recommend-ledger-shadow', () =>
  api.pickLedgerRecords().catch(() => null),
)

/**
 * 上期票面（页面同源实时口径）：用当前引擎与设置重算最近几期的票面。
 * 「票面追号位」的候选池与重注说明都用它 —— 账本里的旧金额规则
 * （365 期：51 元 / 重注 32 号 16 元）会与页面当时展示的票面（40 元 / 重注 10 号 10 元）冲突。
 */
const { data: prevTicketData } = await useAsyncData('recommend-prev-ticket', () =>
  api.pickPrevTicket().catch(() => null),
)

/**
 * 三中三累计结算（只读）：按账本里带 three3 冻结项的期结算平码命中。
 * 历史期没有该冻结项，所以累计从挂上之后的下一期开始计。
 */
const three3Ledger = computed(() => ledgerRecords.value?.three3 ?? null)
const three3RoiText = computed(() => {
  const roi = three3Ledger.value?.roi
  if (roi == null || !Number.isFinite(roi)) return '—'
  return `${roi > 0 ? '+' : ''}${(roi * 100).toFixed(0)}%`
})

const precisionReasonText = computed(() =>
  (precisionData.value?.signals ?? [])
    .map(signal => `${pad(signal.number)} ${signal.tag || signal.rule}：${signal.reason}`)
    .join('；'))

/** 已结算记录（过滤空 signals 的脏数据），按期号倒序 */
const precisionSettled = computed(() =>
  (precisionData.value?.recent ?? [])
    .filter(r => (r.signals ?? []).length > 0)
    .sort((a, b) => b.period - a.period))

const precisionStats = computed(() => precisionData.value?.stats ?? null)

function hitRateText(hits: number, attempts: number): string {
  if (!attempts) return '—'
  return `${((hits / attempts) * 100).toFixed(1)}%`
}

/**
 * 夹心空档（隔号）：票内同时有 n 与 n+2、而中间的 n+1 没买。
 * 纯展示标记，不改变票面；回测 219 期 338 个空档号命中 2.66%（随机 2.04%），差异在噪声内。
 */
const gapPicks = computed(() => {
  const numbers = (result.value?.picks ?? []).map(pick => Number(pick.number))
  const set = new Set(numbers)
  const out: Array<{ gap: number, left: number, right: number }> = []
  for (const number of [...set].sort((a, b) => a - b)) {
    const right = number + 2
    if (!set.has(right)) continue
    const gap = number + 1
    if (set.has(gap)) continue
    out.push({ gap, left: number, right })
  }
  return out
})

const picksByPeriod = computed(() => {
  const map = new Map<number, number[]>()
  for (const row of pnlSnapshot.value?.recent ?? []) {
    const period = Number(row.period)
    if (!Number.isFinite(period)) continue
    const nums = (row.picks ?? [])
      .map((pick) => Number(pick.number))
      .filter((n) => Number.isFinite(n) && n >= 1 && n <= 49)
    if (nums.length) map.set(period, nums)
  }
  return map
})

/**
 * 本期收益测算：只读当期票面的真实金额。
 *
 * 为什么不按「命中率 × 满额」算：重炮只压在少数几个号上，命中底注号的回收
 * 覆盖不了总投入 —— 344 期开 13、13 只压 5 元就是典型。这里直接逐号列出
 * 「中了回收多少、净盈亏多少」，并标出真正能盈利的保本号。
 */
const oddsValue = computed(() => {
  const value = Number(settings.value?.odds)
  return Number.isFinite(value) && value > 0 ? value : 47
})

const totalStake = computed(() => {
  const staked = Number(result.value?.staked_total)
  if (Number.isFinite(staked) && staked > 0) return staked
  return (result.value?.picks ?? []).reduce((sum, pick) => sum + (Number(pick.amount) || 0), 0)
})

const profitRows = computed(() => {
  const stake = totalStake.value
  return (result.value?.picks ?? [])
    .map((pick) => {
      const amount = Number(pick.amount) || 0
      const payout = amount * oddsValue.value
      return {
        number: pick.number,
        amount,
        net: payout - stake,
        breakEven: stake > 0 && payout >= stake,
        heavy: !!pick.heavy_label,
      }
    })
    .sort((a, b) => b.amount - a.amount)
})

const breakEvenCount = computed(() => profitRows.value.filter(row => row.breakEven).length)
const bestNet = computed(() =>
  profitRows.value.length ? Math.max(...profitRows.value.map(row => row.net)) : 0)
const worstNet = computed(() =>
  profitRows.value.length ? Math.min(...profitRows.value.map(row => row.net)) : 0)

/**
 * 看板首屏三块指标：执行建议 / 本期投入 / 保本号。
 * 只做视觉聚合，数值全部来自上面的既有口径（bet_advice、totalStake、profitRows），不引入新算法。
 */
const adviceTone = computed<'emerald' | 'amber' | 'slate'>(() => {
  const advice = result.value?.bet_advice
  if (advice !== 'bet') return 'slate'
  return Number(result.value?.multiplier ?? 0) >= 4.5 ? 'emerald' : 'amber'
})

const adviceHeadline = computed(() => {
  const advice = result.value?.bet_advice
  if (advice !== 'bet') return result.value?.bet_advice_label || '建议空仓'
  return result.value?.bet_advice_label || '建议下注'
})

const multipleText = computed(() => {
  const multiplier = Number(result.value?.multiplier ?? 0)
  if (multiplier >= 4.5) return `${multiplier}× 全打`
  if (multiplier >= 1.4) return `${multiplier}× 半注`
  return '1× 标准注'
})

const avgStake = computed(() => {
  const count = (result.value?.picks ?? []).length
  return count ? Math.round(totalStake.value / count) : 0
})

function signedYuan(value: number): string {
  const rounded = Math.round(value)
  return `${rounded > 0 ? '+' : ''}${rounded}`
}

function parseDrawDayUtc(iso: string): number | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso).trim())
  if (!match) return null
  return Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
}

/** 本池已加载样本内：各号距最近一次出现的自然日（最新一期开奖日为锚点） */
const heatDaysSinceLastByNumber = computed(() => {
  const newestFirst = normalizeDraws(rawDraws.value)
  const map = new Map<number, number | null>()
  for (let n = 1; n <= 49; n += 1) map.set(n, null)
  const anchorMs = newestFirst[0]?.draw_date
    ? parseDrawDayUtc(newestFirst[0].draw_date)
    : null
  if (anchorMs == null) return map
  for (let i = 0; i < newestFirst.length; i += 1) {
    const num = newestFirst[i].special_number
    if (map.get(num) !== null) continue
    const dayMs = parseDrawDayUtc(newestFirst[i].draw_date ?? '')
    if (dayMs == null) continue
    map.set(num, Math.max(0, Math.round((anchorMs - dayMs) / 86_400_000)))
  }
  return map
})

function heatDaysSinceShort(days: number | null | undefined): string {
  if (days == null || !Number.isFinite(days)) return '未出'
  if (days <= 0) return '今日'
  return `${Math.trunc(days)} 天`
}

const heatZodiacLabelByNumber = computed(() => {
  const map = new Map<number, string>()
  for (const row of heatZodiacTable.value?.numbers ?? []) {
    const label = row.zodiac_label?.trim()
    if (label) map.set(row.number, label)
  }
  return map
})

const sampleSize = computed(() => normalizeDraws(rawDraws.value).length)

/**
 * 回抽生肖（中线热 + 短线冷）：近 30 期频次前 3 的生肖里，剔除近 10 期仍在前 3 的，
 * 剩下的就是「刚退潮但中线仍热」的核心。
 *
 * 纯展示，不参与选号、不改票面、不改金额：
 * 221 期回测里这类号单注命中 5.04%（随机 2.04%，z≈3.5），但把它换进票面反而变差
 * （结构被破坏），所以只作人工单挑的加分参考。
 */
const pullbackZodiacInfo = computed(() => {
  const rows = normalizeDraws(rawDraws.value)
  if (rows.length < 30) return null
  const labelOf = heatZodiacLabelByNumber.value
  if (!labelOf.size) return null
  const labels = [...new Set(labelOf.values())]
  const tally = (slice: typeof rows) => {
    const map = new Map<string, number>()
    for (const row of slice) {
      const label = labelOf.get(Number(row.special_number))
      if (!label) continue
      map.set(label, (map.get(label) ?? 0) + 1)
    }
    return map
  }
  const count30 = tally(rows.slice(0, 30))
  const count10 = tally(rows.slice(0, 10))
  /**
   * 并列时的 tie-break：先按次数降序，再按「最近一次出现更近」优先，最后才按字符序。
   * 这样消掉了「前 3 名」在并列时被字符序任意截断的问题（252 期回测 1.15× → 1.22×）。
   */
  const lastIndexOf = (slice: typeof rows) => {
    const map = new Map<string, number>()
    slice.forEach((row, idx) => {
      const label = labelOf.get(Number(row.special_number))
      if (label) map.set(label, idx)
    })
    return map
  }
  const rank = (slice: typeof rows) => {
    const counts = tally(slice)
    const last = lastIndexOf(slice)
    return [...labels].sort((a, b) => {
      const diff = (counts.get(b) ?? 0) - (counts.get(a) ?? 0)
      if (diff) return diff
      const la = last.get(a) ?? 999
      const lb = last.get(b) ?? 999
      if (la !== lb) return la - lb
      return a < b ? -1 : a > b ? 1 : 0
    })
  }
  const top30 = rank(rows.slice(0, 30)).slice(0, 3)
  const top10 = new Set(rank(rows.slice(0, 10)).slice(0, 3))
  const pullback = top30.filter(label => !top10.has(label))
  if (!pullback.length) return null
  const inTicket = new Set((result.value?.picks ?? []).map(pick => Number(pick.number)))
  const groups = pullback.map((label) => ({
    label,
    count30: count30.get(label) ?? 0,
    count10: count10.get(label) ?? 0,
    numbers: [...labelOf.entries()]
      .filter(([, value]) => value === label)
      .map(([number]) => number)
      .sort((a, b) => a - b)
      .map(number => ({ number, inTicket: inTicket.has(number) })),
  }))
  return { groups }
})

/** 生肖雷达四态配色：共振=红（避）/ 回抽=绿（看）/ 短线突发=琥珀 / 其余=灰 */const ZODIAC_STATE_STYLE: Record<string, string> = {
  resonance: 'border-rose-400/60 bg-rose-500/15 text-rose-100',
  pullback: 'border-emerald-400/60 bg-emerald-500/15 text-emerald-100',
  surge: 'border-amber-400/60 bg-amber-500/15 text-amber-100',
  neutral: 'border-slate-600/40 bg-slate-700/20 text-slate-400',
}

const ZODIAC_STATE_LABEL: Record<string, string> = {
  resonance: '追高区',
  pullback: '回马枪',
  surge: '异动',
  neutral: '冷宫',
}

/**
 * 反弹判断（按上一步幅度分档）：只作方向参考，不进票面、不改金额。
 *
 * 两个口径必须分开看，卡片并列展示，且都必须扣掉基准：
 *   1) 方向：下一步比当期高还是低。看似 88.2%，但急降后当期号本来就低，
 *      随机基准（按当期号位置加权）已有 84.3%，扣掉后只剩 +4.0pp、z=0.68，不显著；
 *   2) 落点：下一步落在给出的号码区间内的比例，与「区间宽度 / 49」的随机基准对比。
 * 四档全部不显著（急降 +4.0pp/z0.68、降 −7.5pp/z−1.11、升 +3.5pp/z0.54、急涨 +1.8pp/z0.29）。
 * 所以这里只做中性描述，不构成方向优势，也不能当概率用。
 *
 * 221 期回测：把反转向逻辑塞进 1.5× 票面无改善（29/151 不变，净利反而少），所以只做人工提示。
 */
const reboundSignal = computed(() => {
  const rows = normalizeDraws(rawDraws.value)
  if (rows.length < 2) return null
  const latest = Number(rows[0].special_number)
  const previous = Number(rows[1].special_number)
  if (!Number.isFinite(latest) || !Number.isFinite(previous)) return null
  const step = latest - previous
  const base = { latest, previous, step }
  if (step <= -25) {
    return {
      ...base,
      tone: 'up' as const,
      label: '偏向上',
      dirText: '走高',
      dirRate: '88.2',
      oppText: '走低',
      oppRate: '11.8',
      sample: 34,
      baseRate: '84.3',
      gapText: '+4.0',
      zText: '0.68',
      bandLow: 18,
      bandHigh: 49,
      bandRate: '64.7',
      bandShare: '65.3',
      bandRatio: '0.99',
      bandVerdict: '≈ 随机',
      desc: `一步急降 ${Math.abs(step)} 点`,
    }
  }
  if (step <= -15) {
    return {
      ...base,
      tone: 'up' as const,
      label: '略偏向上',
      dirText: '走高',
      dirRate: '63.2',
      oppText: '走低',
      oppRate: '34.2',
      sample: 38,
      baseRate: '70.7',
      gapText: '-7.5',
      zText: '-1.11',
      bandLow: 25,
      bandHigh: 49,
      bandRate: '36.8',
      bandShare: '51.0',
      bandRatio: '0.72',
      bandVerdict: '低于随机',
      desc: `下跌 ${Math.abs(step)} 点`,
    }
  }
  if (step < 15) {
    return {
      ...base,
      tone: 'flat' as const,
      label: '无方向',
      dirText: '',
      dirRate: '',
      oppText: '',
      oppRate: '',
      sample: 0,
      baseRate: '',
      gapText: '',
      zText: '',
      bandLow: null,
      bandHigh: null,
      bandRate: '',
      bandShare: '',
      bandRatio: '',
      bandVerdict: '',
      desc: `变化 ${step > 0 ? '+' : ''}${step} 点（普通波动，|Δ|<15）`,
    }
  }
  if (step < 25) {
    return {
      ...base,
      tone: 'down' as const,
      label: '略偏向下',
      dirText: '走低',
      dirRate: '73.2',
      oppText: '走高',
      oppRate: '26.8',
      sample: 41,
      baseRate: '69.6',
      gapText: '+3.5',
      zText: '0.54',
      bandLow: 1,
      bandHigh: 24,
      bandRate: '46.3',
      bandShare: '49.0',
      bandRatio: '0.95',
      bandVerdict: '≈ 随机',
      desc: `上涨 ${step} 点`,
    }
  }
  return {
    ...base,
    tone: 'down' as const,
    label: '偏向下',
    dirText: '走低',
    dirRate: '83.3',
    oppText: '走高',
    oppRate: '13.9',
    sample: 36,
    baseRate: '81.6',
    gapText: '+1.8',
    zText: '0.29',
    bandLow: 1,
    bandHigh: 17,
    bandRate: '38.9',
    bandShare: '34.7',
    bandRatio: '1.12',
    bandVerdict: '略高于随机',
    desc: `一步急涨 ${step} 点`,
  }
})

/** 49 个号的当前遗漏天数（以本池最新一期开奖日为基准；0 = 最新一期就是它） */
const currentOmissions = computed(() => {
  const rows = normalizeDraws(rawDraws.value)
  const map = new Map<number, number | null>()
  if (!rows.length) return map
  const latestMs = parseDrawDayUtc(rows[0].draw_date ?? '')
  if (latestMs == null) return map
  for (let n = 1; n <= 49; n += 1) map.set(n, null)
  // 由旧到新遍历，最后一次写入即「最近一次出现」
  for (let i = rows.length - 1; i >= 0; i -= 1) {
    const num = Number(rows[i].special_number)
    const ms = parseDrawDayUtc(rows[i].draw_date ?? '')
    if (!Number.isFinite(num) || ms == null) continue
    map.set(num, Math.max(0, Math.round((latestMs - ms) / 86_400_000)))
  }
  return map
})

/**
 * 市场风格（只看不做）：近 10 期开奖号「被开出时」的遗漏落在哪一段最多。
 *
 * 三段口径与票面同源：活跃 0–20 / 死区 21–69 / 极寒 ≥70。
 * 实测这个指标**对下一期没有预测力**（走前 AUC≈0.55，风格换票相对基准 ±0，
 * 死区连开≥2 期后原票反而更好），所以纯展示，不参与选号、不改金额。
 */
const MARKET_STYLE_WINDOW = 10
/** 时间轴可回看的期数范围（滑块）：默认 10 期，最多 60 期 */
const STYLE_TIMELINE_MIN = 10
const STYLE_TIMELINE_MAX = 60
const styleTimelineWindow = ref(MARKET_STYLE_WINDOW)

/**
 * 逐期「被开出时」的遗漏天数（键 = rows 下标）。
 * 锚点是**上一期开奖日**（与后端 omissions 同口径），按整段历史算，
 * 所以放大/缩小时间轴窗口都不影响已算出期的遗漏值。
 */
function specialGapDays(
  rows: Array<{ special_number: number | string, draw_date?: string | null }>,
): Map<number, number> {
  const gaps = new Map<number, number>()
  const seen = new Map<number, number>()
  const oldest = rows.length ? parseDrawDayUtc(rows[rows.length - 1]!.draw_date ?? '') : null
  for (let i = rows.length - 1; i >= 0; i -= 1) {
    const num = Number(rows[i]!.special_number)
    const ms = parseDrawDayUtc(rows[i]!.draw_date ?? '')
    if (!Number.isFinite(num) || ms == null) continue
    const anchor = i + 1 < rows.length ? parseDrawDayUtc(rows[i + 1]!.draw_date ?? '') : null
    if (anchor != null) {
      const prev = seen.get(num)
      if (prev != null) {
        gaps.set(i, Math.max(0, Math.round((anchor - prev) / 86_400_000)))
      } else if (oldest != null) {
        // 从未开出过：从最早一期起算（与后端「未开出 = 起算日 + 1」同口径）
        gaps.set(i, Math.max(0, Math.round((anchor - oldest) / 86_400_000)) + 1)
      }
    }
    seen.set(num, ms)
  }
  return gaps
}
/** 长期基准（本池 283 期实测）：活跃 37.5% / 死区 42.8% / 极寒 19.8% */
const MARKET_STYLE_BASE: Record<string, number> = { active: 0.375, dead: 0.428, cold: 0.198 }
const marketStyle = computed(() => {
  const rows = normalizeDraws(rawDraws.value) // 最新在前
  const window = rows.slice(0, MARKET_STYLE_WINDOW)
  const empty = {
    total: 0,
    top: '',
    topLabel: '数据不足',
    tie: false,
    topShare: 0,
    topDelta: 0,
    streakBand: '',
    streakLabel: '',
    streak: 0,
    runStartPeriod: 0,
    prevRun: null as { band: string, bandLabel: string, length: number, fromPeriod: number, toPeriod: number } | null,
    streakRef: '',
    runs: [] as Array<{ band: string, bandLabel: string, length: number, fromPeriod: number, toPeriod: number }>,
    counts: [
      { key: 'active', label: '活跃 0–20', short: '活跃', count: 0, share: 0, base: 0.375, delta: 0 },
      { key: 'dead', label: '死区 21–69', short: '死区', count: 0, share: 0, base: 0.428, delta: 0 },
      { key: 'cold', label: '极寒 ≥70', short: '极寒', count: 0, share: 0, base: 0.198, delta: 0 },
    ],
    recent: [] as Array<{ period: number, number: number, gap: number | null, band: string, bandLabel: string }>,
  }
  if (window.length < 3) return empty

  // 每期开奖号「被开出前」的遗漏天数（口径见 specialGapDays）
  const gapByIndex = specialGapDays(rows)

  const buckets: Record<string, number> = { active: 0, dead: 0, cold: 0 }
  const recent: Array<{ period: number, number: number, gap: number | null, band: string, bandLabel: string }> = []
  let total = 0
  for (let i = 0; i < window.length; i += 1) {
    const num = Number(window[i].special_number)
    const gap = gapByIndex.get(i) ?? null
    let band = 'unknown'
    let bandLabel = '首次出现'
    if (gap != null) {
      if (gap <= 20) {
        band = 'active'
        bandLabel = '活跃'
      } else if (gap <= 69) {
        band = 'dead'
        bandLabel = '死区'
      } else {
        band = 'cold'
        bandLabel = '极寒'
      }
      buckets[band] += 1
      total += 1
    }
    recent.push({
      period: Number(window[i].period),
      number: num,
      gap,
      band,
      bandLabel,
    })
  }
  if (!total) return empty

  const order: Array<{ key: string, label: string, short: string }> = [
    { key: 'active', label: '活跃 0–20', short: '活跃' },
    { key: 'dead', label: '死区 21–69', short: '死区' },
    { key: 'cold', label: '极寒 ≥70', short: '极寒' },
  ]
  const counts = order.map(item => {
    const share = buckets[item.key] / total
    const base = MARKET_STYLE_BASE[item.key] ?? 0
    return {
      key: item.key,
      label: item.label,
      short: item.short,
      count: buckets[item.key],
      share,
      base,
      delta: share - base,
    }
  })
  const maxCount = Math.max(...counts.map(item => item.count))
  const leaders = counts.filter(item => item.count === maxCount)
  const top = leaders.length === 1 ? leaders[0]! : null
  // 最新连续同段（用于「连开N期」提示）
  let streak = 0
  const firstBand = recent[0]?.band ?? ''
  for (const row of recent) {
    if (row.band !== firstBand || !row.band || row.band === 'unknown') break
    streak += 1
  }
  // 连开段（按时间正序）：直接回答「连开两次 / 三次 / 切换一次」
  const runs: Array<{ band: string, bandLabel: string, length: number, fromPeriod: number, toPeriod: number }> = []
  for (let i = recent.length - 1; i >= 0; i -= 1) {
    const row = recent[i]!
    const last = runs[runs.length - 1]
    if (last && last.band === row.band) {
      last.length += 1
      last.toPeriod = row.period
      continue
    }
    runs.push({
      band: row.band,
      bandLabel: row.bandLabel,
      length: 1,
      fromPeriod: row.period,
      toPeriod: row.period,
    })
  }
  const runStartPeriod = runs.length ? runs[runs.length - 1]!.fromPeriod : 0
  const prevRun = runs.length > 1 ? runs[runs.length - 2]! : null
  // 历史参考（本池实测）：连开 N 期死区后，下期是否仍开死区。
  // 用与「当前状态」完全相同的遗漏口径全量现算，不写死数字（写死会随数据增长失真）。
  const fullBands: string[] = []
  for (let i = rows.length - 1; i >= 0; i -= 1) {
    const gap = gapByIndex.get(i)
    // 首次出现的号按极寒处理（与后端 omissions 同口径）
    fullBands.push(gap == null ? 'cold' : gap <= 20 ? 'active' : gap <= 69 ? 'dead' : 'cold')
  }
  const refGroups: Record<'1' | '2' | '3', { denom: number, hit: number }> = {
    '1': { denom: 0, hit: 0 },
    '2': { denom: 0, hit: 0 },
    '3': { denom: 0, hit: 0 },
  }
  let prevDead = 0
  for (let i = 0; i < fullBands.length; i += 1) {
    if (prevDead >= 1) {
      const hit = fullBands[i] === 'dead' ? 1 : 0
      if (prevDead === 1) {
        refGroups['1'].denom += 1
        refGroups['1'].hit += hit
      }
      if (prevDead >= 2) {
        refGroups['2'].denom += 1
        refGroups['2'].hit += hit
      }
      if (prevDead >= 3) {
        refGroups['3'].denom += 1
        refGroups['3'].hit += hit
      }
    }
    prevDead = fullBands[i] === 'dead' ? prevDead + 1 : 0
  }
  const refText = (key: '1' | '2' | '3'): string => {
    const group = refGroups[key]
    if (!group.denom) return ''
    const rate = (100 * group.hit) / group.denom
    return `${rate >= 10 ? rate.toFixed(0) : rate.toFixed(1)}%（${group.denom} 次）`
  }
  // 文案写的是「连 ≥N」，所以 streak=2 用「已连 ≥2 期」组，streak≥3 用「已连 ≥3 期」组
  const streakRef = firstBand === 'dead'
    ? (streak >= 3 ? refText('3') : streak === 2 ? refText('2') : refText('1'))
    : ''
  return {
    total,
    top: top?.key ?? '',
    topLabel: top ? top.label : leaders.map(item => item.label.split(' ')[0]).join(' / '),
    tie: leaders.length > 1,
    topShare: top?.share ?? maxCount / total,
    topDelta: top?.delta ?? 0,
    streakBand: firstBand,
    streakLabel: recent[0]?.bandLabel ?? '',
    streak,
    runStartPeriod,
    prevRun,
    streakRef,
    runs,
    counts,
    recent,
  }
})

/**
 * 市场风格形态提示（只展示、不下注）。
 *
 * 口径：把每期「被开出时」的遗漏折成 3 个风格码（A 活跃 0–20 / B 死区 21–69 / C 极寒 ≥70），
 * 取最近 2–3 期拼成形态码（从旧到新），与本池 296 期普查里**样本够**的 4 个形态比对。
 *
 * 为什么只有 4 个：296 期里 4 位形态只有 3 种样本 ≥8（最多 9 次），5 位没有任何形态达到 8 次。
 * 2/3 位里样本 ≥13 且卡方最高的就是 AB(31 次) / AA(30) / BC(17) / AAB(13)。
 * 走步回测 40–42%、置换检验 p≈0.49，**没有预测力**，所以这里只做标注，不参与选号、不改金额。
 */
const STYLE_PATTERN_HINTS: Record<string, { n: number, next: 'active' | 'dead' | 'cold', hit: number }> = {
  AB: { n: 31, next: 'dead', hit: 20 },
  AA: { n: 30, next: 'dead', hit: 15 },
  BC: { n: 17, next: 'dead', hit: 10 },
  AAB: { n: 13, next: 'dead', hit: 9 },
}
const STYLE_PATTERN_LABEL: Record<string, string> = { A: '活跃', B: '死区', C: '极寒' }
/** 倾向标签：键是 STYLE_PATTERN_HINTS 里的 next（active/dead/cold），不是形态字母 */
const STYLE_PATTERN_NEXT_LABEL: Record<'active' | 'dead' | 'cold', string> = {
  active: '活跃',
  dead: '死区',
  cold: '极寒',
}

const stylePatternHint = computed(() => {
  const rows = normalizeDraws(rawDraws.value) // 最新在前
  if (rows.length < 30) return null
  const gaps = specialGapDays(rows)
  // 本池内「之前出现过」的期才算真实遗漏；首次出现（无历史参照）不参与形态
  const appearsOlder = new Array<boolean>(rows.length).fill(false)
  const seen = new Set<number>()
  for (let i = rows.length - 1; i >= 0; i -= 1) {
    const num = Number(rows[i]!.special_number)
    if (seen.has(num)) appearsOlder[i] = true
    seen.add(num)
  }
  // 最近几期的风格码（新 → 旧）
  const letters: string[] = []
  for (let i = 0; i < rows.length && letters.length < 3; i += 1) {
    const gap = gaps.get(i)
    if (gap == null || !appearsOlder[i]) continue
    letters.push(gap <= 20 ? 'A' : gap <= 69 ? 'B' : 'C')
  }
  // 先试 3 位，再试 2 位；拼成从旧到新的形态码
  for (const length of [3, 2]) {
    if (letters.length < length) continue
    const code = letters.slice(0, length).reverse().join('')
    const stat = STYLE_PATTERN_HINTS[code]
    if (!stat) continue
    return {
      code,
      path: code.split('').map(ch => STYLE_PATTERN_LABEL[ch]).join('→'),
      n: stat.n,
      hit: stat.hit,
      share: Math.round((stat.hit / stat.n) * 100),
      next: stat.next,
      nextLabel: STYLE_PATTERN_NEXT_LABEL[stat.next],
    }
  }
  return null
})

/**
 * 市场风格时间轴：左起最新、右侧更早，块内上排开奖号、下排「被开出时」的遗漏天数。
 * 期数由 styleTimelineWindow 滑块控制（默认 10 期），只影响展示，不参与统计与选号。
 */
const styleTimeline = computed(() => {
  const rows = normalizeDraws(rawDraws.value)
  const window = rows.slice(0, Math.max(STYLE_TIMELINE_MIN, styleTimelineWindow.value))
  const gaps = specialGapDays(rows)
  return window.map((row, index) => {
    const gap = gaps.get(index) ?? null
    const band = gap == null ? 'unknown' : gap <= 20 ? 'active' : gap <= 69 ? 'dead' : 'cold'
    const bandLabel = band === 'active' ? '活跃' : band === 'dead' ? '死区' : band === 'cold' ? '极寒' : '首次出现'
    return { period: Number(row.period), number: Number(row.special_number), gap, band, bandLabel }
  })
})/**
 * 三段号码筛选：按当前遗漏把 1–49 分成 活跃 0–20 / 死区 21–69 / 极寒 ≥70。
 * 与票面同源口径；只用于快速查看，不参与选号。
 */
type BandKey = 'active' | 'dead' | 'cold'
const bandFilter = ref<BandKey | 'all'>('all')
const bandNumbers = computed(() => {
  const omissions = currentOmissions.value
  const inTicket = new Set((result.value?.picks ?? []).map(pick => Number(pick.number)))
  const groups: Record<BandKey, Array<{ number: number, days: number | null, inTicket: boolean }>> = {
    active: [],
    dead: [],
    cold: [],
  }
  for (let n = 1; n <= 49; n += 1) {
    const raw = omissions.get(n)
    const days = raw == null ? null : Number(raw)
    const key: BandKey = days == null ? 'cold' : days <= 20 ? 'active' : days <= 69 ? 'dead' : 'cold'
    groups[key].push({ number: n, days, inTicket: inTicket.has(n) })
  }
  const byGap = (a: { days: number | null, number: number }, b: { days: number | null, number: number }) =>
    (a.days ?? 9999) - (b.days ?? 9999) || a.number - b.number
  groups.active.sort(byGap)
  groups.dead.sort(byGap)
  groups.cold.sort(byGap)
  return groups
})
/**
 * 生肖筛选：点某个生肖只看它的号，并按当前遗漏天数排序。
 * 默认由浅到深（遗漏小的在前），可切换成由深到浅。与段筛选叠加时会重置为「全部」段。
 * 只读展示，不参与选号。
 */
const zodiacFilter = ref<string | null>(null)
const zodiacSortDesc = ref(false)

const bandList = computed(() => {
  const groups = bandNumbers.value
  let list = bandFilter.value === 'all'
    ? [...groups.active, ...groups.dead, ...groups.cold]
    : [...groups[bandFilter.value]]
  if (zodiacFilter.value) {
    list = list.filter(item => heatZodiacLabelByNumber.value.get(item.number) === zodiacFilter.value)
    const dir = zodiacSortDesc.value ? -1 : 1
    list.sort((a, b) => ((a.days ?? 9999) - (b.days ?? 9999)) * dir || a.number - b.number)
  }
  return list
})
const bandFilterOptions = computed(() => [
  { key: 'all' as const, label: '全部', count: 49 },
  { key: 'active' as const, label: '活跃 0–20', count: bandNumbers.value.active.length },
  { key: 'dead' as const, label: '死区 21–69', count: bandNumbers.value.dead.length },
  { key: 'cold' as const, label: '极寒 ≥70', count: bandNumbers.value.cold.length },
])

const zodiacOptions = computed(() => {
  const order: string[] = []
  const counts = new Map<string, number>()
  for (let n = 1; n <= 49; n += 1) {
    const label = heatZodiacLabelByNumber.value.get(n)
    if (!label) continue
    if (!counts.has(label)) order.push(label)
    counts.set(label, (counts.get(label) ?? 0) + 1)
  }
  return order.map(label => ({ label, count: counts.get(label) ?? 0 }))
})
function toggleZodiac(label: string) {
  if (zodiacFilter.value === label) {
    zodiacFilter.value = null
    return
  }
  zodiacFilter.value = label
  bandFilter.value = 'all'
}

/**
 * 尾数连开 / 差值连开检验：用两张图说明这两层没有可利用的规律。
 * 全部现算、只读展示，不参与选号、不改金额。
 */
const patternCheck = computed(() => {
  const rows = normalizeDraws(patternDraws.value ?? rawDraws.value) // 最新在前
  const nums = rows
    .slice()
    .reverse()
    .map(row => Number(row.special_number))
    .filter(n => Number.isFinite(n))
  const empty = {
    count: 0,
    tailGroups: [] as Array<{ tail: number, hit: number, denom: number, rate: number }>,
    tailRate: 0,
    tailBase: 9.9,
    diffPath: '',
    diffRate: 0,
    diffBase: 2.04,
    repeatPoints: [] as Array<{ x: number, y: number }>,
    diff5: { hit: 0, denom: 0 },
    latestDiff: 0,
  }
  if (nums.length < 20) return empty

  // 同尾连开：上期尾 = 本期尾
  const tailHit = new Array(10).fill(0)
  const tailDenom = new Array(10).fill(0)
  let tailSame = 0
  for (let i = 1; i < nums.length; i += 1) {
    const tail = nums[i - 1]! % 10
    tailDenom[tail] += 1
    if (nums[i]! % 10 === tail) {
      tailHit[tail] += 1
      tailSame += 1
    }
  }
  const total = nums.length - 1
  const tailGroups = Array.from({ length: 10 }, (_, tail) => {
    const denom = tailDenom[tail] ?? 0
    const hit = tailHit[tail] ?? 0
    return { tail, hit, denom, rate: denom ? (100 * hit) / denom : 0 }
  }).sort((a, b) => b.rate - a.rate || a.tail - b.tail)

  // 理论基准：按各尾覆盖号数加权（尾 0 只有 4 个号，其余 5 个）
  let baseSum = 0
  for (let tail = 0; tail < 10; tail += 1) {
    baseSum += ((tail === 0 ? 4 : 5) / 49) * ((tailDenom[tail] ?? 0) / total)
  }

  // 差值序列
  const diffs: number[] = []
  for (let i = 1; i < nums.length; i += 1) diffs.push(nums[i]! - nums[i - 1]!)
  const points = diffs.map((diff, index) => ({
    x: 6 + (index * 368) / Math.max(1, diffs.length - 1),
    y: 60 - (diff / 48) * 48,
    repeat: index > 0 && diffs[index - 1] === diff,
    diff,
  }))
  const diffSame = points.filter(point => point.repeat).length

  // 差 +5 之后再来一次 +5 的次数
  const diff5 = { hit: 0, denom: 0 }
  for (let i = 1; i < diffs.length; i += 1) {
    if (diffs[i - 1] !== 5) continue
    diff5.denom += 1
    if (diffs[i] === 5) diff5.hit += 1
  }

  return {
    count: nums.length,
    tailGroups,
    tailRate: (100 * tailSame) / total,
    tailBase: 100 * baseSum,
    diffPath: points
      .map((point, index) => `${index === 0 ? 'M' : 'L'}${point.x.toFixed(1)},${point.y.toFixed(1)}`)
      .join(' '),
    diffRate: (100 * diffSame) / Math.max(1, diffs.length - 1),
    diffBase: 2.04,
    repeatPoints: points.filter(point => point.repeat).map(point => ({ x: point.x, y: point.y })),
    diff5,
    latestDiff: diffs[diffs.length - 1] ?? 0,
  }
})

/** 尾连开条形宽度：固定按 20% 上限映射，便于与基准竖线比较 */
function tailBarWidth(rate: number): string {
  return `${Math.max(1, Math.min(100, (rate / 20) * 100))}%`
}
/** 基准竖线在条形轨道里的位置 */
const tailBaseLeft = computed(
  () => `${Math.min(100, (patternCheck.value.tailBase / 20) * 100)}%`,
)

/**
 * 反弹区间 ∩ 回马枪生肖 的交集号：只作人工单挑选号参考。
 *
 * 条件：落在 reboundSignal 给的号码区间内、生肖属于回马枪组、且遗漏不在 21–69 死区。
 * 纯展示，不参与选号、不改票面；区间本身落点≈随机，交集号不构成概率优势。
 */
const reboundCandidates = computed(() => {
  const rebound = reboundSignal.value
  const info = pullbackZodiacInfo.value
  if (!rebound || rebound.bandLow == null || rebound.bandHigh == null || !info) return []
  const low = rebound.bandLow
  const high = rebound.bandHigh
  const omissions = currentOmissions.value
  const inTicket = new Set((result.value?.picks ?? []).map(pick => Number(pick.number)))
  const out: Array<{
    number: number
    zodiac: string
    tail: number
    days: number | null
    inTicket: boolean
  }> = []
  for (const group of info.groups) {
    for (const item of group.numbers) {
      const n = Number(item.number)
      if (!Number.isFinite(n) || n < low || n > high) continue
      const days = omissions.get(n) ?? null
      if (days != null && days >= 21 && days <= 69) continue
      out.push({ number: n, zodiac: group.label, tail: n % 10, days, inTicket: item.inTicket })
    }
  }
  return out.sort((a, b) => (a.days ?? 999) - (b.days ?? 999))
})

/**
 * 12 生肖温度矩阵：横看中线（近30期）、纵看短线（近10期），按排名着色。
 * 口径与回抽判定完全一致（都是频次前 3，并列按名称序），纯展示、不参与选号。
 */
const zodiacMatrix = computed(() => {
  const rows = normalizeDraws(rawDraws.value)
  if (rows.length < 30) return null
  const labelOf = heatZodiacLabelByNumber.value
  if (!labelOf.size) return null
  const labels = [...new Set(labelOf.values())]
  const tally = (slice: typeof rows) => {
    const map = new Map<string, number>()
    for (const row of slice) {
      const label = labelOf.get(Number(row.special_number))
      if (!label) continue
      map.set(label, (map.get(label) ?? 0) + 1)
    }
    return map
  }
  const count30 = tally(rows.slice(0, 30))
  const count10 = tally(rows.slice(0, 10))
  const lastIndexOf = (slice: typeof rows) => {
    const map = new Map<string, number>()
    slice.forEach((row, idx) => {
      const label = labelOf.get(Number(row.special_number))
      if (label) map.set(label, idx)
    })
    return map
  }
  const order = (slice: typeof rows) => {
    const counts = tally(slice)
    const last = lastIndexOf(slice)
    return [...labels].sort((a, b) => {
      const diff = (counts.get(b) ?? 0) - (counts.get(a) ?? 0)
      if (diff) return diff
      const la = last.get(a) ?? 999
      const lb = last.get(b) ?? 999
      if (la !== lb) return la - lb
      return a < b ? -1 : a > b ? 1 : 0
    })
  }
  const order30 = order(rows.slice(0, 30))
  const order10 = order(rows.slice(0, 10))
  const hot30 = new Set(order30.slice(0, 3))
  const hot10 = new Set(order10.slice(0, 3))
  // 生肖遗漏期数：rows 按时间倒序，首个出现位置即「距今多少期没开」
  const gapOf = (label: string) => {
    const idx = rows.findIndex(row => labelOf.get(Number(row.special_number)) === label)
    return idx === -1 ? rows.length : idx
  }
  /**
   * 下期窗口方向（确定性，不预测开奖）：
   * 当前近 N 期窗口 = rows[0..N-1]（新→旧），下期开窗后滑出的是 rows[N-1]。
   *   滑出期是本生肖 → 未开则次数 −1、开出则不变 ⇒ down「即将减少」（预警）
   *   滑出期非本生肖 → 未开则不变、开出才 +1     ⇒ flat「持平」
   * 「必定增加」在开出前无法成立，因此不标 ↑；两种方向的具体次数都写进 tooltip。
   */
  const slideOutLabel = (size: number) => {
    const row = rows[size - 1]
    return row ? labelOf.get(Number(row.special_number)) ?? '' : ''
  }
  const out10 = slideOutLabel(10)
  const out30 = slideOutLabel(30)
  return order30.map((label, index) => {
    const in30 = hot30.has(label)
    const in10 = hot10.has(label)
    const state = in30 && in10 ? 'resonance' : in30 ? 'pullback' : in10 ? 'surge' : 'neutral'
    const c30 = count30.get(label) ?? 0
    const c10 = count10.get(label) ?? 0
    const drop10 = out10 === label
    const drop30 = out30 === label
    return {
      label,
      count30: c30,
      count10: c10,
      rank30: index + 1,
      rank10: order10.indexOf(label) + 1,
      gap: gapOf(label),
      state,
      dir10: drop10 ? 'down' as const : 'flat' as const,
      dir30: drop30 ? 'down' as const : 'flat' as const,
      tip10: `近10期 ${c10} 次：下期未开→${c10 - (drop10 ? 1 : 0)} 次，开出→${c10 + (drop10 ? 0 : 1)} 次（${drop10 ? '即将减少' : '持平，开出才 +1'}）`,
      tip30: `近30期 ${c30} 次：下期未开→${c30 - (drop30 ? 1 : 0)} 次，开出→${c30 + (drop30 ? 0 : 1)} 次（${drop30 ? '即将减少' : '持平，开出才 +1'}）`,
    }
  })
})

/**
 * 生肖三角砖塔：把按中线次数排好序的 12 生肖切成 1·2·2·3·4 五层，
 * 塔尖=最强，逐层加宽，形成三角积木轮廓（只展示，不参与选号、不改金额）。
 */
const zodiacPyramid = computed(() => {
  const rows = zodiacMatrix.value ?? []
  if (rows.length < 12) return []
  const sizes = [1, 2, 2, 3, 4]
  const out: (typeof rows)[] = []
  let cursor = 0
  for (const size of sizes) {
    out.push(rows.slice(cursor, cursor + size))
    cursor += size
  }
  return out
})

/**
 * 重炮生肖：取票面金额最高的号（同额取小号）所在生肖。
 * 回测 168 期：该生肖次期再现 24/168 = 14.29%（基准 8.45%，lift 1.69，z+2.72），只做展示标记。
 */
const heavyZodiacLabel = computed(() => {
  const picks = result.value?.picks ?? []
  if (!picks.length) return ''
  const labelOf = heatZodiacLabelByNumber.value
  let best: { amount: number, number: number } | null = null
  for (const pick of picks) {
    const amount = Number(pick.amount ?? 0)
    const number = Number(pick.number)
    if (!Number.isFinite(number)) continue
    if (!best || amount > best.amount || (amount === best.amount && number < best.number)) {
      best = { amount, number }
    }
  }
  return best ? (labelOf.get(best.number) ?? '') : ''
})

/** 4/2 过热生肖（近30期4次、近10期2次）：回测次期命中仅 0.34×，砖塔上淡化表示「避」 */
function isOverheatedZodiac(row: { count30: number, count10: number }): boolean {
  return row.count30 === 4 && row.count10 === 2
}

/** 1/0 淡出生肖（近30期1次、近10期0次）：次期命中 10.78%、lift 1.31，仅「观」不下重注 */
function isWatchZodiac(row: { count30: number, count10: number }): boolean {
  return row.count30 === 1 && row.count10 === 0
}

/** 4/0、5/0：命中率看似高但样本仅 29 / 7 次，只提示「样本少」不建议据此下注 */
function isThinSampleZodiac(row: { count30: number, count10: number }): boolean {
  return row.count10 === 0 && (row.count30 === 4 || row.count30 === 5)
}

/**
 * 生肖遗漏带（296 期回测口径，只提示、不改选号与金额）：
 *   rebound 回补带 = 漏 21–23（主信号）：单肖口径 21/115 = 18.26%（基准 8.22%，lift 2.22，z +3.92）；
 *     按期聚合 21/99 = 21.21%（期望 9.54%，z +3.95）；打乱序列置换检验 p≈0.02；
 *     分半 11.3% / 14.9% 方向一致。约 62% 的期无信号。
 *     注意：20–30 整段都偏高，31 起才衰减到随机——
 *       20–24 = 15.76%（z +3.91）、25–30 = 14.58%（z +2.30）、31–40 = 6.56%（−0.46）、41+ = 8.33%。
 *   near30 = 漏 26–35（观察）：合计 lift 1.47、z +1.63，不显著且样本少。
 *   near10 = 漏 8–13（降级）：lift 1.10，无显著优势，只保留灰色文字记录位置。
 */
function nearGapBand(row: { gap: number }): 'rebound' | 'near10' | 'near30' | null {
  if (row.gap >= 21 && row.gap <= 23) return 'rebound'
  if (row.gap >= 8 && row.gap <= 13) return 'near10'
  if (row.gap >= 26 && row.gap <= 35) return 'near30'
  return null
}

/**
 * 已错过回补窗口：漏 ≥24 说明它已经完整穿过 21–23 而没开（定义上必然成立）。
 * 砖块变灰、角标写「已错过」，避免误以为它还在有效窗口里。
 */
function isMissedWindow(row: { gap: number }): boolean {
  return row.gap >= 24
}

/**
 * 回补带独立高亮区：当前落在漏 21–23 的生肖及其全部号码。
 * 与砖塔上的「回补」角标同源同口径，单独成块是因为砖塔有 12 块、主信号容易被淹没。
 */
const reboundBandZodiacs = computed(() => {
  const rows = zodiacMatrix.value ?? []
  if (!rows.length) return []
  const labelOf = heatZodiacLabelByNumber.value
  const omissions = currentOmissions.value
  const ticket = new Set((result.value?.picks ?? []).map(pick => Number(pick.number)))
  return rows
    .filter(item => nearGapBand(item) === 'rebound')
    .sort((a, b) => a.gap - b.gap)
    .map(item => ({
      label: item.label,
      gap: item.gap,
      count10: item.count10,
      count30: item.count30,
      numbers: [...labelOf.entries()]
        .filter(([, label]) => label === item.label)
        .sort((a, b) => a[0] - b[0])
        .map(([number]) => ({
          number,
          days: omissions.get(number) ?? null,
          inTicket: ticket.has(number),
        })),
    }))
})


const scope = computed(() => scopeLabel(sampleSize.value))
const truncated = computed(() => sampleSize.value >= SAMPLE_LIMIT)

/* ---------------- 01 - 49 出现热度（与开奖页同一口径：只数本池已导入样本） ---------------- */

/**
 * 数据源复用本页已抓取的样本（`draws-sample` = GET /api/draws），**不新增请求**。
 * 口径与开奖页一致：只统计「本池已导入」记录里特码的出现次数，不涉及任何全市场 / 预测语义。
 *
 * 「统计期数」窗口只是本页展示状态：默认取最大档（= 本页一次能加载的全部样本），
 * 切换只重算热度网格，不写库、不进任何请求体（api.recommend 的参数完全不受影响）。
 */
const heatWindowOptions = STATS_SAMPLE_LIMIT_OPTIONS.filter(
  option => Number.isFinite(option) && option <= SAMPLE_LIMIT,
)
/** 默认档 = 最大可选档（= 单次加载上限）：首屏等同「统计全部已加载样本」，行为与改动前一致 */
const HEAT_WINDOW_DEFAULT = heatWindowOptions.includes(100)
  ? 100
  : (heatWindowOptions[heatWindowOptions.length - 1] ?? SAMPLE_LIMIT)
const heatWindow = ref(HEAT_WINDOW_DEFAULT)

/** 实际参与统计的期数：本池更少时以全部期数为准（min 保证任何 slice 都不越界） */
const heatWindowEffective = computed(() => Math.min(heatWindow.value, sampleSize.value))

/**
 * 窗口内开奖记录。listDraws 返回**新→旧**（同类页面一致约定：本池最新一期在 [0]），
 * 所以「最近 N 期」= slice(0, N)；本池不足 N 期时切片天然返回全部，无需特判。
 */
const heatWindowDraws = computed(() => {
  const newestFirst = normalizeDraws(rawDraws.value)
  return newestFirst.slice(0, heatWindowEffective.value)
})

const heatCounts = computed(() => {
  const map = new Map<number, number>()
  for (const draw of heatWindowDraws.value) {
    map.set(draw.special_number, (map.get(draw.special_number) ?? 0) + 1)
  }
  return map
})

/** 近 100 期特码出现次数（固定窗口，与热度网格的可调窗互不影响） */
const recent100Counts = computed(() => {
  const map = new Map<number, number>()
  for (const draw of normalizeDraws(rawDraws.value).slice(0, 100)) {
    map.set(draw.special_number, (map.get(draw.special_number) ?? 0) + 1)
  }
  return map
})

/**
 * 平推号描述性数据：遗漏天数 + 近 100 期出现次数（不改变下期概率）。
 * 号码行下方已有引擎给出的 reason（其中自带「遗漏N天」），此时只补近 100 期次数，避免同一信息重复两行。
 */
function pickHistoryText(number: number, includeOmit = true): string {
  const count = recent100Counts.value.get(number) ?? 0
  if (!includeOmit) return `近100期 ${count} 次`
  const days = heatDaysSinceLastByNumber.value.get(number)
  return `遗漏 ${heatDaysSinceShort(days)} · 近100期 ${count} 次`
}

/** 01 - 49 固定 49 格；格内附带生肖、距上次出现；本期推荐号码由 HeatGrid marked 角标「预」标识 */
const heatCells = computed(() => {
  const lat = result.value?.lattice
  const bandSet = new Set(
    lat?.enabled && lat.band
      ? (lat.numbers ?? []).filter(row => row.in_band).map(row => pad(row.number))
      : [],
  )
  return Array.from({ length: 49 }, (_, index) => {
    const number = index + 1
    const padded = pad(number)
    const count = heatCounts.value.get(number) ?? 0
    const zodiac = heatZodiacLabelByNumber.value.get(number) ?? ''
    const days = heatDaysSinceLastByNumber.value.get(number)
    const omitShort = heatDaysSinceShort(days)
    const inBand = bandSet.has(padded)
    let hint = `所选期数内特码出现 ${count} 次`
    if (zodiac) hint += ` · 生肖 ${zodiac}`
    hint += ` · 距上次 ${avoidColdDaysText(days)}`
    if (inBand) hint += ' · 预测波动带内'
    return {
      number: padded,
      value: count,
      label: zodiac || undefined,
      sublabel: omitShort,
      hint,
      // 与「市场风格」卡同源的三段配色：活跃 0–20 / 死区 21–69 / 极寒 ≥70
      band: days == null ? '' : days <= 20 ? 'active' : days <= 69 ? 'dead' : 'cold',
    }
  })
})

/** 本期推荐号码（热度网格角标「预」；与 result.picks 一致，约 bet_count 注） */
const heatPickMarkedNumbers = computed(() =>
  (result.value?.picks ?? []).map(pick => pad(pick.number)),
)

/** 号码 → 生肖（农历年口径）：体检标签按这个映射判断「肖热」 */
const zodiacLabelOfNumber = computed(() => {
  const map = new Map<number, string>()
  for (const row of heatZodiacTable.value?.numbers ?? []) {
    if (row.zodiac_label) map.set(row.number, row.zodiac_label)
  }
  return (number: number) => map.get(number) ?? null
})

/** 票面体检：只读标签，不改选号、不改金额 */
const ticketCheckItems = computed(() =>
  buildTicketCheck({
    numbers: (result.value?.picks ?? []).map(pick => pick.number),
    draws: normalizeDraws(rawDraws.value).map(item => ({ special_number: item.special_number })),
    zodiacOf: zodiacLabelOfNumber.value,
    multiplier: result.value?.multiplier,
  }),
)

/** 距离带覆盖（第 8 条）单独取出来整块展示：只提示覆盖偏向，不加注 */
const distanceCheck = computed(() =>
  ticketCheckItems.value.find(item => item.key === 'distance-band') ?? null,
)


/** 以第 refIndex 期（0 = 最新一期）为时点的各号遗漏（期数口径，0 = 该期就是它） */
function omissionMapFromRows(rows: Array<{ special_number: number | string }>, refIndex: number) {
  const map = new Map<number, number>()
  for (let index = refIndex; index < rows.length; index += 1) {
    const number = Number(rows[index]?.special_number)
    if (!Number.isFinite(number) || map.has(number)) continue
    map.set(number, index - refIndex)
  }
  return map
}

/**
 * 票面追号位（只提示：不改票面、不改金额、不进单注）：
 * 上期冻结票面里「漏 90–149」的号，取漏最深的 1 个，每期 10 元、只追 1 期。
 *
 * 回测（`chase_slot.py` 292 期走步，赔率 47、每号 10 元）：
 *   - 只追 1 期：171 次投注 / 15 中 / 8.77%（4.3× 基准 2.04%）/ 净利 +5340 / ROI +312.3% / 最长连黑 22；
 *   - 追 2 期 7.82%（+267.6%）、追 3 期 7.78%（+265.6%）→ 边际为负，所以同一注只追 1 期；
 *   - 对照：不限票面的「漏 90–149 最深」3.94%、「全池漏最深」3.08%、「漏 ≥150」1.77% 且亏损，
 *     说明「上期票面」这层筛选才是关键（约 41% 的期数没有候选，自动空仓）。
 */
const CHASE_SLOT_STAKE = 10
const chaseSlot = computed(() => {
  const rows = normalizeDraws(rawDraws.value)
  const latest = rows[0]
  if (!latest) return null
  const records = ledgerRecords.value?.records ?? []
  const sameSource = prevTicketData.value?.history ?? []
  /** 取某期的票面号：优先「页面同源实时口径」，缺失时退回账本冻结票面 */
  const ticketOf = (period: number): number[] => {
    const hit = sameSource.find(item => Number(item.period) === period)
    if (hit?.picks?.length) return hit.picks.map(pick => Number(pick.number))
    let found: number[] = []
    for (const record of records) {
      if (Number(record.period) !== period) continue
      const entry = (record.strategies ?? []).find(item => item.strategy === 'POLAR_HUNTER_8')
      if (entry?.picks?.length) found = entry.picks.map(pick => Number(pick))
    }
    return found
  }
  /** 上期票面的重注号（页面当时展示的那张，含金额） */
  const heavyOf = (period: number) => {
    const hit = sameSource.find(item => Number(item.period) === period)
    if (!hit?.heavy) return null
    return { number: Number(hit.heavy.number), amount: Number(hit.heavy.amount ?? 0) }
  }
  const prevPeriod = Number(latest.period)
  const prevPicks = ticketOf(prevPeriod)
  if (!prevPicks.length) return null

  const labelOf = zodiacLabelOfNumber.value
  const inTicket = new Set((result.value?.picks ?? []).map(pick => Number(pick.number)))
  const poolOf = (picks: number[], gaps: Map<number, number>) =>
    picks
      .map(number => ({ number, days: gaps.get(number) ?? null }))
      .filter(item => item.days != null && item.days >= 90 && item.days <= 149)
      .sort((a, b) => (b.days ?? 0) - (a.days ?? 0) || a.number - b.number)

  // 当前时点 = 最新一期已开，票面取「最新一期那一张」，遗漏取开奖后口径
  const gapsNow = omissionMapFromRows(rows, 0)
  const pool = poolOf(prevPicks, gapsNow)
  const top = pool[0] ?? null
  // 上期重注号当前遗漏：写清「规则不吃重注、只看遗漏区间」，避免和重注号混淆
  const prevHeavyNow = heavyOf(prevPeriod)
  const prevHeavy = prevHeavyNow
    ? { ...prevHeavyNow, days: gapsNow.get(prevHeavyNow.number) ?? null }
    : null

  // 上一注回看：再上一期票面的候选追到最新这一期，结果已知
  const beforePeriod = rows[1] ? Number(rows[1].period) : null
  const beforePicks = beforePeriod == null ? [] : ticketOf(beforePeriod)
  const beforeTop = beforePicks.length
    ? (poolOf(beforePicks, omissionMapFromRows(rows, 1))[0] ?? null)
    : null
  const lastRound = beforePicks.length
    ? {
        number: beforeTop?.number ?? null,
        hit: beforeTop != null && beforeTop.number === Number(latest.special_number),
      }
    : null

  return {
    prevPeriod,
    prevPicks,
    /** 上期票面的重注号、金额与当前遗漏（页面同源），用来自证「上期票面」并解释为何不追它 */
    prevHeavy,
    pool,
    top,
    zodiac: top ? labelOf(top.number) : null,
    inTicket: top ? inTicket.has(top.number) : false,
    lastRound,
    stake: CHASE_SLOT_STAKE,
  }
})

/** 遗漏低效段（第 9 条）：极寒浅层 70–89 / 死区深段 51–60，弱排除，可人工取舍 */
const omissionBandCheck = computed(() =>
  ticketCheckItems.value.find(item => item.key === 'omission-band') ?? null,
)

/**
 * 相邻差值最热榜（滚动绝对值，与 /stats/trend 的差值口径一致）。
 * 近 10 / 近 30 期各取出现次数最多的前 3 个差值（次数相同取差值小的）。
 */
const diffSeriesRecent = computed(() => {
  const specials = normalizeDraws(rawDraws.value).map(item => Number(item.special_number))
  const list: number[] = []
  for (let index = 0; index + 1 < specials.length; index += 1) {
    list.push(Math.abs(specials[index]! - specials[index + 1]!))
  }
  return list
})

function hottestDiffs(windowSize: number) {
  const counts = new Map<number, number>()
  for (const diff of diffSeriesRecent.value.slice(0, windowSize)) {
    counts.set(diff, (counts.get(diff) ?? 0) + 1)
  }
  return [...counts.entries()]
    .map(([diff, count]) => ({ diff, count }))
    .sort((a, b) => b.count - a.count || a.diff - b.diff)
    .slice(0, 3)
}

const diffHot10 = computed(() => hottestDiffs(10))
const diffHot30 = computed(() => hottestDiffs(30))

/** 两个窗口都进前 3 的差值：最值得盯的距离 */
const diffHotShared = computed(() => {
  const set10 = new Set(diffHot10.value.map(item => item.diff))
  return new Set(diffHot30.value.filter(item => set10.has(item.diff)).map(item => item.diff))
})

/** 两窗最热榜的展示配置：10 期玫红 / 30 期浅蓝（与走势页差值图同配色） */
const diffHotWindows = computed(() => [
  { size: 10, rows: diffHot10.value, tone: 'rose' },
  { size: 30, rows: diffHot30.value, tone: 'sky' },
])

/** 第 8 / 9 条面板：大结论徽章配色（绿=可追/覆盖到位，红=不追，琥珀=告警） */
function verdictClass(tone?: string): string {
  if (tone === 'good') return 'border-emerald-400/60 bg-emerald-400/25 text-emerald-50'
  if (tone === 'bad') return 'border-rose-400/60 bg-rose-400/25 text-rose-50'
  if (tone === 'warn') return 'border-amber-400/60 bg-amber-400/25 text-amber-50'
  return 'border-white/20 bg-white/10 text-slate-100'
}

/** 第 8 / 9 条面板：外框配色跟着结论方向走 */
function panelToneClass(tone?: string): string {
  if (tone === 'good') return 'border-emerald-400/40 bg-emerald-400/[0.09]'
  if (tone === 'bad') return 'border-rose-400/45 bg-rose-400/[0.09]'
  if (tone === 'warn') return 'border-amber-400/45 bg-amber-400/[0.09]'
  return 'border-white/15 bg-white/[0.05]'
}

/** 待剔号清单：把命中的号码与原因拼成一行，光看标签数不出来是哪个号 */
const ticketCheckPending = computed(() =>
  ticketCheckItems.value
    .filter(item => item.strength !== '参考' && item.numbers.length)
    .map(item => ({
      key: item.key,
      text: `${item.numbers.map(n => String(n).padStart(2, '0')).join('、')}（${item.label}·${item.strength}）`,
    })),
)

/**
 * 票面徽标：把体检命中的号码直接标在票面卡片上（硬排除红 / 弱排除琥珀）。
 * 只加标记，不改号码、不改金额。
 */
/**
 * 票面徽标短标签。必须覆盖 ticketCheck 的全部 key——
 * 之前用三元链兜底，任何未列出的 key（距离带 / 遗漏低效段 / 择时档位）
 * 都会被误标成「邻号同尾」，属于标签错配。
 */
const TICKET_CHECK_SHORT_LABELS: Record<string, string> = {
  'hot-zodiac': '肖热',
  'repeat-number': '连开2次',
  'overheat-zodiac': '4/2虚化',
  'resonance-zodiac': '共振追高',
  'near-prev': '邻号同尾',
  'timing': '择时档位',
  'distance-band': '距离带',
  'omission-band': '遗漏分布',
}

const ticketCheckFlags = computed(() => {
  const map = new Map<number, Array<{ key: string; label: string; strong: boolean }>>()
  for (const item of ticketCheckItems.value) {
    if (item.strength === '参考') continue
    const label = TICKET_CHECK_SHORT_LABELS[item.key] ?? item.label
    for (const number of item.numbers) {
      const list = map.get(number) ?? []
      list.push({ key: item.key, label, strong: item.strength === '硬排除' })
      map.set(number, list)
    }
  }
  return map
})

function checkFlagsOf(number: number) {
  return ticketCheckFlags.value.get(number) ?? []
}

/** 本期预测号里落在预测带外的（点阵 / 热力勾选时用 bloom 红，与改造前一致） */
const heatPickOutBandNumbers = computed(() =>
  (result.value?.picks ?? [])
    .filter(pick => pick.in_lattice_band !== true)
    .map(pick => pad(pick.number)),
)

/** 图例口径随所选窗口走，保证图例与格子永不打架（只描述样本内计数，无预测含义） */
const heatScope = computed(() => scopeLabel(heatWindowEffective.value))

/** 本池最新一期特码（仅用于在热度网格上高亮这一格，样本为空时 null） */
const latestSampleNumber = computed(
  () => normalizeDraws(rawDraws.value)[0]?.special_number ?? null,
)

/** 本池最新一期期号 + 开奖日（开奖大球下方展示，明确是哪一期） */
const latestPeriodLabel = computed(() => {
  const latest = normalizeDraws(rawDraws.value)[0]
  return latest ? periodText(latest) : ''
})
const latestDateLabel = computed(
  () => normalizeDraws(rawDraws.value)[0]?.draw_date ?? '',
)

function recommendPayload() {
  return {
    mode: mode.value,
    bet_count: betCount.value,
    amount_seed: amountSeed.value,
    // 必须带整数：undefined 会被 JSON 丢掉，后端永远当成第 0 批
    pick_seed: pickRerollCount.value,
    trend_bias: 'neutral' as const,
    trend_window: trendWindow.value,
    stake_top: mode.value === 'ladder' ? stakeTop.value : undefined,
    pattern_mode: patternMode.value,
    strategy: strategyMode.value,
  }
}

const {
  data: rawResult,
  pending,
  error,
} = await useAsyncData<RecommendResult>(
  () =>
    `recommend:${mode.value}:${patternMode.value}:${strategyMode.value}:${betCount.value}:${trendWindow.value}:${stakeTop.value}:${pickRerollCount.value}:${rerollCount.value}`,
  () => api.recommend(recommendPayload()),
  {
    // 禁止用 SSR/静态 payload 顶掉换批结果（固定 key 时 refresh 会一直吐首屏那批号）
    getCachedData: () => undefined,
  },
)

const generateBusy = computed(() => pending.value || generating.value)

/** 同一组参数已生成过的阵型直接复用，来回切换不再重复等待远程请求。 */
const recommendationCache = new Map<string, RecommendResult>()
if (rawResult.value) {
  recommendationCache.set(JSON.stringify(recommendPayload()), rawResult.value)
}

/**
 * 展示层归一化：把 recommend payload 里「模板按数组用」的字段补齐为数组。
 *
 * 为什么必须做：`RecommendResult` 的字段类型只是**编译期**约定，运行时不校验 ——
 * 只要响应里缺 `notes` / `picks` 等数组字段（旧版 / 部分 / 被代理截断的 payload），
 * 模板里 `result.notes.length`、`result.picks.length` 就会在渲染期抛
 * `Cannot read properties of undefined (reading 'length')`（本页历史崩溃点即
 * `result.notes.length`）。这里只在拿到对象时补齐缺失数组（缺字段按「无内容」展示，
 * 不编造），拿不到数据（undefined / null / 非对象）时原样返回 undefined，
 * 因此 `!result` 与 error 分支的语义完全不变。
 */
function normalizeRecommendResult(raw: unknown): RecommendResult | undefined {
  if (!raw || typeof raw !== 'object') return undefined
  const source = raw as Partial<RecommendResult>
  const asArray = <T>(value: T[] | null | undefined): T[] =>
    Array.isArray(value) ? value : []
  const soft = source.soft_weights
  const pivots = source.price_pivots
  return {
    ...(source as RecommendResult),
    picks: asArray(source.picks),
    notes: asArray(source.notes),
    missing_waves: asArray(source.missing_waves),
    focus_order: asArray(source.focus_order),
    latest_zodiac: asArray(source.latest_zodiac),
    ...(pivots
      ? {
          price_pivots: {
            ...pivots,
            support: asArray(pivots.support),
            resistance: asArray(pivots.resistance),
            preferred_numbers: asArray(pivots.preferred_numbers),
          },
        }
      : {}),
    ...(soft
      ? {
          soft_weights: {
            ...soft,
            repeat_number_picks: asArray(soft.repeat_number_picks),
            repeat_zodiac_picks: asArray(soft.repeat_zodiac_picks),
            stale_picks: asArray(soft.stale_picks),
          },
        }
      : {}),
  }
}

/** 模板统一读这个归一化后的对象（`result.value` 语义不变，只是数组字段一定存在） */
const result = computed(() => normalizeRecommendResult(rawResult.value))

/** 连黑提醒（后端只告警不拦功能）：连黑超过 3 把时展示提示卡 */
const fuseAlert = computed(() => result.value?.fuse_alert ?? null)

/**
 * 手动参考：段内连开 → 本期跳过（只提示，**不改票面、不改执行建议**）。
 *
 * 触发条件：最新一期开出的号，在它**开出时**的遗漏落在 21–69 段；
 * 往前连续多期都这样时，streak 记录连开长度。
 * 恢复条件：某一期开奖号离开 21–69 段（遗漏 <21 或 >69），提示自动消失。
 *
 * 回测 221 期（aggro 8 码、票面真实金额）：
 *   · 段内连开期间出手 95 期，命中 8 期 = 8.4%，净 −1106（ROI −32.0%）
 *   · 段外 126 期，命中 30 期 = 23.8%，净 +16699（ROI +192.4%）
 *   · 46 个 5× 期**全部**出现在段外，所以跳过不会错过 5× 出手
 */
const bandSkipInfo = computed(() => {
  const rows = normalizeDraws(rawDraws.value)
  if (rows.length < 2) return null
  let streak = 0
  let days = 0
  let number = 0
  let period: string | number = ''
  for (let i = 0; i < rows.length - 1; i += 1) {
    const num = Number(rows[i].special_number)
    const dayMs = parseDrawDayUtc(rows[i].draw_date ?? '')
    let prevMs: number | null = null
    for (let j = i + 1; j < rows.length; j += 1) {
      if (Number(rows[j].special_number) === num) {
        prevMs = parseDrawDayUtc(rows[j].draw_date ?? '')
        break
      }
    }
    if (dayMs == null || prevMs == null) break
    const gap = Math.round((dayMs - prevMs) / 86_400_000)
    if (gap < 21 || gap > 69) break
    if (streak === 0) {
      streak = 1
      days = gap
      number = num
      period = rows[i].period
    } else {
      streak += 1
    }
  }
  if (!streak) return null
  return { streak, days, number, period }
})

/** 点阵 / 热力共用：当前选中会连线的号码（默认 = 本期预测 picks） */
const latticeSelected = ref<number[]>([])

const latticePickSet = computed(() => {
  const set = new Set<number>()
  for (const pick of result.value?.picks ?? []) {
    const n = Number(pick.number)
    if (Number.isFinite(n) && n >= 1 && n <= 49) set.add(Math.trunc(n))
  }
  return set
})

function syncLatticeSelectedFromPicks() {
  latticeSelected.value = [...latticePickSet.value].sort((a, b) => a - b)
}

watch(
  () => (result.value?.picks ?? []).map(pick => Number(pick.number)).join(','),
  () => {
    syncLatticeSelectedFromPicks()
  },
  { immediate: true },
)

function toggleLatticeNumber(raw: number | string) {
  const n = typeof raw === 'number' ? raw : Number(String(raw).replace(/^0+/, '') || raw)
  if (!Number.isFinite(n)) return
  const num = Math.trunc(n)
  if (num < 1 || num > 49) return
  const set = new Set(latticeSelected.value)
  if (set.has(num)) set.delete(num)
  else set.add(num)
  latticeSelected.value = [...set].sort((a, b) => a - b)
}

const heatSelectedNumbers = computed(() => latticeSelected.value.map(pad))

const latticeSelectedCount = computed(() => latticeSelected.value.length)

/** 热力格自定义投注串同样执行绝对平推，不再按筹码模式重算金额。 */

function buildSelectionCopyText(picks: Array<{ number: number; amount: number }>): string {
  if (!picks.length) return ''
  const groups: Array<{ amount: number; numbers: number[] }> = []
  const amountIndex = new Map<number, number>()
  for (const pick of picks) {
    const amount = Math.trunc(pick.amount)
    const number = Math.trunc(pick.number)
    const idx = amountIndex.get(amount)
    if (idx === undefined) {
      amountIndex.set(amount, groups.length)
      groups.push({ amount, numbers: [number] })
    } else {
      groups[idx].numbers.push(number)
    }
  }
  // 号码用短横连接，金额直接跟在号码后（不加冒号，单号也带「各」）
  const lines: string[] = []
  for (const group of groups) {
    const joined = group.numbers.map(pad).join('-')
    lines.push(`${joined}各${group.amount}元；`)
  }
  return lines.join('\n')
}

const selectionTicketPicks = computed(() => {
  const selected = new Set(latticeSelected.value)
  const originalPicks = new Map((result.value?.picks ?? []).map(pick => [pick.number, pick]))
  const heavyReasons = new Map((result.value?.heavy_picks ?? []).map(pick => [pick.number, pick.reason]))
  const ordered: number[] = []
  for (const pick of result.value?.picks ?? []) {
    const num = Math.trunc(Number(pick.number))
    if (selected.has(num) && !ordered.includes(num)) ordered.push(num)
  }
  for (const num of [...selected].sort((a, b) => a - b)) {
    if (!ordered.includes(num)) ordered.push(num)
  }
  return ordered.map(number => {
    const original = originalPicks.get(number)
    return {
      number,
      base_amount: original?.base_amount ?? 3,
      add_amount: original?.add_amount ?? 0,
      amount: original?.amount ?? 3,
      heavy_label: original?.heavy_label ?? '',
      heavy_reason: heavyReasons.get(number) ?? '',
    }
  })
})

/** 票上全部重炮（加注 > 0 且有标签） */
const heavyAllPicks = computed(() =>
  selectionTicketPicks.value.filter(pick => pick.add_amount > 0 && pick.heavy_label),
)
/** 重炮加注卡只留**金额最大**的一个（同额取加注更多，再同则取小号），不再并列展示 */
const heavyTicketPicks = computed(() => {
  const list = heavyAllPicks.value
  if (list.length <= 1) return list
  const top = list.reduce((best, pick) => {
    if (pick.amount !== best.amount) return pick.amount > best.amount ? pick : best
    if (pick.add_amount !== best.add_amount) return pick.add_amount > best.add_amount ? pick : best
    return pick.number < best.number ? pick : best
  })
  return [top]
})
const heavyAddTotal = computed(() =>
  heavyTicketPicks.value.reduce((sum, pick) => sum + pick.add_amount, 0),
)
/** 票上**全部**重炮的加注合计（重炮卡只展示最大的一个，但钱还是这张票的总加注） */
const heavyAddTotalAll = computed(() =>
  heavyAllPicks.value.reduce((sum, pick) => sum + pick.add_amount, 0),
)

/**
 * 短线双窗（近 10 / 近 30 期）：每个号在窗口内的出现次数与冷热档。
 *
 * 口径：只用开奖前可见的最近 10 / 30 期，不含目标期；滚动窗口，不拿全量历史拟合。
 * 冷 = 近10期没开过；温 = 近10期开过 1 次；热 = 近10期开过 ≥2 次，或近30期开过 ≥3 次。
 * 只读展示，不参与选号、不改金额、不影响倍数。命中率为样本内倾向，不是预测。
 */
type ShortWindowTier = 'cold' | 'warm' | 'hot'
const SHORT_WINDOW_TIER_LABEL: Record<ShortWindowTier, string> = {
  cold: '冷',
  warm: '温',
  hot: '热',
}
const SHORT_WINDOW_TIER_NOTE: Record<ShortWindowTier, string> = {
  cold: '近30期都没开过：全池单号 2.15%（220 期）',
  warm: '近10期没开、近30期出过：2.08%',
  hot: '近10期开过：1.67%，同比最低，不建议重注',
}
const shortWindowRows = computed(() => {
  const recent = normalizeDraws(rawDraws.value).slice(0, 30)
  const count10 = new Map<number, number>()
  const count30 = new Map<number, number>()
  recent.forEach((draw, index) => {
    const number = draw.special_number
    count30.set(number, (count30.get(number) ?? 0) + 1)
    if (index < 10) count10.set(number, (count10.get(number) ?? 0) + 1)
  })
  const inTicket = new Set(selectionTicketPicks.value.map(pick => pick.number))
  const zodiacOf = heatZodiacLabelByNumber.value
  return Array.from({ length: 49 }, (_, index) => index + 1).map((number) => {
    const ten = count10.get(number) ?? 0
    const thirty = count30.get(number) ?? 0
    const tier: ShortWindowTier = ten >= 1 ? 'hot' : thirty >= 1 ? 'warm' : 'cold'
    return { number, ten, thirty, tier, inTicket: inTicket.has(number), zodiac: zodiacOf.get(number) ?? '' }
  })
})
const shortWindowSummary = computed(() => {
  const pool: Record<ShortWindowTier, number> = { cold: 0, warm: 0, hot: 0 }
  const ticket: Record<ShortWindowTier, number> = { cold: 0, warm: 0, hot: 0 }
  for (const row of shortWindowRows.value) {
    pool[row.tier] += 1
    if (row.inTicket) ticket[row.tier] += 1
  }
  return { pool, ticket }
})

/**
 * 短线双窗砖塔：49 个号按「热→温→冷、近30期次数少→多、号码小→大」排好后，
 * 切成 1·3·5·7·9·11·13 七层（合计 49），塔尖最热、塔基最冷。
 * 只展示，不参与选号、不改金额。
 */
const SHORT_WINDOW_PYRAMID_ROWS = [1, 3, 5, 7, 9, 11, 13]
const shortWindowPyramid = computed(() => {
  const tierRank: Record<ShortWindowTier, number> = { hot: 0, warm: 1, cold: 2 }
  const sorted = [...shortWindowRows.value].sort((a, b) =>
    tierRank[a.tier] - tierRank[b.tier]
    || a.thirty - b.thirty
    || a.ten - b.ten
    || a.number - b.number)
  const out: (typeof sorted)[] = []
  let cursor = 0
  for (const size of SHORT_WINDOW_PYRAMID_ROWS) {
    out.push(sorted.slice(cursor, cursor + size))
    cursor += size
  }
  return out
})
/**
 * 砖块配色：一档一色 —— 热=红、温=琥珀、冷=偏蓝，方便一眼扫。
 */
function shortWindowChipClass(item: { tier: ShortWindowTier }): string {
  if (item.tier === 'hot') return 'border-rose-400/50 bg-rose-500/15 text-rose-200'
  if (item.tier === 'warm') return 'border-amber-400/40 bg-amber-500/10 text-amber-200'
  return 'border-sky-400/40 bg-sky-500/10 text-sky-200'
}

/**
 * 避坑提示：三条已证实的**负向**规则，只用近 10 期与上期数据检查当前票面是否踩中。
 *
 * 三条的历史命中率都低于随机基线（样本 250–257 期）：
 *   近10最热2肖 10.51% vs 16.33%（z −2.52）
 *   近10最热8码 12.00% vs 16.33%（z −1.85）
 *   上期同尾      7.20% vs 10.03%（z −1.49）
 * 只做提示，不剔除号码、不改金额、不影响倍数。
 */
const pitfallRows = computed(() => {
  const draws = normalizeDraws(rawDraws.value)
  const last10 = draws.slice(0, 10)
  const picks = selectionTicketPicks.value
  const tickets = new Set(picks.map(pick => pick.number))
  const labelOf = heatZodiacLabelByNumber.value

  // 1) 近10期最热 2 肖（按出现次数，同次数按名称排序保持稳定）
  const zodiacCount = new Map<string, number>()
  for (const draw of last10) {
    const label = labelOf.get(draw.special_number)
    if (label) zodiacCount.set(label, (zodiacCount.get(label) ?? 0) + 1)
  }
  const hotZodiacs = [...zodiacCount.entries()]
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]))
    .slice(0, 2)
    .map(([label, count]) => ({ label, count }))
  const hotZodiacSet = new Set(hotZodiacs.map(item => item.label))
  const zodiacNumbers = Array.from({ length: 49 }, (_, index) => index + 1)
    .filter(number => hotZodiacSet.has(labelOf.get(number) ?? ''))

  // 2) 近10期最热 8 码
  const numberCount = new Map<number, number>()
  for (const draw of last10) {
    numberCount.set(draw.special_number, (numberCount.get(draw.special_number) ?? 0) + 1)
  }
  const hotNumbers = [...numberCount.entries()]
    .sort((a, b) => b[1] - a[1] || a[0] - b[0])
    .slice(0, 8)
    .map(([number, count]) => ({ number, count }))

  // 3) 上期同尾
  const prev = draws[0]
  const prevTail = prev ? prev.special_number % 10 : null
  const tailNumbers = prevTail == null
    ? []
    : picks.filter(pick => pick.number % 10 === prevTail).map(pick => pick.number)

  return {
    zodiac: { hotZodiacs, numbers: zodiacNumbers, hit: zodiacNumbers.filter(n => tickets.has(n)) },
    hotNumber: { list: hotNumbers, hit: hotNumbers.filter(item => tickets.has(item.number)).map(item => item.number) },
    tail: { prevNumber: prev?.special_number ?? null, tail: prevTail, hit: tailNumbers },
  }
})
const pitfallCount = computed(() =>
  pitfallRows.value.zodiac.hit.length
  + pitfallRows.value.hotNumber.hit.length
  + pitfallRows.value.tail.hit.length,
)
/** 负向标注用：近10期最热 2 肖（生肖雷达砖块角标） */
const pitfallHotZodiacSet = computed(
  () => new Set(pitfallRows.value.zodiac.hotZodiacs.map(item => item.label)),
)
/** 负向标注用：票内踩中负向规则的号码（去重，用于票面/砖塔角标） */
const pitfallTicketNumbers = computed(() => {
  const picks = selectionTicketPicks.value
  const hot8 = new Set(pitfallRows.value.hotNumber.list.map(item => item.number))
  const zodiacSet = new Set(pitfallRows.value.zodiac.numbers)
  const tail = pitfallRows.value.tail.tail
  const out = new Set<number>()
  for (const pick of picks) {
    const number = pick.number
    if (hot8.has(number) || zodiacSet.has(number) || (tail != null && number % 10 === tail)) {
      out.add(number)
    }
  }
  return out
})

/** 重炮单与当前勾选共用一份号码和最终金额，取消勾选后不会残留加注。 */
const currentHeavyCopyText = computed(() => {
  if (!selectionTicketPicks.value.length) return ''
  const lines = [
    `【${patternMode.value}码】`,
    buildSelectionCopyText(selectionTicketPicks.value),
    '重炮加注',
  ]
  if (heavyTicketPicks.value.length) {
    for (const pick of heavyTicketPicks.value) {
      lines.push(`${pad(pick.number)}（${pick.heavy_label}）再加${pick.add_amount}元，单压${pick.amount}元；`)
    }
    if (heavyAllPicks.value.length > 1) {
      lines.push(`另有${heavyAllPicks.value.length - 1}注重炮已计入各自单压金额，合计加注${heavyAddTotalAll.value}元；`)
    }
  } else {
    lines.push('本期无合格重炮，不加注；')
  }
  lines.push(`加注小计${heavyAddTotal.value}元；总投注${selectionTicketTotal.value}元`)
  return lines.join('\n')
})

/** 投注串：始终按热力格当前勾选重排（空选则空串） */
const displayCopyText = computed(() => buildSelectionCopyText(selectionTicketPicks.value))

const selectionTicketTotal = computed(() =>
  selectionTicketPicks.value.reduce((sum, pick) => sum + pick.amount, 0),
)

/** 默认勾选完整财富密码时保留阵型原始金额；自定义勾选后使用前端重算结果。 */
const generatedSelectionActive = computed(() => {
  const generated = latticePickSet.value
  const selected = latticeSelected.value
  return generated.size === selected.length && selected.every(n => generated.has(n))
})
const currentCopyText = computed(() => {
  const text = generatedSelectionActive.value
    ? result.value?.copy_text || displayCopyText.value
    : displayCopyText.value
  return text ? `【${patternMode.value}码】\n${text}` : ''
})
const displayTicketTotal = computed(() =>
  generatedSelectionActive.value
    ? result.value?.staked_total ?? result.value?.total_amount ?? 0
    : selectionTicketTotal.value,
)
const displayTicketCount = computed(() =>
  generatedSelectionActive.value
    ? result.value?.picks.length ?? 0
    : selectionTicketPicks.value.length,
)

/** 各注金额（随机分配下通常不等，如实展示，不做任何美化） */
const amounts = computed(() => result.value?.picks.map(pick => pick.amount) ?? [])
const amountsEqual = computed(() =>
  amounts.value.length > 0 && new Set(amounts.value).size === 1)

/** 1.5× / 5× 追加位：票内最冷号 +6 元、重炮+12 加 3–6 元（后端只加钱，不改票面结构） */
const afterAddPicks = computed(() =>
  (result.value?.picks ?? []).filter(pick => String(pick.after_add ?? '').length > 0))

/** 避冷加权本次是否确实压低了金额（旧后端缺字段 → 视为未生效） */
const avoidColdActive = computed(() =>
  result.value?.avoid_cold?.enabled === true
  && (result.value?.avoid_cold?.penalized_picks ?? 0) > 0)

/** 实际分配到各注的合计（避冷加权压低后可能 < 最大投注金额） */
const stakedTotal = computed(() =>
  result.value?.staked_total ?? result.value?.total_amount ?? 0)

/**
 * 零注（预算连 1 个注码单位都覆盖不了）：后端返回 `status = 'no_ticket'` +
 * 英文原因码 + 中文说明，此时 `picks` 为空。
 *
 * **不能把空列表当成「正常但没选到号」**：必须把原因显示出来。
 * 老后端不返回该字段 → 按 `ok` 处理（保持原行为）。
 */
const NO_TICKET_FALLBACK_REASON = '预算不足以购买 1 注，请提高总金额或降低每注金额。'

const noTicket = computed(() => result.value?.status === 'no_ticket')

const noTicketReason = computed(() => {
  if (result.value?.status !== 'no_ticket') return ''
  return result.value.reason_message?.trim() || NO_TICKET_FALLBACK_REASON
})

const waveTabs = [
  { type: 'small' as const, label: '小波动' },
  { type: 'normal' as const, label: '常规波动' },
  { type: 'big' as const, label: '大跳' },
]

const roleBlocks: Array<{ key: 'primary' | 'secondary' | 'defense'; label: string; tone: 'aqua' | 'neutral' | 'nebula' }> = [
  { key: 'primary', label: '主推区', tone: 'aqua' },
  { key: 'secondary', label: '次选区', tone: 'neutral' },
  { key: 'defense', label: '平推区', tone: 'nebula' },
]

const activeWaveDist = computed<TrendWaveRoles | null>(() => {
  const waves = result.value?.trend_distributions?.waves
  if (!waves) return null
  return waves[activeWaveTab.value] ?? null
})

const trendWindowLabel = computed(() => {
  const used = result.value?.trend_distributions?.used_window
  const win = result.value?.trend_window ?? trendWindow.value
  if (used != null) {
    return win === 0 ? `本池全部 ${used} 期` : `本池近 ${used} 期`
  }
  return win === 0 ? '本池全部样本' : `本池近 ${win} 期`
})

function roleNumbers(role: 'primary' | 'secondary' | 'defense'): TrendNumberStat[] {
  return activeWaveDist.value?.[role] ?? []
}

/**
 * 卡片内「走势参考」：取该 pick 所属波动档 × 同角色列表
 * （wave_type → waves[wave].primary|secondary|defense）。
 */
function pickTrendRefs(pick: { wave_type: string; role: 'primary' | 'secondary' | 'defense' }): TrendNumberStat[] {
  const waves = result.value?.trend_distributions?.waves
  if (!waves) return []
  const band = waves[pick.wave_type]
  if (!band) return []
  return band[pick.role] ?? []
}

function formatRate(rate: number | undefined) {
  if (rate == null || !Number.isFinite(rate)) return '—'
  return `${(rate * 100).toFixed(1)}%`
}

/** 近窗 0 次号的附注：有自然日差写「距上次 N 天」，否则「样本内未出现」。 */
function formatZeroCountNote(item: TrendNumberStat): string {
  if (item.days_since_last == null) return '样本内未出现'
  return `距上次 ${item.days_since_last} 天`
}

/** 走势列表 / tooltip 文案。 */
function trendCountLabel(item: TrendNumberStat): string {
  if ((item.count ?? 0) > 0) {
    return `${item.count} 次 · ${formatRate(item.rate)}`
  }
  return `0 次 · ${formatZeroCountNote(item)}`
}

/* ---------------------------------------------------------------------- */
/* 号码标签徽章：重号 / 同肖 / 冷号（只打标，不降权）                        */
/* ---------------------------------------------------------------------- */

/** 徽章色调：英文码 → StatChip tone（重号=暖红、同肖=琥珀、冷号=冷色） */
const SOFT_REASON_TONES: Record<string, 'bloom' | 'amber' | 'aqua'> = {
  repeat_number: 'bloom',
  repeat_zodiac: 'amber',
  stale: 'aqua',
}

/**
 * 本注命中的号码标签。
 * 口径由后端判定（repeat_number / repeat_zodiac / stale），这里只做展示过滤。
 */
function pickSoftReasons(pick: Pick): string[] {
  const reasons = pick.soft_reasons ?? []
  return reasons.filter(reason => reason in SOFT_REASON_LABELS)
}

/** 号码标签摘要（旧后端缺字段 → null，照实不展示） */
const softSummary = computed(() => result.value?.soft_weights ?? null)

const lattice = computed(() => result.value?.lattice ?? null)
const latticeBand = computed(() => lattice.value?.band ?? null)

/** 最新 6 肖展示条数（不重复生肖） */
const LATEST_ZODIAC_DISPLAY_COUNT = 6

/** 单期生肖键：英文码优先，其次中文标签 / 号码表（与最新 6 肖同口径） */
function drawZodiacKey(draw: {
  special_number: number
  zodiac?: string
  zodiac_label?: string
}): string {
  const code = typeof draw.zodiac === 'string' ? draw.zodiac.trim() : ''
  if (code) return code
  const fromDraw = zodiacText(draw)
  if (fromDraw) return fromDraw
  return heatZodiacLabelByNumber.value.get(draw.special_number) ?? ''
}

/**
 * 特码生肖组：与后端 ``zodiac_group`` 同口径 ``(n-1) % 12``。
 * 重肖统计必须用组号，不能只靠 API 生肖字符串（缺字段 / 中英不一致会漏计）。
 * 例：34 与 46 同组 → 相邻开出即重肖。
 */
function zodiacGroupOf(number: number): number {
  return (Math.trunc(number) - 1) % 12
}

function drawZodiacLabel(draw: {
  special_number: number
  zodiac?: string
  zodiac_label?: string
}): string {
  return zodiacText(draw) || drawZodiacKey(draw) || heatZodiacLabelByNumber.value.get(draw.special_number) || ''
}

/**
 * 本池最近一次「相邻两期」重号 / 重肖距最新隔了几期（纯展示）。
 * newest-first：draws[i] 与 draws[i+1]（更早一期）比较；periodsAgo=i（0=最新一期即重号/重肖）。
 * 重肖 = 相邻两期特码不同号、但 ``(n-1)%12`` 同组（与选号 ``is_repeat_zodiac`` 同口径；纯重号不算重肖）。
 */
const latestRepeatGaps = computed(() => {
  const draws = normalizeDraws(rawDraws.value)
  let numberAgo: number | null = null
  let zodiacAgo: number | null = null
  let numberPair: {
    number: number
    label: string
    period: number | null
  } | null = null
  let zodiacPair: {
    newer: number
    older: number
    label: string
    period: number | null
  } | null = null
  for (let index = 0; index < draws.length - 1; index += 1) {
    const newer = draws[index]
    const older = draws[index + 1]
    if (numberAgo == null && newer.special_number === older.special_number) {
      numberAgo = index
      numberPair = {
        number: newer.special_number,
        label: drawZodiacLabel(newer),
        period: newer.period,
      }
    }
    // 重肖：不同号 + 同生肖组（34 后接 46 算；46 后再 46 只算重号）
    if (
      zodiacAgo == null
      && newer.special_number !== older.special_number
      && zodiacGroupOf(newer.special_number) === zodiacGroupOf(older.special_number)
    ) {
      zodiacAgo = index
      zodiacPair = {
        newer: newer.special_number,
        older: older.special_number,
        label: drawZodiacLabel(newer) || drawZodiacLabel(older),
        period: newer.period,
      }
    }
    if (numberAgo != null && zodiacAgo != null) break
  }
  return { numberAgo, zodiacAgo, numberPair, zodiacPair }
})

function periodsAgoLabel(ago: number): string {
  return ago === 0 ? '最新' : `${ago}期前`
}

const WAVE_TREND_WINDOW_DEFAULT = 100
const WAVE_TREND_WINDOW_OPTIONS = [30, 60, 100, 0]
const waveTrendWindow = ref(WAVE_TREND_WINDOW_DEFAULT)
/**
 * 预测带往前步数：0 = 本期（最新日后的前瞻）；
 * 1 = 最近已开奖那一期当时的预测；越大越早，可一直往前翻。
 */
const latticeHistoryOffset = ref(0)

/**
 * 当前预测锚点特码历史上「出现过后的下一期」号码列表（纯展示，不参与选号）。
 * 开奖序列约定最新在前；跟 latticeHistoryOffset 同步：
 *   offset=0（本期）→ 锚点 draws[0]；offset>0（更早）→ 锚点 draws[offset]
 *   （与点阵回放的历史锚点同号）。
 * 更早的同号出现在更大下标，其下一期实开 = draws[i-1]。
 * 本期尚无下一期，不把 draws[0] 自己算进去；回放期已有实开，会计入。
 * 顺序 = 最近一次转移在前；同号可重复出现（每次历史都列）。
 */
const latestNumberNextDraws = computed(() => {
  const draws = normalizeDraws(rawDraws.value)
  const empty = {
    anchor: null as number | null,
    successors: [] as Array<{
      number: number
      fromPeriod: number | null
      toPeriod: number | null
      /** 该次「下一期实开」距本池最新一期隔了几期（0 = 就是最新一期） */
      periodsAgo: number
    }>,
  }
  if (!draws.length) return empty
  const offset = Math.max(
    0,
    Math.min(latticeHistoryOffset.value, draws.length - 1),
  )
  const anchor = draws[offset]?.special_number
  if (anchor == null) return empty
  const successors: Array<{
    number: number
    fromPeriod: number | null
    toPeriod: number | null
    periodsAgo: number
  }> = []
  for (let index = 1; index < draws.length; index += 1) {
    if (draws[index].special_number !== anchor) continue
    const next = draws[index - 1]
    successors.push({
      number: next.special_number,
      fromPeriod: draws[index].period,
      toPeriod: next.period,
      // 下一期实开在 newest-first 下标 index-1 → 距最新隔了 index-1 期
      periodsAgo: index - 1,
    })
  }
  return { anchor, successors }
})

/**
 * 预测点阵旁：从当前回放锚点起，特码历史上最新开出的 6 个不重复生肖（新→旧）。
 * 跟 latticeHistoryOffset 同步（本期 / 更早），避免「今日也是同肖时把前天同号吞掉却看不出号码」。
 * 每项带上首次入列的特码与距最新隔了几期；纯展示，不参与选号。
 */
const latestSixZodiacs = computed(() => {
  const draws = normalizeDraws(rawDraws.value)
  const out: Array<{
    code: string
    label: string
    number: number
    period: number | null
    periodsAgo: number
  }> = []
  if (!draws.length) return out
  const start = Math.max(
    0,
    Math.min(latticeHistoryOffset.value, draws.length - 1),
  )
  const seen = new Set<string>()
  for (let index = start; index < draws.length; index += 1) {
    const draw = draws[index]
    const code = typeof draw.zodiac === 'string' ? draw.zodiac.trim() : ''
    const fromDraw = zodiacText(draw)
    const fromTable = heatZodiacLabelByNumber.value.get(draw.special_number) ?? ''
    const label = fromDraw || fromTable || code
    if (!label) continue
    const key = code || label
    if (seen.has(key)) continue
    seen.add(key)
    out.push({
      code,
      label,
      number: draw.special_number,
      period: draw.period,
      periodsAgo: index,
    })
    if (out.length >= LATEST_ZODIAC_DISPLAY_COUNT) break
  }
  return out
})

/** 十二生肖固定顺序（只用下标换算，与具体年份无关） */
const ZODIAC_ORDER = ['鼠', '牛', '虎', '兔', '龙', '蛇', '马', '羊', '猴', '鸡', '狗', '猪']

/**
 * 回放锚点所在农历年的「号码 → 生肖」映射。
 *
 * 生肖随农历年轮转，直接用「最新一年」的表去标注历史期，跨过春节后 49 个号的生肖会整列错位。
 * 这里用锚点自身「特码 + 生肖」反推当年的偏移常量 c：zodiac(n) = ZODIAC_ORDER[(c - (n-1)%12) mod 12]，
 * 再铺满 1-49，保证回放到任何一年都对得上当期开奖记录里的生肖。
 */
const replayZodiacLabelByNumber = computed(() => {
  const draws = normalizeDraws(rawDraws.value)
  const offset = Math.max(0, Math.min(latticeHistoryOffset.value, draws.length - 1))
  const anchor = draws[offset]
  const label = anchor ? zodiacText(anchor) : ''
  const base = ZODIAC_ORDER.indexOf(label)
  if (!anchor || base < 0) return heatZodiacLabelByNumber.value
  const c = (base + (anchor.special_number - 1) % 12) % 12
  const map = new Map<number, string>()
  for (let n = 1; n <= 49; n += 1) {
    map.set(n, ZODIAC_ORDER[((c - (n - 1) % 12) % 12 + 12) % 12]!)
  }
  return map
})

const latticeReplayWindow = computed(() => {
  const newestFirst = normalizeDraws(rawDraws.value)
  const CHART_HISTORY_CAP = 500
  const sample = newestFirst.length > CHART_HISTORY_CAP
    ? newestFirst.slice(0, CHART_HISTORY_CAP)
    : newestFirst
  const window = typeof settings.value?.lattice_window === 'number'
    ? settings.value.lattice_window
    : 30
  return { sample, window, maxOffset: maxReplayOffset(sample.length) }
})

const historyReplay = computed(() => {
  const offset = latticeHistoryOffset.value
  if (offset <= 0) return null
  const { sample, window, maxOffset } = latticeReplayWindow.value
  if (offset > maxOffset) return null
  return replayWaveBandAt(
    sample.map(item => item.special_number),
    sample.map(item => Number(item.period) || 0),
    offset - 1,
    window,
  )
})

/** 本池预测带命中率：优先用已加载开奖即时重算（录入后 refresh draws-sample 即更新） */
const latticeHitStats = computed(() => {
  const fromApi = result.value?.lattice?.hit_stats
  const { sample, window } = latticeReplayWindow.value
  const local = latticeBandHitStats(
    sample.map(item => item.special_number),
    sample.map(item => item.period),
    window,
    12,
  )
  // 样本与后端一致时优先本地，保证录入刷新后不依赖再跑一次 recommend
  if (local.dataStatus === 'OK') return local
  if (fromApi && fromApi.data_status === 'OK') {
    return {
      dataStatus: 'OK' as const,
      sampleSize: fromApi.sample_size,
      evaluated: fromApi.evaluated,
      hits: fromApi.hits,
      misses: fromApi.misses,
      hitRate: fromApi.hit_rate,
      latticeWindow: fromApi.lattice_window,
      latest: fromApi.latest
        ? {
            targetIndex: fromApi.latest.target_index,
            period: fromApi.latest.period,
            anchor: fromApi.latest.anchor,
            actual: fromApi.latest.actual,
            diff: fromApi.latest.diff,
            hit: fromApi.latest.hit,
            low: fromApi.latest.low,
            high: fromApi.latest.high,
          }
        : null,
      recent: [],
    }
  }
  return local
})

function goLivePrediction() {
  latticeHistoryOffset.value = 0
}

function stepHistoryEarlier() {
  const { maxOffset } = latticeReplayWindow.value
  if (maxOffset <= 0) return
  latticeHistoryOffset.value = Math.min(maxOffset, latticeHistoryOffset.value + 1)
}

function stepHistoryLater() {
  latticeHistoryOffset.value = Math.max(0, latticeHistoryOffset.value - 1)
}

/** 点阵图左右键：delta>0 更早，delta<0 更新 */
function onLatticePeriodStep(payload: { delta: number }) {
  if (payload.delta > 0) stepHistoryEarlier()
  else if (payload.delta < 0) stepHistoryLater()
}

/** 竖列点选 / 回车：仅「本期」可改选中；回放只浏览 */
function onLatticeCandidateClick(payload: { value: number }) {
  if (latticeHistoryOffset.value > 0) return
  toggleLatticeNumber(payload.value)
}

watch(
  () => latticeReplayWindow.value.maxOffset,
  (maxOffset) => {
    if (latticeHistoryOffset.value > maxOffset) {
      latticeHistoryOffset.value = maxOffset
    }
  },
)

const waveTrendChart = computed(() => {
  type ColumnCandidate = {
    value: number
    label: string
    zodiac?: string
    tone: 'emerald' | 'bloom' | 'nebula' | 'slate'
    selected: boolean
    noLink?: boolean
    pinLabel?: boolean
  }
  type Annotation = {
    index: number
    value: number
    label: string
    tone: 'slate' | 'emerald' | 'bloom'
  }
  type ChartBand = {
    from: number
    to: number
    label: string
    tone?: 'aqua' | 'amber' | 'emerald' | 'bloom'
  }
  const empty = {
    series: [] as Array<{ name: string, values: Array<number | null>, tone?: 'aqua' }>,
    labels: [] as string[],
    bands: [] as ChartBand[],
    candidateColumn: [] as ColumnCandidate[],
    candidateColumnFromIndex: null as number | null,
    annotations: [] as Annotation[],
    pointCount: 0,
    historySummary: null as null | {
      offset: number
      maxOffset: number
      anchorPeriod: number
      targetPeriod: number
      anchor: number
      actual: number
      diff: number
      hit: boolean
      low: number
      high: number
    },
  }
  const meta = lattice.value
  const band = latticeBand.value
  const offset = latticeHistoryOffset.value
  const replay = historyReplay.value
  const useHistory = offset > 0
  if (!meta?.enabled) return empty
  if (!useHistory && !band) return empty
  if (useHistory && !replay) return empty

  const { sample, maxOffset } = latticeReplayWindow.value
  // offset>0：切到更早开奖日，走势去掉更新的 offset 期，末端 = 当时锚点
  let forChart = useHistory ? sample.slice(offset) : sample
  const ordered = forChart.slice().reverse()
  if (ordered.length < 2) return empty

  const specialValues: number[] = []
  const labels: string[] = []
  for (let i = 0; i < ordered.length; i += 1) {
    specialValues.push(ordered[i].special_number)
    labels.push(periodText(ordered[i]) || ordered[i].draw_date || `第${i + 1}点`)
  }
  const clampToLane = (value: number) => Math.min(49, Math.max(1, Math.round(value)))
  /** 与 pushDiffBands 画出来的整数色带同一口径（避免浮点带宽 vs 圆整色带打架） */
  const numberInPaintedBand = (num: number, anchor: number, low: number, high: number) => {
    if (!Number.isFinite(anchor) || !Number.isFinite(low) || !Number.isFinite(high)) return false
    const lowerFrom = clampToLane(anchor - high)
    const lowerTo = clampToLane(anchor - low)
    const upperFrom = clampToLane(anchor + low)
    const upperTo = clampToLane(anchor + high)
    const inLower = num >= Math.min(lowerFrom, lowerTo) && num <= Math.max(lowerFrom, lowerTo)
    const inUpper = num >= Math.min(upperFrom, upperTo) && num <= Math.max(upperFrom, upperTo)
    return inLower || inUpper
  }
  const pushDiffBands = (
    list: ChartBand[],
    anchor: number,
    low: number,
    high: number,
    label: string,
    tone: ChartBand['tone'],
  ) => {
    if (!Number.isFinite(anchor) || !Number.isFinite(low) || !Number.isFinite(high)) return
    const lowerFrom = clampToLane(anchor - high)
    const lowerTo = clampToLane(anchor - low)
    list.push({
      from: Math.min(lowerFrom, lowerTo),
      to: Math.max(lowerFrom, lowerTo),
      label,
      tone,
    })
    const upperFrom = clampToLane(anchor + low)
    const upperTo = clampToLane(anchor + high)
    list.push({
      from: Math.min(upperFrom, upperTo),
      to: Math.max(upperFrom, upperTo),
      label: '',
      tone,
    })
  }

  const endDraw = ordered[ordered.length - 1]
  const endValue = endDraw.special_number
  const annotations: Annotation[] = []
  const bands: ChartBand[] = []
  let candidateColumn: ColumnCandidate[] = []
  let candidateColumnFromIndex: number | null = null
  /** 回放文案 / 点色用的命中：跟画出来的色带一致 */
  let displayHit: boolean | null = replay ? replay.hit : null

  if (useHistory && replay) {
    const low = replay.band.low
    const high = replay.band.high
    // 点色跟「画出来的色带」走：带外实开必须是 bloom（红），不能因浮点命中仍亮绿
    const actualInBand = numberInPaintedBand(replay.actual, replay.anchor, low, high)
    displayHit = actualInBand
    pushDiffBands(
      bands,
      replay.anchor,
      low,
      high,
      `第${replay.anchorPeriod}期后的预测带`,
      actualInBand ? 'emerald' : 'amber',
    )
    // 回放高亮 = 该期实际生成的财富密码 6 个号（不再按带宽铺满整列）
    const pickSet = new Set(picksByPeriod.value.get(replay.targetPeriod) ?? [])
    candidateColumn = Array.from({ length: 49 }, (_, index) => {
      const num = index + 1
      const isPick = pickSet.has(num)
      const isActual = num === replay.actual
      let tone: ColumnCandidate['tone'] = 'slate'
      if (isActual) tone = actualInBand ? 'emerald' : 'bloom'
      else if (isPick) tone = 'amber'
      return {
        value: num,
        label: pad(num),
        zodiac: replayZodiacLabelByNumber.value.get(num) || undefined,
        tone,
        // 财富密码的号高亮但不连线；只有实开号连回锚点
        selected: isPick || isActual,
        noLink: isPick && !isActual,
        // 实开号强制出标签并置顶，避免 01/02/03 等边缘号被邻点盖住
        pinLabel: isActual,
      }
    })
    candidateColumnFromIndex = specialValues.length - 1
    annotations.push({
      index: specialValues.length - 1,
      value: replay.anchor,
      label: `第 ${replay.anchorPeriod} 期 · 特码 ${pad(replay.anchor)}`,
      tone: 'slate',
    })
  } else if (band) {
    // 本期色带用「反弹判断」给出的号码区间，但只作弱参考：
    // 实测落点 ≈ 区间宽度占比（0.72×~1.12×），没有概率优势，所以统一用中性色、标注「弱」；
    // 判不出方向（普通波动）时退回原差值带（四分位 |Δ| 上下界）。
    const rebound = reboundSignal.value
    const reboundBand = rebound && rebound.bandLow != null && rebound.bandHigh != null ? rebound : null
    if (reboundBand) {
      bands.push({
        from: reboundBand.bandLow!,
        to: reboundBand.bandHigh!,
        label: `区间参考（弱）${pad(reboundBand.bandLow!)}–${pad(reboundBand.bandHigh!)}`,
        tone: 'aqua',
      })
    } else {
      pushDiffBands(bands, endValue, Number(band.low), Number(band.high), '本期预测带', 'aqua')
    }
    const selectedSet = new Set(latticeSelected.value)
    const pickSet = latticePickSet.value
    const pickInBand = new Map<number, boolean>()
    for (const pick of result.value?.picks ?? []) {
      const n = Number(pick.number)
      if (!Number.isFinite(n)) continue
      pickInBand.set(Math.trunc(n), pick.in_lattice_band === true)
    }
    /** 与画出来的色带同口径：有反弹区间时按区间判，否则按后端差值带 */
    const inPaintBand = (num: number): boolean => {
      if (reboundBand) return num >= reboundBand.bandLow! && num <= reboundBand.bandHigh!
      return pickInBand.get(num) === true
    }
    candidateColumn = Array.from({ length: 49 }, (_, index) => {
      const num = index + 1
      const selected = selectedSet.has(num)
      const isPick = pickSet.has(num)
      let tone: ColumnCandidate['tone'] = 'slate'
      if (selected && isPick) tone = inPaintBand(num) ? 'emerald' : 'bloom'
      else if (selected) tone = 'nebula'
      return {
        value: num,
        label: pad(num),
        zodiac: heatZodiacLabelByNumber.value.get(num) || undefined,
        tone,
        selected,
      }
    })
    if (candidateColumn.some(item => item.selected)) {
      candidateColumnFromIndex = specialValues.length - 1
    }
    annotations.push({
      index: specialValues.length - 1,
      value: endValue,
      label: `最新一期 ${periodText(endDraw)} · 特码 ${pad(endValue)}`,
      tone: 'slate',
    })
  }

  labels.push('')
  return {
    series: [{ name: '特码走势', values: specialValues, tone: 'aqua' as const }],
    labels,
    bands,
    candidateColumn,
    candidateColumnFromIndex,
    annotations,
    pointCount: specialValues.length,
    historySummary: replay
      ? {
          offset,
          maxOffset,
          anchorPeriod: replay.anchorPeriod,
          targetPeriod: replay.targetPeriod,
          anchor: replay.anchor,
          actual: replay.actual,
          diff: replay.diff,
          hit: displayHit === true,
          low: replay.band.low,
          high: replay.band.high,
          picks: picksByPeriod.value.get(replay.targetPeriod) ?? [],
        }
      : null,
  }
})

/**
 * 切换筹码模式 / 注数 / 走势取样窗 = 只重算本页（临时预览）。
 * ⚠️ 这里刻意**不调用** api.updateSettings：默认值只在设置页改。
 */
function clearCopyFeedback() {
  copied.value = false
  copiedSource.value = ''
  copyError.value = ''
}

watch(mode, (next) => {
  // 切回档位时对齐 2-3-4（9 注）；其它模式不改用户临场注数
  if (next === 'ladder' && (betCount.value === 6 || betCount.value === 8)) {
    betCount.value = 9
  }
})

watch([mode, patternMode, betCount, trendWindow, stakeTop], () => {
  clearCopyFeedback()
  rerollCount.value = 0
  pickRerollCount.value = 0
})

/** 显式重新生成：换一批号码。直接 POST，不走 useAsyncData 缓存。 */
async function generate() {
  if (generateBusy.value) return
  generating.value = true
  clearCopyFeedback()
  pickRerollCount.value += 1
  try {
    const payload = recommendPayload()
    rawResult.value = await api.recommend(payload)
    recommendationCache.set(JSON.stringify(payload), rawResult.value)
    generateHit.fire()
  } finally {
    generating.value = false
  }
}

/** 重新随机：换一个显式种子，得到另一份金额分配（仅随机分配模式可点） */
async function reroll() {
  if (generateBusy.value) return
  generating.value = true
  rerollCount.value += 1
  clearCopyFeedback()
  try {
    const payload = recommendPayload()
    rawResult.value = await api.recommend(payload)
    recommendationCache.set(JSON.stringify(payload), rawResult.value)
    generateHit.fire()
  } finally {
    generating.value = false
  }
}

function pad(n: number) {
  return String(n).padStart(2, '0')
}

/**
 * 各注号码的生肖文案（汉字标签，缺失时退到英文码）。
 *
 * 口径：生肖是「号码 → 生肖」的**固定映射**，随农历年（春节）轮转；
 * 农历年由后端按本池最新一期开奖日推导，与上方「最新同肖」号码组同源。
 * 拿不到农历年时后端返回 null —— 这里照实留空，绝不拿前端本地日期猜。
 */
function pickZodiac(pick: { zodiac?: string | null; zodiac_label?: string | null }): string {
  return zodiacText(pick)
}

/** 波动 → StatChip 色调（小波动 / 常规 / 大跳） */
const waveTones: Record<string, 'emerald' | 'amber' | 'bloom'> = {
  small: 'emerald',
  normal: 'amber',
  big: 'bloom',
}

/** 角色 → StatChip 色调（主推 / 次选 / 防守） */
const roleTones: Record<string, 'aqua' | 'neutral' | 'nebula'> = {
  primary: 'aqua',
  secondary: 'neutral',
  defense: 'nebula',
}

/** AI 阵型：按 role 分组 */
const primaryPicks = computed(() => (result.value?.picks ?? []).filter(p => p.role === 'primary'))
const secondaryPicks = computed(() => (result.value?.picks ?? []).filter(p => p.role === 'secondary'))
const defensePicks = computed(() => (result.value?.picks ?? []).filter(p => p.role === 'defense'))

/** 平推区实际投入合计（1.5× 期按半注执行后，单注不再是固定 5 元） */
const defenseStake = computed(() =>
  defensePicks.value.reduce((sum, pick) => sum + (Number(pick.amount) || 0), 0))

/** 半注档：1.5× 期按半注参与，金额已由后端减半 */
const isHalfStake = computed(() => {
  const multiplier = Number(result.value?.multiplier ?? 0)
  return multiplier >= 1.4 && multiplier < 4.5
})

/** 盘面判定 → 色标 tone */
function marketTone(judgment: string): 'emerald' | 'amber' | 'bloom' {
  const t = (judgment || '').toLowerCase()
  if (t.includes('变盘') || t.includes('透支')) return 'bloom'
  if (t.includes('极寒')) return 'amber'
  return 'emerald' // 顺热期
}

/** 庄家手法 → StatChip tone（只使用 StatChip 支持的 tone） */
function patternTone(code: string): 'emerald' | 'amber' | 'bloom' | 'neutral' {
  if (code === 'P3') return 'emerald'
  if (code === 'P1' || code === 'P5') return 'amber'
  if (code === 'P4' || code === 'P7' || code === 'P2') return 'bloom'
  return 'neutral'
}

/** 加注倍数 → StatChip tone（只使用 StatChip 支持的 tone） */
function multiplierTone(mult: number): 'emerald' | 'amber' | 'bloom' | 'neutral' {
  if (mult >= 4.5) return 'emerald'
  if (mult >= 1.5) return 'amber'
  if (mult >= 0.8) return 'neutral'
  return 'bloom'  // 低倍/空仓用 bloom（红色系）
}

// ===== 赛博风辅助函数 =====
function formatMultiplier(mult: number | undefined): string {
  if (mult == null) return '1×'
  if (mult === 0) return '🚫'
  if (mult >= 4.5) return `${mult}×`
  if (mult >= 1.5) return `${mult}×`
  if (mult >= 0.8) return '1×'
  return `${mult}×`
}

function multiplierLabel(mult: number | undefined): string {
  if (mult == null) return 'STANDARD'
  if (mult >= 4.5) return 'MAX BULL · 极加注'
  if (mult >= 1.5) return 'LIGHT BULL · 轻加注'
  if (mult >= 0.8) return 'STANDARD · 标准注'
  if (mult > 0) return 'MIN · 最低注'
  return 'STOP · 空仓'
}

// 容器样式（边框+背景色）
function badgeContainerClass(result: any): string {
  const m = result.multiplier ?? 0
  if (m >= 4.5) return 'border-emerald-400/60 bg-gradient-to-r from-emerald-950/60 via-slate-900/40 to-emerald-950/60'
  if (m >= 1.5) return 'border-amber-400/50 bg-gradient-to-r from-amber-950/40 via-slate-900/40 to-amber-950/40'
  if (m >= 0.8) return 'border-slate-500/40 bg-slate-900/40'
  if (m > 0) return 'border-rose-400/40 bg-gradient-to-r from-rose-950/30 via-slate-900/40 to-rose-950/30'
  return 'border-red-500/60 bg-gradient-to-r from-red-950/50 via-slate-900/40 to-red-950/50'
}

// ========== 统一判定：空仓/拦截 还是 可以买入 ==========
function isStopped(result: any): boolean {
  if (!result) return true  // 没拿到 result 前默认空仓态
  // 三条件任一 → 空仓/拦截：
  //   1) 后端显式 blocked=true（P9 等坏手法无强信号盖过）
  //   2) multiplier === 0 或 undefined（normal 或被强制拦截）
  //   3) badge_color === 'red'（后端 status_summary 判定红色状态）
  if (result.blocked === true) return true
  if (result.badge_color === 'red') return true
  const m = result.multiplier
  if (m === 0 || m === undefined || m === null) return true
  return false
}
function isMaxBull(result: any): boolean {
  if (!isStopped(result)) {
    const m = result?.multiplier
    return m !== undefined && m !== null && m >= 4.5
  }
  return false
}
function strongestPattern(result: any): string {
  const pats = result?.detected_patterns
  if (!pats?.length) return '无手法信号'
  const best = [...pats].sort((a, b) => (b.multiplier ?? 0) - (a.multiplier ?? 0))[0]
  return `${best.code} ${best.name}（ROI ${(best.roi ?? 0) >= 0 ? '+' : ''}${best.roi ?? 0}%）`
}

// ========== 顶部行情状态大横幅 helper ==========
function statusBannerClass(result: any): string {
  if (isStopped(result)) return 'border-red-500/70 bg-gradient-to-r from-red-950/70 via-red-900/40 to-red-950/70 shadow-[0_0_24px_rgba(239,68,68,0.25)]'
  const m = result.multiplier ?? 0
  if (m >= 4.5) return 'border-emerald-400/70 bg-gradient-to-r from-emerald-950/70 via-emerald-900/40 to-emerald-950/70 shadow-[0_0_24px_rgba(16,185,129,0.3)]'
  if (m >= 1.5) return 'border-amber-400/60 bg-gradient-to-r from-amber-950/60 via-amber-900/40 to-amber-950/60 shadow-[0_0_20px_rgba(245,158,11,0.2)]'
  if (m >= 0.8) return 'border-slate-400/40 bg-gradient-to-r from-slate-800/50 via-slate-900/40 to-slate-800/50'
  if (m > 0) return 'border-rose-400/50 bg-gradient-to-r from-rose-950/50 via-rose-900/30 to-rose-950/50'
  return 'border-red-500/60 bg-gradient-to-r from-red-950/60 via-red-900/40 to-red-950/60'
}
function statusGlowClass(result: any): string {
  if (isStopped(result)) return 'bg-[radial-gradient(ellipse_at_center,rgba(239,68,68,0.25),transparent_70%)]'
  const m = result.multiplier ?? 0
  if (m >= 4.5) return 'bg-[radial-gradient(ellipse_at_center,rgba(16,185,129,0.35),transparent_70%)]'
  if (m >= 1.5) return 'bg-[radial-gradient(ellipse_at_center,rgba(245,158,11,0.25),transparent_70%)]'
  return 'bg-[radial-gradient(ellipse_at_center,rgba(100,116,139,0.15),transparent_70%)]'
}
function statusPulseClass(result: any): string {
  if (isStopped(result)) return 'bg-red-400/10 ring-2 ring-red-400/40'
  return 'bg-emerald-400/10 ring-2 ring-emerald-400/40'
}
function statusBadgeIcon(result: any): string {
  const m = result.multiplier ?? 0
  if (m >= 4.5) return '🔥'
  if (m >= 1.5) return '⭐'
  if (m >= 0.8) return '●'
  if (m > 0) return '⚠️'
  return '🚫'
}
function statusBadgeLabel(result: any): string {
  const m = result.multiplier ?? 0
  if (m >= 4.5) return 'MAX BULL · 极加注'
  if (m >= 1.5) return 'LIGHT BULL · 轻加注'
  if (m >= 0.8) return 'STANDARD · 标准注'
  if (m > 0) return 'MIN BET · 最低注'
  return 'STOP · 空仓'
}
function statusTitleClass(result: any): string {
  if (result.blocked) return 'bg-gradient-to-r from-red-300 via-red-400 to-red-500 bg-clip-text text-transparent drop-shadow-[0_0_8px_rgba(239,68,68,0.5)]'
  const m = result.multiplier ?? 0
  if (m >= 4.5) return 'bg-gradient-to-r from-emerald-300 via-emerald-400 to-emerald-500 bg-clip-text text-transparent drop-shadow-[0_0_8px_rgba(16,185,129,0.6)]'
  if (m >= 1.5) return 'bg-gradient-to-r from-amber-200 via-amber-400 to-amber-500 bg-clip-text text-transparent drop-shadow-[0_0_6px_rgba(245,158,11,0.5)]'
  if (m >= 0.8) return 'text-slate-200'
  return 'bg-gradient-to-r from-rose-300 to-rose-500 bg-clip-text text-transparent'
}
function statusMetaClass(result: any): string {
  if (result.blocked) return 'text-red-300'
  const m = result.multiplier ?? 0
  if (m >= 4.5) return 'text-emerald-400'
  if (m >= 1.5) return 'text-amber-400'
  return 'text-slate-400'
}

// 发光背景
function badgeGlowClass(result: any): string {
  const m = result.multiplier ?? 0
  if (m >= 4.5) return 'bg-[radial-gradient(ellipse_at_left,rgba(16,185,129,0.25),transparent_60%)]'
  if (m >= 1.5) return 'bg-[radial-gradient(ellipse_at_left,rgba(245,158,11,0.2),transparent_60%)]'
  if (m >= 0.8) return 'bg-[radial-gradient(ellipse_at_left,rgba(100,116,139,0.15),transparent_60%)]'
  return 'bg-[radial-gradient(ellipse_at_left,rgba(239,68,68,0.2),transparent_60%)]'
}

// 脉冲层（只给 5× 极加注）
function badgePulseClass(_result: any): string {
  return 'bg-emerald-400/5 ring-2 ring-emerald-400/30'
}

// 巨形数字样式
function badgeNumberClass(result: any): string {
  const m = result.multiplier ?? 0
  if (m >= 4.5) return 'bg-gradient-to-b from-emerald-300 via-emerald-400 to-emerald-600 bg-clip-text text-transparent drop-shadow-[0_0_12px_rgba(16,185,129,0.6)]'
  if (m >= 1.5) return 'bg-gradient-to-b from-amber-200 via-amber-400 to-amber-600 bg-clip-text text-transparent drop-shadow-[0_0_8px_rgba(245,158,11,0.5)]'
  if (m >= 0.8) return 'text-slate-200'
  if (m > 0) return 'bg-gradient-to-b from-rose-300 to-rose-500 bg-clip-text text-transparent'
  return 'bg-gradient-to-b from-red-400 to-red-600 bg-clip-text text-transparent'
}

// 标签样式
function badgeLabelClass(result: any): string {
  const m = result.multiplier ?? 0
  if (m >= 4.5) return 'text-emerald-400'
  if (m >= 1.5) return 'text-amber-400'
  if (m >= 0.8) return 'text-slate-400'
  if (m > 0) return 'text-rose-400'
  return 'text-red-400'
}

// 手法芯片样式
function chipClass(p: any): string {
  const c = p.code as string
  const mult = p.multiplier as number
  if (mult >= 4.5) return 'border-emerald-400/60 bg-emerald-500/10 text-emerald-300 shadow-[0_0_8px_rgba(16,185,129,0.3)]'
  if (mult >= 1.5) return 'border-amber-400/50 bg-amber-500/10 text-amber-300'
  if (mult >= 0.8) return 'border-slate-500/40 bg-slate-500/10 text-slate-300'
  if (mult > 0) return 'border-rose-400/40 bg-rose-500/10 text-rose-300'
  return 'border-red-400/60 bg-red-500/15 text-red-300'
}

function chipTextClass(p: any): string {
  const mult = p.multiplier as number
  if (mult >= 4.5) return 'text-emerald-300'
  if (mult >= 1.5) return 'text-amber-300'
  if (mult >= 0.8) return 'text-slate-300'
  return 'text-red-300'
}

function chipIcon(_p: any): string {
  return ''
}

/** 避热肖：本期被降权但仍入选的号码（需手动确认） */
const hotZodiacWarnNumbers = computed(() =>
  (result.value?.picks ?? [])
    .filter((pick) => pick.hot_zodiac_warn)
    .map((pick) => pad(pick.number))
    .join('、')
)
/** 连升三期软约束：本期被降权但仍入选的号码（需手动确认） */
const trendWarnNumbers = computed(() =>
  (result.value?.picks ?? [])
    .filter((pick) => pick.trend_warn)
    .map((pick) => pad(pick.number))
    .join('、')
)

function chipEmoji(code: string): string {
  switch (code) {
    case 'P3': return '🔥'    // 上期极寒回补
    case 'P10': return '⚖️'   // 大小偏向
    case 'P7': return '🔄'    // 大小反转
    case 'P5': return '🦘'    // 远跳震荡
    case 'P6': return '🎯'    // 尾数锁定
    case 'P4': return '🐍'    // 同肖追杀
    case 'P9': return '💀'    // 连号收割
    case 'P1': return '❄️'    // 杀温
    case 'P8': return '🎯'    // 收敛
    default: return '⚡'
  }
}

/** 取值表与设置页共用同一份（composables/useApi.ts） */
const chipModes = CHIP_MODE_OPTIONS
const trendWindowOptions = TREND_WINDOW_OPTIONS

/**
 * 手机走局域网地址（http://192.168.x.x）时不是安全上下文，
 * `navigator.clipboard` 直接不存在（不只是权限被拒），因此必须留一条
 * textarea + execCommand 的退路，否则移动端永远提示「复制失败」。
 */
function legacyCopy(text: string): boolean {
  const area = document.createElement('textarea')
  area.value = text
  area.setAttribute('readonly', '')
  area.contentEditable = 'true'
  area.style.position = 'fixed'
  area.style.top = '0'
  area.style.left = '0'
  area.style.width = '1px'
  area.style.height = '1px'
  area.style.padding = '0'
  area.style.border = '0'
  area.style.opacity = '0'
  document.body.appendChild(area)
  const selection = document.getSelection()
  const saved = selection && selection.rangeCount > 0 ? selection.getRangeAt(0) : null
  area.focus()
  area.select()
  area.setSelectionRange(0, text.length)
  let ok = false
  try {
    ok = document.execCommand('copy')
  } catch {
    ok = false
  }
  document.body.removeChild(area)
  if (saved && selection) {
    selection.removeAllRanges()
    selection.addRange(saved)
  }
  return ok
}

async function writeClipboard(text: string, source: 'ticket' | 'heavy' | 'ai') {
  if (!text) return
  let ok = false
  if (window.isSecureContext && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text)
      ok = true
    } catch {
      ok = false
    }
  }
  if (!ok) ok = legacyCopy(text)
  if (ok) {
    copied.value = true
    copiedSource.value = source
    copyError.value = ''
    copyHit.fire()
    setTimeout(() => {
      copied.value = false
      copiedSource.value = ''
    }, 2000)
  } else {
    copied.value = false
    copiedSource.value = source
    copyError.value = '复制失败，请手动选中下方文本'
  }
}

async function copy() {
  const text = currentCopyText.value
  if (!text) return
  await writeClipboard(text, 'ticket')
}

async function copyHeavyTicket() {
  const text = currentHeavyCopyText.value
  if (!text) return
  await writeClipboard(text, 'heavy')
}

/** 一键复制本期数据与当前推荐，供手动粘贴给 AI 复核 */
async function copyAiContext() {
  const text = result.value?.ai_context
  if (!text) {
    copyError.value = '当前结果没有可复制的 AI 数据，请重新生成财富密码'
    copiedSource.value = 'ai'
    return
  }
  await writeClipboard(text, 'ai')
}

useHead({ title: '两极猎庄 · 四叶沙盘' })
</script>

<template>
  <main class="relative px-5 py-10 text-slate-100 sm:py-14">
    <!-- PC 加宽：点阵 100 期一屏时内容区太窄会挤；手机仍用 3xl -->
    <div class="mx-auto flex w-full max-w-3xl flex-col gap-7 lg:max-w-6xl">
      <!-- 头部 -->
      <MotionReveal :index="0" class="flex flex-wrap items-start justify-between gap-4">
        <div class="space-y-2.5">
          <div>
            <BrandMark size="sm" />
          </div>
          <h1 class="text-gradient text-3xl font-semibold tracking-tight sm:text-4xl">
            两极猎庄
          </h1>
          <p class="max-w-xl text-sm text-slate-400">
            按本池已导入的开奖记录推算波动，给出当期的财富密码候选号码；所有数字只描述本池样本，
            样本不足时只输出「数据不足」，不做越界推断。
          </p>
          <div class="flex flex-wrap items-center gap-2">
            <StatChip tone="neutral" size="sm" dot>{{ scope }}</StatChip>
            <StatChip v-if="truncated" tone="amber" size="sm">
              本次只读取最近 {{ SAMPLE_LIMIT }} 期
            </StatChip>
            <NuxtLink to="/stats/pnl" class="text-xs text-aqua-300 underline-offset-2 hover:underline">
              模拟收益仪表
            </NuxtLink>
          </div>
        </div>
        <AppNav />
      </MotionReveal>

      <!-- === 手动参考：段内连开 → 本期跳过（置顶通栏，只提示，不改票面与执行建议） === -->
      <div
        v-if="bandSkipInfo"
        class="overflow-hidden rounded-2xl border-2 border-rose-300/60 bg-gradient-to-br from-rose-600 via-rose-500 to-rose-700 p-4 shadow-[0_18px_50px_-16px_rgba(244,63,94,0.85)] sm:p-5"
      >
        <div class="flex items-start gap-3 sm:gap-4">
          <span class="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-white/15 ring-1 ring-white/40">
            <svg
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              stroke-width="2"
              stroke-linecap="round"
              stroke-linejoin="round"
              class="h-6 w-6 text-white"
            >
              <circle cx="12" cy="12" r="8.5" />
              <path d="M8 12h8" />
            </svg>
          </span>
          <div class="min-w-0 flex-1 space-y-2">
            <div class="flex flex-wrap items-center gap-2">
              <span class="rounded-md bg-white px-2 py-0.5 text-[12px] font-black tracking-wider text-rose-700">
                手动参考 · 本期跳过
              </span>
              <span class="rounded-md bg-black/25 px-2 py-0.5 text-[12px] font-black text-white">
                已连续 {{ bandSkipInfo.streak }} 期开在 21–69 段
              </span>
            </div>
            <p class="text-lg font-black leading-tight text-white sm:text-xl">
              建议本期空仓：上期开
              <span class="num underline decoration-white/50 decoration-2 underline-offset-4">{{ pad(bandSkipInfo.number) }}</span>
              落在 21–69 段
            </p>
            <p class="text-[13px] leading-relaxed text-white/95">
              <b>触发条件</b>：第 {{ bandSkipInfo.period }} 期开
              <b class="num">{{ pad(bandSkipInfo.number) }}</b>，开出时遗漏
              <b class="num">{{ bandSkipInfo.days }}</b> 天（≥21 且 ≤69）→ 命中本规则，本期跳一期。
            </p>
            <p class="text-[13px] leading-relaxed text-white/85">
              <b>恢复条件</b>：等某一期开奖号离开该段（开出时遗漏 &lt;21 或 &gt;69），下一条提示自动消失，再按执行建议正常下注。
            </p>
            <p class="text-[12px] leading-relaxed text-white/70">
              回测 221 期：段内期间出手 95 期仅中 8（8.4%）、净 −1106；段外 126 期中 30（23.8%）。
              46 个 5× 期全部在段外 —— 跳过不会错过 5×。下方执行建议照常显示，是否上车由你决定。
            </p>
          </div>
        </div>
      </div>

      <!-- 本期基线 + 显式重新生成 -->
      <MotionReveal :index="1">
        <GlassPanel variant="strong" padding="lg" rounded="3xl" glow tone="aqua">
          <!-- 加载中（首屏还没有结果时） -->
          <div v-if="pending && !result" class="flex flex-col items-center gap-3 py-3">
            <SpecialBall :number="null" size="xl" tone="aqua" rolling label="计算中" />
            <p class="text-sm text-slate-400">正在按当前筹码模式推算…</p>
          </div>

          <!-- 接口不可用：如实报错（重试就走下方那颗「生成财富密码」） -->
          <p
            v-else-if="error"
            class="glass-panel rounded-2xl border border-bloom-400/40 px-4 py-3 text-sm text-bloom-200"
          >
            {{ (error as any)?.data?.detail || error.message || '生成失败' }}
          </p>

          <!-- 无结果：数据不足就说数据不足 -->
          <p v-else-if="!result" class="text-center text-sm text-slate-500">
            数据不足：本池还没有可用于推算的开奖记录。
          </p>

          <div v-else class="flex flex-col gap-5">
            <!-- === 看板首屏三指标：执行建议 / 本期投入 / 保本号（只聚合既有口径） === -->
            <div class="grid grid-cols-3 gap-2 sm:gap-3">
              <div
                class="relative overflow-hidden rounded-xl border px-3 py-2.5"
                :class="adviceTone === 'emerald'
                  ? 'border-emerald-400/30 bg-emerald-400/[0.07]'
                  : adviceTone === 'amber'
                    ? 'border-amber-400/30 bg-amber-400/[0.07]'
                    : 'border-white/10 bg-white/[0.03]'"
              >
                <span
                  class="absolute inset-y-0 left-0 w-[2px]"
                  :class="adviceTone === 'emerald'
                    ? 'bg-emerald-400'
                    : adviceTone === 'amber' ? 'bg-amber-400' : 'bg-slate-500/60'"
                />
                <div class="flex items-start gap-2">
                  <div class="min-w-0 flex-1">
                    <p class="text-[12px] font-black tracking-[0.18em] text-slate-500">执行建议</p>
                    <p
                      class="mt-1.5 truncate text-lg font-black leading-none"
                      :class="adviceTone === 'emerald'
                        ? 'text-emerald-200'
                        : adviceTone === 'amber' ? 'text-amber-200' : 'text-slate-300'"
                    >
                      {{ adviceHeadline }}
                    </p>
                    <p class="mt-1 truncate text-[12px] text-slate-400">{{ multipleText }}</p>
                  </div>
                  <!-- 精准算号前向成绩：桌面端放在建议右侧空位，手机端见下方紫色卡片 -->
                  <div
                    v-if="precisionStats && precisionStats.periods > 0"
                    class="ml-auto hidden shrink-0 text-right sm:block"
                  >
                    <p class="text-[11px] font-black tracking-wider text-violet-300/90">
                      精算已结算 <span class="num">{{ precisionStats.periods }}</span> 期
                    </p>
                    <p class="mt-0.5 text-[11px] text-slate-400">
                      期命中
                      <b class="num" :class="precisionStats.period_hits > 0 ? 'text-emerald-300' : 'text-slate-300'">
                        {{ precisionStats.period_hits }}/{{ precisionStats.periods }}
                      </b>
                      <span class="num text-slate-400">（{{ hitRateText(precisionStats.period_hits, precisionStats.periods) }}）</span>
                    </p>
                    <div class="mt-0.5 space-y-0.5">
                      <p
                        v-for="rule in precisionStats.rules"
                        :key="rule.rule"
                        class="text-[11px] text-slate-500"
                      >
                        {{ rule.rule }}
                        <b class="num" :class="rule.hits > 0 ? 'text-emerald-300' : 'text-slate-400'">
                          {{ rule.hits }}/{{ rule.attempts }}
                        </b>
                        <span class="num">{{ hitRateText(rule.hits, rule.attempts) }}</span>
                      </p>
                      <p class="text-[10px] text-slate-600">随机基准 2.0%</p>
                    </div>
                  </div>
                </div>
              </div>
              <div class="relative overflow-hidden rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2.5">
                <p class="text-[12px] font-black tracking-[0.18em] text-slate-500">本期投入</p>
                <p class="mt-1.5 truncate text-lg font-black leading-none text-slate-100">
                  <span class="text-[12px] font-bold text-slate-500">¥</span><span class="num">{{ totalStake }}</span>
                </p>
                <p class="mt-1 truncate text-[12px] text-slate-400">
                  {{ (result.picks ?? []).length }} 注 · 均注 ¥{{ avgStake }}
                </p>
              </div>
              <div class="relative overflow-hidden rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2.5">
                <p class="text-[12px] font-black tracking-[0.18em] text-slate-500">保本号</p>
                <p class="mt-1.5 truncate text-lg font-black leading-none text-slate-100">
                  <span class="num">{{ breakEvenCount }}</span>
                  <span class="text-[12px] font-bold text-slate-500">/{{ profitRows.length }}</span>
                </p>
                <p class="mt-1 truncate text-[12px] text-slate-400">
                  最好 <span class="num text-emerald-300">{{ signedYuan(bestNet) }}</span>
                </p>
              </div>
            </div>

            <!-- === 三中三（独立观察项，5 元单注 · 600 倍，不改选号/金额/倍数） === -->
            <div
              v-if="result.three3?.numbers?.length"
              class="rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2.5"
            >
              <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                <p class="text-[12px] font-black tracking-[0.18em] text-slate-500">三中三 · 5 元单注</p>
                <span class="rounded bg-amber-400/15 px-1.5 py-0.5 text-[10px] font-bold text-amber-300">赔率 600</span>
                <span class="text-[10px] text-slate-500">平码里中 3 个即中</span>
              </div>
              <div class="mt-1.5 flex flex-wrap items-center gap-1.5">
                <span
                  v-for="n in result.three3!.numbers"
                  :key="`t3-${n}`"
                  class="inline-flex h-7 w-7 items-center justify-center rounded-md bg-amber-400/15 font-mono text-[13px] font-black text-amber-200 ring-1 ring-amber-400/40"
                >{{ String(n).padStart(2, '0') }}</span>
                <span class="text-[12px] text-slate-400">
                  成本 ¥{{ result.three3!.cost }}，中则回 ¥{{ result.three3!.unit * result.three3!.odds }}
                </span>
              </div>
              <div class="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-slate-500">
                <template v-if="(three3Ledger?.settled ?? 0) > 0">
                  <span>账本已结算 <span class="num text-slate-300">{{ three3Ledger?.settled }}</span> 期</span>
                  <span>中 <span class="num text-slate-300">{{ three3Ledger?.hits ?? 0 }}</span> 次</span>
                  <span>净额
                    <span
                      class="num"
                      :class="(three3Ledger?.profit ?? 0) > 0 ? 'text-emerald-300' : 'text-slate-300'"
                    >{{ signedYuan(three3Ledger?.profit ?? 0) }}</span>
                  </span>
                  <span>ROI
                    <span
                      class="num"
                      :class="(three3Ledger?.roi ?? 0) > 0 ? 'text-emerald-300' : 'text-rose-300'"
                    >{{ three3RoiText }}</span>
                  </span>
                  <span v-if="(three3Ledger?.derived ?? 0) > 0" class="text-slate-600">
                    （含回推 {{ three3Ledger?.derived }} 期）
                  </span>
                </template>
                <span v-else>账本累计：从下一期冻结起开始结算（历史期无该冻结项）</span>
              </div>
            </div>

            <!-- === 票面体检：排除清单只读标签（不改选号 / 不改金额） === -->
            <div
              v-if="ticketCheckItems.length"
              class="relative overflow-hidden rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2.5"
            >
              <div class="flex flex-wrap items-center gap-1.5">
                <span class="text-[13px] font-black tracking-[0.18em] text-slate-500">票面体检</span>
                <span class="text-[11px] text-slate-600">只提示 · 不改票面</span>
                <NuxtLink
                  to="/ticket-check"
                  class="ml-auto rounded-lg border border-white/12 bg-white/5 px-2 py-0.5 text-[11px] font-bold text-slate-300 transition-colors hover:bg-white/10"
                >
                  手改票面？去分区体检 →
                </NuxtLink>
              </div>

              <!-- 差值最热榜：近 10 / 近 30 期滚动绝对值 Top3（与走势页差值同口径） -->
              <div class="mt-2 grid gap-2 sm:grid-cols-2">
                <div
                  v-for="window in diffHotWindows"
                  :key="`hot-diff-${window.size}`"
                  class="rounded-lg border px-2.5 py-2"
                  :class="window.tone === 'rose'
                    ? 'border-rose-400/30 bg-rose-400/[0.07]'
                    : 'border-sky-400/30 bg-sky-400/[0.07]'"
                >
                  <p class="flex items-center justify-between">
                    <span
                      class="text-[12px] font-black tracking-[0.12em]"
                      :class="window.tone === 'rose' ? 'text-rose-200/90' : 'text-sky-200/90'"
                    >
                      近 {{ window.size }} 期最热差值
                    </span>
                    <span class="num text-[11px] text-slate-500">Top3</span>
                  </p>
                  <div class="mt-1.5 flex items-stretch gap-1.5">
                    <div
                      v-for="(row, index) in window.rows"
                      :key="`hot-${window.size}-${row.diff}`"
                      class="flex min-w-0 flex-1 items-baseline justify-center gap-1 rounded-md border px-1 py-1"
                      :class="[
                        window.tone === 'rose'
                          ? 'border-rose-400/35 bg-rose-400/10'
                          : 'border-sky-400/35 bg-sky-400/10',
                        index === 0 ? 'ring-1 ring-amber-300/50' : '',
                      ]"
                    >
                      <span
                        class="num text-xl font-black leading-none"
                        :class="window.tone === 'rose' ? 'text-rose-100' : 'text-sky-100'"
                      >{{ row.diff }}</span>
                      <span class="num text-[11px] font-bold text-slate-400">×{{ row.count }}</span>
                    </div>
                    <div
                      v-if="!window.rows.length"
                      class="flex-1 rounded-md border border-white/10 bg-white/5 px-2 py-1 text-[12px] text-slate-500"
                    >
                      样本不足
                    </div>
                  </div>
                </div>
              </div>
              <div
                v-if="diffHotShared.size"
                class="mt-1.5 flex flex-wrap items-center gap-1 text-[12px] text-slate-400"
              >
                <span class="font-bold text-amber-200/90">双窗共同</span>
                <span
                  v-for="diff in [...diffHotShared]"
                  :key="`shared-diff-${diff}`"
                  class="num rounded border border-amber-300/50 bg-amber-300/15 px-1.5 py-0.5 text-[13px] font-black text-amber-100"
                >{{ diff }}</span>
                <span class="text-slate-500">两个窗口都进前 3 的距离，最值得盯</span>
              </div>

              <div class="mt-2 flex flex-wrap gap-1">
                <StatChip
                  v-for="item in ticketCheckItems"
                  :key="item.key"
                  :tone="item.tone"
                  size="md"
                  :title="item.detail"
                >
                  {{ item.label }}·{{ item.strength }}
                  <b class="num">{{ item.value }}</b>
                </StatChip>
              </div>
              <!-- 第 8 条 · 距离带覆盖：大结论 → 关键数字 → 说明 -->
              <div
                v-if="distanceCheck"
                class="mt-2 rounded-xl border px-3 py-2.5"
                :class="panelToneClass(distanceCheck.verdictTone)"
              >
                <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <span class="rounded bg-white/10 px-1.5 py-0.5 text-[11px] font-black tracking-[0.16em] text-slate-400">
                    第 8 条
                  </span>
                  <span class="text-[14px] font-black text-white">距离带覆盖</span>
                  <span class="text-[11px] text-slate-500">{{ distanceCheck.subtitle }}</span>
                  <span
                    class="ml-auto rounded-lg border px-3 py-1 text-lg font-black leading-none"
                    :class="verdictClass(distanceCheck.verdictTone)"
                  >{{ distanceCheck.verdict }}</span>
                </div>
                <div class="mt-2 grid grid-cols-3 gap-1.5">
                  <div
                    v-for="metric in distanceCheck.metrics ?? []"
                    :key="`distance-m-${metric.label}`"
                    class="rounded-lg bg-black/25 px-1 py-1.5 text-center"
                  >
                    <p class="text-[11px] text-slate-500">{{ metric.label }}</p>
                    <p class="num mt-0.5 text-xl font-black leading-none text-white">{{ metric.value }}</p>
                    <p v-if="metric.hint" class="mt-0.5 text-[10px] text-slate-500">{{ metric.hint }}</p>
                  </div>
                </div>
                <p class="mt-1.5 text-[11px] leading-relaxed text-slate-400">{{ distanceCheck.advice }}</p>
              </div>
              <!-- 第 9 条 · 遗漏低效段：弱排除 -->
              <div
                v-if="omissionBandCheck"
                class="mt-2 rounded-xl border px-3 py-2.5"
                :class="panelToneClass(omissionBandCheck.verdictTone)"
              >
                <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <span class="rounded bg-white/10 px-1.5 py-0.5 text-[11px] font-black tracking-[0.16em] text-slate-400">
                    第 9 条
                  </span>
                  <span class="text-[14px] font-black text-white">遗漏低效段</span>
                  <span class="text-[11px] text-slate-500">{{ omissionBandCheck.subtitle }}</span>
                  <span
                    class="ml-auto rounded-lg border px-3 py-1 text-lg font-black leading-none"
                    :class="verdictClass(omissionBandCheck.verdictTone)"
                  >{{ omissionBandCheck.verdict }}</span>
                </div>
                <div class="mt-2 grid grid-cols-3 gap-1.5">
                  <div
                    v-for="metric in omissionBandCheck.metrics ?? []"
                    :key="`omission-m-${metric.label}`"
                    class="rounded-lg bg-black/25 px-1 py-1.5 text-center"
                  >
                    <p class="text-[11px] text-slate-500">{{ metric.label }}</p>
                    <p class="num mt-0.5 text-xl font-black leading-none text-white">{{ metric.value }}</p>
                    <p v-if="metric.hint" class="mt-0.5 text-[10px] text-slate-500">{{ metric.hint }}</p>
                  </div>
                </div>
                <p class="mt-1.5 text-[11px] leading-relaxed text-slate-400">{{ omissionBandCheck.advice }}</p>
              </div>
              <p
                v-if="ticketCheckPending.length"
                class="mt-1.5 rounded-lg border border-amber-400/25 bg-amber-400/10 px-2 py-1.5 text-[12px] font-medium leading-relaxed text-amber-100"
              >
                待剔：{{ ticketCheckPending.map(item => item.text).join('；') }}
                <span class="text-amber-200/70">（只提示，票面与金额不动）</span>
              </p>
              <p class="mt-1.5 text-[11px] leading-relaxed text-slate-500">
                口径：229 期走步回测。硬排除 = 肖热（生肖近 10 期 ≥3 次）、连开号（近 10 期已开 2 次）、4/2 虚化（雷达虚化：近 30 期 4 次且近 10 期 2 次，0.33×）；弱排除 = 共振追高（0.74×）、上期特码 ±1 邻号 / 同尾（1.5% vs 随机 2.04%）；择时档位按上期特码的分区 + 连开数 + 本期倍数档取命中率（极寒连开 ≥2：5× 69.2% / 全部 62.5%；极寒单发 30.0%；死区连开 ≥2 34.4%；死区单发 18.4%；活跃 29.4%），不改注码。距离带覆盖 = 上期特码所在位置决定下期 |Δ| 分布（290 对转移样本）：上期 10–24 时 ±5 占 33.3%（1.48×，每号 ≈3.03% vs 基准 2.04%），近带越空越吃亏；上期在 1–9 / 41–49 边界时 ±5 只有 12.7% / 17.6%（0.62× / 0.86×）、远跳 ≥21 占 50.8% / 54.9%，堆近带等于压低概率带。只提示覆盖偏向，不加注、不改选号与金额。遗漏低效段 = 每号当前遗漏落在两个负期望段时提示（231 期走步）：极寒浅层漏 70–89（约 5.1 号/期，命中 7.66% vs 期望 10.4%，0.75×，ROI −29.7%，连黑 42 期）与死区深段漏 51–60（约 3.5 号/期，4.41% vs 7.1%，0.62×，ROI −40.4%，连黑 48 期）；对照：深极寒漏 ≥90 为 1.57×（ROI +50.5%）、死区漏 21–40 为 +9.7%，所以「刚进极寒」和「死区深处」才是该避的两块。弱排除，建议票内合计 ≤1 个。
              </p>
            </div>


            <!-- === 票面追号位：上期票面里「漏 90–149 最深」的那 1 个号（只提示，10 元 / 只追 1 期） === -->
            <div
              v-if="chaseSlot"
              class="relative overflow-hidden rounded-2xl border-2 py-3.5 pl-4 pr-3.5"
              :class="chaseSlot.top
                ? 'border-violet-300/55 bg-gradient-to-br from-violet-400/[0.16] via-violet-400/[0.05] to-transparent shadow-[0_0_30px_-6px_rgba(167,139,250,0.6)]'
                : 'border-white/12 bg-white/[0.03]'"
            >
              <span
                class="absolute inset-y-0 left-0 w-[5px]"
                :class="chaseSlot.top
                  ? 'bg-gradient-to-b from-violet-200 via-violet-400 to-violet-600'
                  : 'bg-white/15'"
              />

              <div class="flex flex-wrap items-center gap-x-3 gap-y-2">
                <div class="min-w-0">
                  <div class="flex items-center gap-2">
                    <span class="text-[19px] font-black tracking-[0.18em] text-white">票面追号位</span>
                    <span class="num rounded-md bg-white/12 px-1.5 py-0.5 text-[12px] font-black text-slate-200">
                      上期票面 第 {{ chaseSlot.prevPeriod }} 期
                    </span>
                  </div>
                  <p class="mt-1 text-[12px] text-slate-400">
                    上期票面 {{ chaseSlot.prevPicks.length }} 个号里，漏 90–149 的有
                    <b class="num text-[14px] text-violet-200">{{ chaseSlot.pool.length }}</b> 个，
                    取漏最深的 1 个
                  </p>
                  <p v-if="chaseSlot.prevHeavy" class="mt-0.5 text-[11px] text-slate-500">
                    上期重注 <b class="num text-slate-300">{{ pad(chaseSlot.prevHeavy.number) }}</b> 号
                    {{ chaseSlot.prevHeavy.amount }} 元（当前漏 {{ chaseSlot.prevHeavy.days ?? '—' }}）{{ chaseSlot.top && chaseSlot.top.number === chaseSlot.prevHeavy.number
                      ? ' · 正是本期追号'
                      : ' · 追号位不看金额，只看漏 90–149，所以不追它' }}
                  </p>
                </div>

                <div
                  class="ml-auto rounded-xl border-2 px-4 py-2 text-right"
                  :class="chaseSlot.top ? 'border-violet-300/70 bg-violet-400/20' : 'border-white/15 bg-white/5'"
                >
                  <p
                    class="text-[12px] font-black tracking-widest"
                    :class="chaseSlot.top ? 'text-violet-200' : 'text-slate-400'"
                  >{{ chaseSlot.top ? `本期追 ${chaseSlot.stake} 元 · 只追 1 期` : '本期空仓' }}</p>
                  <p v-if="chaseSlot.top" class="num mt-0.5 text-[34px] font-black leading-none tracking-tight text-white">
                    {{ pad(chaseSlot.top.number) }}
                  </p>
                  <p v-else class="mt-1 text-[14px] font-black leading-none text-white/70">无符合号</p>
                </div>
              </div>

              <div v-if="chaseSlot.top" class="mt-3 flex flex-wrap items-center gap-2">
                <div class="rounded-xl border-2 border-violet-300/40 bg-violet-400/10 px-3 py-1.5">
                  <span class="num text-[20px] font-black text-white">{{ pad(chaseSlot.top.number) }}</span>
                  <span class="ml-1 text-[13px] font-bold text-violet-200">{{ chaseSlot.zodiac ?? '—' }}</span>
                </div>
                <div class="rounded-xl border-2 border-sky-300/40 bg-sky-300/10 px-3 py-1.5 text-[13px] font-black text-sky-200">
                  漏 {{ chaseSlot.top.days }} 期 · 极寒
                </div>
                <div
                  class="rounded-xl border px-3 py-1.5 text-[12px] font-bold"
                  :class="chaseSlot.inTicket
                    ? 'border-emerald-400/45 bg-emerald-400/12 text-emerald-200'
                    : 'border-white/12 bg-white/5 text-slate-400'"
                >
                  {{ chaseSlot.inTicket ? '已在本期票面' : '不在本期票面（独立追加）' }}
                </div>
                <div
                  v-if="chaseSlot.lastRound"
                  class="rounded-xl border px-3 py-1.5 text-[12px] font-bold"
                  :class="chaseSlot.lastRound.hit
                    ? 'border-emerald-400/45 bg-emerald-400/12 text-emerald-200'
                    : 'border-white/12 bg-white/5 text-slate-400'"
                >
                  上期这一注：{{ chaseSlot.lastRound.number == null ? '空仓' : pad(Number(chaseSlot.lastRound.number)) }}
                  {{ chaseSlot.lastRound.number == null ? '' : chaseSlot.lastRound.hit ? '开出' : '未开出' }}
                </div>
              </div>

              <div v-if="chaseSlot.pool.length > 1" class="mt-2 flex flex-wrap items-center gap-1.5">
                <span class="text-[11px] text-slate-500">候选池：</span>
                <span
                  v-for="item in chaseSlot.pool"
                  :key="`cs-${item.number}`"
                  class="num rounded border px-1.5 py-0.5 text-[12px] font-black"
                  :class="item.number === chaseSlot.top?.number
                    ? 'border-violet-300/60 bg-violet-400/20 text-violet-100'
                    : 'border-white/12 bg-white/[0.05] text-slate-300'"
                >{{ pad(item.number) }} · 漏 {{ item.days }}</span>
              </div>

              <div class="mt-3 grid grid-cols-3 gap-2">
                <div class="rounded-lg bg-black/30 px-1 py-2 text-center">
                  <p class="text-[11px] text-slate-400">单号命中（171 注）</p>
                  <p class="num mt-1 text-[20px] font-black leading-none text-white">8.77%</p>
                  <p class="mt-1 text-[10px] text-slate-500">15 中 · 4.3× 基准 2.04%</p>
                </div>
                <div class="rounded-lg bg-black/30 px-1 py-2 text-center">
                  <p class="text-[11px] text-slate-400">292 期 ROI</p>
                  <p class="num mt-1 text-[20px] font-black leading-none text-emerald-200">+312.3%</p>
                  <p class="mt-1 text-[10px] text-slate-500">投入 1710 · 净利 +5340</p>
                </div>
                <div class="rounded-lg bg-black/30 px-1 py-2 text-center">
                  <p class="text-[11px] text-slate-400">最长连黑</p>
                  <p class="num mt-1 text-[20px] font-black leading-none text-rose-200">22 期</p>
                  <p class="mt-1 text-[10px] text-slate-500">约 41% 期数空仓</p>
                </div>
              </div>

              <p v-if="!chaseSlot.top" class="mt-2 text-[12px] font-black leading-relaxed text-slate-300">
                上期票面 {{ chaseSlot.prevPicks.length }} 个号里没有漏 90–149 的号 → 本期不追、别硬凑号（回测里约 41% 的期数就是这样空仓的）。
              </p>
              <p class="mt-2 text-[12px] leading-relaxed text-slate-400">
                规则：只看<b class="text-violet-200">上期票面</b>（与推荐页同源、按当前引擎重算）里的号，取当时漏 90–149 且漏最深的那 1 个，
                每期 10 元、只追 1 期，没中就换下一期重新挑。
                回测：171 次投注中 15 次 = 8.77%，但追 2 期掉到 7.82%、追 3 期 7.78%，所以只追这一期。
              </p>
              <p class="mt-1 text-[11px] leading-relaxed text-slate-500">
                对照：不限票面的「漏 90–149 最深」只有 3.94%、「全池漏最深」3.08%、「漏 ≥150」1.77% 且亏损，
                说明起作用的不是「漏得久」，而是「它还在上期票面上」。高波动：最长连黑 22 期，命中返 470。
                票面与金额都不动，这一注是独立追加。
              </p>
            </div>

            <!-- === 本期变化（只读）：和上期比变了什么 === -->
            <div
              v-if="deltaData && deltaData.status === 'OK'"
              class="relative overflow-hidden rounded-xl border-2 border-cyan-300/25 bg-gradient-to-br from-cyan-300/[0.07] via-white/[0.03] to-transparent px-3.5 py-3"
            >
              <div class="flex flex-wrap items-center gap-2">
                <span class="text-[14px] font-black tracking-widest text-white">本期变化 · 只读</span>
                <span class="num rounded border border-white/15 bg-white/5 px-1.5 py-0.5 text-[11px] font-black text-slate-300">
                  第 {{ deltaData.target_period }} 期
                </span>
                <span
                  v-if="deltaData.stake.changed"
                  class="rounded border border-rose-400/40 bg-rose-400/15 px-1.5 py-0.5 text-[11px] font-black text-rose-200"
                >档位刚切换</span>
                <span v-else class="rounded border border-white/12 bg-white/5 px-1.5 py-0.5 text-[11px] font-black text-slate-400">
                  档位未变
                </span>
              </div>

              <div class="mt-2 space-y-1.5">
                <!-- 档位 -->
                <div class="flex flex-wrap items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.04] px-2 py-1.5">
                  <span class="w-9 shrink-0 text-[11px] font-bold text-slate-400">档位</span>
                  <span class="text-[12px] font-black text-slate-400">{{ deltaData.stake.label_prev }}</span>
                  <span class="text-[11px] text-slate-600">→</span>
                  <span
                    class="text-[13px] font-black"
                    :class="deltaData.stake.changed ? 'text-rose-200' : 'text-slate-200'"
                  >{{ deltaData.stake.label_now }}</span>
                </div>

                <!-- 票面 -->
                <div class="flex flex-wrap items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.04] px-2 py-1.5">
                  <span class="w-9 shrink-0 text-[11px] font-bold text-slate-400">票面</span>
                  <span class="num text-[12px] font-black text-slate-200">
                    换 {{ Math.max(deltaData.ticket.added.length, deltaData.ticket.removed.length) }} 个
                  </span>
                  <span class="text-[10px] text-slate-500">保留 {{ deltaData.ticket.kept }} / {{ deltaData.ticket.size }}</span>
                  <template v-if="deltaData.ticket.added.length">
                    <span class="rounded bg-emerald-400/15 px-1 text-[10px] font-black text-emerald-200">进</span>
                    <span class="num text-[12px] font-black text-emerald-200">
                      {{ deltaData.ticket.added.map((n) => pad(n)).join(' ') }}
                    </span>
                  </template>
                  <template v-if="deltaData.ticket.removed.length">
                    <span class="rounded bg-slate-400/15 px-1 text-[10px] font-black text-slate-400">出</span>
                    <span class="num text-[12px] font-black text-slate-500">
                      {{ deltaData.ticket.removed.map((n) => pad(n)).join(' ') }}
                    </span>
                  </template>
                </div>

                <!-- 信号 -->
                <div class="flex flex-wrap items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.04] px-2 py-1.5">
                  <span class="w-9 shrink-0 text-[11px] font-bold text-slate-400">信号</span>
                  <span class="num text-[12px] font-black text-slate-200">{{ deltaData.signals.now }} 条触发</span>
                  <span class="num text-[10px] text-slate-500">（上期 {{ deltaData.signals.prev }}）</span>
                  <template v-if="deltaData.signals.fresh.length">
                    <span class="rounded bg-cyan-400/15 px-1 text-[10px] font-black text-cyan-200">新出现</span>
                    <span class="text-[11px] font-black text-cyan-100">
                      {{ deltaData.signals.fresh.slice(0, 3).join(' / ') }}
                      <template v-if="deltaData.signals.fresh.length > 3">+{{ deltaData.signals.fresh.length - 3 }}</template>
                    </span>
                  </template>
                  <template v-else>
                    <span class="text-[11px] text-slate-600">无新增</span>
                  </template>
                  <template v-if="deltaData.signals.gone.length">
                    <span class="rounded bg-slate-400/15 px-1 text-[10px] font-black text-slate-400">消失</span>
                    <span class="text-[11px] text-slate-500">
                      {{ deltaData.signals.gone.slice(0, 2).join(' / ') }}
                      <template v-if="deltaData.signals.gone.length > 2">+{{ deltaData.signals.gone.length - 2 }}</template>
                    </span>
                  </template>
                </div>

                <!-- 连开链 -->
                <div class="flex flex-wrap items-center gap-1.5 rounded-lg border border-white/10 bg-white/[0.04] px-2 py-1.5">
                  <span class="w-9 shrink-0 text-[11px] font-bold text-slate-400">连开</span>
                  <span
                    class="text-[12px] font-black"
                    :class="deltaData.band.now === 'dead'
                      ? 'text-amber-200'
                      : deltaData.band.now === 'cold' ? 'text-sky-200' : 'text-rose-200'"
                  >{{ deltaData.band.label }} × {{ deltaData.band.streak }}</span>
                  <span
                    v-if="deltaData.band.switched"
                    class="rounded border border-cyan-400/40 bg-cyan-400/15 px-1 text-[10px] font-black text-cyan-200"
                  >刚切换到{{ deltaData.band.label }}</span>
                  <span v-else class="text-[10px] text-slate-500">延续中</span>
                  <span class="num text-[10px] text-slate-600">
                    起于第 {{ deltaData.band.run_start ?? '—' }} 期 · 本期落点遗漏 {{ deltaData.band.gap }} 天
                  </span>
                </div>
              </div>

              <p class="mt-1.5 text-[10px] leading-relaxed text-slate-500">{{ deltaData.note }}</p>
            </div>

            <!-- === 市场风格（只看不做）：近 10 期热度，实测无预测力 === -->
            <div
              class="relative overflow-hidden rounded-xl border-2 border-white/15 bg-gradient-to-br from-white/[0.10] via-white/[0.03] to-transparent px-3.5 py-3"
            >
              <div class="flex flex-wrap items-center gap-2">
                <span class="text-[14px] font-black tracking-widest text-white">市场风格 · 只看不做</span>
                <span class="rounded border border-white/15 bg-white/5 px-1.5 py-0.5 text-[11px] font-black text-slate-300">
                  近 {{ marketStyle.total }} 期
                </span>
                <span
                  v-if="marketStyle.streak >= 2 && marketStyle.streakBand !== 'unknown'"
                  class="rounded border px-1.5 py-0.5 text-[11px] font-black"
                  :class="marketStyle.streakBand === 'dead'
                    ? 'border-amber-400/40 bg-amber-400/15 text-amber-200'
                    : marketStyle.streakBand === 'cold'
                      ? 'border-sky-400/40 bg-sky-400/15 text-sky-200'
                      : 'border-rose-400/40 bg-rose-400/15 text-rose-200'"
                >
                  最新连开 {{ marketStyle.streak }} 期{{ marketStyle.streakLabel }}
                </span>
              </div>

              <!-- 即时状态：信号刚出现就报，不等汇总 -->
              <div
                v-if="marketStyle.streakBand !== 'unknown'"
                class="mt-2 rounded-lg border px-2.5 py-2"
                :class="marketStyle.streak >= 2
                  ? (marketStyle.streakBand === 'dead'
                    ? 'border-amber-400/40 bg-amber-400/[0.12]'
                    : marketStyle.streakBand === 'cold'
                      ? 'border-sky-400/40 bg-sky-400/[0.12]'
                      : 'border-rose-400/40 bg-rose-400/[0.12]')
                  : 'border-white/12 bg-white/[0.04]'"
              >
                <div class="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                  <span class="text-[11px] font-bold text-slate-400">当前状态</span>
                  <span
                    class="text-[13px] font-black"
                    :class="marketStyle.streakBand === 'dead'
                      ? 'text-amber-200'
                      : marketStyle.streakBand === 'cold' ? 'text-sky-200' : 'text-rose-200'"
                  >
                    {{ marketStyle.streak >= 2 ? '连开' : '刚落到' }}{{ marketStyle.streakLabel }} {{ marketStyle.streak }} 期
                  </span>
                  <span class="text-[11px] text-slate-400">
                    起于第 {{ marketStyle.runStartPeriod }} 期
                    <template v-if="marketStyle.prevRun">
                      · 之前是<b class="text-slate-200">{{ marketStyle.prevRun.bandLabel }}×{{ marketStyle.prevRun.length }}</b>
                      （第 {{ marketStyle.prevRun.fromPeriod }}–{{ marketStyle.prevRun.toPeriod }} 期）
                    </template>
                  </span>
                </div>
                <p
                  v-if="marketStyle.streak >= 2 && marketStyle.streakRef"
                  class="mt-1 text-[11px] font-bold text-amber-200/90"
                >
                  历史：连 ≥{{ marketStyle.streak }} 期死区后，下期仍开死区 {{ marketStyle.streakRef }}
                </p>
                <p
                  v-else-if="marketStyle.streak === 1 && marketStyle.prevRun"
                  class="mt-1 text-[11px] text-slate-400"
                >
                  刚切换：{{ marketStyle.prevRun.bandLabel }} → {{ marketStyle.streakLabel }}，本期是切换后第 1 期
                </p>
              </div>

              <!-- 形态提示：最近 2/3 期风格码命中历史有样本的 4 个形态时标注（只展示） -->
              <div
                v-if="stylePatternHint"
                class="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-1.5 rounded-xl border-2 px-3 py-2.5"
                :class="stylePatternHint.next === 'dead'
                  ? 'border-amber-300/70 bg-amber-400/15'
                  : stylePatternHint.next === 'cold'
                    ? 'border-sky-300/70 bg-sky-400/15'
                    : 'border-rose-300/70 bg-rose-400/15'"
              >
                <span class="text-[12px] font-black tracking-widest text-white">形态提示</span>
                <span class="num rounded-md bg-white/18 px-2 py-0.5 text-[15px] font-black text-white">{{ stylePatternHint.code }}</span>
                <span class="text-[13px] font-bold text-slate-200">{{ stylePatternHint.path }}</span>
                <span class="text-[12px] font-bold text-slate-300">
                  历史 {{ stylePatternHint.n }} 次，下期偏
                  <b
                    class="text-[17px] font-black"
                    :class="stylePatternHint.next === 'dead'
                      ? 'text-amber-200'
                      : stylePatternHint.next === 'cold' ? 'text-sky-200' : 'text-rose-200'"
                  >{{ stylePatternHint.nextLabel }}</b>
                  <b class="num text-[15px] font-black text-white"> {{ stylePatternHint.share }}%</b>
                  <span class="num text-slate-400">（{{ stylePatternHint.hit }}/{{ stylePatternHint.n }}）</span>
                </span>
                <span class="text-[11px] text-slate-400">样本内倾向 · 非预测，不参与选号</span>
              </div>

              <!-- 连开链：把「连两次 / 三次 / 切换一次」直接列出来 -->
              <div v-if="marketStyle.runs.length" class="mt-2 flex flex-wrap items-center gap-1">
                <span class="text-[10px] text-slate-500">连开：</span>
                <template v-for="(run, index) in marketStyle.runs" :key="`${run.band}-${run.fromPeriod}`">
                  <span
                    class="num rounded px-1.5 py-0.5 text-[10px] font-black"
                    :class="[
                      run.band === 'dead'
                        ? 'bg-amber-400/15 text-amber-200'
                        : run.band === 'cold' ? 'bg-sky-400/15 text-sky-200' : 'bg-rose-400/15 text-rose-200',
                      index === marketStyle.runs.length - 1 ? 'ring-1 ring-white/40' : '',
                    ]"
                  >{{ run.bandLabel }}{{ index === 0 ? '≥' : '' }}{{ run.length }}</span>
                  <span v-if="index < marketStyle.runs.length - 1" class="text-[9px] text-slate-600">→</span>
                </template>
                <span class="ml-1 text-[10px] text-slate-600">（左旧 → 右新）</span>
              </div>

              <!-- 热度条：三段占比，竖线为长期基准 -->
              <div class="mt-2.5 flex h-9 w-full overflow-hidden rounded-lg ring-1 ring-white/10">
                <div
                  v-for="item in marketStyle.counts"
                  :key="`seg-${item.key}`"
                  class="relative flex items-center justify-center transition-all"
                  :class="item.key === 'dead'
                    ? 'bg-amber-400/80 text-slate-900'
                    : item.key === 'cold' ? 'bg-sky-400/80 text-slate-900' : 'bg-rose-400/80 text-slate-900'"
                  :style="{ width: `${Math.max(item.share * 100, 0)}%` }"
                >
                  <span v-if="item.share >= 0.14" class="num text-[13px] font-black">
                    {{ item.count }}
                  </span>
                </div>
              </div>
              <p class="mt-1 text-[10px] text-slate-500">
                三段拼接 = 近 10 期开奖号按「被开出时的遗漏」落在哪一段，块内数字是次数。
              </p>

              <!-- 三段明细：条长 = 占比，右侧 = 相对基准的冷热 -->
              <div class="mt-2 space-y-1">
                <div
                  v-for="item in marketStyle.counts"
                  :key="item.key"
                  class="flex items-center gap-2"
                >
                  <span class="w-16 shrink-0 text-[11px] font-bold text-slate-400">{{ item.label }}</span>
                  <div class="relative h-2.5 flex-1 overflow-hidden rounded bg-white/10">
                    <div
                      class="h-full rounded"
                      :class="item.key === 'dead'
                        ? 'bg-amber-400'
                        : item.key === 'cold' ? 'bg-sky-400' : 'bg-rose-400'"
                      :style="{ width: `${Math.round(item.share * 100)}%` }"
                    />
                    <span
                      class="absolute top-0 h-full w-px bg-white/60"
                      :style="{ left: `${Math.round(item.base * 100)}%` }"
                    />
                  </div>
                  <span class="num w-8 shrink-0 text-right text-[12px] font-black text-slate-200">{{ item.count }}</span>
                  <span
                    class="w-14 shrink-0 text-right text-[11px] font-black"
                    :class="item.delta > 0.02
                      ? 'text-rose-300'
                      : item.delta < -0.02 ? 'text-sky-300' : 'text-slate-500'"
                  >
                    {{ item.delta > 0 ? '+' : '' }}{{ Math.round(item.delta * 100) }}pp
                  </span>
                </div>
              </div>

              <!-- 时间轴：最新在左、右侧更早；滑块决定展开多少期（默认 10 期） -->
              <div class="mt-2 flex items-center gap-2">
                <span class="shrink-0 text-[10px] font-bold text-slate-400">时间轴</span>
                <input
                  v-model.number="styleTimelineWindow"
                  type="range"
                  :min="STYLE_TIMELINE_MIN"
                  :max="STYLE_TIMELINE_MAX"
                  step="5"
                  class="h-1 min-w-0 flex-1 accent-rose-400"
                  aria-label="时间轴展开期数"
                />
                <span class="num w-12 shrink-0 text-right text-[10px] font-black text-slate-300">近 {{ styleTimelineWindow }} 期</span>
              </div>
              <div class="mt-1 flex items-end gap-1 overflow-x-auto pb-1">
                <div
                  v-for="row in styleTimeline"
                  :key="row.period"
                  class="flex w-[26px] shrink-0 flex-col items-center gap-0.5"
                >
                  <div
                    class="flex w-full flex-col items-center justify-center rounded-md border py-1"
                    :class="[row.band === 'dead'
                      ? 'border-amber-400/35 bg-amber-400/15'
                      : row.band === 'cold'
                        ? 'border-sky-400/35 bg-sky-400/15'
                        : row.band === 'active'
                          ? 'border-rose-400/40 bg-rose-400/15'
                          : 'border-white/10 bg-white/5',
                    row.period === marketStyle.runStartPeriod ? 'ring-2 ring-white/60' : '']"
                    :title="`第 ${row.period} 期 · 遗漏 ${row.gap ?? '—'} 天`"
                  >
                    <span
                      class="num text-[13px] font-black"
                      :class="row.band === 'dead'
                        ? 'text-amber-100'
                        : row.band === 'cold'
                          ? 'text-sky-100'
                          : row.band === 'active' ? 'text-rose-100' : 'text-slate-500'"
                    >{{ pad(row.number) }}</span>
                    <span class="num text-[9px] leading-none opacity-70"
                      :class="row.band === 'dead' ? 'text-amber-200' : row.band === 'cold' ? 'text-sky-200' : 'text-rose-200'"
                    >{{ row.gap == null ? '—' : row.gap }}</span>
                  </div>
                </div>
              </div>
              <p class="mt-1 text-[10px] text-slate-500">
                左起最新 → 右侧更早；块内上排是开奖号，下排是它被开出时的遗漏天数。上方滑块可左右滑动查看更多期（默认 10 期）。
              </p>

              <!-- 号码筛选：快速看某一段现在有哪些号 -->
              <div class="mt-2.5 border-t border-white/10 pt-2">
                <div class="flex flex-wrap items-center gap-1">
                  <span class="mr-1 text-[11px] font-bold text-slate-400">查号码</span>
                  <button
                    v-for="option in bandFilterOptions"
                    :key="option.key"
                    type="button"
                    class="rounded-lg border px-2 py-1 text-[11px] font-black transition-colors"
                    :class="[
                      bandFilter === option.key
                        ? 'border-white/60 bg-white/20 text-white'
                        : 'border-white/12 bg-white/5 text-slate-400 hover:bg-white/10',
                      option.key === 'dead' && bandFilter !== option.key ? 'text-amber-200/80' : '',
                      option.key === 'cold' && bandFilter !== option.key ? 'text-sky-200/80' : '',
                      option.key === 'active' && bandFilter !== option.key ? 'text-rose-200/80' : '',
                    ]"
                    @click="bandFilter = option.key"
                  >
                    {{ option.label }}
                    <span class="num ml-0.5 opacity-70">{{ option.count }}</span>
                  </button>
                </div>

                <!-- 生肖筛选：点生肖 → 只看该生肖的号并按遗漏排序（默认由浅到深） -->
                <div class="mt-1.5 flex flex-wrap items-center gap-1">
                  <span class="mr-1 text-[11px] font-bold text-slate-400">生肖</span>
                  <button
                    v-for="option in zodiacOptions"
                    :key="`zodiac-${option.label}`"
                    type="button"
                    class="rounded-lg border px-1.5 py-0.5 text-[11px] font-black transition-colors"
                    :class="zodiacFilter === option.label
                      ? 'border-emerald-300/60 bg-emerald-400/20 text-emerald-100'
                      : 'border-white/12 bg-white/5 text-slate-400 hover:bg-white/10'"
                    @click="toggleZodiac(option.label)"
                  >
                    {{ option.label }}
                    <span class="num ml-0.5 opacity-60">{{ option.count }}</span>
                  </button>
                  <template v-if="zodiacFilter">
                    <button
                      type="button"
                      class="rounded-lg border border-white/25 bg-white/10 px-1.5 py-0.5 text-[11px] font-black text-slate-200"
                      @click="zodiacSortDesc = !zodiacSortDesc"
                    >遗漏{{ zodiacSortDesc ? '由深到浅 ↓' : '由浅到深 ↑' }}</button>
                    <button
                      type="button"
                      class="rounded-lg border border-white/12 bg-white/5 px-1.5 py-0.5 text-[11px] font-black text-slate-400"
                      @click="zodiacFilter = null"
                    >清除</button>
                    <span class="text-[10px] font-bold text-emerald-200/80">
                      {{ zodiacFilter }} · {{ bandList.length }} 个号
                    </span>
                  </template>
                </div>

                <div class="mt-2 grid grid-cols-7 gap-1">
                  <div
                    v-for="item in bandList"
                    :key="`band-${item.number}`"
                    class="relative flex flex-col items-center rounded-md border py-1"
                    :class="[
                      item.days != null && item.days >= 21 && item.days <= 69
                        ? 'border-amber-400/30 bg-amber-400/10'
                        : (item.days != null && item.days >= 70)
                          ? 'border-sky-400/30 bg-sky-400/10'
                          : item.days != null ? 'border-rose-400/30 bg-rose-400/10' : 'border-white/10 bg-white/[0.04]',
                      item.inTicket ? 'ring-2 ring-emerald-300 ring-offset-1 ring-offset-slate-950' : '',
                    ]"
                    :title="`${item.days == null ? '本池未开出过' : `遗漏 ${item.days} 天`}${item.inTicket ? ' · 在票内' : ''}`"
                  >
                    <span
                      v-if="item.inTicket"
                      class="absolute -right-1 -top-1 h-2 w-2 rounded-full bg-emerald-300 shadow"
                    />
                    <span
                      class="num text-[13px] font-black"
                      :class="item.days != null && item.days >= 21 && item.days <= 69
                        ? 'text-amber-100'
                        : (item.days != null && item.days >= 70)
                          ? 'text-sky-100'
                          : item.days != null ? 'text-rose-100' : 'text-slate-300'"
                    >{{ pad(item.number) }}</span>
                    <span class="num text-[9px] leading-none text-slate-500">{{ item.days == null ? '—' : item.days }}</span>
                  </div>
                </div>
                <p class="mt-1 text-[10px] text-slate-500">
                  红 = 活跃（热）；琥珀 = 死区（票面禁选）；天蓝 = 极寒（冷）；绿圈 = 在票内。下排数字 = 当前遗漏天数。点生肖 = 只看该生肖的号，并按遗漏天数排序。
                </p>
              </div>

              <!-- === 生肖雷达（中线近30期 × 短线近10期）：只作人工参考，不参与选号 === -->
              <div
                v-if="pullbackZodiacInfo && zodiacMatrix"
                class="relative mt-2.5 rounded-lg border border-emerald-400/25 bg-emerald-400/[0.04] px-3 py-2 text-[12px]"
              >
                <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <span class="font-black tracking-widest text-emerald-200">生肖雷达</span>
                  <span class="text-slate-500">灰度 = 近30期次数 / 近10期次数 · 塔尖最热，1·2·2·3·4 砖逐层加宽 · 不参与选号</span>
                </div>

                <!-- 四态图例 -->
                <div class="mt-1 flex flex-wrap items-center gap-1">
                  <span
                    v-for="key in ['resonance', 'pullback', 'surge', 'neutral']"
                    :key="key"
                    class="rounded border px-1.5 py-0.5 text-[11px] font-semibold"
                    :class="ZODIAC_STATE_STYLE[key]"
                  >
                    {{ ZODIAC_STATE_LABEL[key] }}
                    <template v-if="key === 'resonance'">· 避</template>
                    <template v-else-if="key === 'pullback'">· 看</template>
                    <template v-else-if="key === 'surge'">· 观</template>
                    <template v-else>· 平</template>
                  </span>
                </div>

                <!-- 12 生肖三角砖塔：按中线次数排序，1·2·2·3·4 砖逐层加宽，塔尖=主线 -->
                <p class="mt-1.5 text-[11px] leading-snug text-slate-400">
                  数字旁箭头 = <b class="text-slate-200">下期该窗口的方向</b>（由「将滑出窗口的那期是否本生肖」决定，不预测开奖）：
                  <b class="text-amber-300">↓ 即将减少</b>（下期不开就 −1 次，开出则不变）·
                  <b class="text-slate-300">→ 持平</b>（下期不开则不变，开出才 +1）·
                  悬停砖块看具体次数 ·
                  回测：↓ 组下期开出率 8.78% ≈ 随机 8.42%，只作窗口提示
                </p>
                <!-- 回补带 · 漏 21–23：独立高亮区（唯一经回测验证的生肖轮转信号） -->
                <div
                  v-if="zodiacMatrix"
                  class="mt-2 rounded-xl border-2 px-3 py-2.5"
                  :class="reboundBandZodiacs.length
                    ? 'border-amber-300/60 bg-gradient-to-br from-amber-300/[0.14] via-amber-300/[0.05] to-transparent'
                    : 'border-slate-600/40 bg-white/[0.03]'"
                >
                  <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                    <span class="text-[13px] font-black tracking-wider text-white">回补带 · 漏 21–23</span>
                    <span class="rounded border border-amber-300/50 bg-amber-300/15 px-1.5 py-0.5 text-[10px] font-black text-amber-200">
                      主信号 · 唯一验证过的生肖轮转
                    </span>
                    <span class="num text-[11px] text-slate-400">
                      命中 18.3% / 基准 8.2% = <b class="text-amber-200">2.2×</b> · z +3.9 · 置换 p≈0.02
                    </span>
                  </div>

                  <div v-if="reboundBandZodiacs.length" class="mt-2 flex flex-col gap-1.5">
                    <div
                      v-for="item in reboundBandZodiacs"
                      :key="item.label"
                      class="flex flex-wrap items-center gap-x-2 gap-y-1"
                    >
                      <span class="flex h-6 min-w-[52px] items-center justify-center rounded bg-amber-300 px-1.5 text-[13px] font-black text-amber-950">
                        {{ item.label }}
                      </span>
                      <span class="num text-[12px] font-black text-amber-200">漏 {{ item.gap }}</span>
                      <span class="text-[11px] text-slate-500">近30期 {{ item.count30 }} 次 / 近10期 {{ item.count10 }} 次</span>
                      <span class="flex flex-wrap items-center gap-1">
                        <b
                          v-for="n in item.numbers"
                          :key="n.number"
                          class="num rounded px-1 py-0.5 text-[13px] font-black"
                          :class="n.inTicket
                            ? 'bg-emerald-400 text-emerald-950'
                            : 'border border-amber-300/50 text-amber-100'"
                          :title="`${n.inTicket ? '已在票内' : '不在票内'} · 遗漏 ${n.days ?? '—'} 期`"
                        >{{ pad(n.number) }}</b>
                      </span>
                      <span v-if="!item.numbers.some(n => n.inTicket)" class="text-[10px] text-slate-500">全在票外</span>
                    </div>
                  </div>
                  <p v-else class="mt-1.5 text-[12px] text-slate-400">
                    本期<b class="text-slate-300">没有</b>生肖落在漏 21–23（约 62% 的期都如此，空仓是常态）
                  </p>

                  <p class="mt-1.5 text-[10px] leading-snug text-slate-500">
                    口径：296 期——单肖 21/115 = 18.3%（基准 8.2%），按期聚合 21/99 = 21.2%（期望 9.5%，z +3.95）；
                    分半 11.3% / 14.9% 方向一致，打乱序列置换检验 p≈0.02。20–30 整段都偏高（20–24 15.8%、25–30 14.6%，z +2.3），31 起衰减到随机（31–40 仅 6.6%）。
                    整肖买（4–5 号 × 5 元）约 17 元/期、命中返 235、EV ≈ +20 元。只提示，不加注、不改票面。
                  </p>
                </div>
                <div class="mt-2 flex flex-col items-center gap-1">
                  <div
                    v-for="(row, level) in zodiacPyramid"
                    :key="level"
                    class="flex justify-center gap-1"
                  >
                    <button
                      v-for="item in row"
                      :key="item.label"
                      type="button"
                      class="relative w-[76px] rounded border-b-[3px] px-1 py-1 text-center transition-colors"
                      :class="[
                        ZODIAC_STATE_STYLE[item.state],
                        zodiacFilter === item.label
                          ? 'ring-2 ring-white/80'
                          : (item.label === heavyZodiacLabel
                              ? 'ring-2 ring-amber-300/80'
                              : (level === 0 ? 'ring-1 ring-emerald-300/70' : '')),
                        isOverheatedZodiac(item) ? 'border-dashed opacity-45' : '',
                        isMissedWindow(item) ? 'opacity-40 saturate-50' : '',
                        nearGapBand(item) === 'rebound'
                          ? 'border-t-[3px] border-t-amber-300 shadow-[0_0_0_2px_rgba(252,211,77,0.6),0_0_12px_rgba(252,211,77,0.35)]'
                          : '',
                        nearGapBand(item) === 'near30' ? 'border-t-2 border-t-violet-300/70' : '',
                      ]"
                      :title="`近30期第${item.rank30}名（${item.count30}次）· 近10期第${item.rank10}名（${item.count10}次）· 遗漏 ${item.gap} 期${nearGapBand(item) === 'rebound' ? '（漏 21–23 · 生肖回补窗口：296 期单肖 18.3%，基准 8.2%，约 2.2 倍，z +3.9；只提示不加注）' : nearGapBand(item) === 'near10' ? '（漏 8–13：回测 lift 1.10，无显著优势，仅记录位置）' : nearGapBand(item) === 'near30' ? '（漏 26–35：回测 lift 1.47，z +1.63，样本少，仅观察）' : ''}${isMissedWindow(item) ? '（已错过漏 21–23 回补窗口：穿过窗口未开，本窗口作废，只作记录）' : ''} · ${item.tip30} · ${item.tip10} · 点击查看该生肖号码`"
                      @click="toggleZodiac(item.label)"
                    >
                      <div class="text-[13px] font-black leading-tight">{{ item.label }}</div>
                      <div class="num text-[11px] leading-tight opacity-80">
                        <span :class="item.dir30 === 'down' ? 'font-black text-amber-300' : 'text-slate-400'">{{ item.count30 }}<b class="ml-px text-[12px]">{{ item.dir30 === 'down' ? '↓' : '→' }}</b></span>
                        <span class="mx-0.5 text-slate-500">/</span>
                        <span :class="item.dir10 === 'down' ? 'font-black text-amber-300' : 'text-slate-400'">{{ item.count10 }}<b class="ml-px text-[12px]">{{ item.dir10 === 'down' ? '↓' : '→' }}</b></span>
                      </div>
                      <div
                        class="num text-[10px] leading-tight"
                        :class="nearGapBand(item) === 'rebound'
                          ? 'font-black text-amber-300'
                          : nearGapBand(item) === 'near30' ? 'font-black text-violet-300' : 'opacity-60'"
                      >
                        漏{{ item.gap }}
                        <span v-if="isMissedWindow(item)" class="ml-0.5 text-slate-400">已错过</span>
                        <span v-else-if="nearGapBand(item) === 'rebound'" class="ml-0.5 font-black text-amber-300">回补</span>
                        <span v-else-if="isWatchZodiac(item)" class="ml-0.5 font-black text-sky-300">观</span>
                        <span v-else-if="isThinSampleZodiac(item)" class="ml-0.5 text-slate-400">样本少</span>
                        <span v-else-if="nearGapBand(item) === 'near30'" class="ml-0.5 text-violet-300/80">近30</span>
                        <span v-else-if="nearGapBand(item) === 'near10'" class="ml-0.5 text-slate-500">近10</span>
                      </div>
                      <!-- 角标：近10期最热 2 肖（历史 10.51% vs 随机 16.33%，z −2.52） -->
                      <span
                        v-if="pitfallHotZodiacSet.has(item.label)"
                        class="absolute -right-1.5 -top-1.5 rounded-full bg-amber-400 px-1 py-[1px] text-[9px] font-black leading-none text-black shadow"
                        title="近10期最热2肖：历史 10.51% vs 随机 16.33%（z −2.52），追它低于随机线，仅提示"
                      >热2</span>
                    </button>
                  </div>
                </div>
                <p class="mt-1 text-center text-[11px] leading-snug text-slate-500">
                  金圈 = 重炮生肖（次期再现 24/168 = 14.3%，基准 8.5%，只作关注）· <b class="text-amber-300">右上角「热2」= 近10期最热 2 肖（10.51% vs 随机 16.33%，z −2.52，负向，仅提示）</b>· <b class="text-amber-300">顶部粗琥珀线+回补 = 漏 21–23 期 · 生肖回补窗口（主信号：296 期单肖 21/115 = 18.3%，基准 8.2%，约 2.2 倍，z +3.9，置换 p≈0.02；约 62% 的期无信号，只提示不加注）</b>· 顶部紫线+近30 = 漏 26–35 期（lift 1.47，z +1.63，样本少，仅观察）· <b class="text-slate-300">灰字已错过 = 漏 ≥24，说明它已整段穿过 21–23 没开，本窗口作废</b> · 灰字近10 = 漏 8–13 期（lift 1.10，无显著优势，已降级为仅记录位置）· 虚化 = 4/2 过热（0.34×，避）· 观 = 1/0 淡出（10.78%，lift 1.31，仅小额）· 样本少 = 4/0、5/0（29 / 7 次，方向对但不可据此下注）· 点砖块 = 联动上方「生肖」筛选
                </p>

                <!-- 回抽号码明细（绿底 = 已在票内） -->
                <div class="mt-1.5 flex flex-col gap-1">
                  <div
                    v-for="group in pullbackZodiacInfo.groups"
                    :key="group.label"
                    class="flex flex-wrap items-center gap-x-2 gap-y-1"
                  >
                    <span
                      class="rounded border border-emerald-400/40 bg-emerald-500/10 px-1.5 py-0.5 font-black text-emerald-100"
                    >
                      {{ group.label }}
                    </span>
                    <span class="text-slate-500">近30期 {{ group.count30 }} 次 / 近10期 {{ group.count10 }} 次</span>
                    <span class="flex flex-wrap items-center gap-1">
                      <b
                        v-for="item in group.numbers"
                        :key="item.number"
                        class="num rounded px-1 py-0.5 text-[13px] font-black"
                        :class="item.inTicket
                          ? 'bg-emerald-400 text-emerald-950'
                          : 'border border-slate-600/60 text-slate-300'"
                        :title="item.inTicket ? '已在票内' : '不在票内'"
                      >{{ pad(item.number) }}</b>
                    </span>
                  </div>
                </div>

                <p class="mt-1 text-[12px] leading-relaxed text-slate-500">
                  红色「追高区」= 刚开过、别追（全样本 0.67×）；绿色「回马枪」= 中线热、短线已退（1.22×）；
                  琥珀「异动」= 短线刚起、中线未成；灰色「冷宫」= 两边都冷（1.26×，略好但不显著）。
                  以上只作人工单挑参考，不改票面、不改金额。
                </p>
                <p class="mt-1 text-[12px] leading-relaxed text-amber-300/80">
                  注意：回马枪是「整组」信号（组内 6–8 个号），组内挑单个号没有可靠规则
                  （回测最好的一档 4.29%，9/210）。要单挑就优先组内遗漏最大者，仍属噪声级，别加注。
                </p>
              </div>

              <p class="mt-1.5 text-[11px] leading-relaxed text-slate-500">
                实测对下一期<b class="text-slate-300">没有预测力</b>（走前 AUC≈0.55，风格换票相对基准 ±0），
                只作你人工判断的参照，不参与选号、不改金额。
              </p>
            </div>

            <!-- === 短线双窗（近 10 / 近 30 期）：只读状态标注，不参与选号与金额 === -->
            <div
              v-if="shortWindowRows.length"
              class="relative overflow-hidden rounded-xl border-2 border-sky-400/20 bg-gradient-to-br from-sky-400/[0.06] via-white/[0.02] to-transparent px-3.5 py-3"
            >
              <div class="flex flex-wrap items-center gap-2">
                <span class="text-[14px] font-black tracking-widest text-sky-200">短线双窗 · 近10 / 近30 期</span>
                <span class="num rounded bg-sky-500/15 px-1.5 py-0.5 text-[12px] font-bold text-sky-200">冷 {{ shortWindowSummary.pool.cold }}</span>
                <span class="num rounded bg-amber-500/15 px-1.5 py-0.5 text-[12px] font-bold text-amber-200">温 {{ shortWindowSummary.pool.warm }}</span>
                <span class="num rounded bg-rose-500/15 px-1.5 py-0.5 text-[12px] font-bold text-rose-200">热 {{ shortWindowSummary.pool.hot }}</span>
                <span class="rounded border border-white/20 bg-white/5 px-1.5 py-0.5 text-[12px] font-bold text-slate-200">
                  票内 冷{{ shortWindowSummary.ticket.cold }} · 温{{ shortWindowSummary.ticket.warm }} · 热{{ shortWindowSummary.ticket.hot }}
                </span>
              </div>
              <!-- 49 号砖塔：塔尖最热 → 塔基最冷 -->
              <div class="mt-1.5 flex flex-col items-center gap-[3px]">
                <div
                  v-for="(row, level) in shortWindowPyramid"
                  :key="level"
                  class="flex justify-center gap-[3px] sm:gap-1"
                >
                  <div
                    v-for="item in row"
                    :key="item.number"
                    class="relative flex w-[25px] flex-col items-center rounded border px-0 py-[1px] leading-tight sm:w-[30px]"
                    :class="[
                      shortWindowChipClass(item),
                      item.inTicket ? 'ring-2 ring-white/85' : '',
                      level === 0 ? 'shadow-[0_0_10px_rgba(251,113,133,0.45)]' : '',
                    ]"
                    :title="`${pad(item.number)}：近10期 ${item.ten} 次 · 近30期 ${item.thirty} 次 · ${SHORT_WINDOW_TIER_LABEL[item.tier]}号（${SHORT_WINDOW_TIER_NOTE[item.tier]}）${item.inTicket ? ' · 在当前票内' : ''}${pitfallTicketNumbers.has(item.number) ? ' · 踩中负向规则（近10最热8码 / 最热2肖 / 上期同尾），历史命中低于随机，仅提示' : ''}`"
                  >
                    <span class="num text-[11px] font-black">{{ pad(item.number) }}</span>
                    <span class="text-[9px] font-bold leading-none opacity-85">{{ item.zodiac || '—' }}</span>
                    <!-- 角标：票内且踩中负向规则（只提示，不剔号） -->
                    <span
                      v-if="pitfallTicketNumbers.has(item.number)"
                      class="absolute -right-1 -top-1 flex h-[11px] w-[11px] items-center justify-center rounded-full bg-amber-400 text-[8px] font-black leading-none text-black shadow"
                      title="踩中负向规则：历史命中低于随机"
                    >!</span>
                  </div>
                </div>
              </div>
              <p class="mt-1 text-[11px] leading-snug text-slate-500">
                从塔尖到塔基依次是 <b class="text-rose-300">热</b> → <b class="text-amber-300">温</b> → <b class="text-sky-300">冷</b>：
                热 = 近10期开过（220 期全池单号 1.67%）；温 = 近10期没开、近30期出过（2.08%）；
                冷 = 近30期都没开（2.15%）。三档差距都在噪声内（|z| ≤ 1.6），
                颜色只描述<b class="text-slate-300">近期活跃度</b>，不是命中率预测，也别据此加注。
                每块小字 = <b class="text-slate-300">该号所属生肖</b>（悬停可看近10/近30期次数），白圈 = 在当前票内。
                口径 = 只用开奖前可见的 10 / 30 期滚动窗口，不参与选号。
              </p>
            </div>

            <!-- === 避坑提示（三条已证实的负向规则）：只读标注，不剔除号码、不改金额 === -->
            <div
              v-if="pitfallRows.zodiac.hotZodiacs.length"
              class="relative overflow-hidden rounded-xl border-2 border-amber-400/25 bg-gradient-to-br from-amber-400/[0.07] via-white/[0.02] to-transparent px-3.5 py-3"
            >
              <div class="flex flex-wrap items-center gap-2">
                <span class="text-[14px] font-black tracking-widest text-amber-200">避坑提示 · 负向规则</span>
                <span
                  class="num rounded px-1.5 py-0.5 text-[12px] font-bold"
                  :class="pitfallCount > 0 ? 'bg-rose-500/20 text-rose-200' : 'bg-white/5 text-slate-400'"
                >
                  票内踩中 {{ pitfallCount }} 个号
                </span>
                <span class="text-[11px] text-slate-500">历史命中率均低于随机，只做提示</span>
              </div>
              <div class="mt-1.5 space-y-1">
                <!-- 1) 近10期最热2肖 -->
                <div class="flex flex-wrap items-center gap-x-2 gap-y-1 rounded border border-white/10 bg-black/20 px-2 py-1.5 text-[12px]">
                  <span class="font-bold text-slate-200">近10期最热 2 肖</span>
                  <span class="num rounded bg-white/5 px-1.5 py-0.5 text-[11px] text-slate-300">
                    {{ pitfallRows.zodiac.hotZodiacs.map(item => `${item.label}${item.count}次`).join(' · ') }}
                  </span>
                  <span class="num text-[11px] text-slate-500">10.51% vs 随机 16.33%（z −2.52）</span>
                  <span v-if="pitfallRows.zodiac.hit.length" class="num font-bold text-rose-300">
                    票内踩中 {{ pitfallRows.zodiac.hit.map(n => pad(n)).join(' ') }}
                  </span>
                  <span v-else class="text-[11px] text-emerald-400/80">票内未踩中</span>
                </div>
                <!-- 2) 近10期最热8码 -->
                <div class="flex flex-wrap items-center gap-x-2 gap-y-1 rounded border border-white/10 bg-black/20 px-2 py-1.5 text-[12px]">
                  <span class="font-bold text-slate-200">近10期最热 8 码</span>
                  <span class="num rounded bg-white/5 px-1.5 py-0.5 text-[11px] text-slate-300">
                    {{ pitfallRows.hotNumber.list.map(item => pad(item.number)).join(' ') }}
                  </span>
                  <span class="num text-[11px] text-slate-500">12.00% vs 随机 16.33%（z −1.85）</span>
                  <span v-if="pitfallRows.hotNumber.hit.length" class="num font-bold text-rose-300">
                    票内踩中 {{ pitfallRows.hotNumber.hit.map(n => pad(n)).join(' ') }}
                  </span>
                  <span v-else class="text-[11px] text-emerald-400/80">票内未踩中</span>
                </div>
                <!-- 3) 上期同尾 -->
                <div class="flex flex-wrap items-center gap-x-2 gap-y-1 rounded border border-white/10 bg-black/20 px-2 py-1.5 text-[12px]">
                  <span class="font-bold text-slate-200">上期同尾</span>
                  <span class="num rounded bg-white/5 px-1.5 py-0.5 text-[11px] text-slate-300">
                    上期 {{ pad(pitfallRows.tail.prevNumber ?? 0) }} · 尾 {{ pitfallRows.tail.tail ?? '—' }}
                  </span>
                  <span class="num text-[11px] text-slate-500">7.20% vs 随机 10.03%（z −1.49）</span>
                  <span v-if="pitfallRows.tail.hit.length" class="num font-bold text-rose-300">
                    票内踩中 {{ pitfallRows.tail.hit.map(n => pad(n)).join(' ') }}
                  </span>
                  <span v-else class="text-[11px] text-emerald-400/80">票内未踩中</span>
                </div>
              </div>
              <p class="mt-1 text-[11px] leading-snug text-slate-500">
                三条规则都是<b class="text-amber-300">负向</b>的（追它们的历史命中率低于随机线），
                所以「票内踩中」时给个提醒，不是让你剔号——剔号在数据上没有收益，只会减少覆盖。
                口径 = 近 10 期 / 上期开奖，样本 250–257 期，均未通过多重比较校正，仅供参考。
              </p>
            </div>

            <!-- === 尾数 / 差值连开检验（只读）：用图说明这两层没有可利用的规律 === -->
            <div
              v-if="patternCheck.count >= 20"
              class="relative overflow-hidden rounded-xl border-2 border-slate-300/20 bg-gradient-to-br from-slate-300/[0.06] via-white/[0.03] to-transparent px-3.5 py-3"
            >
              <div class="flex flex-wrap items-center gap-2">
                <span class="text-[14px] font-black tracking-widest text-white">尾数 / 差值连开检验 · 只读</span>
                <span class="num rounded border border-white/15 bg-white/5 px-1.5 py-0.5 text-[11px] font-black text-slate-300">
                  样本 {{ patternCheck.count }} 期
                </span>
                <span class="rounded border border-white/12 bg-white/5 px-1.5 py-0.5 text-[10px] font-bold text-slate-400">
                  结论：两层都低于理论值，不可用
                </span>
              </div>

              <div class="mt-2 grid gap-2.5 lg:grid-cols-2">
                <!-- 左：同尾连开条形图 -->
                <div class="rounded-lg border border-white/10 bg-white/[0.04] px-2.5 py-2">
                  <div class="flex flex-wrap items-baseline justify-between gap-1">
                    <span class="text-[12px] font-black text-slate-200">同尾连开</span>
                    <span
                      class="num text-[11px] font-bold"
                      :class="patternCheck.tailRate >= patternCheck.tailBase ? 'text-emerald-200' : 'text-rose-200'"
                    >
                      {{ patternCheck.tailRate.toFixed(2) }}%
                      <span class="text-slate-500">vs 理论 {{ patternCheck.tailBase.toFixed(1) }}%</span>
                    </span>
                  </div>
                  <div class="mt-1.5 space-y-[3px]">
                    <div
                      v-for="item in patternCheck.tailGroups"
                      :key="`tail-${item.tail}`"
                      class="flex items-center gap-1.5"
                    >
                      <span class="num w-6 shrink-0 text-[10px] font-black text-slate-400">尾{{ item.tail }}</span>
                      <div class="relative h-2 min-w-0 flex-1 overflow-hidden rounded-full bg-white/[0.07]">
                        <div
                          class="h-full rounded-full"
                          :class="item.rate >= patternCheck.tailBase ? 'bg-rose-400/80' : 'bg-slate-400/50'"
                          :style="{ width: tailBarWidth(item.rate) }"
                        />
                        <span class="absolute inset-y-0 w-px bg-white/45" :style="{ left: tailBaseLeft }" />
                      </div>
                      <span class="num w-10 shrink-0 text-right text-[10px] font-bold text-slate-300">
                        {{ item.rate.toFixed(1) }}%
                      </span>
                      <span class="num w-11 shrink-0 text-right text-[9px] text-slate-500">
                        {{ item.hit }}/{{ item.denom }}
                      </span>
                    </div>
                  </div>
                  <p class="mt-1 text-[9px] leading-relaxed text-slate-500">
                    竖线 = 理论基准；红色 = 高于基准。尾 0 只有 4 个号，基准略低。
                  </p>
                </div>

                <!-- 右：差值连开折线 -->
                <div class="rounded-lg border border-white/10 bg-white/[0.04] px-2.5 py-2">
                  <div class="flex flex-wrap items-baseline justify-between gap-1">
                    <span class="text-[12px] font-black text-slate-200">差值连开</span>
                    <span
                      class="num text-[11px] font-bold"
                      :class="patternCheck.diffRate >= patternCheck.diffBase ? 'text-emerald-200' : 'text-rose-200'"
                    >
                      {{ patternCheck.diffRate.toFixed(2) }}%
                      <span class="text-slate-500">vs 理论 {{ patternCheck.diffBase.toFixed(2) }}%</span>
                    </span>
                  </div>
                  <svg viewBox="0 0 380 120" class="mt-1 h-[118px] w-full" preserveAspectRatio="none">
                    <line
                      x1="6" y1="60" x2="374" y2="60"
                      stroke="rgba(255,255,255,0.22)" stroke-width="1" stroke-dasharray="4 3"
                    />
                    <path :d="patternCheck.diffPath" fill="none" stroke="rgba(148,197,255,0.5)" stroke-width="1" />
                    <circle
                      v-for="(point, index) in patternCheck.repeatPoints"
                      :key="`diff-repeat-${index}`"
                      :cx="point.x" :cy="point.y" r="2.6" fill="#fda4af"
                    />
                  </svg>
                  <div class="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[9px] text-slate-500">
                    <span>虚线 = 零轴（差值 0）</span>
                    <span class="text-rose-200">红点 = 同差连开（全史 {{ patternCheck.repeatPoints.length }} 次）</span>
                    <span class="num">
                      当前差 {{ patternCheck.latestDiff > 0 ? '+' : '' }}{{ patternCheck.latestDiff }}
                      ；差 +5 后再 +5：{{ patternCheck.diff5.hit }}/{{ patternCheck.diff5.denom }}
                    </span>
                  </div>
                </div>
              </div>

              <p class="mt-1.5 text-[10px] leading-relaxed text-slate-500">
                两张图只用来说明：同尾连开与差值连开都低于理论值，没有可利用的规律。热力图不做，是因为 283 期摊到 100 个格子里每格不足 3 次，只会把噪声画成规律。
              </p>
            </div>


            <!-- === 规律信号（只看不做）：50 条结构性规律的候选号与普查效力 === -->
            <div
              v-if="signalScan && signalScan.data_status === 'OK'"
              class="relative overflow-hidden rounded-xl border-2 border-emerald-300/25 bg-gradient-to-br from-emerald-300/[0.08] via-white/[0.03] to-transparent px-3.5 py-3"
            >
              <div class="flex flex-wrap items-center gap-2">
                <span class="text-[14px] font-black tracking-widest text-white">规律信号 · 只看不做</span>
                <span class="num rounded border border-white/15 bg-white/5 px-1.5 py-0.5 text-[11px] font-black text-slate-300">
                  {{ scanCounts?.total ?? 0 }} 条规律
                </span>
                <span class="num rounded border border-white/15 bg-white/5 px-1.5 py-0.5 text-[11px] font-black text-slate-300">
                  本期触发 {{ scanCounts?.triggered ?? 0 }}
                </span>
                <span class="num rounded border border-emerald-400/40 bg-emerald-400/10 px-1.5 py-0.5 text-[11px] font-black text-emerald-200">
                  正收益 {{ scanCounts?.positive ?? 0 }} · 计分 {{ scanCounts?.scored ?? 0 }}
                </span>
                <span class="num ml-auto text-[10px] text-slate-500">第 {{ signalScan.target_period }} 期</span>
              </div>

              <!-- 前向记账：每期自动冻结综合前 3，开奖后按特码结算 -->
              <div class="mt-2 rounded-lg border border-white/12 bg-white/[0.04] px-2.5 py-2">
                <div class="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                  <span class="text-[11px] font-bold text-slate-400">前向记账</span>
                  <template v-if="scanForward && scanForward.periods">
                    <span class="text-[13px] font-black text-emerald-200">
                      命中 {{ scanForward.hits }}/{{ scanForward.periods }}
                      = {{ ((scanForward.rate ?? 0) * 100).toFixed(1) }}%
                    </span>
                    <span class="text-[11px] text-slate-500">
                      随机 {{ ((scanForward.base ?? 0) * 100).toFixed(2) }}%
                    </span>
                    <span
                      v-if="scanForward.lift != null"
                      class="text-[12px] font-black"
                      :class="scanForward.lift >= 1.2 ? 'text-emerald-300' : 'text-slate-400'"
                    >{{ scanForward.lift.toFixed(2) }}×</span>
                    <span v-if="scanForward.z != null" class="text-[10px] text-slate-500">
                      z {{ scanForward.z.toFixed(2) }}
                    </span>
                    <span v-if="scanForward.periods < 30" class="text-[10px] font-bold text-amber-200/80">
                      样本不足 30 期，别当结论
                    </span>
                  </template>
                  <span v-else class="text-[11px] text-slate-500">从本期开始记录，开奖后自动结算</span>
                  <span class="num ml-auto text-[10px] text-slate-500">待结算 {{ scanForward?.pending ?? 0 }} 期</span>
                </div>
                <div v-if="scanForward?.recent?.length" class="mt-1.5 flex flex-wrap items-center gap-1">
                  <span
                    v-for="row in scanForward.recent"
                    :key="`scan-fw-${row.period}`"
                    class="num rounded border px-1.5 py-0.5 text-[10px] font-black"
                    :class="!row.settled
                      ? 'border-white/15 bg-white/5 text-slate-300'
                      : row.hit
                        ? 'border-emerald-400/40 bg-emerald-400/15 text-emerald-200'
                        : 'border-white/10 bg-white/[0.04] text-slate-500'"
                  >
                    {{ row.period }}期
                    {{ row.numbers.length ? row.numbers.map((n) => pad(n)).join(' ') : '无候选' }}
                    <template v-if="row.settled">
                      → 开{{ row.actual == null ? '?' : pad(row.actual) }}{{ row.hit ? ' ✓' : ' ✗' }}
                    </template>
                    <template v-else>· 待开</template>
                  </span>
                </div>
              </div>

              <!-- 综合前 3（排除死区）+ 全池前 5 -->
              <div class="mt-2 rounded-lg border border-emerald-400/30 bg-emerald-400/[0.08] px-2.5 py-2">
                <div class="flex flex-wrap items-baseline gap-2">
                  <span class="text-[11px] font-bold text-emerald-200">综合前 3 · 排除死区</span>
                  <span class="text-[10px] text-slate-500">走步 1.59×（z=1.95，ROI +53%）· 前 8 名会退化到随机，别往下看</span>
                </div>
                <div class="mt-1 flex flex-wrap items-center gap-1.5">
                  <div
                    v-for="row in scanTop3"
                    :key="`scan-top3-${row.number}`"
                    class="flex items-center gap-1.5 rounded-lg border border-white/15 bg-white/[0.06] px-2 py-1"
                  >
                    <span class="num text-[16px] font-black text-white">{{ pad(row.number) }}</span>
                    <span class="num text-[10px] font-black text-emerald-300">{{ row.score.toFixed(2) }}</span>
                    <span class="text-[9px] text-slate-500">{{ row.signals.length }} 条</span>
                    <span v-if="row.in_ticket" class="rounded bg-emerald-400/20 px-1 text-[9px] font-black text-emerald-200">票内</span>
                  </div>
                  <span v-if="!scanTop3.length" class="text-[11px] text-slate-500">本期无超过阈值的信号</span>
                </div>
                <div class="mt-1.5 flex flex-wrap items-center gap-1">
                  <span class="text-[10px] text-slate-500">全池前 5：</span>
                  <span
                    v-for="row in scanTop5"
                    :key="`scan-top5-${row.number}`"
                    class="num rounded bg-white/10 px-1.5 py-0.5 text-[11px] font-black text-slate-200"
                  >
                    {{ pad(row.number) }}<span class="ml-1 text-[9px] text-slate-500">{{ row.score.toFixed(2) }}</span>
                  </span>
                  <span v-if="!scanTop5.length" class="text-[10px] text-slate-500">—</span>
                </div>
              </div>

              <!-- 49 格：号 / 遗漏 / 信号数 / 浓度条 -->
              <div class="mt-2 grid grid-cols-7 gap-1">
                <div
                  v-for="row in scanNumbers"
                  :key="`scan-cell-${row.number}`"
                  class="relative flex flex-col items-center rounded-md border px-[2px] pb-1 pt-0.5"
                  :class="[
                    row.in_ticket
                      ? 'ring-2 ring-emerald-300 ring-offset-1 ring-offset-slate-950'
                      : row.score > 0
                        ? 'ring-1 ring-emerald-300/40'
                        : '',
                    row.gap >= 70
                      ? 'border-sky-400/30 bg-sky-400/10'
                      : row.gap >= 21
                        ? 'border-amber-400/30 bg-amber-400/10'
                        : 'border-rose-400/30 bg-rose-400/10',
                  ]"
                  :title="`${pad(row.number)} · 遗漏 ${row.gap} 天 · ${row.signals.length} 条信号${row.in_ticket ? ' · 在票内' : ''}`"
                >
                  <span
                    v-if="row.in_ticket"
                    class="absolute -right-1 -top-1 h-2 w-2 rounded-full bg-emerald-300 shadow"
                  />
                  <span
                    class="num text-[12px] font-black"
                    :class="row.gap >= 70 ? 'text-sky-100' : row.gap >= 21 ? 'text-amber-100' : 'text-rose-100'"
                  >{{ pad(row.number) }}</span>
                  <span class="num text-[9px] leading-none text-slate-500">{{ row.gap }}</span>
                  <span
                    class="num mt-0.5 text-[9px] font-black leading-none"
                    :class="row.signals.length ? 'text-slate-200' : 'text-slate-700'"
                  >{{ row.signals.length }}</span>
                  <div class="mt-0.5 h-1 w-full overflow-hidden rounded bg-white/10">
                    <div class="h-full rounded bg-emerald-300" :style="{ width: scanBarWidth(row.score) }" />
                  </div>
                </div>
              </div>

              <!-- 本期触发的规律清单 -->
              <div class="mt-2.5 border-t border-white/10 pt-2">
                <div class="flex flex-wrap items-center gap-2">
                  <span class="text-[11px] font-bold text-slate-400">本期触发的规律</span>
                  <span class="text-[10px] text-slate-600">按历史倍数降序 · 只有标「计分」的进综合分</span>
                  <button
                    type="button"
                    class="ml-auto rounded-lg border border-white/15 bg-white/5 px-2 py-0.5 text-[11px] font-black text-slate-300 hover:bg-white/10"
                    @click="scanShowNegative = !scanShowNegative"
                  >
                    {{ scanShowNegative ? '隐藏负收益' : `显示负收益 ${scanNegativeCount} 条` }}
                  </button>
                </div>
                <div class="mt-1.5 space-y-1">
                  <div
                    v-for="item in scanVisibleSignals"
                    :key="item.key"
                    class="flex flex-wrap items-center gap-x-2 gap-y-0.5 rounded-md border px-2 py-1"
                    :class="item.tier === 'positive'
                      ? 'border-emerald-400/25 bg-emerald-400/[0.07]'
                      : item.tier === 'negative'
                        ? 'border-rose-400/25 bg-rose-400/[0.06]'
                        : 'border-white/10 bg-white/[0.03]'"
                  >
                    <span
                      class="w-[92px] shrink-0 text-[11px] font-black"
                      :class="item.tier === 'positive'
                        ? 'text-emerald-200'
                        : item.tier === 'negative' ? 'text-rose-200' : 'text-slate-300'"
                    >{{ item.label }}</span>
                    <span class="rounded bg-white/10 px-1 text-[9px] font-black text-slate-400">{{ item.family }}</span>
                    <span class="num text-[12px] font-black text-white">
                      {{ item.numbers.map((n) => pad(n)).join(' ') }}
                    </span>
                    <span
                      v-if="item.scored"
                      class="rounded bg-emerald-400/20 px-1 text-[9px] font-black text-emerald-200"
                    >计分</span>
                    <span
                      v-else-if="item.stats && item.stats.n < 50"
                      class="rounded bg-white/10 px-1 text-[9px] font-black text-slate-500"
                    >样本不足</span>
                    <span
                      class="num ml-auto text-[11px] font-black"
                      :class="!item.stats
                        ? 'text-slate-600'
                        : item.stats.lift > 1.1 ? 'text-emerald-300' : item.stats.lift < 0.9 ? 'text-rose-300' : 'text-slate-400'"
                    >{{ item.stats ? `${item.stats.lift.toFixed(2)}×` : '—' }}</span>
                    <span class="num w-12 text-right text-[10px] text-slate-500">
                      z {{ item.stats ? item.stats.z.toFixed(2) : '—' }}
                    </span>
                    <span class="num w-12 text-right text-[10px] text-slate-600">
                      n {{ item.stats ? item.stats.n : '—' }}
                    </span>
                  </div>
                </div>
                <p class="mt-1.5 text-[10px] leading-relaxed text-slate-500">{{ signalScan.caveat }}</p>
                <p class="mt-1 text-[10px] leading-relaxed text-slate-600">
                  格内上＝号、中＝当前遗漏天数、下＝被几条规律同时指向，底部绿条＝综合浓度；绿圈＝在 8 码票内。
                  本面板不改票面、不改金额、不影响倍数与执行建议。
                </p>
              </div>
            </div>

            <!-- 手动参考未触发时的低调备忘（触发时的通栏在页面顶部） -->
            <p
              v-if="!bandSkipInfo && sampleSize >= 2"
              class="px-1 text-[11px] leading-relaxed text-slate-600"
            >
              手动参考：上期开奖号不在 21–69 段，跳过规则未触发，按执行建议正常下注。
            </p>

            <!-- 连黑提醒：只提醒，不拦截任何功能 -->
            <div
              v-if="fuseAlert"
              class="overflow-hidden rounded-2xl border border-amber-400/30 bg-gradient-to-br from-amber-400/[0.18] via-amber-400/[0.05] to-transparent p-4"
            >
              <div class="flex items-start gap-3">
                <span
                  class="flex h-10 w-10 shrink-0 items-center justify-center rounded-2xl bg-amber-400/15 ring-1 ring-amber-400/35"
                >
                  <svg
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    stroke-width="1.8"
                    stroke-linecap="round"
                    stroke-linejoin="round"
                    class="h-5 w-5 text-amber-200"
                  >
                    <path d="M12 4.5 3.5 19.5h17L12 4.5Z" />
                    <path d="M12 10v4" />
                    <path d="M12 17h.01" />
                  </svg>
                </span>
                <div class="min-w-0 flex-1 space-y-1.5">
                  <div class="flex flex-wrap items-center gap-2">
                    <p class="text-sm font-semibold text-amber-100">连黑提醒 · 建议暂停下注</p>
                    <span
                      class="rounded-full bg-amber-400/15 px-2 py-0.5 text-[12px] font-medium text-amber-200 ring-1 ring-amber-400/30"
                    >
                      连黑 {{ fuseAlert.streak }} 把
                    </span>
                  </div>
                  <p class="text-xs leading-relaxed text-amber-100/70">
                    已连续超过 3 把未命中，盘感与模型正在被庄家克制。系统仍按当前数据正常生成号码，下注与否由你决定。
                  </p>
                  <div class="flex flex-wrap items-center gap-2 text-[12px]">
                    <span
                      class="inline-flex items-center gap-1 rounded-lg bg-white/[0.06] px-2 py-1 text-slate-200 ring-1 ring-white/10"
                    >
                      建议冷静至
                      <b class="num font-semibold text-white">{{ fuseAlert.unlock_at }}</b>
                    </span>
                    <span
                      class="inline-flex items-center gap-1 rounded-lg bg-white/[0.06] px-2 py-1 text-slate-300 ring-1 ring-white/10"
                    >
                      录入 / 生成均不受影响
                    </span>
                  </div>
                </div>
              </div>
            </div>
            <!-- 最新一期开奖锚点：置顶显示（order-first），先看到最新号再看其余推演 -->
            <div
              class="order-first flex flex-col items-center gap-5 rounded-2xl border border-white/10 bg-white/[0.03] px-3 py-3 text-center sm:flex-row sm:items-center sm:justify-between sm:px-4 sm:text-left"
            >
              <div class="w-full min-w-0 space-y-3 sm:flex-1">
                <StatChip tone="aqua" size="sm" dot>最新开奖号</StatChip>
                <div class="flex flex-wrap items-center justify-center gap-3 sm:justify-start">
                  <!-- 平码在前、特码在最右：与「开奖号录入」的 6+1 口径一致 -->
                  <div
                    v-if="latestRegularNumbers.length"
                    class="flex flex-wrap items-center justify-center gap-1.5"
                  >
                    <span class="mr-1 text-[11px] tracking-widest text-slate-500">平码</span>
                    <span
                      v-for="number in latestRegularNumbers"
                      :key="number"
                      class="regular-ball num"
                    >{{ pad(number) }}</span>
                    <span class="num mx-1 text-base font-light text-slate-500">+</span>
                  </div>
                  <!-- 最新一期开奖球：换号时重新弹入并闪白一次 -->
                  <div class="flex flex-col items-center gap-1">
                    <div :key="result.latest" class="latest-orb">
                      <span class="latest-ring" aria-hidden="true" />
                      <span class="latest-ball">
                        <span class="latest-num num">{{ pad(result.latest) }}</span>
                        <span class="latest-flash" aria-hidden="true" />
                      </span>
                    </div>
                    <span class="text-[10px] text-slate-500">特码</span>
                  </div>
                  <div class="text-left">
                    <p class="text-[12px] font-black tracking-[0.22em] text-aqua-200/80">LATEST DRAW</p>
                    <p class="mt-0.5 text-[12px] text-slate-400">本期推演锚点</p>
                  </div>
                </div>
                <div class="flex flex-wrap items-center justify-center gap-2 sm:justify-start">
                  <StatChip tone="neutral" size="sm">
                    上期号码 {{ result.previous === null ? '—' : pad(result.previous) }}
                  </StatChip>
                  <StatChip
                    v-if="result.prev_wave"
                    :tone="waveTones[result.prev_wave.type] ?? 'neutral'"
                    size="sm"
                  >
                    上期波动 {{ result.prev_wave.label }} · 差值 {{ result.prev_wave.diff }}
                  </StatChip>
                  <StatChip v-else tone="neutral" size="sm">上期波动：数据不足</StatChip>
                </div>
                <div class="flex flex-wrap items-center justify-center gap-2 sm:justify-start">
                  <span class="text-xs text-slate-500">本期侧重</span>
                  <StatChip
                    v-for="item in result.focus_order"
                    :key="item.type"
                    :tone="waveTones[item.type] ?? 'neutral'"
                    size="xs"
                  >
                    {{ item.label }}
                  </StatChip>
                </div>
                <div
                  v-if="result.adopted_round"
                  class="flex flex-wrap items-center justify-center gap-2 sm:justify-start"
                >
                  <StatChip tone="emerald" size="sm" dot>
                    模拟买入 · {{ displayPeriodText(result.adopted_round.period, latestDateLabel) }} · 模拟成本
                    {{ result.adopted_round.cost }}元 · 赔率 {{ result.adopted_round.odds }}
                  </StatChip>
                  <p class="w-full text-[12px] leading-relaxed text-slate-500 sm:w-auto">
                    按当期生成号码与设定赔率试算；非真实投注记录。
                  </p>
                </div>
                <div class="flex flex-wrap items-center justify-center gap-2 sm:justify-start">
                  <span class="text-xs text-slate-500">
                    {{ result.settings?.exclude_repeat_zodiac ? '重肖（需避开）' : '最新同肖' }}
                  </span>
                  <!-- 这一组号码对应的生肖（与卡片上的生肖同一张农历年表，不会互相打架） -->
                  <StatChip v-if="result.latest_zodiac_label" tone="nebula" size="xs">
                    {{ result.latest_zodiac_label }}
                  </StatChip>
                  <StatChip
                    v-for="number in result.latest_zodiac"
                    :key="number"
                    :tone="result.settings?.exclude_repeat_zodiac ? 'bloom' : 'neutral'"
                    size="xs"
                  >
                    {{ pad(number) }}
                  </StatChip>
                  <span
                    v-if="!result.settings?.exclude_repeat_zodiac"
                    class="text-[12px] text-slate-500"
                  >
                    （当前未避开，同肖号可入选）
                  </span>
                </div>

                <!-- 最新 6 肖（AI 输入数据） -->
                <div
                  v-if="result.zodiac_6_recent?.length"
                  class="flex flex-wrap items-center gap-1.5"
                >
                  <span class="text-xs text-slate-500">最新 6 肖</span>
                  <div class="flex flex-wrap gap-1">
                    <StatChip
                      v-for="item in result.zodiac_6_recent"
                      :key="item.code"
                      tone="nebula"
                      size="xs"
                    >
                      {{ item.animal }}
                    </StatChip>
                  </div>
                </div>

                <!-- 极寒号（AI 输入数据） -->
                <div
                  v-if="result.extreme_cold?.length"
                  class="flex flex-wrap items-center gap-1.5"
                >
                  <span class="text-xs text-slate-500">极寒号</span>
                  <div class="flex flex-wrap gap-1">
                    <StatChip
                      v-for="item in result.extreme_cold.slice(0, 8)"
                      :key="item.number"
                      tone="amber"
                      size="xs"
                    >
                      {{ pad(item.number) }} · {{ item.days }}天
                    </StatChip>
                    <span
                      v-if="result.extreme_cold.length > 8"
                      class="text-[12px] text-slate-500"
                    >
                      +{{ result.extreme_cold.length - 8 }}
                    </span>
                  </div>
                </div>

                <!-- 最近重号 / 最近重肖 / X 后曾开 -->
                <div
                  v-if="latestRepeatGaps.numberPair || latestNumberNextDraws.anchor != null"
                  class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-[12px] text-slate-500"
                >
                  <span v-if="latestRepeatGaps.numberPair" class="inline-flex items-center gap-1.5">
                    <span>最近重号</span>
                    <StatChip tone="bloom" size="xs">{{ pad(latestRepeatGaps.numberPair.number) }}</StatChip>
                    <span class="num rounded-md border border-bloom-400/35 bg-bloom-400/10 px-1.5 py-0.5 text-[12px] text-bloom-200/90">{{ periodsAgoLabel(latestRepeatGaps.numberAgo) }}</span>
                  </span>
                  <span v-if="latestRepeatGaps.zodiacPair" class="inline-flex items-center gap-1.5">
                    <span>最近重肖</span>
                    <StatChip tone="amber" size="xs">{{ pad(latestRepeatGaps.zodiacPair.newer) }}</StatChip>
                    <span class="text-[12px] text-slate-500">/</span>
                    <StatChip tone="amber" size="xs">{{ pad(latestRepeatGaps.zodiacPair.older) }}</StatChip>
                    <span class="num rounded-md border border-amber-400/35 bg-amber-400/10 px-1.5 py-0.5 text-[12px] text-amber-200/90">{{ periodsAgoLabel(latestRepeatGaps.zodiacAgo) }}</span>
                  </span>
                  <template v-if="latestNumberNextDraws.anchor != null">
                    <span v-if="latestRepeatGaps.numberPair || latestRepeatGaps.zodiacPair" class="mx-1 text-slate-600">·</span>
                    <span class="text-[12px] text-slate-500">
                      <span class="num text-slate-300">{{ pad(latestNumberNextDraws.anchor) }}</span>
                      后曾开 <template v-if="latestNumberNextDraws.successors.length">· {{ latestNumberNextDraws.successors.length }} 次</template>
                    </span>
                    <span v-if="latestNumberNextDraws.successors.length" class="inline-flex flex-wrap items-center gap-x-2 gap-y-1">
                      <span
                        v-for="(item, i) in latestNumberNextDraws.successors"
                        :key="`${item.fromPeriod}-${item.toPeriod}-${item.number}-${i}`"
                        class="inline-flex items-center gap-1"
                      >
                        <StatChip tone="aqua" size="xs">{{ pad(item.number) }}</StatChip>
                        <span class="num text-[12px] text-slate-500">{{ item.periodsAgo === 0 ? '最新' : `${item.periodsAgo}期前` }}</span>
                      </span>
                    </span>
                    <span v-else class="text-[12px] text-amber-200/90">本池此前未开过该号</span>
                  </template>
                </div>
              </div>

              <div class="shrink-0">
                <SpecialBall
                  :key="result.latest"
                  :number="result.latest"
                  size="xl"
                  :tone="latestOmissionZone?.tone ?? 'aqua'"
                  label="最新一期"
                  :glow="true"
                  :live="true"
                >
                  <template #label>
                    <span class="block text-center leading-tight">
                      <span class="block text-[12px] font-semibold text-aqua-200/90">{{ latestPeriodLabel || '最新一期' }}</span>
                      <span v-if="latestDateLabel" class="mt-0.5 block text-[12px] text-slate-500">{{ latestDateLabel }}</span>
                      <StatChip
                        v-if="latestOmissionZone"
                        :tone="latestOmissionZone.chipTone"
                        size="xs"
                        class="mt-1"
                      >遗漏 {{ latestSpecialOmission }} 期 · {{ latestOmissionZone.label }}</StatChip>
                    </span>
                  </template>
                </SpecialBall>
              </div>
            </div>

          </div>

          <hr class="glass-hairline my-5">

          <!-- 选号策略已固定为 aggro（两极轮动 / 保守稳打 已下线，不再提供切换） -->

          <!-- 主行动：显式重新生成（首屏自动生成一次的行为保留；按钮常驻，任何状态下都能点） -->
          <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div>
              <div class="mb-2 flex flex-wrap items-center gap-1.5">
                <span class="mr-1 text-xs text-slate-500">覆盖阵型</span>
                <button
                  v-for="option in patternOptions"
                  :key="option.value"
                  type="button"
                  class="rounded-lg px-2.5 py-1.5 text-[12px] ring-1 transition"
                  :class="patternMode === option.value
                    ? 'bg-aqua-400/15 text-aqua-200 ring-aqua-400/35'
                    : 'bg-white/[0.03] text-slate-400 ring-white/10 hover:text-slate-200'"
                  @click="patternMode = option.value"
                >
                  {{ option.label }}
                </button>
              </div>
              <p class="text-xs leading-relaxed text-slate-500">
                选择覆盖面后点击生成；相同遗漏与上期号码会得到同一组号码。这里不会改动设置页默认值。
              </p>
            </div>
            <div class="relative inline-flex shrink-0 rounded-[14px]">
              <GlassButton
                variant="primary"
                size="lg"
                class="min-h-[48px] w-full sm:w-auto"
                :loading="generateBusy"
                :disabled="generateBusy"
                @click="generate"
              >
                {{ generateBusy ? '生成中…' : '生成财富密码' }}
              </GlassButton>
              <PulseRing :trigger="generateHit.key" tone="aqua" :rings="2" />
            </div>
          </div>
        </GlassPanel>
      </MotionReveal>

      <template v-if="result && !error">
        <!-- 无解波动提示 -->
        <MotionReveal v-if="result.missing_waves.length" :index="2">
          <div class="glass-panel space-y-1.5 rounded-2xl border border-amber-400/50 px-4 py-3">
            <p
              v-for="item in result.missing_waves"
              :key="item.type"
              class="text-sm font-medium text-amber-200"
            >
              ⚠ {{ item.note }}
            </p>
          </div>
        </MotionReveal>

        <!-- 财富密码（AI 阵型 · 紧凑投注票据） -->
        <MotionReveal :index="5" class="space-y-1">
          <GlassPanel
            padding="sm"
            rounded="2xl"
            class="holo-card overflow-hidden"
            :class="
              result.bet_advice === 'bet'
                ? 'ring-1 ring-emerald-400/35 shadow-[0_0_28px_rgba(16,185,129,0.12)]'
                : result.bet_advice === 'skip'
                  ? 'ring-1 ring-slate-600/25'
                  : ''
            "
          >
            <!-- 标题行 -->
            <div class="mb-2 flex flex-wrap items-center justify-between gap-2">
              <div class="flex flex-wrap items-center gap-2">
                <h2 class="text-[15px] font-semibold tracking-[0.08em] text-white">财富密码</h2>
                <span class="rounded-lg bg-aqua-400/10 px-2 py-1 text-[12px] font-medium text-aqua-200 ring-1 ring-aqua-400/25">
                  双极轮动 · {{ result.pattern_label || '8码' }} · 基础5元
                </span>
                <!-- 8 码策略长期战绩：逐期重算（与 /api/recommend 同引擎），只读展示 -->
                <span
                  v-if="prevTicketData?.main_ticket?.periods"
                  class="inline-flex flex-wrap items-center gap-x-1.5 rounded-lg bg-white/[0.06] px-2 py-1 text-[12px] font-bold text-slate-300 ring-1 ring-white/12"
                >
                  <span class="text-slate-400">8 码近 {{ prevTicketData.main_ticket.periods }} 期</span>
                  <span class="text-emerald-200">
                    命中 {{ prevTicketData.main_ticket.hit_rate == null
                      ? '—'
                      : `${(prevTicketData.main_ticket.hit_rate * 100).toFixed(1)}%` }}
                  </span>
                  <span class="text-slate-500">
                    （{{ prevTicketData.main_ticket.hits }}/{{ prevTicketData.main_ticket.periods }}）
                  </span>
                  <span class="text-slate-600">·</span>
                  <span class="text-rose-200">最长连黑 {{ prevTicketData.main_ticket.longest_miss }} 期</span>
                  <span class="text-slate-600">·</span>
                  <span class="text-amber-200">当前 {{ prevTicketData.main_ticket.current_miss }} 期</span>
                </span>
                <span
                  v-if="result.bet_advice"
                  class="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-[12px] font-black tracking-wide"
                  :class="
                    result.bet_advice === 'bet'
                      ? 'bg-emerald-400/15 text-emerald-200 ring-1 ring-emerald-400/60 shadow-[0_0_16px_rgba(16,185,129,0.35)]'
                      : 'bg-slate-700/40 text-slate-300 ring-1 ring-slate-500/40'
                  "
                >
                  <span
                    class="h-1.5 w-1.5 rounded-full"
                    :class="result.bet_advice === 'bet' ? 'animate-pulse bg-emerald-300' : 'bg-slate-400'"
                  />
                  {{ result.bet_advice_label || (result.bet_advice === 'bet' ? '建议执行' : '建议跳过') }}
                </span>
              </div>
              <!-- ========== ① 顶部行情状态大横幅（最醒目） ========== -->
              <div
                class="relative w-full overflow-hidden rounded-xl border px-4 py-2.5"
                :class="statusBannerClass(result)"
              >
                <!-- 动态发光背景 -->
                <div class="pointer-events-none absolute inset-0 opacity-50" :class="statusGlowClass(result)" />
                <!-- 脉冲动画层 -->
                <div
                  v-if="isStopped(result) || isMaxBull(result)"
                  class="pointer-events-none absolute inset-0 animate-pulse rounded-xl"
                  :class="statusPulseClass(result)"
                />
                
                <!-- === 顶部主行：图标 + 状态 + 倍数 === -->
                <div class="relative flex items-center gap-3">
                  <span
                    class="text-3xl leading-none"
                    :class="isStopped(result) ? 'animate-bounce' : (isMaxBull(result) ? 'animate-pulse' : '')"
                  >
                    {{ isStopped(result) ? '🛑' : statusBadgeIcon(result) }}
                  </span>
                  
                  <div class="flex-1">
                    <p class="font-black tracking-wide leading-tight" :class="statusTitleClass(result)" style="font-size: 1.15rem;">
                      {{ result.badge || statusBadgeLabel(result) }}
                    </p>
                    <p class="text-[12px] font-bold uppercase tracking-[0.2em]" :class="statusMetaClass(result)">
                      {{ isStopped(result) ? 'SYSTEM LOCKED · 强制拦截' : 'READY TO BET · 可以买入' }}
                    </p>
                  </div>
                  
                  <div class="flex flex-col items-end text-right">
                    <span
                      class="font-black text-xl"
                      :class="isStopped(result) ? 'text-red-300' : ((result.multiplier ?? 0) >= 4.5 ? 'text-emerald-300' : (result.multiplier ?? 0) >= 1.5 ? 'text-amber-300' : 'text-slate-300')"
                    >
                      {{ isStopped(result) ? '空仓' : ((result.multiplier ?? 0) === 0 ? '0×' : `${(result.multiplier ?? 0).toFixed(1)}×`) }}
                    </span>
                    <span class="text-[12px] font-semibold opacity-70" :class="statusMetaClass(result)">
                      {{ result.action || (isStopped(result) ? '强制空仓' : '标准注') }}
                    </span>
                  </div>
                </div>

                <!-- === 手法 chip 横条（说人话版：中文名 + ROI + 加注） === -->
                <div class="relative mt-2 flex flex-wrap items-center gap-1.5">
                  <template v-if="result.detected_patterns?.length">
                    <div
                      v-for="p in result.detected_patterns"
                      :key="p.code"
                      class="group relative flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[12px] font-bold transition-transform hover:scale-105"
                      :class="chipClass(p)"
                    >
                      <span :class="chipIcon(p)">{{ chipEmoji(p.code) }}</span>
                      <!-- 直接显示中文名，不再出现 P3/P5 码 -->
                      <span class="opacity-90">{{ p.name }}</span>
                      <!-- ROI 紧凑显示 -->
                      <span :class="(p.roi ?? 0) >= 0 ? 'text-emerald-400' : 'text-red-400'" class="font-mono">
                        {{ (p.roi ?? 0) >= 0 ? '+' : '' }}{{ p.roi ?? 0 }}%
                      </span>
                      <span :class="p.multiplier === 0 ? 'text-red-400' : p.multiplier >= 4.5 ? 'text-emerald-400' : p.multiplier >= 1.5 ? 'text-amber-400' : 'text-slate-400'">
                        {{ p.multiplier }}×
                      </span>
                      <!-- hover 详情（中文名 + 完整描述） -->
                      <div class="pointer-events-none absolute bottom-full left-0 z-10 mb-1 hidden min-w-[200px] rounded-md border border-white/20 bg-slate-900/95 px-2 py-1.5 text-[12px] font-normal text-slate-200 shadow-lg group-hover:block">
                        <div class="mb-0.5 font-bold" :class="chipTextClass(p)">{{ p.name }}</div>
                        <div class="text-slate-400">{{ p.description }}</div>
                        <div class="mt-1 flex gap-2 text-[11px]">
                          <span class="text-emerald-400">🎯 命中 {{ p.hit_rate }}%</span>
                          <span :class="p.roi >= 0 ? 'text-emerald-400' : 'text-red-400'">ROI {{ p.roi > 0 ? '+' : '' }}{{ p.roi }}%</span>
                        </div>
                        <div class="mt-0.5 text-[11px] text-slate-500">建议加注 {{ p.multiplier }}×</div>
                      </div>
                    </div>
                  </template>
                  <!-- Normal 无手法 -->
                  <div class="flex items-center gap-1 rounded-md border border-slate-500/40 bg-slate-700/30 px-1.5 py-0.5 text-[12px] font-bold text-slate-400">
                    <span>○</span>
                    <span>NORMAL</span>
                    <span class="opacity-60">·</span>
                    <span class="text-red-400 font-mono">-3%</span>
                    <span class="opacity-40">·</span>
                    <span>0×</span>
                  </div>
                </div>

                <!-- === 判定依据说明（所有状态都显示） === -->
                <div
                  class="relative mt-2 border-l-2 pl-2.5"
                  :class="
                    isStopped(result) ? 'border-red-400/60' :
                    isMaxBull(result) ? 'border-emerald-400/60' :
                    'border-slate-500/40'
                  "
                >
                  <!-- 空仓/拦截依据 -->
                  <p v-if="isStopped(result)" class="text-[12px] font-medium leading-relaxed text-red-200">
                    {{ result.block_reason || '检测到庄家收割手法或盘面无信号，系统强制拦截' }}
                  </p>
                  <!-- MAX BULL 依据 -->
                  <p v-else-if="isMaxBull(result)" class="text-[12px] font-medium leading-relaxed text-emerald-200">
                    强信号（{{ strongestPattern(result) }}）· 历史平均 ROI +84.8% · 建议 5× 极加注
                  </p>
                  <!-- LIGHT BULL 依据 -->
                  <p v-else-if="(result.multiplier ?? 0) >= 1.5" class="text-[12px] font-medium leading-relaxed text-amber-200">
                    弱信号（{{ strongestPattern(result) }}）· 1.5× 档实测命中 16.7%，接近随机，建议轻仓或跳过
                  </p>
                  <!-- STANDARD 依据 -->
                  <p v-else class="text-[12px] font-medium leading-relaxed text-slate-300">
                    弱信号组合（{{ strongestPattern(result) }}）· 建议 1× 标准注或观望
                  </p>
                </div>

                <!-- === 实盘执行建议（5× 全打 / 仅 P10 的 1.5× 可打 / 其余空仓） === -->
                <div
                  v-if="result.bet_advice"
                  class="relative mt-2 overflow-hidden rounded-lg border bg-slate-950/40 py-1.5 pl-3 pr-2.5"
                  :class="
                    result.bet_advice === 'bet'
                      ? 'border-emerald-400/25'
                      : 'border-slate-600/25'
                  "
                >
                  <span
                    class="absolute inset-y-0 left-0 w-[3px]"
                    :class="result.bet_advice === 'bet' ? 'bg-emerald-400' : 'bg-slate-500/70'"
                  />
                  <div class="relative flex items-center gap-2.5">
                    <span
                      class="shrink-0 text-[12px] font-bold tracking-wide"
                      :class="result.bet_advice === 'bet' ? 'text-emerald-300' : 'text-slate-400'"
                    >
                      {{ result.bet_advice_label || (result.bet_advice === 'bet' ? '建议执行' : '建议跳过') }}
                    </span>
                    <span class="h-3 w-px shrink-0 bg-white/10" />
                    <p
                      class="min-w-0 flex-1 truncate text-[12px] leading-relaxed"
                      :class="result.bet_advice === 'bet' ? 'text-emerald-100/80' : 'text-slate-400'"
                      :title="result.bet_advice_reason"
                    >
                      {{ result.bet_advice_reason }}
                    </p>
                    <span
                      class="shrink-0 font-mono text-[12px] font-bold tracking-[0.16em]"
                      :class="result.bet_advice === 'bet' ? 'text-emerald-400/80' : 'text-slate-500'"
                    >
                      {{ (result.multiplier ?? 0) >= 4.5 ? 'SIGNAL A' : (result.bet_advice === 'bet' ? 'SIGNAL B' : 'HOLD') }}
                    </span>
                  </div>
                </div>

                <!-- === 累计模拟盈亏（已结算采用快照，口径与「模拟收益」页一致） === -->
                <div
                  v-if="pnlSummary && pnlSummary.settled > 0"
                  class="relative mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-white/10 bg-white/[0.03] px-3 py-1.5 text-[12px]"
                >
                  <span class="font-black tracking-widest text-slate-200">累计模拟盈亏</span>
                  <span class="text-slate-500">已结算 {{ pnlSummary.settled }} 期</span>
                  <span class="text-slate-400">成本 ¥{{ Math.round(pnlSummary.totalCost) }}</span>
                  <span class="text-slate-400">回收 ¥{{ Math.round(pnlSummary.totalPayout) }}</span>
                  <span
                    class="num font-black"
                    :class="pnlSummary.totalProfit >= 0 ? 'text-emerald-300' : 'text-rose-300'"
                  >{{ signedYuan(pnlSummary.totalProfit) }}</span>
                  <span class="text-slate-400">命中率 {{ percentText(pnlSummary.hitRate) }}</span>
                  <NuxtLink
                    to="/stats/pnl"
                    class="ml-auto font-bold text-sky-300 transition-colors hover:text-sky-200"
                  >明细 ›</NuxtLink>
                </div>

                <!-- === 精准算号（实验）：固定规则候选，只展示不计注 === -->
                <div
                  v-if="precisionData"
                  class="relative mt-2 rounded-lg border border-violet-400/25 bg-violet-400/[0.04] px-3 py-2 text-[12px]"
                >
                  <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                    <span class="font-black tracking-widest text-violet-200">精准算号（实验）</span>
                    <span class="text-slate-500">第 {{ precisionData.next_period ?? '—' }} 期 · 多候选人工审核 · 不计入投注</span>
                  </div>
                  <div v-if="precisionData.signals.length" class="mt-1 flex flex-wrap items-center gap-1.5">
                    <span
                      v-for="signal in precisionData.signals"
                      :key="(signal.tag || signal.rule) + signal.number"
                      class="inline-flex items-center gap-1 rounded border border-violet-400/30 bg-violet-500/10 px-1.5 py-0.5"
                    >
                      <b class="num text-[13px] font-black text-violet-100">{{ pad(signal.number) }}</b>
                      <span class="text-violet-300">{{ signal.tag || signal.rule }}</span>
                    </span>
                  </div>
                  <p v-else class="mt-1 text-slate-400">本期两条规则均未触发。</p>
                  <p v-if="precisionReasonText" class="mt-1 leading-relaxed text-slate-400">
                    {{ precisionReasonText }}
                  </p>

                  <!-- 命中率统计区：独立成行，不再埋在副标题 -->
                  <div v-if="precisionStats && precisionStats.periods > 0" class="mt-2 rounded border border-violet-400/20 bg-slate-900/40 px-2 py-1.5">
                    <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
                      <span class="text-slate-400">已结算 <b class="num text-slate-200">{{ precisionStats.periods }}</b> 期</span>
                      <span class="text-slate-400">
                        期命中 <b class="num" :class="precisionStats.period_hits > 0 ? 'text-emerald-300' : 'text-slate-300'">
                          {{ precisionStats.period_hits }}/{{ precisionStats.periods }}
                        </b>
                        <span class="num text-slate-300">（{{ hitRateText(precisionStats.period_hits, precisionStats.periods) }}）</span>
                      </span>
                    </div>
                    <div class="mt-1 grid gap-0.5">
                      <div
                        v-for="rule in precisionStats.rules"
                        :key="rule.rule"
                        class="flex items-center gap-2 text-slate-400"
                      >
                        <span class="w-16 text-violet-300">{{ rule.rule }}</span>
                        <span class="num">{{ rule.hits }}/{{ rule.attempts }}</span>
                        <span class="num" :class="rule.hits > 0 ? 'text-emerald-300' : 'text-slate-500'">
                          {{ hitRateText(rule.hits, rule.attempts) }}
                        </span>
                        <span class="text-[11px] text-slate-600">随机基准 2.0%</span>
                      </div>
                    </div>
                  </div>
                  <p v-else class="mt-2 text-slate-500">暂无已结算记录，开奖后自动累计命中率。</p>

                  <!-- 最近结算明细 -->
                  <div v-if="precisionSettled.length" class="mt-1.5 space-y-0.5">
                    <div
                      v-for="record in precisionSettled.slice(0, 5)"
                      :key="record.period"
                      class="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-slate-400"
                    >
                      <span class="num text-slate-500">第{{ record.period }}期</span>
                      <span>开 <b class="num text-slate-200">{{ pad(record.actual ?? 0) }}</b></span>
                      <span class="flex flex-wrap gap-1">
                        <span
                          v-for="sig in record.signals"
                          :key="(sig.tag || sig.rule) + sig.number"
                          class="num rounded px-1"
                          :class="sig.hit ? 'bg-emerald-500/20 text-emerald-300' : 'text-slate-500'"
                        >{{ pad(sig.number) }}</span>
                      </span>
                      <span :class="record.signals.some(s => s.hit) ? 'text-emerald-300' : 'text-slate-600'">
                        {{ record.signals.some(s => s.hit) ? '中' : '未中' }}
                      </span>
                    </div>
                  </div>

                  <p class="mt-1 text-[12px] leading-relaxed text-slate-500">
                    三条规则固定不筛号，候选全部列出：近30期正好出现2次的号；号位相近(±5)的历史大波动(位移≥20)平移到本期；单步急涨≥25后的半吐(−18)与整吐(−28)位。
                    只供人工审核，样本不足时命中率不可信，切勿因此加注。
                  </p>
                </div>

                <!-- === 夹心空档（隔号）：票内 n 与 n+2 都有、中间 n+1 空着 === -->
                <div
                  v-if="gapPicks.length"
                  class="relative mt-2 rounded-lg border border-fuchsia-400/25 bg-fuchsia-400/[0.04] px-3 py-2 text-[12px]"
                >
                  <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                    <span class="font-black tracking-widest text-fuchsia-200">夹心空档</span>
                    <span class="text-slate-500">票内跳过的中间号 · 不计入投注</span>
                  </div>
                  <div class="mt-1 flex flex-wrap items-center gap-1.5">
                    <span
                      v-for="row in gapPicks"
                      :key="row.gap"
                      class="inline-flex items-center gap-1 rounded border border-fuchsia-400/40 bg-fuchsia-500/10 px-1.5 py-0.5"
                      :title="`${pad(row.left)} 与 ${pad(row.right)} 都在票内，中间 ${pad(row.gap)} 空着`"
                    >
                      <b class="num text-[13px] font-black text-fuchsia-100">{{ pad(row.gap) }}</b>
                      <span class="text-fuchsia-300/80">{{ pad(row.left) }}·{{ pad(row.right) }}之间</span>
                    </span>
                  </div>
                  <p class="mt-1 text-[12px] leading-relaxed text-slate-500">
                    回测 219 期 338 个空档号命中 2.66%（随机 2.04%，差异在噪声内）。
                    只做标记提示，是否单挑由你决定。
                  </p>
                </div>

                <!-- === 反弹判断（步长分档）：只作方向参考，不进票面 === -->
                <div
                  v-if="reboundSignal"
                  class="relative mt-2 overflow-hidden rounded-xl border-2 px-3 py-3"
                  :class="reboundSignal.tone === 'up'
                    ? 'border-emerald-400/70 bg-gradient-to-r from-emerald-500/25 via-emerald-500/10 to-transparent'
                    : reboundSignal.tone === 'down'
                      ? 'border-rose-400/70 bg-gradient-to-r from-rose-500/25 via-rose-500/10 to-transparent'
                      : 'border-slate-400/40 bg-gradient-to-r from-slate-500/20 via-slate-500/8 to-transparent'"
                >
                  <span
                    class="absolute inset-y-0 left-0 w-1.5"
                    :class="reboundSignal.tone === 'up' ? 'bg-emerald-400'
                      : reboundSignal.tone === 'down' ? 'bg-rose-400' : 'bg-slate-400'"
                  />

                  <div class="relative flex flex-wrap items-center gap-2">
                    <span class="text-[15px] font-black tracking-widest text-white">反弹判断</span>
                    <span
                      class="rounded px-2 py-0.5 text-[13px] font-black"
                      :class="reboundSignal.tone === 'up'
                        ? 'bg-emerald-400 text-emerald-950'
                        : reboundSignal.tone === 'down'
                          ? 'bg-rose-400 text-rose-950'
                          : 'bg-slate-300 text-slate-900'"
                    >
                      {{ reboundSignal.label }}
                    </span>
                    <span class="num ml-auto text-[13px] font-bold text-slate-200">
                      {{ pad(reboundSignal.latest) }} ← {{ pad(reboundSignal.previous) }}
                      （{{ reboundSignal.step > 0 ? '+' : '' }}{{ reboundSignal.step }}）
                    </span>
                  </div>

                  <div v-if="reboundSignal.dirRate" class="relative mt-2 space-y-1">
                    <div class="flex flex-wrap items-end gap-x-3 gap-y-1">
                      <span
                        class="num text-[30px] font-black leading-none"
                        :class="reboundSignal.tone === 'up' ? 'text-emerald-300' : 'text-rose-300'"
                      >
                        {{ reboundSignal.dirRate }}%
                      </span>
                      <span
                        class="pb-1 text-[15px] font-black"
                        :class="reboundSignal.tone === 'up' ? 'text-emerald-200' : 'text-rose-200'"
                      >
                        {{ reboundSignal.dirText }}
                      </span>
                      <span class="pb-1.5 text-[12px] font-bold text-slate-400">
                        反向 {{ reboundSignal.oppText }} {{ reboundSignal.oppRate }}%
                        · 样本 {{ reboundSignal.sample }} 期
                      </span>
                      <span
                        class="mb-1 rounded border border-white/25 bg-white/5 px-1.5 py-0.5 text-[11px] font-black text-slate-300"
                        title="按当期号位置加权的随机基准校正后，超出幅度不显著"
                      >
                        不显著
                      </span>
                    </div>
                    <p class="text-[11px] leading-relaxed text-slate-400">
                      位置基准 <b class="num text-slate-200">{{ reboundSignal.baseRate }}%</b>
                      （当期号越低，随机往上越容易）· 超出
                      <b class="num text-slate-200">{{ reboundSignal.gapText }}pp</b>
                      · z = <b class="num text-slate-200">{{ reboundSignal.zText }}</b>
                      → 扣掉基准后没有可用的方向优势。
                    </p>
                  </div>

                  <p class="relative mt-1.5 text-[13px] font-bold text-slate-200">
                    {{ reboundSignal.desc }}
                    <span class="mx-1 text-slate-500">→</span>
                    位置倾向
                    <span class="mx-0.5 rounded bg-white/10 px-1.5 py-0.5 text-[13px] font-black text-white">
                      {{ reboundSignal.dirText }}（不显著）
                    </span>
                  </p>

                  <div
                    v-if="reboundSignal.bandLow != null && reboundSignal.bandHigh != null"
                    class="relative mt-2 rounded-lg border border-white/10 bg-black/20 px-2.5 py-2"
                  >
                    <div class="flex flex-wrap items-center gap-x-2 gap-y-1">
                      <span class="rounded border border-white/15 px-1.5 py-0.5 text-[11px] font-black text-slate-300">
                        区间参考 · 弱
                      </span>
                      <span class="num text-[13px] font-black text-slate-200">
                        {{ pad(reboundSignal.bandLow) }}–{{ pad(reboundSignal.bandHigh) }}
                      </span>
                      <span class="text-[12px] font-bold text-slate-400">
                        落点 {{ reboundSignal.bandRate }}%
                      </span>
                      <span class="text-[11px] text-slate-500">
                        宽度基准 {{ reboundSignal.bandShare }}%
                        → {{ reboundSignal.bandRatio }}×（{{ reboundSignal.bandVerdict }}）
                      </span>
                    </div>
                    <p class="mt-1 text-[11px] leading-relaxed text-slate-500">
                      方向那一侧扣掉位置基准后只超出 {{ reboundSignal.gapText }}pp（不显著）；
                      这里的落点又与「区间宽度 / 49」几乎相等 —— 两个口径都不能当概率用，只能当粗筛。
                    </p>
                  </div>

                  <div
                    v-if="reboundCandidates.length"
                    class="relative mt-2 rounded-lg border border-white/15 bg-black/25 px-2.5 py-2"
                  >
                    <div class="flex flex-wrap items-center gap-2">
                      <span class="text-[12px] font-black tracking-wider text-white">
                        交集号 · 回马枪 ∧ 反弹区间
                      </span>
                      <span class="text-[11px] text-slate-400">
                        共 {{ reboundCandidates.length }} 个，按遗漏从小到大
                      </span>
                    </div>
                    <div class="mt-1.5 flex flex-wrap gap-1.5">
                      <span
                        v-for="item in reboundCandidates"
                        :key="item.number"
                        class="inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[12px] font-bold"
                        :class="item.inTicket
                          ? 'border-emerald-400/60 bg-emerald-400/20 text-emerald-100'
                          : 'border-white/20 bg-white/5 text-slate-200'"
                        :title="`${item.zodiac} · ${item.tail}尾 · 遗漏 ${item.days ?? '—'} 天${item.inTicket ? ' · 已在票内' : ' · 不在票内'}`"
                      >
                        <b class="num text-[14px]">{{ pad(item.number) }}</b>
                        <span class="text-[11px] opacity-80">{{ item.zodiac }}{{ item.tail }}尾</span>
                        <span class="num text-[11px] opacity-70">{{ item.days ?? '—' }}天</span>
                        <span v-if="item.inTicket" class="text-[10px] font-black">票内</span>
                      </span>
                    </div>
                    <p class="mt-1.5 text-[11px] leading-relaxed text-slate-500">
                      区间落点 {{ reboundSignal.bandRate }}% ≈ 宽度基准
                      {{ reboundSignal.bandShare }}%，所以交集号不继承任何概率优势：
                      单号仍是 1/49 ≈ 2.0%，{{ reboundCandidates.length }} 个全打约
                      {{ ((reboundCandidates.length / 49) * 100).toFixed(1) }}%。别加注。
                    </p>
                  </div>

                  <p class="relative mt-1 text-[11px] text-slate-500">
                    <template v-if="reboundSignal.dirRate">
                      方向已按「当期号位置」扣随机基准（{{ reboundSignal.baseRate }}% → {{ reboundSignal.dirRate }}%，不显著）；
                      区间落点也与宽度占比持平。两个口径都不构成优势。
                    </template>
                    <template v-else>走高走低各约 50%，没有方向信息。</template>
                    只作人工参考，不影响票面。
                  </p>
                </div>

                <!-- === 连升三期趋势软约束（降权 + 手动确认提示） === -->
                <div
                  v-if="result.trend_flag"
                  class="relative mt-2 flex items-start gap-2 overflow-hidden rounded-lg border border-amber-400/30 bg-amber-400/[0.05] py-1.5 pl-3 pr-2.5"
                >
                  <span class="absolute inset-y-0 left-0 w-[3px] bg-amber-400" />
                  <span
                    class="relative mt-0.5 shrink-0 rounded bg-amber-400 px-1 py-[1px] text-[11px] font-black tracking-wide text-amber-950"
                  >
                    软约束
                  </span>
                  <div class="relative min-w-0 flex-1">
                    <p class="text-[12px] leading-relaxed text-amber-200/90">
                      {{ result.trend_note }}
                    </p>
                    <p v-if="trendWarnNumbers" class="mt-0.5 text-[12px] font-semibold text-amber-300">
                      ⚠ 受影响号码：{{ trendWarnNumbers }} —— 请手动确认后再决定是否下单
                    </p>
                  </div>
                </div>

                <!-- === 避热肖软约束（近10期最热生肖降权 + 手动确认提示） === -->
                <div
                  v-if="result.hot_zodiac_label"
                  class="relative mt-2 flex items-start gap-2 overflow-hidden rounded-lg border border-fuchsia-400/30 bg-fuchsia-400/[0.05] py-1.5 pl-3 pr-2.5"
                >
                  <span class="absolute inset-y-0 left-0 w-[3px] bg-fuchsia-400" />
                  <span
                    class="relative mt-0.5 shrink-0 rounded bg-fuchsia-400 px-1 py-[1px] text-[11px] font-black tracking-wide text-fuchsia-950"
                  >
                    避热肖
                  </span>
                  <div class="relative min-w-0 flex-1">
                    <p class="text-[12px] leading-relaxed text-fuchsia-200/90">
                      {{ result.hot_zodiac_note }}
                    </p>
                    <p
                      v-if="hotZodiacWarnNumbers"
                      class="mt-0.5 text-[12px] font-semibold text-fuchsia-300"
                    >
                      ⚠ 热肖号仍入选：{{ hotZodiacWarnNumbers }} —— 请手动确认后再决定是否下单
                    </p>
                  </div>
                </div>

                <!-- market_judgment 完整展示（代码生成、非 AI 编造） -->
                <p v-if="result.market_judgment" class="relative mt-1.5 text-[12px] leading-relaxed text-slate-400">
                  {{ result.market_judgment }}
                </p>
              </div>

              <!-- ========== 赛博风：加注倍数巨徽章（保留作细节） ========== -->
              <div
                class="relative mt-1 overflow-hidden rounded-xl border px-3 py-2"
                :class="badgeContainerClass(result)"
              >
                <!-- 动态发光背景 -->
                <div
                  class="pointer-events-none absolute inset-0 opacity-40"
                  :class="badgeGlowClass(result)"
                />
                <!-- 脉冲动画层 -->
                <div
                  v-if="(result.multiplier ?? 0) >= 4.5"
                  class="pointer-events-none absolute inset-0 animate-pulse rounded-xl"
                  :class="badgePulseClass(result)"
                />
                
                <div class="relative flex items-center gap-3">
                  <!-- 左：巨形加注数 -->
                  <div class="flex flex-col items-center">
                    <span
                      class="font-black leading-none tracking-tighter"
                      :class="badgeNumberClass(result)"
                      style="font-size: 2.2rem;"
                    >
                      {{ formatMultiplier(result.multiplier) }}
                    </span>
                    <span class="mt-0.5 text-[12px] font-semibold tracking-widest uppercase" :class="badgeLabelClass(result)">
                      {{ multiplierLabel(result.multiplier) }}
                    </span>
                  </div>
                  
                  <!-- 中：手法芯片组 -->
                  <div class="flex flex-wrap items-center gap-1.5">
                    <template v-if="result.detected_patterns?.length">
                      <div
                        v-for="p in result.detected_patterns"
                        :key="p.code"
                        class="group relative flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[12px] font-bold transition-transform hover:scale-105"
                        :class="chipClass(p)"
                        :title="`${p.name} · 历史命中${p.hit_rate}% · ROI ${p.roi}%`"
                      >
                        <span :class="chipIcon(p)">{{ chipEmoji(p.code) }}</span>
                        <span class="opacity-80">{{ p.code }}</span>
                        <span class="ml-0.5 text-[11px] opacity-60">{{ p.multiplier }}×</span>
                        <!-- hover 弹出详情 -->
                        <div class="pointer-events-none absolute bottom-full left-0 z-10 mb-1 hidden min-w-[180px] rounded-md border border-white/20 bg-slate-900/95 px-2 py-1.5 text-[12px] font-normal text-slate-200 shadow-lg group-hover:block">
                          <div class="mb-0.5 font-bold" :class="chipTextClass(p)">{{ p.code }} {{ p.name }}</div>
                          <div class="text-slate-400">{{ p.description }}</div>
                          <div class="mt-1 flex gap-2 text-[11px]">
                            <span class="text-emerald-400">🎯 命中 {{ p.hit_rate }}%</span>
                            <span :class="p.roi >= 0 ? 'text-emerald-400' : 'text-red-400'">ROI {{ p.roi > 0 ? '+' : '' }}{{ p.roi }}%</span>
                          </div>
                        </div>
                      </div>
                    </template>
                    <div v-else class="rounded-md border border-slate-600/40 bg-slate-600/20 px-1.5 py-0.5 text-[12px] font-semibold text-slate-400">
                      ○ NORMAL
                    </div>
                  </div>
                  
                  <!-- 右：金额统计 -->
                  <div class="ml-auto flex flex-col items-end text-right">
                    <span class="text-[12px] font-semibold tracking-wider text-slate-400">本期投入</span>
                    <span class="font-mono text-sm font-bold text-amber-300">
                      ¥{{ (displayTicketTotal * (result.multiplier ?? 1)).toFixed(0) }}
                      <span class="text-[12px] text-slate-500">· {{ displayTicketCount }}注</span>
                    </span>
                  </div>
                </div>
                
                <!-- 底部手法详情横条（命中/ROI 进度条） -->
                <div v-if="result.detected_patterns?.length" class="relative mt-2 flex items-center gap-2 border-t border-white/10 pt-2">
                  <div
                    v-for="p in result.detected_patterns"
                    :key="'bar-'+p.code"
                    class="flex items-center gap-1 text-[11px]"
                  >
                    <span class="font-bold" :class="chipTextClass(p)">{{ p.code }}</span>
                    <!-- ROI 迷你条 -->
                    <div class="h-1 w-16 overflow-hidden rounded-full bg-slate-700/50">
                      <div
                        class="h-full rounded-full transition-all"
                        :class="(p.roi ?? 0) >= 0 ? 'bg-gradient-to-r from-emerald-500 to-emerald-300' : 'bg-gradient-to-r from-red-400 to-red-500'"
                        :style="{ width: `${Math.min(100, Math.abs(p.roi ?? 0))}%` }"
                      />
                    </div>
                    <span :class="(p.roi ?? 0) >= 0 ? 'text-emerald-400' : 'text-red-400'" class="font-mono">
                      {{ (p.roi ?? 0) > 0 ? '+' : '' }}{{ p.roi ?? 0 }}%
                    </span>
                  </div>
                </div>
              </div>
              
              <!-- 🛑 拦截警告（全宽红色警报条） -->
              <div
                v-if="result.blocked || result.multiplier === 0"
                class="mt-2 relative overflow-hidden rounded-lg border-2 border-red-500 bg-gradient-to-r from-red-900/40 via-red-800/30 to-red-900/40 px-4 py-2.5"
              >
                <div class="absolute inset-0 animate-pulse bg-[radial-gradient(circle_at_center,rgba(239,68,68,0.15),transparent_70%)]" />
                <div class="relative flex items-center gap-3">
                  <span class="text-2xl animate-bounce">🛑</span>
                  <div>
                    <p class="text-xs font-black tracking-wider text-red-300 uppercase">SYSTEM LOCK · 系统拦截</p>
                    <p class="text-[12px] font-semibold text-red-200">
                      {{ result.block_reason || '当前盘面无明确手法信号，历史 ROI -3%，建议空仓' }}
                    </p>
                  </div>
                </div>
              </div>
            </div>
            <p v-if="result.logic_brief" class="mb-1.5 text-[12px] leading-relaxed text-slate-400">
              {{ result.logic_brief }}
            </p>

            <!-- 同肖优选对比（后端代码生成，非 AI 编造） -->
            <div
              v-if="result.same_zodiac_comparison?.length"
              class="mb-2 rounded-xl border border-white/10 bg-white/[0.03] px-3.5 py-2.5"
            >
              <p class="mb-1.5 text-xs font-semibold tracking-wide text-slate-300">同肖优选对比</p>
              <ul class="space-y-1">
                <li
                  v-for="(line, i) in result.same_zodiac_comparison"
                  :key="i"
                  class="text-xs leading-relaxed text-slate-400"
                >
                  · {{ line }}
                </li>
              </ul>
            </div>
            <p
              v-if="result.ai_violations?.length"
              class="mb-1.5 text-[12px] leading-relaxed text-amber-300/80"
            >
              AI 第 {{ result.ai_attempts }} 次生成通过校验 · 拦截：{{ result.ai_violations.join('；') }}
            </p>

            <!-- 零注兜底 -->
            <p v-if="noTicket" class="mb-2 rounded-lg border border-amber-400/30 bg-amber-400/10 px-3 py-2 text-xs text-amber-200">
              <strong>本次不出票</strong>：{{ noTicketReason }}
            </p>

            <!-- 三档票据 · 赛博终端风 -->
            <div
              v-if="!noTicket"
              class="overflow-hidden rounded-xl border border-white/[0.07] bg-slate-950/25"
            >
              <!-- 1档 · 20元 主攻（金色大横幅 + 呼吸光） -->
              <div v-if="primaryPicks.length" class="relative">
                <!-- 左侧色条 + 背景光 -->
                <span class="absolute inset-y-0 left-0 w-[4px] bg-gradient-to-b from-amber-200 via-amber-400 to-amber-600 shadow-[0_0_20px_rgba(251,191,36,0.5)]" />
                <div class="absolute inset-0 bg-[radial-gradient(ellipse_at_right,rgba(251,191,36,0.12),transparent_65%)]" />
                <!-- 5× 极加注时的脉冲光 -->
                <div v-if="(result?.multiplier ?? 0) >= 4.5" class="absolute inset-0 animate-pulse bg-[radial-gradient(circle_at_center,rgba(251,191,36,0.08),transparent_60%)]" />
                
                <div class="relative px-3 py-2.5">
                  <div class="mb-2 flex items-center gap-2.5">
                    <!-- 筹码图标 -->
                    <span class="flex h-6 w-6 items-center justify-center rounded-full bg-gradient-to-br from-amber-300 to-amber-600 text-[12px] font-black text-amber-950 shadow-[0_0_10px_rgba(251,191,36,0.5)] ring-1 ring-amber-200">1</span>
                    <span class="text-xs font-black tracking-widest text-amber-200">攻 · PRIMARY</span>
                    <span class="rounded border border-amber-400/40 bg-amber-500/10 px-1.5 py-0.5 text-[12px] font-bold text-amber-300">¥{{ primaryPicks[0].amount }} × {{ primaryPicks.length }}</span>
                    <span class="ml-auto flex items-center gap-1">
                      <template v-if="(result?.multiplier ?? 0) >= 4.5">
                        <span class="animate-pulse text-[12px] font-black text-emerald-300">🔥</span>
                        <span class="animate-pulse rounded border border-emerald-400/50 bg-emerald-500/10 px-1.5 py-0.5 text-[12px] font-black tracking-wider text-emerald-300">MAX BULL</span>
                      </template>
                    </span>
                  </div>
                  <!-- 主攻号：大球 + 金额 chip -->
                  <div class="grid gap-2 sm:grid-cols-2">
                    <div
                      v-for="(pick, index) in primaryPicks"
                      :key="pick.number"
                      class="pick-card pick-card-amber group relative overflow-hidden rounded-xl border border-amber-400/20 bg-gradient-to-br from-slate-800/60 to-slate-900/40 px-2.5 py-2 transition-transform hover:scale-[1.02]"
                    >
                      <div class="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_at_left,rgba(251,191,36,0.08),transparent_50%)]" />
                      <div class="relative flex items-center gap-2.5">
                        <!-- 立体发光球 -->
                        <div class="relative shrink-0">
                          <div class="absolute -inset-1 rounded-full bg-gradient-to-br from-amber-400/60 to-amber-600/30 blur-[3px]" />
                          <div class="pick-orb relative flex h-9 w-9 items-center justify-center rounded-full bg-gradient-to-br from-amber-200 via-amber-400 to-amber-700 shadow-[inset_0_2px_4px_rgba(255,255,255,0.4),inset_0_-2px_4px_rgba(0,0,0,0.3),0_2px_6px_rgba(251,191,36,0.4)] ring-2 ring-amber-200/50">
                            <span class="font-black leading-none text-amber-950" style="font-size: 0.9rem; text-shadow: 0 1px 0 rgba(255,255,255,0.3);">{{ pad(pick.number) }}</span>
                          </div>
                        </div>
                        <div class="min-w-0 flex-1">
                          <div class="flex items-center gap-1.5 text-[12px]">
                            <span class="font-bold text-amber-200">{{ pickZodiac(pick) || '—' }}</span>
                            <span class="text-slate-600">·</span>
                            <span class="text-slate-400">差值 {{ pick.diff }}</span>
                            <span v-if="pick.heavy_label" class="ml-1 rounded bg-amber-500/20 px-1 py-[1px] text-[11px] font-bold text-amber-200">{{ pick.heavy_label }}</span>
                            <span v-if="streakOf(pick.number) >= 2" class="rounded bg-violet-500/25 px-1 py-[1px] text-[10px] font-black text-violet-200">连推{{ streakOf(pick.number) }}期</span>
                            <span
                              v-for="flag in checkFlagsOf(pick.number)"
                              :key="flag.key"
                              class="rounded px-1 py-[1px] text-[10px] font-black"
                              :class="flag.strong ? 'bg-rose-500/25 text-rose-200' : 'bg-amber-500/20 text-amber-200'"
                            >{{ flag.label }}</span>
                          </div>
                          <p v-if="pick.reason" class="mt-1 text-[12px] leading-tight text-slate-300" :title="pick.reason">{{ pick.reason }}</p>
                        </div>
                        <!-- 金额 chip -->
                        <div class="shrink-0 rounded-md border border-amber-400/40 bg-amber-500/10 px-1.5 py-0.5 text-right">
                          <div class="num text-[12px] font-black leading-none text-amber-200">¥{{ pick.amount }}</div>
                        </div>
                      </div>
                    </div>
                  </div>
                </div>
              </div>

              <!-- 2档 · 10元 中坚（蓝色） -->
              <div v-if="secondaryPicks.length" class="relative border-t border-white/[0.04]">
                <span class="absolute inset-y-0 left-0 w-[3px] bg-gradient-to-b from-sky-300 via-sky-500 to-sky-700" />
                <div class="relative px-3 py-2">
                  <div class="mb-2 flex items-center gap-2">
                    <span class="flex h-5 w-5 items-center justify-center rounded-full bg-gradient-to-br from-sky-300 to-sky-600 text-[11px] font-black text-sky-950 ring-1 ring-sky-200">2</span>
                    <span class="text-[12px] font-bold tracking-wider text-sky-200">中坚</span>
                    <span class="rounded border border-sky-400/40 bg-sky-500/10 px-1.5 py-0.5 text-[12px] font-bold text-sky-300">¥{{ secondaryPicks[0].amount }} × {{ secondaryPicks.length }}</span>
                  </div>
                  <div class="grid gap-1.5 sm:grid-cols-2 xl:grid-cols-3">
                    <div
                      v-for="pick in secondaryPicks"
                      :key="pick.number"
                      class="pick-card pick-card-sky flex items-center gap-2 overflow-hidden rounded-lg border border-sky-400/15 bg-gradient-to-br from-slate-800/40 to-slate-900/30 px-2 py-1.5 transition-colors hover:border-sky-400/30"
                    >
                      <div class="relative shrink-0">
                        <div class="absolute -inset-0.5 rounded-full bg-gradient-to-br from-sky-400/40 to-sky-600/20 blur-[2px]" />
                        <div class="pick-orb relative flex h-7 w-7 items-center justify-center rounded-full bg-gradient-to-br from-sky-200 via-sky-400 to-sky-700 shadow-[inset_0_2px_3px_rgba(255,255,255,0.4),0_1px_3px_rgba(56,189,248,0.3)] ring-1 ring-sky-200/40">
                          <span class="font-black leading-none text-sky-950 text-[12px]">{{ pad(pick.number) }}</span>
                        </div>
                      </div>
                      <div class="min-w-0 flex-1">
                        <div class="flex items-center gap-1 text-[12px] font-semibold text-slate-200">
                          <span>{{ pickZodiac(pick) || '—' }}</span>
                          <span v-if="pick.heavy_label" class="rounded bg-sky-500/20 px-1 py-[1px] text-[8px] font-bold text-sky-200">{{ pick.heavy_label }}</span>
                          <span v-if="streakOf(pick.number) >= 2" class="rounded bg-violet-500/25 px-1 py-[1px] text-[9px] font-black text-violet-200">连推{{ streakOf(pick.number) }}</span>
                          <span
                            v-for="flag in checkFlagsOf(pick.number)"
                            :key="flag.key"
                            class="rounded px-1 py-[1px] text-[9px] font-black"
                            :class="flag.strong ? 'bg-rose-500/25 text-rose-200' : 'bg-amber-500/20 text-amber-200'"
                          >{{ flag.label }}</span>
                        </div>
                        <p v-if="pick.reason" class="mt-0.5 text-[12px] leading-tight text-slate-300" :title="pick.reason">{{ pick.reason }}</p>
                      </div>
                      <div class="shrink-0 text-[12px] font-bold text-sky-300">¥{{ pick.amount }}</div>
                    </div>
                  </div>
                </div>
              </div>

              <!-- 双极轮动平推 · 每注5元（绿色） -->
              <div v-if="defensePicks.length" class="relative border-t border-white/[0.04]">
                <span class="absolute inset-y-0 left-0 w-[3px] bg-gradient-to-b from-emerald-300 via-emerald-500 to-emerald-700 shadow-[0_0_16px_rgba(16,185,129,0.45)]" />
                <div class="pointer-events-none absolute inset-0 bg-[radial-gradient(ellipse_at_top_left,rgba(16,185,129,0.06),transparent_60%)]" />
                <div v-if="(result?.multiplier ?? 0) >= 4.5" class="pointer-events-none absolute inset-0 animate-pulse bg-[radial-gradient(circle_at_center,rgba(16,185,129,0.10),transparent_60%)]" />
                <div class="relative px-3 py-2">
                  <div class="mb-2 flex items-center gap-2">
                    <span class="flex h-5 w-5 items-center justify-center rounded-full bg-gradient-to-br from-emerald-300 to-emerald-600 text-[11px] font-black text-emerald-950 shadow-[0_0_10px_rgba(16,185,129,0.5)] ring-1 ring-emerald-200">3</span>
                    <span class="text-xs font-black tracking-widest text-emerald-200">平推 · DEFENSE</span>
                    <span class="rounded border border-emerald-400/40 bg-emerald-500/10 px-1.5 py-0.5 text-[12px] font-bold text-emerald-300">合计 ¥{{ defenseStake }} × {{ defensePicks.length }} 注</span>
                    <span v-if="isHalfStake" class="rounded border border-amber-400/40 bg-amber-500/10 px-1.5 py-0.5 text-[12px] font-black text-amber-300">半注</span>
                    <span v-if="heavyAddTotalAll" class="ml-auto rounded border border-amber-400/40 bg-amber-500/10 px-1.5 py-0.5 text-[12px] font-bold text-amber-300">⚡ 重炮 +¥{{ heavyAddTotalAll }}</span>
                  </div>
                  <div class="grid gap-2 sm:grid-cols-2">
                    <div
                      v-for="pick in defensePicks"
                      :key="pick.number"
                      class="pick-card group relative overflow-hidden rounded-xl border border-emerald-400/20 bg-gradient-to-br from-emerald-500/[0.07] via-slate-900/60 to-slate-900/30 px-2.5 py-2 transition-all duration-200 hover:-translate-y-0.5 hover:border-emerald-300/40 hover:shadow-[0_4px_18px_rgba(16,185,129,0.18)]"
                      :class="{ 'pick-card-amber border-amber-400/40 from-amber-500/[0.08] hover:border-amber-300/50 hover:shadow-[0_4px_18px_rgba(251,191,36,0.18)]': !!pick.heavy_label, 'pick-card-emerald': !pick.heavy_label }"
                    >
                      <div class="pointer-events-none absolute -right-4 -top-4 h-12 w-12 rounded-full bg-emerald-400/15 blur-xl" />
                      <div class="pointer-events-none absolute inset-x-0 bottom-0 h-px bg-gradient-to-r from-transparent via-emerald-300/50 to-transparent opacity-0 transition-opacity duration-200 group-hover:opacity-100" />
                      <div class="relative flex items-center gap-3">
                        <div class="relative shrink-0">
                          <div
                            class="absolute -inset-2 rounded-full opacity-70 blur-[2px]"
                            style="background: conic-gradient(from 0deg, transparent 0deg, rgba(16,185,129,0.75) 55deg, transparent 130deg, transparent 215deg, rgba(52,211,153,0.55) 275deg, transparent 350deg); animation: glass-spin 9s linear infinite;"
                          />
                          <div class="absolute -inset-1 rounded-full bg-gradient-to-br from-emerald-300/60 to-emerald-600/25 blur-[3px]" />
                          <div class="pick-orb relative flex h-9 w-9 items-center justify-center rounded-full bg-gradient-to-br from-emerald-100 via-emerald-400 to-emerald-700 shadow-[inset_0_2px_3px_rgba(255,255,255,0.45),inset_0_-2px_3px_rgba(0,0,0,0.25),0_2px_6px_rgba(16,185,129,0.35)] ring-2 ring-emerald-200/50">
                            <span class="font-black leading-none text-emerald-950 text-xs">{{ pad(pick.number) }}</span>
                          </div>
                        </div>
                        <div class="min-w-0 flex-1">
                          <div class="flex items-center gap-1.5 text-[12px]">
                            <span class="font-bold text-emerald-100">{{ pickZodiac(pick) || '—' }}</span>
                            <span v-if="pick.heavy_label" class="rounded border border-amber-400/50 bg-amber-500/10 px-1 py-[1px] text-[11px] font-black text-amber-300">{{ pick.heavy_label }}</span>
                            <span v-if="streakOf(pick.number) >= 2" class="rounded bg-violet-500/25 px-1 py-[1px] text-[10px] font-black text-violet-200">连推{{ streakOf(pick.number) }}期</span>
                            <span
                              v-for="flag in checkFlagsOf(pick.number)"
                              :key="flag.key"
                              class="rounded px-1 py-[1px] text-[10px] font-black"
                              :class="flag.strong ? 'bg-rose-500/25 text-rose-200' : 'bg-amber-500/20 text-amber-200'"
                            >{{ flag.label }}</span>
                            <span v-if="pick.heavy_label" class="text-[12px] font-bold text-amber-400">+{{ pick.add_amount }}元</span>
                          </div>
                          <div class="mt-0.5 text-[12px] font-medium leading-snug text-emerald-300/70">
                            {{ pickHistoryText(pick.number, !pick.reason) }}
                          </div>
                          <p
                            v-if="pick.reason"
                            class="mt-0.5 line-clamp-2 text-[12px] leading-snug text-slate-300"
                            :title="pick.reason"
                          >
                            <span class="mr-1 text-emerald-400/70">›</span>{{ pick.reason }}
                          </p>
                        </div>
                        <div class="shrink-0 rounded-md border border-emerald-400/40 bg-emerald-500/10 px-1.5 py-0.5 text-[12px] font-black text-emerald-200">
                          ¥{{ pick.amount }}
                        </div>
                      </div>
                    </div>
                  </div>
                  <p class="mt-1.5 text-[12px] leading-snug text-slate-500">
                    单号命中概率恒为 1/49（≈2.04%）；遗漏天数与近 100 期次数只描述过去，不改变下期概率。
                  </p>
                </div>
              </div>

              <!-- 🎰 重炮加注芯片卡（金色发光） -->
              <div v-if="heavyTicketPicks.length" class="relative mt-1 border-t border-amber-400/20 bg-gradient-to-b from-amber-500/[0.08] via-slate-900/40 to-slate-900/40 px-3 py-2.5">
                <div class="absolute inset-x-0 top-0 h-px bg-gradient-to-r from-transparent via-amber-300/60 to-transparent" />
                <div class="mb-2 flex items-center justify-between">
                  <div class="flex items-center gap-2">
                    <span class="text-sm">🎯</span>
                    <span class="text-[12px] font-black tracking-wider text-amber-200">重炮加注卡</span>
                    <span class="rounded bg-amber-500/20 px-1.5 py-0.5 text-[12px] font-black text-amber-300">+¥{{ heavyAddTotal }}</span>
                    <span v-if="heavyAllPicks.length > 1" class="text-[11px] text-slate-500">共 {{ heavyAllPicks.length }} 注 · 只列最大</span>
                  </div>
                  <GlassButton size="sm" variant="ghost" class="!h-7 !text-[12px]" @click="copyHeavyTicket">
                    {{ copied && copiedSource === 'heavy' ? '已复制 ✓' : '复制' }}
                  </GlassButton>
                </div>
                <div class="grid gap-2">
                  <div v-for="pick in heavyTicketPicks" :key="pick.number" class="pick-card pick-card-amber relative overflow-hidden rounded-xl border border-amber-400/40 bg-gradient-to-br from-amber-500/10 via-slate-900/50 to-amber-600/[0.05] p-2.5 shadow-[0_0_15px_rgba(251,191,36,0.15)]">
                    <div class="pointer-events-none absolute -right-3 -top-3 h-12 w-12 rounded-full bg-amber-400/20 blur-xl" />
                    <div class="relative flex items-center gap-2">
                      <div class="relative shrink-0">
                        <div class="absolute -inset-1 rounded-full bg-gradient-to-br from-amber-300/80 to-amber-600/40 blur-[4px]" />
                        <div class="pick-orb relative flex h-8 w-8 items-center justify-center rounded-full bg-gradient-to-br from-amber-100 via-amber-400 to-amber-700 shadow-[inset_0_2px_3px_rgba(255,255,255,0.5),0_0_10px_rgba(251,191,36,0.5)] ring-2 ring-amber-200">
                          <span class="font-black leading-none text-amber-950" style="font-size: 0.8rem;">{{ pad(pick.number) }}</span>
                        </div>
                      </div>
                      <div class="min-w-0 flex-1">
                        <div class="flex items-center gap-1 text-[12px] font-black tracking-wide text-amber-200">
                          <span>{{ pick.heavy_label }}</span>
                          <span v-if="streakOf(pick.number) >= 2" class="rounded bg-violet-500/25 px-1 py-[1px] text-[10px] font-black text-violet-200">连推{{ streakOf(pick.number) }}期</span>
                          <span
                            v-for="flag in checkFlagsOf(pick.number)"
                            :key="flag.key"
                            class="rounded px-1 py-[1px] text-[10px] font-black"
                            :class="flag.strong ? 'bg-rose-500/25 text-rose-200' : 'bg-amber-500/20 text-amber-200'"
                          >{{ flag.label }}</span>
                        </div>
                        <p class="mt-0.5 truncate text-[12px] text-slate-400">{{ pick.heavy_reason }}</p>
                      </div>
                      <div class="shrink-0 text-right">
                        <div class="num text-sm font-black text-amber-300">+{{ pick.add_amount }}</div>
                        <div class="text-[11px] text-slate-500">单压 ¥{{ pick.amount }}</div>
                      </div>
                    </div>
                  </div>
                </div>
                <code class="mt-2 block whitespace-pre-wrap break-words rounded border border-white/5 bg-black/30 px-2 py-1.5 font-mono text-[12px] leading-4 text-slate-500">{{ currentHeavyCopyText }}</code>
              </div>
            </div>

            <!-- 1.5× / 5× 追加位：票内最冷号 +6 元、重炮+12 加 3–6 元（只加钱，不改票面与重炮） -->
            <div
              v-if="afterAddPicks.length"
              class="relative mt-2 rounded-lg border border-cyan-400/25 bg-cyan-400/[0.05] px-3 py-2"
            >
              <div class="flex flex-wrap items-center gap-2">
                <span class="text-[12px] font-black tracking-widest text-cyan-200">1.5× / 5× 追加位</span>
                <span class="text-[12px] text-slate-400">票面与重炮不动，只加钱</span>
              </div>
              <div class="mt-1 flex flex-col gap-1">
                <div
                  v-for="pick in afterAddPicks"
                  :key="pick.number"
                  class="flex flex-wrap items-center gap-2 text-[12px]"
                >
                  <span class="num rounded bg-cyan-400/15 px-1.5 py-0.5 font-black text-cyan-100">{{ pad(pick.number) }}</span>
                  <span class="num font-bold text-slate-200">压 ¥{{ pick.amount }}</span>
                  <span class="text-slate-400">{{ pick.after_add }}</span>
                </div>
              </div>
              <p class="mt-1 text-[11px] leading-snug text-slate-500">
                回测（190–357 期）：1.5× 期 110 期叠加净 +2442（ROI 82.7%→107.5%）；5× 期 38 期叠加净 +1443、命中 34.2%→42.1%（ROI 215%→226%）。只加钱、不改号码与重炮位置。
              </p>
            </div>

            <!-- 本期收益测算：每个号中了能回收多少、净盈亏多少 -->
            <div
              v-if="profitRows.length && totalStake > 0"
              class="relative mt-1 border-t border-white/5 px-3 py-2"
            >
              <div class="mb-1.5 flex flex-wrap items-center gap-2">
                <span class="text-[12px] font-black tracking-widest text-emerald-200">本期收益测算</span>
                <span class="rounded border border-white/10 bg-white/5 px-1.5 py-0.5 text-[12px] font-bold text-slate-300">
                  投入 ¥{{ totalStake }} · 赔率 {{ oddsValue }}
                </span>
                <span class="rounded border border-emerald-400/30 bg-emerald-500/10 px-1.5 py-0.5 text-[12px] font-bold text-emerald-300">
                  保本号 {{ breakEvenCount }} / {{ profitRows.length }}
                </span>
              </div>
              <div class="grid gap-1 sm:grid-cols-2">
                <div
                  v-for="row in profitRows"
                  :key="row.number"
                  class="flex items-center justify-between rounded-lg border px-2 py-1 text-[12px]"
                  :class="row.breakEven
                    ? 'border-emerald-400/30 bg-emerald-500/[0.07]'
                    : 'border-white/5 bg-white/[0.02]'"
                >
                  <span class="num font-bold text-slate-200">
                    {{ pad(row.number) }}
                    <span class="ml-1 text-[12px] font-medium text-slate-400">压 ¥{{ row.amount }}</span>
                    <span v-if="row.heavy" class="ml-1 text-[11px] font-black text-amber-300">重炮</span>
                  </span>
                  <span
                    class="num font-black"
                    :class="row.net >= 0 ? 'text-emerald-300' : 'text-slate-500'"
                  >{{ signedYuan(row.net) }}</span>
                </div>
              </div>
              <p class="mt-1.5 text-[12px] leading-snug text-slate-500">
                绿色才是保本号：命中它们才真正盈利；开在非保本号上，即使中奖也是亏的。
                当前最好 <span class="num text-emerald-300">{{ signedYuan(bestNet) }}</span>、最差 <span class="num text-slate-400">{{ signedYuan(worstNet) }}</span>。
              </p>
            </div>

            <!-- 投注串：默认保留当前阵型金额，自定义勾选后同步号码与重算金额 -->
            <div
              v-if="!noTicket && currentCopyText"
              class="mt-2 flex flex-wrap items-center justify-between gap-2 border-t border-white/5 pt-2"
            >
              <code
                class="min-w-0 flex-1 whitespace-pre-wrap break-words font-mono text-[12px] leading-4 text-slate-300"
                :title="currentCopyText"
              >
                {{ currentCopyText }}
              </code>
              <div class="flex shrink-0 items-center gap-2">
                <GlassButton size="sm" variant="primary" @click="copy">
                  {{ copied && copiedSource === 'ticket' ? '已复制 ✓' : '复制' }}
                </GlassButton>
                <GlassButton
                  v-if="result.ai_context"
                  size="sm"
                  variant="ghost"
                  @click="copyAiContext"
                >
                  {{ copied && copiedSource === 'ai' ? '已复制 ✓' : '复制AI数据' }}
                </GlassButton>
              </div>
            </div>
            <p v-if="copyError && copiedSource === 'heavy'" class="mt-1 text-[12px] text-bloom-300">
              {{ copyError }}
            </p>
            <p v-else-if="copied && copiedSource === 'heavy'" class="mt-1 text-[12px] text-emerald-300">
              已复制基础平推与重炮加注单
            </p>
            <p v-if="copyError && copiedSource === 'ticket'" class="mt-1 text-[12px] text-bloom-300">
              {{ copyError }}
            </p>
            <p v-else-if="copied && copiedSource === 'ticket'" class="mt-1 text-[12px] text-emerald-300">
              已复制到剪贴板
            </p>
            <p v-if="copyError && copiedSource === 'ai'" class="mt-1 text-[12px] text-bloom-300">
              {{ copyError }}
            </p>
            <p v-else-if="copied && copiedSource === 'ai'" class="mt-1 text-[12px] text-emerald-300">
              已复制本期数据与当前推荐，可直接粘贴给 AI
            </p>
          </GlassPanel>
        </MotionReveal>

        <MotionReveal v-if="lattice?.enabled && latticeBand && waveTrendChart.pointCount" :index="6" class="min-w-0">
          <GlassPanel padding="lg" rounded="3xl" class="min-w-0 space-y-3 overflow-hidden">
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div class="space-y-1">
                <h2 class="text-lg font-medium text-white">预测点阵</h2>
                <p class="text-xs leading-relaxed text-slate-500">
                  「本期」= 最新开奖日之后的预测；「更早 / 更新」可一期一期往前或往后翻，按当天重画预测带与右侧号码连线，实开号会高亮。
                  点进图后：↑↓ 移动竖列号码，←→ 切换更早 / 更新，回车切换选中（仅本期）。
                  下方「N 期」是一屏显示多少期。命中率 = 实开差值落在当时预测带内的本池样本对照，不是概率。
                  本期色带 = 上方「反弹判断」的号码区间，**只作弱参考**（落点 ≈ 区间宽度占比，没有概率优势；判不出方向时退回原差值带）；右上命中率仍按原差值带口径统计，不随色带改。
                </p>
                <p
                  v-if="latticeHitStats.dataStatus === 'OK'"
                  class="text-sm text-slate-200"
                >
                  带内命中
                  <span class="font-medium text-aqua-200">
                    {{ latticeHitStats.hits }}/{{ latticeHitStats.evaluated }}
                  </span>
                  （{{ formatBandHitRate(latticeHitStats.hitRate) }}）
                  <span
                    v-if="latticeHitStats.latest"
                    class="ml-1 text-xs"
                    :class="latticeHitStats.latest.hit ? 'text-emerald-300/90' : 'text-rose-300/90'"
                  >
                    · 最近第 {{ latticeHitStats.latest.period ?? '—' }} 期
                    {{ latticeHitStats.latest.hit ? '落在带内' : '落在带外' }}
                  </span>
                </p>
                <p v-else class="text-xs text-amber-200/90">
                  本池至少要 3 期开奖记录，才能统计预测带命中率。
                </p>
              </div>
              <div class="flex flex-col items-stretch gap-2 sm:items-end">
                <div class="flex flex-wrap items-center gap-1" role="group" aria-label="预测带日期">
                  <button
                    type="button"
                    class="inline-flex min-h-[32px] items-center justify-center rounded-lg border px-2.5 text-xs font-medium transition-colors"
                    :class="latticeHistoryOffset === 0
                      ? 'border-aqua-400/60 bg-aqua-400/15 text-aqua-100'
                      : 'border-white/10 bg-white/5 text-slate-300 active:bg-white/15'"
                    :aria-pressed="latticeHistoryOffset === 0"
                    @click="goLivePrediction"
                  >
                    本期
                  </button>
                  <button
                    type="button"
                    class="inline-flex min-h-[32px] items-center justify-center rounded-lg border border-white/10 bg-white/5 px-2.5 text-xs font-medium text-slate-300 transition-colors active:bg-white/15 disabled:cursor-not-allowed disabled:opacity-40"
                    :disabled="latticeHistoryOffset <= 0"
                    @click="stepHistoryLater"
                  >
                    更新
                  </button>
                  <button
                    type="button"
                    class="inline-flex min-h-[32px] items-center justify-center rounded-lg border px-2.5 text-xs font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-40"
                    :class="latticeHistoryOffset > 0
                      ? 'border-amber-400/60 bg-amber-400/15 text-amber-100'
                      : 'border-white/10 bg-white/5 text-slate-300 active:bg-white/15'"
                    :disabled="latticeHistoryOffset >= latticeReplayWindow.maxOffset"
                    @click="stepHistoryEarlier"
                  >
                    更早
                  </button>
                </div>
              </div>
            </div>
            <p
              v-if="waveTrendChart.historySummary"
              class="text-xs leading-relaxed"
              :class="waveTrendChart.historySummary.hit ? 'text-emerald-300/90' : 'text-rose-300/90'"
            >
              已往前 {{ waveTrendChart.historySummary.offset }} 期
              （可再往前 {{ waveTrendChart.historySummary.maxOffset - waveTrendChart.historySummary.offset }} 期）：
              锚点第 {{ waveTrendChart.historySummary.anchorPeriod }} 期特码 {{ waveTrendChart.historySummary.anchor }}，
              下一期（第 {{ waveTrendChart.historySummary.targetPeriod }} 期）实开
              {{ waveTrendChart.historySummary.actual }}（差 {{ waveTrendChart.historySummary.diff }}），
              {{ waveTrendChart.historySummary.hit ? '落在带内' : '落在带外' }}。
              <template v-if="waveTrendChart.historySummary.picks.length">
                右侧高亮 = 该期生成的财富密码 {{ waveTrendChart.historySummary.picks.length }} 个号（{{ waveTrendChart.historySummary.picks.join('、') }}）；
                「实开 {{ pad(waveTrendChart.historySummary.actual) }}」单独连线标出。
              </template>
              <template v-else>
                该期没有财富密码生成记录，仅标出实开号
                「{{ pad(waveTrendChart.historySummary.actual) }}」（预测带 {{ waveTrendChart.historySummary.low }}–{{ waveTrendChart.historySummary.high }}）。
              </template>
            </p>
            <p v-else-if="latticeReplayWindow.maxOffset <= 0" class="text-xs text-amber-200/90">
              本池至少要 3 期开奖记录，才能往前翻看历史预测带。
            </p>
            <LineChart
              :series="waveTrendChart.series"
              :labels="waveTrendChart.labels"
              :bands="waveTrendChart.bands"
              :candidate-column="waveTrendChart.candidateColumn"
              :candidate-column-from-index="waveTrendChart.candidateColumnFromIndex"
              :candidate-column-by-value="true"
              :annotations="waveTrendChart.annotations"
              :height="220"
              :y-min="1"
              :y-max="49"
              scrollable
              keyboard-mode="column-period"
              v-model:window-size="waveTrendWindow"
              :window-options="WAVE_TREND_WINDOW_OPTIONS"
              empty-text="数据不足"
              empty-hint="本池至少要 2 期开奖记录才能连成预测波动线"
              @period-step="onLatticePeriodStep"
              @candidate-click="onLatticeCandidateClick"
            />
            <div
              v-if="result.price_pivots"
              class="space-y-1.5 border-t border-white/5 pt-2"
            >
              <p class="text-[12px] leading-relaxed text-slate-500">
                特码拐点（左右各 {{ result.price_pivots.span }} 期，近
                {{ result.price_pivots.lookback ?? 60 }} 期）
                <template v-if="result.price_pivots.enabled">· 近窗抬权</template>
                <template v-else>· 偏好已关闭</template>
                · K 线转向：低点=支撑、高点=压力；只优先近窗；不硬塞。
              </p>
              <div
                v-if="(result.price_pivots.preferred_numbers ?? []).length"
                class="flex flex-wrap gap-x-3 gap-y-1 text-[12px]"
              >
                <span class="inline-flex flex-wrap items-center gap-1 text-emerald-300/90">
                  支撑
                  <template v-if="(result.price_pivots.support ?? []).length">
                    <StatChip
                      v-for="row in result.price_pivots.support"
                      :key="`sup-${row.number}`"
                      tone="emerald"
                      size="xs"
                    >
                      {{ pad(row.number) }}
                      <span v-if="row.count > 1" class="opacity-70">×{{ row.count }}</span>
                    </StatChip>
                  </template>
                  <span v-else class="text-slate-500">—</span>
                </span>
                <span class="inline-flex flex-wrap items-center gap-1 text-bloom-300/90">
                  压力
                  <template v-if="(result.price_pivots.resistance ?? []).length">
                    <StatChip
                      v-for="row in result.price_pivots.resistance"
                      :key="`res-${row.number}`"
                      tone="bloom"
                      size="xs"
                    >
                      {{ pad(row.number) }}
                      <span v-if="row.count > 1" class="opacity-70">×{{ row.count }}</span>
                    </StatChip>
                  </template>
                  <span v-else class="text-slate-500">—</span>
                </span>
              </div>
              <p
                v-else
                class="text-[12px] text-amber-200/90"
                role="status"
              >
                样本不足以标出局部高低点，本期不抬权。
              </p>
            </div>
          </GlassPanel>
        </MotionReveal>

        <MotionReveal :index="7" class="min-w-0">
          <QuantMarketBoard />
        </MotionReveal>

        <!-- 01 - 49 出现热度：点选主入口，与上方预测点阵连线同步 -->
        <MotionReveal :index="8">
          <GlassPanel padding="md" rounded="3xl">
            <div class="mb-2 flex flex-wrap items-end justify-between gap-x-3 gap-y-1.5">
              <div class="space-y-0.5">
                <h2 class="text-base font-medium text-white">01 - 49 出现热度</h2>
                <p class="text-[12px] leading-relaxed text-slate-500">
                  点格勾选后在上方点阵连线。「预」=本期预测；绿=带内预测，红=带外预测，紫=自选。已选 {{ latticeSelectedCount }}。
                </p>
              </div>
              <div class="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  class="inline-flex min-h-[32px] items-center justify-center rounded-lg border border-white/10 bg-white/5 px-2.5 text-xs text-slate-300 transition-colors active:bg-white/15"
                  @click="syncLatticeSelectedFromPicks"
                >
                  恢复预测号
                </button>
                <div class="flex flex-wrap gap-1" role="group" aria-label="热度统计期数">
                  <button
                    v-for="option in heatWindowOptions"
                    :key="option"
                    type="button"
                    class="num inline-flex min-h-[32px] min-w-[44px] items-center justify-center rounded-lg border px-2.5 text-xs font-medium transition-colors duration-200 select-none active:scale-[0.98]"
                    :class="option === heatWindow
                      ? 'border-aqua-400/60 bg-aqua-400/15 text-aqua-100'
                      : 'border-white/10 bg-white/5 text-slate-300 active:bg-white/15'"
                    :aria-pressed="option === heatWindow"
                    @click="heatWindow = option"
                  >
                    {{ option }}
                  </button>
                </div>
              </div>
            </div>

            <HeatGrid
              :cells="heatCells"
              :columns="7"
              :row-scale="0.58"
              :gap="3"
              tone="aqua"
              show-labels
              selectable
              :highlight="latestSampleNumber === null ? [] : [pad(latestSampleNumber)]"
              :marked="heatPickMarkedNumbers"
              :marked-out-band="heatPickOutBandNumbers"
              :selected="heatSelectedNumbers"
              legend
              value-unit="次"
              :legend-scope="heatScope"
              empty-text="数据不足"
              @toggle="toggleLatticeNumber"
            />
          </GlassPanel>
        </MotionReveal>

        <!-- 走势分布参考：默认折叠，完整三档仍可展开查阅（与卡片内点阵互补） -->
        <MotionReveal v-if="result.trend_distributions" :index="9">
          <GlassPanel padding="lg" rounded="3xl" class="space-y-3">
            <button
              type="button"
              class="flex w-full flex-wrap items-center justify-between gap-2 text-left"
              :aria-expanded="trendDistExpanded"
              aria-controls="trend-dist-panel"
              @click="trendDistExpanded = !trendDistExpanded"
            >
              <div class="space-y-1">
                <h2 class="text-lg font-medium text-white">走势分布参考</h2>
                <p class="text-xs leading-relaxed text-slate-500">
                  完整三档明细（默认收起）；卡片内已挂同角色点阵。口径：经验频率，非概率 / 非预测。
                </p>
              </div>
              <div class="flex shrink-0 items-center gap-2">
                <StatChip tone="aqua" size="sm" dot>{{ trendWindowLabel }}</StatChip>
                <span
                  class="inline-flex min-h-[40px] items-center rounded-xl bg-white/5 px-3 text-sm text-slate-200 ring-1 ring-white/10"
                >
                  {{ trendDistExpanded ? '收起' : '展开' }}
                </span>
              </div>
            </button>

            <div
              v-show="trendDistExpanded"
              id="trend-dist-panel"
              class="space-y-4 border-t border-white/5 pt-3"
            >
              <div class="space-y-2">
                <p class="text-[12px] leading-relaxed text-slate-500">
                  取样窗只改本块统计展示，不改上方财富密码号码或金额。热号 / 冷号偏好加权已停用。
                </p>
                <div
                  role="radiogroup"
                  aria-label="走势分布取样窗"
                  class="flex flex-wrap gap-2"
                >
                  <GlassButton
                    v-for="option in trendWindowOptions"
                    :key="option.value"
                    role="radio"
                    :aria-checked="trendWindow === option.value"
                    :variant="trendWindow === option.value ? 'primary' : 'glass'"
                    class="min-h-[40px] px-3 text-sm"
                    @click="trendWindow = option.value"
                  >
                    {{ option.label }}
                  </GlassButton>
                </div>
              </div>
              <p class="text-[12px] leading-relaxed text-slate-500">
                {{ result.trend_distributions.rule }}
              </p>

              <div
                role="tablist"
                aria-label="波动档"
                class="flex flex-wrap gap-2"
              >
                <GlassButton
                  v-for="tab in waveTabs"
                  :key="tab.type"
                  role="tab"
                  :aria-selected="activeWaveTab === tab.type"
                  :variant="activeWaveTab === tab.type ? 'primary' : 'glass'"
                  class="min-h-[40px] px-4 text-sm"
                  @click.stop="activeWaveTab = tab.type"
                >
                  {{ tab.label }}
                </GlassButton>
              </div>

              <div class="grid gap-3 sm:grid-cols-3">
                <div
                  v-for="block in roleBlocks"
                  :key="block.key"
                  class="glass-panel-soft space-y-2 rounded-2xl p-3"
                >
                  <StatChip :tone="block.tone" size="sm" dot>{{ block.label }}</StatChip>
                  <p
                    v-if="!roleNumbers(block.key).length"
                    class="text-xs text-slate-500"
                  >
                    数据不足：本档暂无可列号码
                  </p>
                  <ul v-else class="space-y-1.5">
                    <li
                      v-for="item in roleNumbers(block.key).slice(0, 8)"
                      :key="`${block.key}-${item.number}`"
                      class="flex items-center justify-between gap-2 text-sm"
                    >
                      <span class="num font-medium text-slate-100">{{ pad(item.number) }}</span>
                      <span class="num text-xs text-slate-400">
                        {{ trendCountLabel(item) }}
                      </span>
                    </li>
                  </ul>
                  <p
                    v-if="roleNumbers(block.key).length > 8"
                    class="text-[12px] text-slate-500"
                  >
                    另有 {{ roleNumbers(block.key).length - 8 }} 个号码未展开
                  </p>
                </div>
              </div>
            </div>
          </GlassPanel>
        </MotionReveal>

        <!-- 说明 -->
        <MotionReveal v-if="(result.notes ?? []).length" :index="12">
          <GlassPanel variant="soft" padding="lg" rounded="3xl" class="space-y-1.5">
            <p v-for="note in (result.notes ?? [])" :key="note" class="text-xs leading-relaxed text-slate-400">
              · {{ note }}
            </p>
          </GlassPanel>
        </MotionReveal>
      </template>
    </div>
  </main>
</template>
