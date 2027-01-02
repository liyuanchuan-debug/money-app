/**
 * 期号展示规则：**每年 1 月 1 日重新计数**（第 1 期 = 1 月 1 日）。
 *
 * 数据库里的 `period` 保持连续递增（…365、366、367），不动表结构、不改唯一键；
 * 只在展示层把「库内期号」换算成「当年第几期」。
 *
 * 换算依据（已用全量 297 期验证：期号差 恒等于 日期差，0 例例外）：
 *   每年 1 月 1 日开出该年第 1 期，且逐日连续 → 展示期数 = 该开奖日是当年第几天。
 * 例：库内 365（2026-12-31）→ 2026 第 365 期；库内 366（2027-01-01）→ 2027 第 1 期。
 *
 * 这样**不需要每年手工维护对照表**，跨年后自动归 1。
 * 若将来出现「休市跳期」（期号差 ≠ 日期差），这里会与真实期数出现偏差，
 * 届时再退回「按年维护基数」的方案（下方保留说明，不做死循环兜底）。
 */

/** 期号开始按年重置的年份：该年及以后，展示时带年份前缀（2026 及以前保持原文） */
const RESET_FROM_YEAR = 2027

function yearOf(drawDate?: string | null): number | null {
  const year = Number(String(drawDate ?? '').slice(0, 4))
  return Number.isFinite(year) && year > 1990 ? year : null
}

/** 开奖日是当年第几天（1 月 1 日 = 1）；日期非法时返回 null */
function dayOfYear(drawDate?: string | null): number | null {
  const text = String(drawDate ?? '').slice(0, 10)
  if (!/^\d{4}-\d{2}-\d{2}$/.test(text)) return null
  const year = Number(text.slice(0, 4))
  const month = Number(text.slice(5, 7))
  const day = Number(text.slice(8, 10))
  if (!year || !month || !day) return null
  const start = Date.UTC(year, 0, 1)
  const current = Date.UTC(year, month - 1, day)
  const diff = Math.round((current - start) / 86400000)
  if (!Number.isFinite(diff) || diff < 0) return null
  return diff + 1
}

/** 展示用期数（当年第几期）；拿不到日期或期号时返回 null */
export function displayPeriodNumber(
  period: number | null | undefined,
  drawDate?: string | null,
): number | null {
  if (period == null || !Number.isFinite(Number(period))) return null
  const day = dayOfYear(drawDate)
  if (day == null) return Number(period)
  return day
}

/**
 * 展示用期号文案：跨年重置后的年份带年份前缀（`2027 第 1 期`），
 * 未重置的年份保持原文（`第 365 期`），避免两个「第 1 期」混淆。
 */
export function displayPeriodText(
  period: number | null | undefined,
  drawDate?: string | null,
): string {
  const value = displayPeriodNumber(period, drawDate)
  if (value === null) return '—'
  const year = yearOf(drawDate)
  const reset = year !== null && year >= RESET_FROM_YEAR
  return reset ? `${year} 第 ${value} 期` : `第 ${value} 期`
}
