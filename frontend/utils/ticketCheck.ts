import { omissionZone } from '~/utils/specialOmission'

/**
 * 票面体检 —— 把「排除清单」变成票面上的只读标签。
 *
 * 口径来自本池 229 期走步回测（每期只用该期之前的开奖）：
 *   - 该号生肖的近 10 期特码出现 ≥3 次 → 下期再开 1.5%（1/68，0.18×）
 *   - 该号近 10 期特码已开 2 次 → 下期 0/177
 *   - 上期特码 ±1 邻号 / 同尾号 → 1.5%（随机 2.04%，0.75×）
 *   - 择时档位（189 期走步）：极寒连开 ≥2 命中 62.5%（5× 档 66.7%）、极寒单发 30.3%、
 *     死区连开 ≥2 34.3%、死区单发 16.3%、活跃 29.0%
 *   - 追肖（189 期走步）：上期重炮生肖未开时追一期，无条件 10.6% 无优势；
 *     非马 + 上期未开 + 漏 ≥10 的组合 8/40 = 20.0%（2.45×）
 *   - 距离带（290 对转移）：上期 10–24 时下期 |Δ|≤5 占 33.3%（1.49×）；
 *     上期在 1–9 / 41–49 边界时 ±5 仅 12.7% / 17.6%、远跳 ≥21 占 50.8% / 54.9%
 *
 * 只提示，不改选号、不改金额、不影响倍数与执行建议。
 */

export type TicketCheckTone = 'aqua' | 'rose' | 'amber' | 'sky' | 'neutral'

/** 面板关键数字（大字展示，2–3 格） */
export interface TicketCheckMetric {
  label: string
  value: string
  /** 次要说明（期望值 / 倍数），小字 */
  hint?: string
}

/** 面板条件清单：pass = 条件是否满足；must = 硬条件（不过就是否决） */
export interface TicketCheckCondition {
  text: string
  pass: boolean
  must?: boolean
}

export interface TicketCheckItem {
  key: string
  label: string
  /** 命中强度：硬排除（不回补）/ 弱排除（可人工取舍）/ 参考（只影响下注节奏） */
  strength: '硬排除' | '弱排除' | '参考'
  /** 命中该项的票内号码（择时为上一期特码） */
  numbers: number[]
  value: string
  tone: TicketCheckTone
  detail: string
  /** 面板副标题（数据来源一行） */
  subtitle?: string
  /** 面板大结论（第 8/9 条用）：主信息，最大的那行字 */
  verdict?: string
  /** 结论方向：good 绿 / bad 红 / warn 琥珀 / neutral 灰 */
  verdictTone?: 'good' | 'bad' | 'warn' | 'neutral'
  /** 面板关键数字 */
  metrics?: TicketCheckMetric[]
  /** 面板条件清单（✓ / ✗） */
  conditions?: TicketCheckCondition[]
  /** 面板一句话说明（次要，小字） */
  advice?: string
}

function pad(number: number): string {
  return String(number).padStart(2, '0')
}

function sameTail(a: number, b: number): boolean {
  return a % 10 === b % 10
}

export function buildTicketCheck(input: {
  numbers: number[]
  draws: Array<{ special_number: number }>
  zodiacOf?: (number: number) => string | null
  /** 本期建议加注倍数（0 = 空仓、1.5 = 加注、5 = 极加注）；缺省按全部档口径 */
  multiplier?: number
  /** 上期票面重炮号（追肖的目标生肖），缺省则不出追肖标签 */
  prevHeavyNumber?: number | null
  /** 本期票面重炮号（判断「下期重炮仍是同一肖」加分项） */
  currentHeavyNumber?: number | null
}): TicketCheckItem[] {
  const numbers = Array.from(new Set(input.numbers)).filter(n => Number.isFinite(n))
  const draws = input.draws
  if (!numbers.length || !draws.length) return []

  /** 近 10 期特码（新 → 旧） */
  const recent = draws.slice(0, 10).map(draw => draw.special_number)
  const prevSpecial = draws[0]!.special_number

  const numberHeat = new Map<number, number>()
  for (const number of recent) numberHeat.set(number, (numberHeat.get(number) ?? 0) + 1)

  const zodiacHeat = new Map<string, number>()
  if (input.zodiacOf) {
    for (const number of recent) {
      const zodiac = input.zodiacOf(number)
      if (zodiac) zodiacHeat.set(zodiac, (zodiacHeat.get(zodiac) ?? 0) + 1)
    }
  }

  let hotZodiac30 = new Set<string>()
  let hotZodiac10 = new Set<string>()

  const hotZodiacNumbers = input.zodiacOf
    ? numbers.filter((number) => {
        const zodiac = input.zodiacOf!(number)
        return zodiac ? (zodiacHeat.get(zodiac) ?? 0) >= 3 : false
      })
    : []

  /** 近 30 期生肖计次与「最近一次出现更近优先」的次序（与生肖雷达 top3 同口径） */
  const window30 = draws.slice(0, 30).map(draw => draw.special_number)
  const zodiacHeat30 = new Map<string, number>()
  const zodiacLast30 = new Map<string, number>()
  if (input.zodiacOf) {
    window30.forEach((number, index) => {
      const zodiac = input.zodiacOf!(number)
      if (!zodiac) return
      zodiacHeat30.set(zodiac, (zodiacHeat30.get(zodiac) ?? 0) + 1)
      if (!zodiacLast30.has(zodiac)) zodiacLast30.set(zodiac, index)
    })
    const zodiacLast10 = new Map<string, number>()
    recent.forEach((number, index) => {
      const zodiac = input.zodiacOf!(number)
      if (zodiac && !zodiacLast10.has(zodiac)) zodiacLast10.set(zodiac, index)
    })
    hotZodiac30 = topZodiacs(zodiacHeat30, zodiacLast30)
    hotZodiac10 = topZodiacs(zodiacHeat, zodiacLast10)
  }

  // 4/2 虚化：近 30 期 4 次且近 10 期 2 次（0.33×，146 样本）
  const overheatNumbers = input.zodiacOf
    ? numbers.filter((number) => {
        const zodiac = input.zodiacOf!(number)
        if (!zodiac) return false
        return (zodiacHeat30.get(zodiac) ?? 0) === 4 && (zodiacHeat.get(zodiac) ?? 0) === 2
      })
    : []
  // 共振·追高：同时进入近 30 期与近 10 期的生肖前 3（0.74×，261 样本）
  const resonanceNumbers = input.zodiacOf
    ? numbers.filter((number) => {
        const zodiac = input.zodiacOf!(number)
        return zodiac ? hotZodiac30.has(zodiac) && hotZodiac10.has(zodiac) : false
      })
    : []
  const repeatNumbers = numbers.filter(number => (numberHeat.get(number) ?? 0) >= 2)
  const nearNumbers = numbers.filter(
    number =>
      number === prevSpecial - 1
      || number === prevSpecial + 1
      || (number !== prevSpecial && sameTail(number, prevSpecial)),
  )

  const items: TicketCheckItem[] = [
    {
      key: 'hot-zodiac',
      label: '肖热排除',
      strength: '硬排除',
      numbers: hotZodiacNumbers,
      value: hotZodiacNumbers.length ? hotZodiacNumbers.map(pad).join(' ') : '无',
      tone: hotZodiacNumbers.length ? 'rose' : 'aqua',
      detail: hotZodiacNumbers.length
        ? `票内 ${hotZodiacNumbers.join('、')} 的生肖近 10 期特码已开 ≥3 次；历史下期再开仅 1.5%（1/68，0.18×）。`
        : '票内没有「生肖近 10 期出现 ≥3 次」的号；该形态历史下期再开仅 1.5%（1/68）。',
    },
    {
      key: 'repeat-number',
      label: '连开号',
      strength: '硬排除',
      numbers: repeatNumbers,
      value: repeatNumbers.length ? repeatNumbers.map(pad).join(' ') : '无',
      tone: repeatNumbers.length ? 'rose' : 'aqua',
      detail: repeatNumbers.length
        ? `票内 ${repeatNumbers.join('、')} 近 10 期特码已开 2 次；该形态历史 0/177。`
        : '票内没有近 10 期已开 2 次的号；该形态历史 0/177。',
    },
    {
      key: 'near-prev',
      label: '邻号同尾',
      strength: '弱排除',
      numbers: nearNumbers,
      value: nearNumbers.length ? nearNumbers.map(pad).join(' ') : '无',
      tone: nearNumbers.length ? 'amber' : 'aqua',
      detail: nearNumbers.length
        ? `票内 ${nearNumbers.join('、')} 是上期特码的 ±1 邻号或同尾号；该形态 1.5%（随机 2.04%）。`
        : '票内没有上期特码的 ±1 邻号或同尾号；该形态 1.5%（随机 2.04%）。',
    },
    {
      key: 'overheat-zodiac',
      label: '4/2虚化',
      strength: '硬排除',
      numbers: overheatNumbers,
      value: overheatNumbers.length ? overheatNumbers.map(pad).join(' ') : '无',
      tone: overheatNumbers.length ? 'rose' : 'aqua',
      detail: overheatNumbers.length
        ? `票内 ${overheatNumbers.join('、')} 的生肖近 30 期 4 次且近 10 期 2 次（雷达虚化）；该形态下期再开 2.7%（4/146，0.33×）。`
        : '票内没有「近 30 期 4 次且近 10 期 2 次」的生肖；该形态下期再开 2.7%（4/146，0.33×）。',
    },
    {
      key: 'resonance-zodiac',
      label: '共振追高',
      strength: '弱排除',
      numbers: resonanceNumbers,
      value: resonanceNumbers.length ? resonanceNumbers.map(pad).join(' ') : '无',
      tone: resonanceNumbers.length ? 'amber' : 'aqua',
      detail: resonanceNumbers.length
        ? `票内 ${resonanceNumbers.join('、')} 的生肖同时位列近 30 期与近 10 期前 3（雷达共振）；该形态下期再开 6.1%（16/261，0.74×）。`
        : '票内没有同时进入近 30 期与近 10 期前 3 的生肖；该形态下期再开 6.1%（16/261，0.74×）。',
    },
  ]

  // 择时档位：上期特码的分区 + 已连开几期，命中率按「本期倍数档」取
  const omissionSeries = buildOmissionSeries(draws)
  const omission = omissionSeries[0]
  const zones = specialZoneSeries(draws)
  const zoneKey = zones[0]
  if (omission !== undefined && zoneKey) {
    let streak = 1
    while (streak < zones.length && zones[streak] === zoneKey) streak += 1
    const tier = stateTier(zoneKey, streak >= 2, input.multiplier)
    items.push({
      key: 'timing',
      label: '择时档位',
      strength: '参考',
      numbers: [prevSpecial],
      value: `${tier.label}${streak >= 2 ? ` ×${streak}` : ''} · ${tier.tierName}档 ${tier.rate}`,
      tone: tier.tone,
      detail: `上期特码 ${prevSpecial} 开出时遗漏 ${omission} 期（${omissionZone(omission).label}），该档已连开 ${streak} 期。`
        + ` 189 期走步回测：${tier.label}在${tier.tierName}档命中 ${tier.rate}（全部档 ${tier.allRate}）。`
        + `${tier.note}只给下注节奏参考，不改注码、不改选号。`,
    })
  }

  const chase = chaseZodiacCheck({
    draws,
    zodiacOf: input.zodiacOf,
    prevHeavyNumber: input.prevHeavyNumber,
    currentHeavyNumber: input.currentHeavyNumber,
  })
  if (chase) items.push(chase)

  items.push(distanceBandCheck(numbers, prevSpecial))
  items.push(omissionBandCheck(numbers, draws))

  return items
}

/**
 * 距离带覆盖（第 9 条）：上期特码「所在位置」决定下期 |Δ| 的分布，用它检查票面的距离覆盖偏向。
 *
 * 290 对转移样本（走步，每期只用该期之前的开奖），字段为该段内下期 |Δ| 的占比：
 *   上期 1–9   n=63  |Δ|≤5 12.7%（理论 20.4% → 0.62×）  |Δ|≥21 50.8%
 *   上期 10–24 n=96  |Δ|≤5 33.3%（理论 22.4% → 1.48×）  |Δ|≥21 25.0%
 *   上期 25–40 n=80  |Δ|≤5 18.8%（理论 22.4% → 0.84×）  |Δ|≥21 33.8%
 *   上期 41–49 n=51  |Δ|≤5 17.6%（理论 20.4% → 0.86×）  |Δ|≥21 54.9%
 *   全样本     n=290 |Δ|≤5 22.1%（理论 20.4%）          |Δ|≥21 38.3%（理论 33.3%）
 *
 * 两条可用结论：
 *   1) 上期落在 10–24：下期有 1/3 落在 ±5 内，是基准的 1.48×（每号 ≈3.03% vs 2.04%），
 *      票面近带号越少越吃亏，近带空窗是硬伤。
 *   2) 上期落在边界（1–9 / 41–49）：±5 内只有 12.7% / 17.6%（0.62× / 0.86×），
 *      而 |Δ|≥21 远跳占 50.8% / 54.9% —— 堆近带等于把钱放低概率带，同时要检查远跳覆盖。
 *
 * 只提示覆盖偏向，不改选号、不改金额、不加注。
 */
function distanceBandCheck(numbers: number[], prevSpecial: number): TicketCheckItem {
  const segment = DIST_SEGMENTS.find(item => prevSpecial <= item.max) ?? DIST_SEGMENTS[3]
  const slots = bandSlots(prevSpecial)
  const theoreticalNear = (slots.near / 49) * 100
  const lift = segment.near / theoreticalNear
  const expectedNear = (numbers.length * slots.near) / 49
  const expectedFar = (numbers.length * slots.far) / 49

  const nearNumbers = numbers.filter(number => {
    const distance = Math.abs(number - prevSpecial)
    return distance >= 1 && distance <= 5
  })
  const farNumbers = numbers.filter(number => Math.abs(number - prevSpecial) >= 21)
  const nearCount = nearNumbers.length
  const farCount = farNumbers.length

  const isHotBand = lift >= 1.2
  let verdict: string
  let tone: TicketCheckTone
  let advice: string
  if (isHotBand) {
    if (nearCount <= 1) {
      verdict = '近带空窗'
      tone = 'amber'
      advice = `该段 1/3 的号都落在上期 ±5 内，票面近带只有 ${nearCount} 个（随机期望 ≈${expectedNear.toFixed(1)} 个），等于主动放弃这一段。`
    } else if (nearCount >= 4) {
      verdict = '近带到位'
      tone = 'aqua'
      advice = `近带 ${nearCount} 个已覆盖，该段 ±5 是 ${lift.toFixed(2)}× 的高概率带，别为了"分散"把号挪去远带。`
    } else {
      verdict = '近带常规'
      tone = 'neutral'
      advice = `近带 ${nearCount} 个，接近随机期望 ≈${expectedNear.toFixed(1)} 个；该段 ±5 是 ${lift.toFixed(2)}× 高概率带，还能再往近带偏一点。`
    }
  } else if (nearCount >= 4) {
    verdict = '近带过密'
    tone = 'amber'
    advice = `该段 ±5 只有 ${segment.near}%（${lift.toFixed(2)}×，低于基准），票面却放了 ${nearCount} 个近带号，等于把钱压在低概率带上。`
  } else if (segment.far >= 45 && farCount <= 2) {
    verdict = '远跳缺口'
    tone = 'amber'
    advice = `该段 |Δ|≥21 占了 ${segment.far}%，票面远跳只有 ${farCount} 个（随机期望 ≈${expectedFar.toFixed(1)} 个），远跳是这一段的主线。`
  } else if (nearCount <= 2) {
    verdict = '避开低概率带'
    tone = 'aqua'
    advice = `该段 ±5 只有 ${segment.near}%（${lift.toFixed(2)}×），票面近带 ${nearCount} 个、远跳 ${farCount} 个，距离结构没压反。`
  } else {
    verdict = '常规'
    tone = 'neutral'
    advice = `该段 ±5 为 ${segment.near}%（${lift.toFixed(2)}×）、|Δ|≥21 为 ${segment.far}%，票面近带 ${nearCount} 个、远跳 ${farCount} 个，无明显偏向。`
  }

  return {
    key: 'distance-band',
    label: '距离带',
    strength: '参考',
    numbers: nearNumbers,
    value: `近带${nearCount} 远跳${farCount} · ${verdict}`,
    tone,
    subtitle: `上期 ${pad(prevSpecial)} · ${segment.label} · n=${segment.n}`,
    verdict,
    verdictTone: tone === 'aqua' ? 'good' : tone === 'amber' ? 'warn' : 'neutral',
    metrics: [
      { label: '近带 ±5', value: `${nearCount} 个`, hint: `期望 ${expectedNear.toFixed(1)}` },
      { label: '远跳 ≥21', value: `${farCount} 个`, hint: `期望 ${expectedFar.toFixed(1)}` },
      { label: '该段近带概率', value: `${segment.near}%`, hint: `${lift.toFixed(2)}× 基准` },
    ],
    advice,
    detail: `上期特码 ${pad(prevSpecial)} 落在 ${segment.label}（该段 n=${segment.n}）。`
      + `\n该段下期 |Δ|≤5 占 ${segment.near}%（理论 ${theoreticalNear.toFixed(1)}%，${lift.toFixed(2)}×；每号 ≈${((segment.near / slots.near)).toFixed(2)}% vs 基准 2.04%），|Δ|≥21 占 ${segment.far}%。`
      + `\n票内：近带（±5）${nearCount} 个${nearNumbers.length ? `（${nearNumbers.map(pad).join('、')}）` : ''}、远跳（≥21）${farCount} 个；随机 ${numbers.length} 码期望 近带 ≈${expectedNear.toFixed(1)}、远跳 ≈${expectedFar.toFixed(1)}。`
      + `\n结论：${advice}`
      + '\n两条规则：① 上期 10–24 → ±5 为 1.48×，近带覆盖越多越好，近带 ≤1 个是硬伤；'
      + '② 上期 1–9 / 41–49 → ±5 只有 0.62× / 0.86×、远跳 ≥21 占 50.8% / 54.9%，别堆近带，先看远跳覆盖。'
      + '\n只提示覆盖偏向，不改选号、不改金额、不加注。',
  }
}

/**
 * 遗漏低效段（第 10 条）：票面里有没有踩中「命中率明显低于随机」的遗漏段。
 *
 * 231 期走步回测（每期只用该期之前开奖，赔率 47、每号 5 元，投入按实际号数折算）：
 *   - 极寒浅层 漏 70–89：约 5.1 号/期，命中 7.66%（17/222），随机期望 10.4% → 0.75×，
 *     ROI −29.7%，最长连黑 42 期，最大回撤 −2080 —— 比整段极寒（+12.8%）差一大截；
 *     而漏 ≥90 的深极寒是 1.57×（ROI +50.5%），说明「刚进极寒」这一段是陷阱。
 *   - 死区深段 漏 51–60：约 3.5 号/期，命中 4.41%（10/227），随机期望 7.1% → 0.62×，
 *     ROI −40.4%，最长连黑 48 期 —— 死区里只有 21–40 段值得买（+9.7%）。
 *
 * 只提示，不改选号、不改金额；弱排除（可人工取舍）。
 */
function omissionBandCheck(
  numbers: number[],
  draws: Array<{ special_number: number }>,
): TicketCheckItem {
  /** 每号当前遗漏 = 它在 draws（新 → 旧）里第一次出现的下标；样本内没开过则无值 */
  const omission = new Map<number, number>()
  draws.forEach((draw, index) => {
    const value = Number(draw.special_number)
    if (Number.isFinite(value) && !omission.has(value)) omission.set(value, index)
  })

  const shallowCold = numbers.filter((number) => {
    const gap = omission.get(number)
    return gap != null && gap >= 70 && gap <= 89
  })
  const deadDeep = numbers.filter((number) => {
    const gap = omission.get(number)
    return gap != null && gap >= 51 && gap <= 60
  })
  const flagged = [...shallowCold, ...deadDeep]
  const total = flagged.length

  const label = (list: number[]) => list.map(pad).join('、')
  let verdict: string
  let tone: TicketCheckTone
  let advice: string
  if (total === 0) {
    verdict = '未踩低效段'
    tone = 'aqua'
    advice = '票内没有「极寒浅层 70–89」也没有「死区深段 51–60」的号，这两个段是回测里最差的两块，避开是对的。'
  } else if (total === 1) {
    verdict = '踩 1 个'
    tone = 'amber'
    advice = `票内只有 1 个号落在这两个低效段（${label(flagged)}），可以接受；若是为了覆盖结构，别为它加注。`
  } else {
    verdict = `踩 ${total} 个`
    tone = 'amber'
    advice = `票内有 ${total} 个号落在低效段（极寒浅层 ${shallowCold.length} 个${shallowCold.length ? `：${label(shallowCold)}` : ''}；`
      + `死区深段 ${deadDeep.length} 个${deadDeep.length ? `：${label(deadDeep)}` : ''}），建议压到 ≤1 个。`
  }

  return {
    key: 'omission-band',
    label: '遗漏低效段',
    strength: '弱排除',
    numbers: flagged,
    value: `浅层寒${shallowCold.length} 深死区${deadDeep.length} · ${verdict}`,
    tone,
    subtitle: '231 期走步 · 每号当前遗漏',
    verdict,
    verdictTone: total === 0 ? 'good' : 'warn',
    metrics: [
      { label: '极寒浅层 70–89', value: `${shallowCold.length} 个`, hint: '7.7%，0.75×' },
      { label: '死区深段 51–60', value: `${deadDeep.length} 个`, hint: '4.4%，0.62×' },
      { label: '合计', value: `${total}/${numbers.length}`, hint: '建议 ≤1' },
    ],
    advice,
    detail: `口径：本池 231 期走步回测（每期只用该期之前开奖），赔率 47、每号 5 元。`
      + `\n极寒浅层（漏 70–89）：约 5.1 号/期，命中 7.66%（17/222），随机期望 10.4% → 0.75×，ROI −29.7%，最长连黑 42 期。`
      + `深极寒（漏 ≥90）反而是 1.57×（ROI +50.5%），所以「刚进极寒」这一段是断崖式低效。`
      + `\n死区深段（漏 51–60）：约 3.5 号/期，命中 4.41%（10/227），随机期望 7.1% → 0.62×，ROI −40.4%，最长连黑 48 期；`
      + `死区里只有漏 21–40 段是正期望（+9.7%）。`
      + `\n票内：极寒浅层 ${shallowCold.length} 个${shallowCold.length ? `（${label(shallowCold)}）` : ''}；`
      + `死区深段 ${deadDeep.length} 个${deadDeep.length ? `（${label(deadDeep)}）` : ''}。`
      + '\n弱排除：只提示取舍，不改选号、不改金额、不加注。',
  }
}

/** 上期特码位置 → 下期 |Δ| 分布的四个段（290 对转移样本，走步回测） */
const DIST_SEGMENTS = [
  { max: 9, label: '下边界 1–9', near: 12.7, far: 50.8, n: 63 },
  { max: 24, label: '中低 10–24', near: 33.3, far: 25.0, n: 96 },
  { max: 40, label: '中高 25–40', near: 18.8, far: 33.8, n: 80 },
  { max: 49, label: '上边界 41–49', near: 17.6, far: 54.9, n: 51 },
] as const

/** 上期特码 prev 的 ±5 / ≥21 两个带在 1–49 内各有多少个可用号 */
function bandSlots(prev: number): { near: number; far: number } {
  let near = 0
  let far = 0
  for (let number = 1; number <= 49; number += 1) {
    const distance = Math.abs(number - prev)
    if (distance <= 5) near += 1
    if (distance >= 21) far += 1
  }
  return { near, far }
}

/**
 * 追肖：上期票面重炮生肖这期没开，要不要「追多一期」同一生肖（只看特码）。
 *
 * 189 期走步回测结论：
 *   - 无条件追一期 20/189 = 10.6%（1.23×），没有优势；
 *   - 三条硬否决（命中任一就不追）：该肖是马（0.91×）、上期已开该肖（连追 2/27 = 7.4%）、
 *     该肖仅漏 0–4 期（1/33 = 3.0%）、近 10 期该肖已开 ≥2 次（0/43 = 0%）；
 *   - 三条加分项：下期重炮仍是该肖（17.5%，1.99×）、该肖漏 ≥10（18.6%，2.13×）、
 *     近 10 期该肖 ≤1 次（18.6%，2.18×）；
 *   - 最佳组合「非马 + 上期未开 + 漏 ≥10」：8/40 = 20.0%（2.45×，2.7σ，基准 8.2%）。
 */
function chaseZodiacCheck(input: {
  draws: Array<{ special_number: number }>
  zodiacOf?: (number: number) => string | null
  prevHeavyNumber?: number | null
  currentHeavyNumber?: number | null
}): TicketCheckItem | null {
  const { draws, zodiacOf, prevHeavyNumber, currentHeavyNumber } = input
  if (!zodiacOf || prevHeavyNumber == null || !draws.length) return null
  const target = zodiacOf(prevHeavyNumber)
  if (!target) return null

  const series = draws.map(item => zodiacOf(item.special_number))
  // 上期（draws[0]）是否开出该肖：开了就是「连追」，历史上不划算
  const prevOpened = series[0] === target
  // 该肖上次出现在几期前（draws 新 → 旧，下标差即期数差）
  let gap = 999
  for (let index = 1; index < series.length; index += 1) {
    if (series[index] === target) {
      gap = index
      break
    }
  }
  const count10 = series.slice(1, 11).filter(zodiac => zodiac === target).length
  const isHorse = target === '马'
  const currentZodiac = currentHeavyNumber == null ? null : zodiacOf(currentHeavyNumber)
  const sameHeavy = currentZodiac === target

  const vetoes: string[] = []
  if (isHorse) vetoes.push('该肖是马（重炮马 0.91×）')
  if (prevOpened) vetoes.push('上期已开该肖（连追 2/27 = 7.4%）')
  if (gap <= 4) vetoes.push(`该肖仅漏 ${gap === 999 ? '—' : gap} 期（漏 0–4 = 1/33，3.0%）`)
  if (count10 >= 2) vetoes.push(`近 10 期该肖已开 ${count10} 次（0/43，0%）`)

  const plus = [
    `下期重炮仍是该肖 ${sameHeavy ? '✓' : `✗（本期重炮 ${pad(Number(currentHeavyNumber))}→${currentZodiac ?? '—'}）`}`,
    `该肖漏 ≥10 ${gap >= 10 ? `✓（${gap} 期）` : `✗（${gap} 期）`}`,
    `近 10 期该肖 ≤1 次 ${count10 <= 1 ? `✓（${count10} 次）` : `✗（${count10} 次）`}`,
  ]
  const musts = [
    `非马 ${isHorse ? '✗' : '✓'}`,
    `上期未开 ${prevOpened ? '✗' : '✓'}`,
    `不连追 ${prevOpened ? '✗' : '✓'}`,
  ]
  const plusCount = plus.filter(text => text.includes('✓')).length
  const shouldChase = vetoes.length === 0 && plusCount >= 2
  const gapText = gap === 999 ? '—' : String(gap)

  return {
    key: 'chase',
    label: '追肖',
    strength: '参考',
    numbers: [],
    value: `${shouldChase ? '可追' : '不追'} · ${target} 漏${gapText} · 近10期${count10}次`,
    tone: shouldChase ? 'aqua' : 'rose',
    subtitle: `上期重炮 ${pad(Number(prevHeavyNumber))} · ${target} · 漏 ${gapText} 期`,
    verdict: shouldChase ? '可追' : '不追',
    verdictTone: shouldChase ? 'good' : 'bad',
    metrics: [
      { label: '目标肖', value: target, hint: '追肖对象' },
      { label: '该肖遗漏', value: gap === 999 ? '—' : `${gap} 期`, hint: gap >= 10 ? '≥10 达标' : '漏 0–4 否决' },
      { label: '近 10 期', value: `${count10} 次`, hint: count10 <= 1 ? '≤1 达标' : '≥2 否决' },
    ],
    conditions: [
      { text: '非马', pass: !isHorse, must: true },
      { text: '上期未开该肖', pass: !prevOpened, must: true },
      { text: `漏 ≥10（${gapText}）`, pass: gap >= 10 },
      { text: `近10期 ≤1 次（${count10}）`, pass: count10 <= 1 },
      { text: '下期重炮同肖', pass: sameHeavy },
    ],
    advice: shouldChase
      ? `否决项全未触发、加分项 ${plusCount}/3：189 期走步回测该组合 8/40 = 20.0%（基准 8.2%）。只追一期，不连追。`
      : `不满足追肖条件（${vetoes.length ? `触发 ${vetoes.length} 条否决项` : `加分项 ${plusCount}/3 < 2`}）：无条件追一期仅 10.6%，没有优势。`,
    detail: `目标：上期重炮 ${pad(Number(prevHeavyNumber))}（${target}）→ 追肖「${target}」`
      + `\n结论：${shouldChase ? '可追（三条否决项全未触发，加分项 ' + plusCount + '/3）' : '不追'}`
      + `\n否决项（命中任一即不追）：${vetoes.length ? vetoes.join('；') : '无'}`
      + `\n强制项：${musts.join(' / ')}`
      + `\n加分项：${plus.join(' / ')}`
      + '\n历史：无条件追一期 10.6%（1.23×）无优势；最佳组合「非马+上期未开+漏≥10」8/40 = 20.0%'
      + '（2.45×，2.7σ，基准 8.2%）。单肖 4 码要 ≥5.0 倍赔率才保本，只追满足条件的期，不连追、不追马、不追刚开过的肖。',
  }
}

/** 189 期走步回测：按「上期分区 × 连开 × 本期倍数档」统计的票面命中率 */
const STATE_RATES = {
  cold: {
    streak: {
      label: '极寒连开',
      rates: { '5×': '69.2%', '1.5×': '62.5%', '基础': '62.5%' },
      all: '62.5%',
      note: '极寒档 1.5×/基础 只有 3 期样本，数值作参考。',
    },
    single: {
      label: '极寒单发',
      rates: { '5×': '30.0%', '1.5×': '30.3%', '基础': '30.3%' },
      all: '30.3%',
      note: '极寒档 1.5×/基础 只有 3 期样本，数值作参考。',
    },
  },
  dead: {
    streak: {
      label: '死区连开',
      rates: { '5×': '34.3%', '1.5×': '34.4%', '基础': '34.4%' },
      all: '34.3%',
      note: '死区档历史上没有 5× 样本，5× 数值等同全部档。',
    },
    single: {
      label: '死区单发',
      rates: { '5×': '16.3%', '1.5×': '18.4%', '基础': '18.4%' },
      all: '16.3%',
      note: '死区档历史上没有 5× 样本，5× 数值等同全部档。',
    },
  },
  active: {
    streak: {
      label: '活跃连开',
      rates: { '5×': '29.0%', '1.5×': '29.4%', '基础': '29.4%' },
      all: '29.0%',
      note: '活跃档历史上没有 5× 样本，5× 数值等同全部档。',
    },
    single: {
      label: '活跃',
      rates: { '5×': '29.0%', '1.5×': '29.4%', '基础': '29.4%' },
      all: '29.0%',
      note: '活跃档历史上没有 5× 样本，5× 数值等同全部档。',
    },
  },
} as const

type TierName = '5×' | '1.5×' | '基础'

/** 建议加注倍数 → 档位名（与线上 1.4 / 4.5 两道阈值同口径） */
function tierNameOf(multiplier?: number): TierName {
  if (multiplier === undefined || !Number.isFinite(multiplier) || multiplier < 1.4) return '基础'
  return multiplier >= 4.5 ? '5×' : '1.5×'
}

function stateTier(
  zone: 'active' | 'dead' | 'cold',
  isStreak: boolean,
  multiplier?: number,
): { label: string; tierName: TierName; rate: string; allRate: string; note: string; tone: TicketCheckTone } {
  const info = STATE_RATES[zone][isStreak ? 'streak' : 'single']
  const tierName = tierNameOf(multiplier)
  const tone: TicketCheckTone = zone === 'cold' && isStreak
    ? 'aqua'
    : zone === 'dead' && !isStreak ? 'amber' : 'neutral'
  return {
    label: info.label,
    tierName,
    rate: info.rates[tierName],
    allRate: info.all,
    note: info.note,
    tone,
  }
}

/**
 * 每期特码「开出时」的遗漏分区（新 → 旧）。
 *
 * draws 为新 → 旧，同号上一次出现在更旧的期（更大下标），所以从旧往新扫，
 * 才能拿到「开出时的遗漏」而不是「到现在为止的遗漏」。
 */
function specialZoneSeries(
  draws: Array<{ special_number: number }>,
): Array<'active' | 'dead' | 'cold'> {
  const lastSeen = new Map<number, number>()
  const zones = new Array<'active' | 'dead' | 'cold'>(draws.length)
  for (let index = draws.length - 1; index >= 0; index -= 1) {
    const number = draws[index]!.special_number
    const previous = lastSeen.get(number)
    const omission = previous === undefined ? 999 : previous - index - 1
    zones[index] = omissionZone(omission).key
    lastSeen.set(number, index)
  }
  return zones
}

/** 生肖前 3：次数降序 → 最近出现更近 → 字符序（与生肖雷达同口径） */function topZodiacs(counts: Map<string, number>, last: Map<string, number>): Set<string> {
  return new Set(
    [...counts.keys()]
      .sort((a, b) => {
        const diff = (counts.get(b) ?? 0) - (counts.get(a) ?? 0)
        if (diff) return diff
        const la = last.get(a) ?? 999
        const lb = last.get(b) ?? 999
        if (la !== lb) return la - lb
        return a < b ? -1 : a > b ? 1 : 0
      })
      .slice(0, 3),
  )
}

/** 每期特码开出时的遗漏期数（新 → 旧）；首次出现按极寒处理（记 9999） */function buildOmissionSeries(draws: Array<{ special_number: number }>): number[] {
  const chronological = [...draws].reverse()
  const lastSeen = new Map<number, number>()
  const series = chronological.map((draw, index) => {
    const previous = lastSeen.get(draw.special_number)
    lastSeen.set(draw.special_number, index)
    return previous === undefined ? 9999 : index - previous - 1
  })
  return series.reverse()
}
