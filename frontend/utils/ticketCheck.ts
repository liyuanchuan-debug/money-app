import { omissionZone } from '~/utils/specialOmission'

/**
 * 票面体检 —— 把「排除清单」变成票面上的只读标签。
 *
 * 口径来自本池 229 期走步回测（每期只用该期之前的开奖）：
 *   - 该号生肖的近 10 期特码出现 ≥3 次 → 下期再开 1.5%（1/68，0.18×）
 *   - 该号近 10 期特码已开 2 次 → 下期 0/177
 *   - 上期特码 ±1 邻号 / 同尾号 → 1.5%（随机 2.04%，0.75×）
 *   - 择时：上期极寒 37.3%、上期 A 区 35.4%、上期死区连开 1 期 15.1%
 *
 * 只提示，不改选号、不改金额、不影响倍数与执行建议。
 */

export type TicketCheckTone = 'aqua' | 'rose' | 'amber' | 'sky' | 'neutral'

export interface TicketCheckItem {
  key: string
  label: string
  value: string
  tone: TicketCheckTone
  detail: string
}

const BAND_LABELS = ['A 区 01–12', 'B 区 13–24', 'C 区 25–36', 'D 区 37–49']

function bandOf(number: number): string {
  if (number <= 12) return BAND_LABELS[0]!
  if (number <= 24) return BAND_LABELS[1]!
  if (number <= 36) return BAND_LABELS[2]!
  return BAND_LABELS[3]!
}

function sameTail(a: number, b: number): boolean {
  return a % 10 === b % 10
}

export function buildTicketCheck(input: {
  numbers: number[]
  draws: Array<{ special_number: number }>
  zodiacOf?: (number: number) => string | null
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

  const hotZodiacNumbers = input.zodiacOf
    ? numbers.filter((number) => {
        const zodiac = input.zodiacOf!(number)
        return zodiac ? (zodiacHeat.get(zodiac) ?? 0) >= 3 : false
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
      value: hotZodiacNumbers.length ? `${hotZodiacNumbers.length} 个待剔` : '0 个',
      tone: hotZodiacNumbers.length ? 'rose' : 'aqua',
      detail: hotZodiacNumbers.length
        ? `票内 ${hotZodiacNumbers.join('、')} 的生肖近 10 期特码已开 ≥3 次；历史下期再开仅 1.5%（1/68，0.18×）。`
        : '票内没有「生肖近 10 期出现 ≥3 次」的号；该形态历史下期再开仅 1.5%（1/68）。',
    },
    {
      key: 'repeat-number',
      label: '连开号',
      value: repeatNumbers.length ? `${repeatNumbers.length} 个待剔` : '0 个',
      tone: repeatNumbers.length ? 'rose' : 'aqua',
      detail: repeatNumbers.length
        ? `票内 ${repeatNumbers.join('、')} 近 10 期特码已开 2 次；该形态历史 0/177。`
        : '票内没有近 10 期已开 2 次的号；该形态历史 0/177。',
    },
    {
      key: 'near-prev',
      label: '邻号同尾',
      value: nearNumbers.length ? `${nearNumbers.length} 个待剔` : '0 个',
      tone: nearNumbers.length ? 'amber' : 'aqua',
      detail: nearNumbers.length
        ? `票内 ${nearNumbers.join('、')} 是上期特码的 ±1 邻号或同尾号；该形态 1.5%（随机 2.04%）。`
        : '票内没有上期特码的 ±1 邻号或同尾号；该形态 1.5%（随机 2.04%）。',
    },
  ]

  // 择时：上期特码的分区（遗漏三档）+ 区间，只给命中率参考
  const omissionSeries = buildOmissionSeries(draws)
  const omission = omissionSeries[0]
  if (omission !== undefined) {
    const zone = omissionZone(omission)
    let streak = 0
    for (const value of omissionSeries) {
      if (omissionZone(value).key !== 'dead') break
      streak += 1
    }
    const deadThin = zone.key === 'dead' && streak <= 1
    const rate = zone.key === 'cold' ? '37.3%' : deadThin ? '15.1%' : '28.6%'
    items.push({
      key: 'timing',
      label: '择时',
      value: `上期${zone.label}${streak > 1 ? ` ×${streak}` : ''} · ${rate}`,
      tone: deadThin ? 'amber' : 'neutral',
      detail: `上期特码 ${prevSpecial} 位于${bandOf(prevSpecial)}、遗漏 ${omission} 期（${zone.label}）。`
        + ' 229 期回测：上期极寒命中 37.3%、上期 A 区 35.4%、上期死区且刚进 1 期仅 15.1%（基础注）。',
    })
  }

  return items
}

/** 每期特码开出时的遗漏期数（新 → 旧）；首次出现按极寒处理（记 9999） */
function buildOmissionSeries(draws: Array<{ special_number: number }>): number[] {
  const chronological = [...draws].reverse()
  const lastSeen = new Map<number, number>()
  const series = chronological.map((draw, index) => {
    const previous = lastSeen.get(draw.special_number)
    lastSeen.set(draw.special_number, index)
    return previous === undefined ? 9999 : index - previous - 1
  })
  return series.reverse()
}
