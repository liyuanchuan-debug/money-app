<script setup lang="ts">
import type { DrawItem } from '~/composables/useApi'
import { normalizeDraws } from '~/composables/useDraws'

/**
 * 票面分区体检（只读工具）。
 *
 * 用途：把你手上的票面文本粘贴进来，按「当前遗漏天数」把每个号码归到
 * 活跃 0–20 / 死区 21–69 / 极寒 ≥70，并统计各区号码数与金额。
 *
 * 支持格式（分隔符可用 - , 、 / 空格；每段末尾写「各N元」或「N元」）：
 *   01-02-04-13-32-25-07各3元；
 *   12-22-03-15-43-37各5元
 *   49各20元；
 *
 * 口径说明：遗漏按「最新一期开奖日 − 该号最近一次开出日」算天数，
 * 与推荐页的分区、颜色完全一致；不参与选号，也不给命中率承诺。
 */
definePageMeta({})

const api = useApi()

const SAMPLE_LIMIT = 500
const { data: rawDraws } = await useAsyncData<DrawItem[]>('ticket-check-draws', () =>
  api.listDraws(SAMPLE_LIMIT, 0),
)

const rows = computed(() => normalizeDraws(rawDraws.value))
const latestDate = computed(() => rows.value[0]?.draw_date ?? '')

/** 每个号当前遗漏天数（以最新一期开奖日为基准；没开过 = null） */
const omissionDays = computed(() => {
  const map = new Map<number, number | null>()
  for (let n = 1; n <= 49; n += 1) map.set(n, null)
  const latest = rows.value[0]
  if (!latest?.draw_date) return map
  const latestMs = Date.parse(`${latest.draw_date}T00:00:00Z`)
  if (!Number.isFinite(latestMs)) return map
  const lastSeen = new Map<number, number>()
  for (const row of rows.value) {
    const number = Number(row.special_number)
    if (!Number.isFinite(number) || lastSeen.has(number)) continue
    const ms = Date.parse(`${row.draw_date ?? ''}T00:00:00Z`)
    if (!Number.isFinite(ms)) continue
    lastSeen.set(number, ms)
  }
  for (const [number, ms] of lastSeen) {
    map.set(number, Math.max(0, Math.round((latestMs - ms) / 86_400_000)))
  }
  return map
})

type BandKey = 'active' | 'dead' | 'cold' | 'unknown'

const BAND_LABEL: Record<BandKey, string> = {
  active: '活跃 0–20',
  dead: '死区 21–69',
  cold: '极寒 ≥70',
  unknown: '未开出',
}

function bandOf(days: number | null): BandKey {
  if (days == null) return 'unknown'
  if (days <= 20) return 'active'
  if (days <= 69) return 'dead'
  return 'cold'
}

const inputText = ref(`01-02-04-13-32-25-07各3元；
12-22-03-15-43-37各5元
49各20元；`)

interface ParsedEntry {
  number: number
  amount: number
}

/** 解析票面文本：每段「号码列表 + 各N元」，返回号码与单注金额 */
function parseTicket(text: string): { entries: ParsedEntry[]; issues: string[] } {
  const entries: ParsedEntry[] = []
  const issues: string[] = []
  const segments = text.split(/[；;\n]+/).map(segment => segment.trim()).filter(Boolean)
  for (const segment of segments) {
    const amountMatch = segment.match(/各?\s*(\d+(?:\.\d+)?)\s*元?$/)
    if (!amountMatch || amountMatch.index == null) {
      issues.push(`没找到金额：${segment}`)
      continue
    }
    const amount = Number(amountMatch[1])
    if (!Number.isFinite(amount) || amount <= 0) {
      issues.push(`金额不合法：${segment}`)
      continue
    }
    const head = segment.slice(0, amountMatch.index).replace(/[各每个]+$/g, '').trim()
    const tokens = head.split(/[-－—,，、/\\\s]+/).map(token => token.trim()).filter(Boolean)
    if (!tokens.length) {
      issues.push(`没找到号码：${segment}`)
      continue
    }
    for (const token of tokens) {
      const number = Number(token)
      if (!Number.isInteger(number) || number < 1 || number > 49) {
        issues.push(`号码越界：${token}`)
        continue
      }
      entries.push({ number, amount })
    }
  }
  return { entries, issues }
}

const parsed = computed(() => parseTicket(inputText.value))

/** 同号在票面出现多次时合并金额，并标记重复 */
const mergedRows = computed(() => {
  const map = new Map<number, { number: number, amount: number, count: number }>()
  for (const entry of parsed.value.entries) {
    const row = map.get(entry.number) ?? { number: entry.number, amount: 0, count: 0 }
    row.amount += entry.amount
    row.count += 1
    map.set(entry.number, row)
  }
  return [...map.values()]
    .map(row => {
      const days = omissionDays.value.get(row.number) ?? null
      const band = bandOf(days)
      return { ...row, days, band, bandLabel: BAND_LABEL[band] }
    })
    .sort((a, b) => a.number - b.number)
})

const totalAmount = computed(() =>
  mergedRows.value.reduce((sum, row) => sum + row.amount, 0))

const zoneStats = computed(() => {
  const order: BandKey[] = ['active', 'dead', 'cold', 'unknown']
  return order.map(key => {
    const list = mergedRows.value.filter(row => row.band === key)
    const amount = list.reduce((sum, row) => sum + row.amount, 0)
    return {
      key,
      label: BAND_LABEL[key],
      count: list.length,
      amount,
      share: totalAmount.value ? amount / totalAmount.value : 0,
      numbers: list.map(row => row.number),
    }
  }).filter(item => item.count > 0)
})

const duplicated = computed(() => mergedRows.value.filter(row => row.count > 1))

function pad(number: number): string {
  return String(number).padStart(2, '0')
}

function bandChipTone(band: BandKey): 'rose' | 'amber' | 'sky' | 'neutral' {
  if (band === 'active') return 'rose'
  if (band === 'dead') return 'amber'
  if (band === 'cold') return 'sky'
  return 'neutral'
}
</script>

<template>
  <main class="relative px-5 py-10 text-slate-100 sm:py-14">
    <div class="mx-auto flex max-w-3xl flex-col gap-6">
      <MotionReveal :index="0" class="space-y-2">
        <div class="flex flex-wrap items-start justify-between gap-3">
          <div class="space-y-2">
            <h1 class="text-gradient text-3xl font-semibold tracking-tight sm:text-4xl">票面分区体检</h1>
            <p class="max-w-xl text-sm text-slate-400">
              粘贴票面文本，按当前遗漏天数把每个号归到 活跃 / 死区 / 极寒，并统计各区号码数与金额。
              只读工具，不参与选号。
            </p>
          </div>
          <AppNav />
        </div>
        <div class="flex flex-wrap items-center gap-1.5">
          <StatChip tone="neutral" size="xs">样本 {{ rows.length }} 期</StatChip>
          <StatChip v-if="latestDate" tone="aqua" size="xs">最新开奖 {{ latestDate }}</StatChip>
        </div>
      </MotionReveal>

      <MotionReveal :index="1">
        <GlassPanel variant="strong" padding="md" rounded="3xl">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <p class="text-[12px] font-black tracking-[0.18em] text-slate-500">票面输入</p>
            <button
              type="button"
              class="rounded-lg border border-white/12 bg-white/5 px-2 py-1 text-[11px] font-bold text-slate-300 hover:bg-white/10"
              @click="inputText = '01-02-04-13-32-25-07各3元；\n12-22-03-15-43-37各5元\n49各20元；'"
            >恢复示例</button>
          </div>
          <textarea
            v-model="inputText"
            rows="6"
            spellcheck="false"
            class="num mt-2 w-full resize-y rounded-xl border border-white/12 bg-black/30 px-3 py-2 text-[13px] leading-relaxed text-slate-100 outline-none focus:border-aqua-400/60"
            placeholder="例如：01-02-04-13-32-25-07各3元；&#10;49各20元"
          />
          <p class="mt-1.5 text-[10px] leading-relaxed text-slate-500">
            格式：每行（或分号分隔）一段「号码-号码-… 各N元」。数字分隔符支持 - , 、 / 空格；
            同一号码出现多次会自动合并金额并标红提示。
          </p>
        </GlassPanel>
      </MotionReveal>

      <MotionReveal :index="2">
        <GlassPanel variant="strong" padding="md" rounded="3xl" glow tone="aqua">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <p class="text-[12px] font-black tracking-[0.18em] text-slate-500">分区汇总</p>
            <p class="num text-sm font-black text-slate-200">
              总投入 <span class="text-aqua-200">¥{{ totalAmount }}</span>
              <span class="ml-2 text-[11px] font-bold text-slate-500">{{ mergedRows.length }} 个号</span>
            </p>
          </div>

          <div class="mt-2 flex flex-wrap gap-1.5">
            <StatChip v-for="item in zoneStats" :key="item.key" :tone="bandChipTone(item.key)" size="sm">
              {{ item.label }} · {{ item.count }} 个 / ¥{{ item.amount }}
              <span class="opacity-70">（{{ (item.share * 100).toFixed(1) }}%）</span>
            </StatChip>
          </div>

          <div class="mt-2 space-y-1">
            <div
              v-for="item in zoneStats"
              :key="`bar-${item.key}`"
              class="flex items-center gap-2"
            >
              <span class="w-20 shrink-0 text-[11px] font-bold text-slate-400">{{ item.label }}</span>
              <div class="relative h-2 flex-1 overflow-hidden rounded bg-white/10">
                <div
                  class="h-full rounded"
                  :class="item.key === 'active' ? 'bg-rose-400' : item.key === 'dead' ? 'bg-amber-400' : item.key === 'cold' ? 'bg-sky-400' : 'bg-slate-500'"
                  :style="{ width: `${Math.max(2, Math.round(item.share * 100))}%` }"
                />
              </div>
              <span class="num w-24 shrink-0 truncate text-right text-[10px] text-slate-500">
                {{ item.numbers.map(pad).join(' ') }}
              </span>
            </div>
          </div>

          <p v-if="duplicated.length" class="mt-2 rounded-lg border border-rose-400/30 bg-rose-400/10 px-2 py-1 text-[10px] font-medium text-rose-100">
            重复号码：
            {{ duplicated.map(row => `${pad(row.number)}（×${row.count}，¥${row.amount}）`).join('、') }}
          </p>
          <p v-if="parsed.issues.length" class="mt-1.5 rounded-lg border border-amber-400/30 bg-amber-400/10 px-2 py-1 text-[10px] font-medium text-amber-100">
            解析提示：{{ parsed.issues.join('；') }}
          </p>
        </GlassPanel>
      </MotionReveal>

      <MotionReveal :index="3">
        <GlassPanel variant="strong" padding="md" rounded="3xl">
          <p class="text-[12px] font-black tracking-[0.18em] text-slate-500">逐号明细</p>
          <div class="mt-2 overflow-x-auto">
            <table class="w-full min-w-[420px] border-collapse text-[12px]">
              <thead>
                <tr class="text-left text-[10px] font-black tracking-wider text-slate-500">
                  <th class="px-2 py-1.5">号码</th>
                  <th class="px-2 py-1.5 text-right">金额</th>
                  <th class="px-2 py-1.5 text-right">出现次数</th>
                  <th class="px-2 py-1.5 text-right">遗漏天数</th>
                  <th class="px-2 py-1.5">分区</th>
                </tr>
              </thead>
              <tbody>
                <tr
                  v-for="row in mergedRows"
                  :key="row.number"
                  class="border-t border-white/8"
                >
                  <td class="num px-2 py-1 font-black text-slate-100">{{ pad(row.number) }}</td>
                  <td class="num px-2 py-1 text-right text-slate-200">¥{{ row.amount }}</td>
                  <td class="num px-2 py-1 text-right" :class="row.count > 1 ? 'font-black text-rose-300' : 'text-slate-500'">
                    {{ row.count }}
                  </td>
                  <td class="num px-2 py-1 text-right text-slate-300">{{ row.days == null ? '—' : row.days }}</td>
                  <td class="px-2 py-1">
                    <span
                      class="rounded border px-1.5 py-0.5 text-[10px] font-black"
                      :class="row.band === 'active'
                        ? 'border-rose-400/40 bg-rose-400/15 text-rose-100'
                        : row.band === 'dead'
                          ? 'border-amber-400/40 bg-amber-400/15 text-amber-100'
                          : row.band === 'cold'
                            ? 'border-sky-400/40 bg-sky-400/15 text-sky-100'
                            : 'border-white/15 bg-white/5 text-slate-400'"
                    >{{ row.bandLabel }}</span>
                  </td>
                </tr>
                <tr v-if="!mergedRows.length">
                  <td colspan="5" class="px-2 py-6 text-center text-[12px] text-slate-500">
                    还没有解析到号码，按上面的格式粘贴票面即可。
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          <p class="mt-2 text-[10px] leading-relaxed text-slate-500">
            分区口径：遗漏 ≤20 天 = 活跃；21–69 天 = 死区；≥70 天 = 极寒（与推荐页一致）。
            遗漏只描述过去，不代表下期概率；本页不参与选号、不改金额。
          </p>
        </GlassPanel>
      </MotionReveal>
    </div>
  </main>
</template>
