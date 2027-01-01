/**
 * 期号展示规则：**每年 1 月 1 日重新计数**。
 *
 * 数据库里的 `period` 保持连续递增（366、367…），不动表结构、不改唯一键；
 * 只在展示层把「库内期号」换算成「当年第几期」。
 *
 * 换算方式：展示期数 = 库内期号 − 上一年最后一期的库内期号。
 * 例：2026 年最后一期是 365 → 2027 年第 1 期在库里是 366，展示为「2027 第 1 期」。
 *
 * 新的一年开始时，只需在 `YEAR_LAST_STORED_PERIOD` 里补一行「上一年最后一期的库内期号」。
 * 表里没有的年份按库内期号原样展示（不会算错，只是不重置）。
 */
export const YEAR_LAST_STORED_PERIOD: Record<number, number> = {
  2026: 365,
}

function yearOf(drawDate?: string | null): number | null {
  const year = Number(String(drawDate ?? '').slice(0, 4))
  return Number.isFinite(year) && year > 1990 ? year : null
}

/** 展示用期数（当年第几期）；拿不到期号时返回 null */
export function displayPeriodNumber(
  period: number | null | undefined,
  drawDate?: string | null,
): number | null {
  if (period == null || !Number.isFinite(Number(period))) return null
  const year = yearOf(drawDate)
  const base = year === null ? undefined : YEAR_LAST_STORED_PERIOD[year]
  return base === undefined ? Number(period) : Number(period) - base
}

/**
 * 展示用期号文案：跨年重置的年份带年份前缀（`2027 第 1 期`），
 * 未重置的年份保持原文（`第 365 期`），避免两个「第 1 期」混淆。
 */
export function displayPeriodText(
  period: number | null | undefined,
  drawDate?: string | null,
): string {
  const value = displayPeriodNumber(period, drawDate)
  if (value === null) return '—'
  const year = yearOf(drawDate)
  const reset = year !== null && YEAR_LAST_STORED_PERIOD[year] !== undefined
  return reset ? `${year} 第 ${value} 期` : `第 ${value} 期`
}
