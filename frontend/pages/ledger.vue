<script setup lang="ts">
import type { LedgerRecord, LedgerRecordStrategy } from '~/composables/useApi'

definePageMeta({ role: 'VIP' })

/**
 * 前瞻验证账本 —— 开奖前冻结票面、开奖后诚实计分。
 *
 * 只读展示两个接口：
 *   - `GET /api/pick/ledger`：进度 / 完整性 / 各策略判定；
 *   - `GET /api/pick/ledger/records`：逐期票面、执行建议、实开与命中。
 * 本页不做任何写操作，也不重新计算统计口径（数字全部来自后端）。
 */
const api = useApi()

const { data: status } = await useAsyncData('pick-ledger-status', () =>
  api.pickLedger().catch(() => null),
)
const { data: detail } = await useAsyncData('pick-ledger-records', () =>
  api.pickLedgerRecords().catch(() => null),
)

type StrategyBlock = {
  label?: string
  hits?: number
  hit_rate?: number | null
  baseline_hit_rate?: number | null
  effective_independent_rows?: number
  scored_rows?: number
  frozen_rows?: number
  pending?: number
  net_pnl?: number
  independent_net_pnl?: number
  evidence_status?: string
  p_greater?: number | null
  minimum_detectable_delta?: number | null
  required_draws?: number | null
  verdict?: { kind?: string; label?: string; text?: string } | null
}

const strategies = computed(() => {
  const raw = (status.value as { strategies?: Record<string, StrategyBlock> } | null)?.strategies
  if (!raw) return []
  return Object.entries(raw).map(([id, block]) => ({ id, ...block }))
})

const records = computed<LedgerRecord[]>(() => detail.value?.records ?? [])

/** 正式票与方案 C 影子票的策略 id（与后端 forward_ledger 常量一致） */
const STRATEGY_BASE = 'POLAR_HUNTER_8'
const STRATEGY_SHADOW = 'TEMPERATURE_C_8'

type LedgerRow = {
  period: number
  scored: boolean
  actual: number | null
  frozen_at: string | null
  strategies: LedgerRecordStrategy[]
}

/**
 * 同一期可能被拆成多条账本记录（正式票与影子票是分别 append 的），
 * 展示层按期合并成一张卡，否则两票迹差异只能人工逐号比对。
 */
const rows = computed<LedgerRow[]>(() => {
  const map = new Map<number, LedgerRow>()
  for (const record of records.value) {
    const row = map.get(record.period) ?? {
      period: record.period,
      scored: false,
      actual: null,
      frozen_at: null,
      strategies: [],
    }
    row.strategies.push(...record.strategies)
    row.scored = row.scored || record.scored
    if (row.actual == null) row.actual = record.actual ?? null
    if (!row.frozen_at) row.frozen_at = record.frozen_at ?? null
    map.set(record.period, row)
  }
  return [...map.values()].sort((a, b) => b.period - a.period)
})

/** 方案 C 相对正式票的换入 / 换出（任一侧缺失时返回 null） */
function rowDiff(row: LedgerRow): { inShadow: number[]; outBase: number[] } | null {
  const base = row.strategies.find(entry => entry.strategy === STRATEGY_BASE)
  const shadow = row.strategies.find(entry => entry.strategy === STRATEGY_SHADOW)
  if (!base || !shadow) return null
  const baseSet = new Set(base.picks)
  const shadowSet = new Set(shadow.picks)
  const inShadow = shadow.picks.filter(number => !baseSet.has(number))
  const outBase = base.picks.filter(number => !shadowSet.has(number))
  if (!inShadow.length && !outBase.length) return null
  return { inShadow, outBase }
}

/** 号码格样式：命中 > 影子换入（玫瑰）> 正式被换出（琥珀划线）> 普通 */
function chipClass(entry: LedgerRecordStrategy, number: number, row: LedgerRow): string {
  if (row.scored && entry.hit && Number(row.actual) === number) {
    return 'bg-emerald-500 text-emerald-950'
  }
  const diff = rowDiff(row)
  if (entry.strategy === STRATEGY_SHADOW && diff?.inShadow.includes(number)) {
    return 'bg-rose-500/20 text-rose-200 ring-1 ring-rose-400/60'
  }
  if (entry.strategy === STRATEGY_BASE && diff?.outBase.includes(number)) {
    return 'bg-amber-500/15 text-amber-200 ring-1 ring-amber-400/50 line-through'
  }
  return 'bg-white/[0.06] text-slate-200'
}

function pct(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return `${(value * 100).toFixed(1)}%`
}

function money(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—'
  const sign = value > 0 ? '+' : ''
  return `${sign}${value.toFixed(0)}`
}

function pad(value: number): string {
  return String(value).padStart(2, '0')
}

function frozenTime(iso?: string | null): string {
  if (!iso) return '—'
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(iso)
  return match ? `${match[1]}-${match[2]}-${match[3]} ${match[4]}:${match[5]}` : iso
}

const scoredCount = computed(() => status.value?.scored_periods?.length ?? 0)
const pendingCount = computed(() => status.value?.pending_periods?.length ?? 0)
</script>

<template>
  <div class="mx-auto w-full max-w-5xl px-3 py-6 sm:px-5">
    <header class="mb-4">
      <h1 class="text-lg font-black tracking-wider text-white sm:text-xl">前瞻验证账本</h1>
      <p class="mt-1 text-[12px] leading-relaxed text-slate-400">
        开奖前冻结票面、开奖后诚实计分。这是唯一能回答「策略到底有没有用」的口径；
        未开奖的期记为待开奖，绝不用还没发生的结果计分。
      </p>
    </header>

    <!-- 账本不可用 -->
    <div
      v-if="status && !status.available"
      class="rounded-xl border border-amber-400/30 bg-amber-500/[0.06] px-3 py-2.5 text-[12px] text-amber-200"
    >
      账本模块当前不可用：{{ status.reason || '未知原因' }}。出票与模拟不受影响。
    </div>

    <template v-else-if="status">
      <!-- 进度卡 -->
      <section class="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <div class="rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2.5">
          <div class="text-[11px] text-slate-400">已冻结</div>
          <div class="num text-lg font-black text-white">{{ status.records ?? 0 }} 期</div>
        </div>
        <div class="rounded-xl border border-emerald-400/25 bg-emerald-500/[0.06] px-3 py-2.5">
          <div class="text-[11px] text-emerald-300/80">已计分</div>
          <div class="num text-lg font-black text-emerald-200">{{ scoredCount }} 期</div>
        </div>
        <div class="rounded-xl border border-sky-400/25 bg-sky-500/[0.06] px-3 py-2.5">
          <div class="text-[11px] text-sky-300/80">待开奖</div>
          <div class="num text-lg font-black text-sky-200">{{ pendingCount }} 期</div>
        </div>
        <div class="rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2.5">
          <div class="text-[11px] text-slate-400">完整性</div>
          <div
            class="num text-lg font-black"
            :class="status.integrity_ok ? 'text-emerald-300' : 'text-rose-300'"
          >
            {{ status.integrity_ok ? '通过' : '异常' }}
          </div>
        </div>
      </section>

      <p class="mt-2 break-all text-[10px] leading-relaxed text-slate-500">
        链根 {{ status.chain_root || '—' }}<br>
        账本文件 {{ status.ledger_path || '—' }}
      </p>

      <!-- 策略判定 -->
      <section class="mt-4 space-y-2">
        <h2 class="text-[13px] font-bold tracking-wide text-slate-200">策略判定</h2>
        <div
          v-for="block in strategies"
          :key="block.id"
          class="rounded-xl border border-white/10 bg-white/[0.03] px-3 py-3"
        >
          <div class="flex flex-wrap items-center gap-2">
            <span class="text-[12px] font-bold text-white">{{ block.label || block.id }}</span>
            <span
              class="rounded border px-1.5 py-0.5 text-[10px] font-bold"
              :class="block.verdict?.kind === 'beyond'
                ? 'border-emerald-400/40 bg-emerald-500/10 text-emerald-300'
                : block.verdict?.kind === 'noise'
                  ? 'border-amber-400/40 bg-amber-500/10 text-amber-300'
                  : 'border-slate-400/30 bg-slate-500/10 text-slate-300'"
            >
              {{ block.verdict?.label || '数据不足' }}
            </span>
          </div>
          <div class="mt-2 grid grid-cols-2 gap-x-3 gap-y-1 text-[11px] sm:grid-cols-4">
            <div><span class="text-slate-400">命中 </span><span class="num font-bold text-white">{{ block.hits ?? 0 }} / {{ block.effective_independent_rows ?? 0 }}</span></div>
            <div><span class="text-slate-400">命中率 </span><span class="num font-bold text-white">{{ pct(block.hit_rate) }}</span></div>
            <div><span class="text-slate-400">随机参考 </span><span class="num text-slate-300">{{ pct(block.baseline_hit_rate) }}</span></div>
            <div>
              <span class="text-slate-400">净盈亏 </span>
              <span class="num font-bold" :class="(block.net_pnl ?? 0) >= 0 ? 'text-emerald-300' : 'text-rose-300'">{{ money(block.net_pnl) }}</span>
            </div>
            <div><span class="text-slate-400">单侧 p </span><span class="num text-slate-300">{{ block.p_greater == null ? '—' : block.p_greater.toFixed(3) }}</span></div>
            <div><span class="text-slate-400">最小可检测 Δ </span><span class="num text-slate-300">{{ pct(block.minimum_detectable_delta) }}</span></div>
            <div><span class="text-slate-400">需要期数 </span><span class="num text-slate-300">{{ block.required_draws ?? '—' }}</span></div>
            <div><span class="text-slate-400">吞吐 </span><span class="num text-slate-300">冻结 {{ block.frozen_rows ?? 0 }} / 判别 {{ block.effective_independent_rows ?? 0 }}</span></div>
          </div>
          <p v-if="block.verdict?.text" class="mt-1.5 text-[11px] leading-snug text-slate-400">
            {{ block.verdict.text }}
          </p>
        </div>
      </section>

      <!-- 逐期明细 -->
      <section class="mt-5">
        <h2 class="mb-2 text-[13px] font-bold tracking-wide text-slate-200">逐期冻结明细</h2>
        <p v-if="!rows.length" class="rounded-xl border border-white/10 bg-white/[0.02] px-3 py-3 text-[12px] text-slate-400">
          还没有冻结记录。录入开奖后系统会自动冻结下一期，或在命令行执行
          <code class="font-mono text-slate-300">forward_validate.py freeze-next</code>。
        </p>
        <div v-else class="space-y-1.5">
          <div
            v-for="row in rows"
            :key="row.period"
            class="rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2"
          >
            <div class="flex flex-wrap items-baseline gap-2">
              <span class="num text-sm font-black text-white">第 {{ row.period }} 期</span>
              <span
                v-if="row.scored"
                class="rounded border border-emerald-400/30 bg-emerald-500/10 px-1.5 py-0.5 text-[10px] font-bold text-emerald-300"
              >
                实开 {{ row.actual == null ? '—' : pad(row.actual) }}
              </span>
              <span
                v-else
                class="rounded border border-sky-400/30 bg-sky-500/10 px-1.5 py-0.5 text-[10px] font-bold text-sky-300"
              >
                待开奖
              </span>
              <span class="text-[10px] text-slate-500">冻结于 {{ frozenTime(row.frozen_at) }}</span>
            </div>
            <div
              v-for="entry in row.strategies"
              :key="entry.strategy"
              class="mt-1.5 flex flex-wrap items-center gap-1.5"
            >
              <span
                class="text-[10px] font-bold"
                :class="entry.strategy === STRATEGY_SHADOW ? 'text-rose-300' : 'text-slate-300'"
              >{{ entry.label }}</span>
              <span
                v-for="number in entry.picks"
                :key="number"
                class="num inline-flex h-6 min-w-6 items-center justify-center rounded-md px-1 text-[11px] font-black"
                :class="chipClass(entry, number, row)"
              >{{ pad(number) }}</span>
              <span
                v-if="entry.bet_advice_label"
                class="rounded border px-1 py-0.5 text-[10px] font-bold"
                :class="entry.bet_advice === 'bet'
                  ? 'border-amber-400/40 bg-amber-500/10 text-amber-300'
                  : 'border-slate-400/30 bg-slate-500/10 text-slate-400'"
              >{{ entry.bet_advice_label }}</span>
              <span
                v-if="entry.hit != null"
                class="text-[10px] font-bold"
                :class="entry.hit ? 'text-emerald-300' : 'text-slate-500'"
              >{{ entry.hit ? '命中' : '未中' }}<template v-if="entry.spend != null"> · 投入 {{ entry.spend }} / 回收 {{ money(entry.return) }}</template></span>
              <span
                v-if="entry.strategy === STRATEGY_SHADOW && rowDiff(row)"
                class="text-[10px] font-bold text-rose-300/90"
              >
                相对正式票：换出 {{ rowDiff(row)!.outBase.map(pad).join('、') || '—' }} → 换入 {{ rowDiff(row)!.inShadow.map(pad).join('、') }}
              </span>
            </div>
          </div>
        </div>
      </section>
    </template>

    <p v-else class="text-[12px] text-slate-400">账本数据读取中…</p>
  </div>
</template>
