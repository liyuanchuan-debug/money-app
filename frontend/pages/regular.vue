<script setup lang="ts">
/**
 * 平码（正码）补录页：把「期号 + 日期 + 6 个平码 + 特码」批量粘贴入库。
 *
 * 数据归属：draws 表仍是特码的唯一事实来源，本页只补 6 个平码；
 * 文本里写了特码 / 日期就与特码表交叉校验，不写就自动取特码表的值。
 * 预览只是浏览器里的轻量解析（方便提交前对一眼），最终结果以后端回执为准。
 */
import type { RegularDrawItem, RegularImportResult } from '~/composables/useApi'

definePageMeta({ role: 'ADMIN' })

const api = useApi()

const SAMPLE_LINES = [
  '358期 2026-12-24: 23,47,46,20,02,44 + 11',
  '357期 2026-12-23: 12,05,31,08,26,40 + 45',
].join('\n')

const text = ref('')
const replaceExisting = ref(true)
const importing = ref(false)
const result = ref<RegularImportResult | null>(null)
const errorMessage = ref('')
const infoMessage = ref('')
const deletingId = ref<number | null>(null)

const { data: records, refresh, pending } = await useAsyncData<RegularDrawItem[]>(
  'regular-draws',
  () => api.listRegular(200, 0),
)

function pad(n: number | null | undefined) {
  return n === null || n === undefined ? '—' : String(n).padStart(2, '0')
}

function fillSample() {
  text.value = SAMPLE_LINES
}

/* ---------------- 提交前预览（轻量解析，仅用于自查） ---------------- */
interface PreviewRow {
  line: number
  raw: string
  period: number | null
  numbers: number[]
  special: number | null
  error: string
}

const preview = computed<PreviewRow[]>(() => {
  const rows: PreviewRow[] = []
  const lines = text.value.split('\n')
  lines.forEach((rawLine, index) => {
    const raw = rawLine.trim()
    if (!raw || raw.startsWith('#')) return
    const row: PreviewRow = {
      line: index + 1,
      raw,
      period: null,
      numbers: [],
      special: null,
      error: '',
    }
    const periodMatch = raw.match(/(\d{1,4})\s*期/)
    if (!periodMatch) {
      row.error = '缺少期号'
      rows.push(row)
      return
    }
    row.period = Number(periodMatch[1])
    const parts = raw.split(/[+＋]/)
    if (parts.length === 2) {
      const specialTokens = parts[1].match(/\d{1,2}/g)
      row.special = specialTokens ? Number(specialTokens[0]) : null
    }
    const area = parts[0]
      .replace(periodMatch[0], ' ')
      .replace(/\d{4}\s*[-/年.]\s*\d{1,2}\s*[-/月.]\s*\d{1,2}\s*日?/, ' ')
    row.numbers = (area.match(/\d{1,2}/g) ?? []).map(Number)
    if (row.numbers.length !== 6) row.error = `平码需 6 个（当前 ${row.numbers.length} 个）`
    else if (new Set(row.numbers).size !== 6) row.error = '平码有重复'
    rows.push(row)
  })
  return rows
})

const previewOkCount = computed(() => preview.value.filter(row => !row.error).length)

async function submit() {
  errorMessage.value = ''
  infoMessage.value = ''
  result.value = null
  if (!text.value.trim()) {
    errorMessage.value = '请先粘贴平码文本'
    return
  }
  importing.value = true
  try {
    const summary = await api.importRegular(text.value, replaceExisting.value)
    result.value = summary
    if (summary.errors.length) {
      errorMessage.value = `${summary.errors.length} 行未入库，请按提示修正后重新提交（只提交出错行即可）`
    } else {
      infoMessage.value = `已入库 ${summary.imported} 期平码`
        + (summary.date_fixes.length ? `，并按文本校准了 ${summary.date_fixes.length} 期日期` : '')
      text.value = ''
    }
    await refresh()
  } catch (error: unknown) {
    const err = error as { data?: { detail?: string }, message?: string }
    errorMessage.value = err?.data?.detail || err?.message || '提交失败，请稍后重试'
  } finally {
    importing.value = false
  }
}

async function removeRecord(row: RegularDrawItem) {
  if (deletingId.value !== null) return
  if (!window.confirm(`确认删除第 ${row.period} 期的平码记录？特码不受影响。`)) return
  deletingId.value = row.id
  try {
    await api.deleteRegular(row.id)
    await refresh()
  } catch (error: unknown) {
    const err = error as { data?: { detail?: string }, message?: string }
    errorMessage.value = err?.data?.detail || err?.message || '删除失败'
  } finally {
    deletingId.value = null
  }
}
</script>

<template>
  <div class="mx-auto flex w-full max-w-5xl flex-col gap-4">
    <GlassPanel class="p-4 sm:p-5">
      <div class="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <h1 class="text-lg font-black tracking-widest text-white">平码补录</h1>
        <span class="text-[11px] text-slate-400">每期 6 个平码 · 特码沿用「开奖号录入」</span>
      </div>
      <p class="mt-2 text-[12px] leading-relaxed text-slate-400">
        一行一期，格式：<code class="text-aqua-200">358期 2026-12-24: 23,47,46,20,02,44 + 11</code>。
        分隔符支持逗号 / 顿号 / 空格，<code class="text-aqua-200">+</code> 后面是特码。
        日期与特码都可以省略（省略时自动取特码表的值）。
        <b class="text-slate-200">特码不一致、期号不存在会拦截；日期不一致不再拦截</b>——特码一致时以文本日期为准自动校准特码表，
        改动会在下方「日期校准」里逐期列出。同一期重复提交默认覆盖该期平码。
      </p>

      <div class="mt-3 flex flex-wrap items-center gap-2">
        <GlassButton size="sm" variant="glass" @click="fillSample">填入示例</GlassButton>
        <label class="flex items-center gap-1.5 text-[12px] text-slate-300">
          <input v-model="replaceExisting" type="checkbox" class="accent-emerald-400">
          同期已存在时覆盖平码
        </label>
      </div>

      <textarea
        v-model="text"
        rows="7"
        class="mt-3 w-full rounded-xl border border-white/15 bg-white/[0.04] px-3 py-2 font-mono text-[12px] leading-relaxed text-slate-100 outline-none placeholder:text-slate-500 focus:border-aqua-300/50"
        placeholder="把多期平码一次性粘贴到这里，例如：&#10;358期 2026-12-24: 23,47,46,20,02,44 + 11&#10;357期 2026-12-23: 12,05,31,08,26,40 + 45"
      />

      <!-- 提交前预览：只读，方便对一眼期号与号码 -->
      <div v-if="preview.length" class="mt-3 overflow-hidden rounded-xl border border-white/10">
        <div class="flex items-center justify-between bg-white/[0.05] px-3 py-1.5 text-[11px] text-slate-300">
          <span>预览：{{ preview.length }} 行，可提交 {{ previewOkCount }} 行</span>
          <span class="text-slate-500">最终结果以后端回执为准</span>
        </div>
        <div class="max-h-56 overflow-auto">
          <div
            v-for="row in preview"
            :key="row.line"
            class="flex flex-wrap items-center gap-x-2 gap-y-0.5 border-t border-white/5 px-3 py-1 text-[11px]"
            :class="row.error ? 'text-rose-300' : 'text-slate-300'"
          >
            <span class="num font-black">{{ row.period ? `${row.period}期` : `第${row.line}行` }}</span>
            <span class="num">{{ row.numbers.map(pad).join(' ') || '—' }}</span>
            <span v-if="row.special !== null" class="num text-amber-200">+ {{ pad(row.special) }}</span>
            <span v-if="row.error" class="text-rose-300">{{ row.error }}</span>
          </div>
        </div>
      </div>

      <div class="mt-3 flex flex-wrap items-center gap-3">
        <GlassButton
          variant="primary"
          :loading="importing"
          :disabled="importing"
          @click="submit"
        >
          提交录入
        </GlassButton>
        <span v-if="infoMessage" class="text-[12px] text-emerald-300">{{ infoMessage }}</span>
        <span v-if="errorMessage" class="text-[12px] text-rose-300">{{ errorMessage }}</span>
      </div>

      <!-- 后端回执 -->
      <div v-if="result" class="mt-3 rounded-xl border border-white/10 bg-white/[0.03] px-3 py-2 text-[12px]">
        <div class="text-slate-300">
          入库 <b class="num text-emerald-300">{{ result.imported }}</b> 期 ·
          跳过 <b class="num">{{ result.skipped }}</b> 期 ·
          失败 <b class="num text-rose-300">{{ result.errors.length }}</b> 行
          <template v-if="result.date_fixes.length">
            · 日期校准 <b class="num text-amber-200">{{ result.date_fixes.length }}</b> 期
          </template>
        </div>
        <ul v-if="result.date_fixes.length" class="mt-1.5 space-y-0.5 text-amber-200/90">
          <li v-for="fix in result.date_fixes" :key="`fix-${fix.period}`">
            第 {{ fix.period }} 期日期：<span class="num">{{ fix.old_date }}</span>
            → <span class="num">{{ fix.new_date }}</span>（特码未改）
          </li>
        </ul>
        <ul v-if="result.errors.length" class="mt-1.5 space-y-1">
          <li v-for="err in result.errors" :key="`${err.line}-${err.text}`" class="text-rose-300">
            第 {{ err.line }} 行：{{ err.message }}
            <span class="block text-[11px] text-slate-500">{{ err.text }}</span>
          </li>
        </ul>
      </div>
    </GlassPanel>

    <!-- 已录平码 -->
    <GlassPanel class="p-4 sm:p-5">
      <div class="flex items-baseline justify-between gap-2">
        <h2 class="text-sm font-black tracking-widest text-white">已录平码</h2>
        <span class="num text-[11px] text-slate-400">共 {{ records?.length ?? 0 }} 期</span>
      </div>

      <p v-if="pending" class="mt-3 text-[12px] text-slate-400">正在读取…</p>
      <p v-else-if="!records?.length" class="mt-3 text-[12px] text-slate-400">
        还没有平码记录。先粘贴上面的格式提交即可。
      </p>

      <div v-else class="mt-3 overflow-x-auto">
        <table class="w-full min-w-[520px] border-collapse text-[12px]">
          <thead>
            <tr class="text-left text-slate-400">
              <th class="border-b border-white/10 px-2 py-1.5 font-medium">期号</th>
              <th class="border-b border-white/10 px-2 py-1.5 font-medium">日期</th>
              <th class="border-b border-white/10 px-2 py-1.5 font-medium">平码（6 个）</th>
              <th class="border-b border-white/10 px-2 py-1.5 font-medium">特码</th>
              <th class="border-b border-white/10 px-2 py-1.5 font-medium">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in records" :key="row.id" class="text-slate-200">
              <td class="num border-b border-white/5 px-2 py-1.5 font-black">{{ row.period }}</td>
              <td class="num border-b border-white/5 px-2 py-1.5">{{ row.draw_date }}</td>
              <td class="border-b border-white/5 px-2 py-1.5">
                <span
                  v-for="n in row.numbers"
                  :key="n"
                  class="num mr-1 inline-block rounded border border-white/10 bg-white/[0.05] px-1.5 py-0.5"
                >{{ pad(n) }}</span>
              </td>
              <td class="num border-b border-white/5 px-2 py-1.5 font-black text-amber-200">
                {{ pad(row.special_number) }}
              </td>
              <td class="border-b border-white/5 px-2 py-1.5">
                <button
                  type="button"
                  class="text-[11px] text-rose-300/80 hover:text-rose-200 disabled:opacity-40"
                  :disabled="deletingId === row.id"
                  @click="removeRecord(row)"
                >
                  {{ deletingId === row.id ? '删除中…' : '删除' }}
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </GlassPanel>
  </div>
</template>
