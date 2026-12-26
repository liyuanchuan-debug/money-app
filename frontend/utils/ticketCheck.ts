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
 *
 * 只提示，不改选号、不改金额、不影响倍数与执行建议。
 */

export type TicketCheckTone = 'aqua' | 'rose' | 'amber' | 'sky' | 'neutral'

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

  return items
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
