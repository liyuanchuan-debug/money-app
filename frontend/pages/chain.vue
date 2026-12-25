<script setup lang="ts">
import type { ChainReport, ChainSettledBet, ChainTicket } from '~/composables/useApi'

definePageMeta({ role: 'VIP' })

const api = useApi()
const { data: report, pending, error, refresh } = await useAsyncData<ChainReport>(
  'chain-report',
  () => api.chainReport(),
)

const copiedSize = ref<number | null>(null)
const copyError = ref('')
const showAllResults = ref(false)
let copyTimer: ReturnType<typeof setTimeout> | null = null

const visibleResults = computed(() => {
  const rows = report.value?.recent_results ?? []
  return showAllResults.value ? rows : rows.slice(0, 6)
})

function pad(value: number) {
  return String(value).padStart(2, '0')
}

function percent(value: number | null) {
  return value === null ? '—' : `${(value * 100).toFixed(1)}%`
}

function roiText(value: number | null) {
  if (value === null) return '—'
  return `${value >= 0 ? '+' : ''}${(value * 100).toFixed(1)}%`
}

function money(value: number, signed = false) {
  const sign = value < 0 ? '-' : signed && value > 0 ? '+' : ''
  return `${sign}¥${Math.abs(value).toLocaleString('zh-CN')}`
}

function statRows(ticket: ChainTicket) {
  const all = ticket.stats_all
  const signal = ticket.stats_signal
  return [
    { key: 'periods', label: '结算 / 出手', all: `${all.periods} 期`, signal: `${signal.periods} 期` },
    { key: 'hit', label: '命中率', all: `${all.hits} 中 · ${percent(all.hit_rate)}`, signal: `${signal.hits} 中 · ${percent(signal.hit_rate)}` },
    { key: 'turnover', label: '投入 / 回收', all: `${all.total_stake} / ${all.total_payout} 元`, signal: `${signal.total_stake} / ${signal.total_payout} 元` },
    { key: 'profit', label: '累计盈亏', all: money(all.total_profit, true), signal: money(signal.total_profit, true) },
    { key: 'roi', label: 'ROI', all: roiText(all.roi), signal: roiText(signal.roi) },
    { key: 'losing', label: '最长连黑', all: `${all.max_losing_streak} 期`, signal: `${signal.max_losing_streak} 期` },
    { key: 'drawdown', label: '最大回撤', all: money(all.max_drawdown), signal: money(signal.max_drawdown) },
  ]
}

function statClass(ticket: ChainTicket, key: string, scope: 'all' | 'signal') {
  if (key !== 'profit' && key !== 'roi') return 'text-slate-200'
  const stats = scope === 'all' ? ticket.stats_all : ticket.stats_signal
  const value = key === 'profit' ? stats.total_profit : stats.roi
  if (value === null || value === 0) return 'text-slate-200'
  return value > 0 ? 'text-emerald-300' : 'text-rose-300'
}

function legacyCopy(text: string): boolean {
  const area = document.createElement('textarea')
  area.value = text
  area.setAttribute('readonly', '')
  area.style.position = 'fixed'
  area.style.left = '-9999px'
  area.style.opacity = '0'
  document.body.appendChild(area)
  area.focus()
  area.select()
  let ok = false
  try {
    ok = document.execCommand('copy')
  } catch {
    ok = false
  }
  document.body.removeChild(area)
  return ok
}

async function copyTicket(ticket: ChainTicket) {
  let ok = false
  if (window.isSecureContext && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(ticket.copy_text)
      ok = true
    } catch {
      ok = false
    }
  }
  if (!ok) ok = legacyCopy(ticket.copy_text)
  copyError.value = ok ? '' : '复制失败，请手动记录生肖组合'
  copiedSize.value = ok ? ticket.chain_size : null
  if (copyTimer) clearTimeout(copyTimer)
  if (ok) {
    copyTimer = setTimeout(() => {
      copiedSize.value = null
    }, 2000)
  }
}

function resultStatus(bet: ChainSettledBet) {
  if (!bet.signal_active) return bet.hit ? '未出手 · 理论命中' : '未出手'
  return bet.hit ? `命中 · ${money(bet.profit, true)}` : `未中 · ${money(bet.profit, true)}`
}

function resultClass(bet: ChainSettledBet) {
  if (!bet.signal_active) return 'border-white/10 bg-white/[0.025] text-slate-400'
  return bet.hit
    ? 'border-emerald-300/25 bg-emerald-300/[0.07] text-emerald-200'
    : 'border-rose-300/15 bg-rose-300/[0.04] text-rose-200'
}

onBeforeUnmount(() => {
  if (copyTimer) clearTimeout(copyTimer)
})
</script>

<template>
  <div class="mx-auto flex w-full max-w-6xl flex-col gap-4">
    <GlassPanel variant="strong" padding="none" class="overflow-hidden">
      <div class="border-b border-white/10 px-4 py-4 sm:px-6">
        <div class="flex flex-wrap items-start justify-between gap-3">
          <div>
            <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
              <h1 class="text-xl font-black tracking-[0.14em] text-white">连肖票面</h1>
              <span class="text-[11px] tracking-wider text-aqua-200">6 平码 + 特码 · 7 号生肖集合</span>
            </div>
            <p class="mt-1.5 text-[12px] text-slate-400">
              独立研究票面，不改特码 8 码选号、结构与金额。每注固定 10 元，含马按对应低赔率结算。
            </p>
          </div>
          <div class="flex items-center gap-2">
            <div v-if="report" class="rounded-xl border border-aqua-300/20 bg-aqua-300/[0.06] px-3 py-2 text-right">
              <div class="text-[10px] tracking-widest text-slate-400">目标期</div>
              <div class="num text-lg font-black text-white">第 {{ report.target_period }} 期</div>
            </div>
            <GlassButton size="sm" variant="glass" :loading="pending" @click="refresh()">
              刷新
            </GlassButton>
          </div>
        </div>
      </div>

      <div v-if="error" class="mx-4 mt-4 rounded-xl border border-rose-300/25 bg-rose-400/10 px-3 py-2 text-[12px] text-rose-200 sm:mx-6">
        连肖报告读取失败，请稍后刷新重试。
      </div>

      <template v-if="report">
        <!-- 最新完整开奖：平码在前，特码固定在最右 -->
        <div v-if="report.latest" class="px-4 py-4 sm:px-6">
          <div class="flex flex-wrap items-center justify-between gap-3">
            <div>
              <div class="text-[11px] text-slate-400">
                最新完整开奖 · <span class="num text-slate-200">{{ report.latest.period }} 期</span>
                · <span class="num">{{ report.latest.draw_date }}</span>
              </div>
              <div class="mt-2 flex flex-wrap items-center gap-1.5">
                <span class="mr-1 text-[10px] tracking-widest text-slate-500">平码</span>
                <span v-for="number in report.latest.regular_numbers" :key="`r-${number}`" class="regular-ball num text-[12px] font-bold text-slate-900">
                  {{ pad(number) }}
                </span>
                <span class="mx-1 text-slate-500">+</span>
                <span class="flex h-[34px] w-[34px] items-center justify-center rounded-full border border-amber-200/70 bg-amber-300 text-[12px] font-black text-amber-950 shadow-[0_0_18px_rgba(252,211,77,.2)]">
                  {{ pad(report.latest.special_number) }}
                </span>
                <span class="text-[10px] text-amber-200">特码</span>
              </div>
            </div>
            <div class="flex flex-wrap items-center gap-1.5">
              <span class="mr-1 text-[10px] text-slate-500">实际集合</span>
              <span v-for="zodiac in report.latest.actual_zodiacs" :key="zodiac" class="rounded-md border border-white/10 bg-white/[0.05] px-2 py-1 text-[12px] text-slate-200">
                {{ zodiac }}
              </span>
            </div>
          </div>
        </div>

        <!-- 唯一主信号：近 10 期平均生肖集合；近 3 期特码生肖仅作辅助提示 -->
        <div class="px-4 pb-4 sm:px-6 sm:pb-5">
          <div
            class="rounded-2xl border p-4"
            :class="report.signal.active
              ? 'border-emerald-300/30 bg-emerald-300/[0.08]'
              : 'border-amber-300/30 bg-amber-300/[0.07]'"
          >
            <div class="flex flex-wrap items-start justify-between gap-3">
              <div>
                <div class="text-[10px] font-bold tracking-[0.2em]" :class="report.signal.active ? 'text-emerald-300' : 'text-amber-300'">
                  本期执行信号
                </div>
                <div class="mt-1 text-2xl font-black tracking-wide" :class="report.signal.active ? 'text-emerald-200' : 'text-amber-200'">
                  {{ report.signal.label }}
                </div>
                <p class="mt-1 text-[12px] text-slate-300">{{ report.signal.reason }}</p>
              </div>
              <div class="text-right">
                <div class="num text-2xl font-black text-white">
                  {{ report.signal.average_zodiac_count?.toFixed(1) ?? '—' }}
                </div>
                <div class="text-[10px] text-slate-400">触发线 {{ report.signal.threshold.toFixed(1) }}</div>
              </div>
            </div>

            <div class="mt-3 grid gap-3 border-t border-white/10 pt-3 sm:grid-cols-2">
              <div>
                <div class="text-[10px] text-slate-500">近 10 期生肖集合数（旧 → 新）</div>
                <div class="mt-1.5 flex flex-wrap gap-1">
                  <span
                    v-for="(size, index) in report.signal.recent_set_sizes"
                    :key="`${index}-${size}`"
                    class="num flex h-6 w-6 items-center justify-center rounded-md border text-[11px]"
                    :class="index === report.signal.recent_set_sizes.length - 1
                      ? 'border-aqua-300/40 bg-aqua-300/10 text-aqua-200'
                      : 'border-white/10 bg-white/[0.04] text-slate-300'"
                  >{{ size }}</span>
                </div>
              </div>
              <div>
                <div class="text-[10px] text-slate-500">辅助信号（不覆盖主信号）</div>
                <div class="mt-1 text-[12px]" :class="report.signal.special3_distinct ? 'text-emerald-200' : 'text-amber-200'">
                  {{ report.signal.auxiliary_label }}
                </div>
                <div class="mt-0.5 text-[11px] text-slate-400">
                  {{ report.signal.recent_special_zodiacs.join(' → ') || '—' }}
                </div>
              </div>
            </div>
          </div>
        </div>
      </template>
    </GlassPanel>

    <div v-if="pending && !report" class="py-12 text-center text-sm text-slate-400">正在逐期重算连肖票面…</div>

    <!-- 当前两张独立票 -->
    <div v-if="report" class="grid gap-4 lg:grid-cols-2">
      <GlassPanel v-for="ticket in report.tickets" :key="ticket.chain_size" padding="none" class="overflow-hidden">
        <div class="flex items-start justify-between gap-3 border-b border-white/10 px-4 py-3.5">
          <div>
            <div class="flex items-center gap-2">
              <h2 class="text-lg font-black text-white">{{ ticket.title }}</h2>
              <span class="rounded-md border border-white/10 bg-white/[0.05] px-1.5 py-0.5 text-[10px] text-slate-300">
                {{ ticket.contains_horse ? `含马 · ${ticket.odds} 倍` : `不含马 · ${ticket.odds} 倍` }}
              </span>
            </div>
            <p class="mt-1 text-[11px] text-slate-400">{{ ticket.strategy }}</p>
          </div>
          <span
            class="shrink-0 rounded-full px-2 py-1 text-[10px] font-bold"
            :class="report.signal.active ? 'bg-emerald-300/15 text-emerald-200' : 'bg-amber-300/15 text-amber-200'"
          >
            {{ report.signal.active ? '本期 10 元' : '参考票 · 建议不投' }}
          </span>
        </div>

        <div class="p-4">
          <div class="grid gap-2" :class="ticket.chain_size === 4 ? 'grid-cols-4' : 'grid-cols-5'">
            <div
              v-for="(zodiac, index) in ticket.zodiacs"
              :key="zodiac"
              class="relative flex aspect-square min-h-[58px] items-center justify-center rounded-2xl border text-2xl font-black shadow-inner"
              :class="ticket.anchor_zodiac === zodiac && index === 0
                ? 'border-amber-200/60 bg-amber-300/[0.13] text-amber-100 shadow-amber-300/10'
                : zodiac === '马'
                  ? 'border-fuchsia-300/35 bg-fuchsia-300/[0.09] text-fuchsia-100'
                  : 'border-aqua-300/25 bg-aqua-300/[0.07] text-white'"
            >
              {{ zodiac }}
              <span v-if="ticket.anchor_zodiac === zodiac && index === 0" class="absolute right-1.5 top-1 text-[9px] font-medium tracking-wider text-amber-300">锚</span>
            </div>
          </div>

          <div v-if="ticket.anchor_number !== null" class="mt-2 rounded-lg border border-amber-200/15 bg-amber-200/[0.04] px-3 py-2 text-[11px] text-amber-100/90">
            本期重炮 <span class="num font-black">{{ pad(ticket.anchor_number) }}</span> · {{ ticket.anchor_zodiac }}肖锚定；
            其余 3 肖按 decay5 衰减热度补足。
          </div>
          <div v-else class="mt-2 rounded-lg border border-white/10 bg-white/[0.025] px-3 py-2 text-[11px] text-slate-400">
            不锚定重炮；集合热度与特码生肖热度合成后取前 5，同分按固定生肖序。
          </div>

          <div class="mt-3 grid grid-cols-3 divide-x divide-white/10 rounded-xl border border-white/10 bg-black/10 py-2.5 text-center">
            <div>
              <div class="text-[10px] text-slate-500">注额</div>
              <div class="num mt-0.5 text-sm font-bold text-white">{{ ticket.stake }} 元</div>
            </div>
            <div>
              <div class="text-[10px] text-slate-500">命中回收</div>
              <div class="num mt-0.5 text-sm font-bold text-white">{{ ticket.potential_payout }} 元</div>
            </div>
            <div>
              <div class="text-[10px] text-slate-500">命中净利</div>
              <div class="num mt-0.5 text-sm font-bold text-emerald-300">+{{ ticket.potential_profit }} 元</div>
            </div>
          </div>

          <GlassButton size="sm" variant="glass" block class="mt-3" @click="copyTicket(ticket)">
            {{ copiedSize === ticket.chain_size ? '已复制投注串' : '复制这张连肖票' }}
          </GlassButton>
          <p v-if="copyError" class="mt-1.5 text-center text-[11px] text-rose-300">{{ copyError }}</p>

          <!-- 两种口径并排，绝不混用未锚定规则的触发期收益 -->
          <div class="mt-4 overflow-hidden rounded-xl border border-white/10">
            <div class="grid grid-cols-[.9fr_1fr_1fr] bg-white/[0.04] px-3 py-2 text-[10px] text-slate-400">
              <span>历史指标</span>
              <span class="text-right">全程回测</span>
              <span class="text-right text-aqua-200">仅触发期</span>
            </div>
            <div
              v-for="row in statRows(ticket)"
              :key="row.key"
              class="grid grid-cols-[.9fr_1fr_1fr] items-center border-t border-white/[0.06] px-3 py-1.5 text-[11px]"
            >
              <span class="text-slate-500">{{ row.label }}</span>
              <span class="num text-right font-medium" :class="statClass(ticket, row.key, 'all')">{{ row.all }}</span>
              <span class="num text-right font-medium" :class="statClass(ticket, row.key, 'signal')">{{ row.signal }}</span>
            </div>
          </div>
          <p class="mt-2 text-[10px] leading-relaxed text-slate-500">
            全程 = 每期都模拟打 10 元；触发期 = 只在主信号可打时计投入与盈亏，跳过期不增加连黑。
          </p>
        </div>
      </GlassPanel>
    </div>

    <!-- 最近逐期自动结算：结果为当期实开，组合由该期之前历史生成 -->
    <GlassPanel v-if="report?.recent_results.length" padding="none" class="overflow-hidden">
      <div class="flex flex-wrap items-baseline justify-between gap-2 border-b border-white/10 px-4 py-3.5 sm:px-5">
        <div>
          <h2 class="text-sm font-black tracking-[0.12em] text-white">最近自动结算</h2>
          <p class="mt-1 text-[11px] text-slate-400">组合只用当期之前的数据；开奖与平码齐全后，刷新即自动计入。</p>
        </div>
        <span class="num text-[11px] text-slate-500">完整 {{ report.sample.complete_periods }} 期 · 回放 {{ report.sample.settled_periods }} 期</span>
      </div>

      <div class="divide-y divide-white/[0.07]">
        <article v-for="result in visibleResults" :key="result.period" class="px-4 py-3 sm:px-5">
          <div class="flex flex-wrap items-start justify-between gap-2">
            <div>
              <div class="num text-[12px] font-bold text-white">{{ result.period }} 期 <span class="ml-1 font-normal text-slate-500">{{ result.draw_date }}</span></div>
              <div class="num mt-1 text-[10px] text-slate-500">
                平码 {{ result.regular_numbers.map(pad).join(' ') }} + 特 {{ pad(result.special_number) }}
              </div>
            </div>
            <div class="flex flex-wrap items-center gap-1">
              <span class="mr-1 text-[10px] text-slate-500">实开集合</span>
              <span v-for="zodiac in result.actual_zodiacs" :key="zodiac" class="rounded bg-white/[0.05] px-1.5 py-0.5 text-[11px] text-slate-300">{{ zodiac }}</span>
            </div>
          </div>

          <div class="mt-2 grid gap-2 sm:grid-cols-2">
            <div v-for="bet in result.bets" :key="bet.chain_size" class="rounded-xl border px-3 py-2" :class="resultClass(bet)">
              <div class="flex items-center justify-between gap-2 text-[11px]">
                <span class="font-bold">{{ bet.chain_size }} 连肖 · {{ bet.odds }} 倍</span>
                <span class="num font-bold">{{ resultStatus(bet) }}</span>
              </div>
              <div class="mt-1 text-[11px] tracking-wide text-slate-300">{{ bet.zodiacs.join(' - ') }}</div>
            </div>
          </div>
        </article>
      </div>

      <div v-if="report.recent_results.length > 6" class="border-t border-white/10 p-3 text-center">
        <GlassButton size="sm" variant="ghost" @click="showAllResults = !showAllResults">
          {{ showAllResults ? '收起结算明细' : `展开最近 ${report.recent_results.length} 期` }}
        </GlassButton>
      </div>
    </GlassPanel>

    <div v-if="report" class="rounded-xl border border-amber-300/15 bg-amber-300/[0.04] px-4 py-3 text-[11px] leading-relaxed text-amber-100/70">
      {{ report.disclaimer }} 最长连黑与最大回撤只是已发生的历史极值，不是未来上限。
    </div>
  </div>
</template>
