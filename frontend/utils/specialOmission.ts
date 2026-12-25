/**
 * 特码遗漏分区 —— 只用于「最新开奖」的视觉标注，不参与选号、不改金额。
 *
 * 遗漏口径：该特码距上次开出相隔的期数（0 = 上期连开）。
 * 分区与配色直接复用 recommend 页「市场风格」的三段口径：
 *   活跃 0–20 → rose / 死区 21–69 → amber / 极寒 ≥70 → sky。
 */

export type OmissionTone = 'rose' | 'amber' | 'sky'

/** StatChip 可接受的色调（与市场风格三段同色） */
export type OmissionChipTone = 'rose' | 'amber' | 'sky'

export interface OmissionZone {
  key: 'active' | 'dead' | 'cold'
  /** 区间文案，如「死区 21–69」 */
  label: string
  min: number
  max: number
  tone: OmissionTone
  chipTone: OmissionChipTone
}

export const OMISSION_ZONES: OmissionZone[] = [
  { key: 'active', label: '活跃 0–20', min: 0, max: 20, tone: 'rose', chipTone: 'rose' },
  { key: 'dead', label: '死区 21–69', min: 21, max: 69, tone: 'amber', chipTone: 'amber' },
  { key: 'cold', label: '极寒 ≥70', min: 70, max: Number.POSITIVE_INFINITY, tone: 'sky', chipTone: 'sky' },
]

/** 遗漏期数 → 分区；越界一律落到最冷档，不抛错 */
export function omissionZone(value: number): OmissionZone {
  return OMISSION_ZONES.find(zone => value >= zone.min && value <= zone.max) ?? OMISSION_ZONES[OMISSION_ZONES.length - 1]!
}

/**
 * 最新特码在开出当期的遗漏期数。
 *
 * @param draws 新 → 旧的样本（normalizeDraws 的顺序）
 * @param number 最新一期特码
 * @returns 0 = 上一期就是它；null = 最新一期不是该号，或本池样本内此前没开过
 */
export function omissionPeriods(draws: Array<{ special_number: number }>, number: number): number | null {
  if (!draws.length || draws[0]?.special_number !== number) return null
  const previous = draws.findIndex((draw, index) => index > 0 && draw.special_number === number)
  if (previous < 0) return null
  return previous - 1
}
