<script setup lang="ts">
import type { ECharts, EChartsOption } from 'echarts'
import type { MarketOverview } from '~/composables/useApi'

type ChartKey = 'trend' | 'omission' | 'zones' | 'deviation' | 'zodiac' | 'tail'

const api = useApi()
const { data: market, pending, error, refresh } = await useAsyncData<MarketOverview>(
  'recommend-market-overview',
  () => api.marketOverview(200, 35),
)

const trendEl = ref<HTMLDivElement | null>(null)
const omissionEl = ref<HTMLDivElement | null>(null)
const zonesEl = ref<HTMLDivElement | null>(null)
const deviationEl = ref<HTMLDivElement | null>(null)
const zodiacEl = ref<HTMLDivElement | null>(null)
const tailEl = ref<HTMLDivElement | null>(null)
const rootEl = ref<HTMLElement | null>(null)
const chartError = ref('')
const isFullscreen = ref(false)
const fallbackFullscreen = ref(false)

const CHART_KEYS: ChartKey[] = ['trend', 'omission', 'zones', 'deviation', 'zodiac', 'tail']
const instances: Partial<Record<ChartKey, ECharts>> = {}
let echartsModule: typeof import('echarts') | null = null
let resizeObserver: ResizeObserver | null = null

const latestPeriod = computed(() => market.value?.trend.at(-1)?.period ?? null)
const pressureZones = computed(() =>
  (market.value?.zones ?? []).filter(row => row.is_pressure).map(row => row.label).join('、') || '—',
)
const supportZones = computed(() =>
  (market.value?.zones ?? []).filter(row => row.is_support).map(row => row.label).join('、') || '—',
)

/**
 * 区间连开统计（289 期 70–358 回测，指标为「上期该区开出 → 下期同区再开」）：
 *   01-12 26.67% / 13-24 35.37%(z+2.29) / 25-36 7.14%(z-3.02) / 37-49 21.33%
 * 25-36 开出后下期有 71.4% 落到 01-12 或 37-49 两端。仅作单挑偏好，不进票面。
 */
type ZoneKey = 'A' | 'B' | 'C' | 'D'
const ZONE_HINTS: Array<{ key: ZoneKey, label: string, keep: string, top: string, verdict: string }> = [
  { key: 'A', label: '01-12', keep: '26.7%', top: '持平（26.7%）', verdict: '均分' },
  { key: 'B', label: '13-24', keep: '35.4%', top: '续 13-24（35.4%）', verdict: '顺·可续' },
  { key: 'C', label: '25-36', keep: '7.1%', top: '37-49（39.3%）', verdict: '断·押两端' },
  { key: 'D', label: '37-49', keep: '21.3%', top: '13-24（29.3%）', verdict: '弱' },
]
function zoneKeyOf(n: number): ZoneKey {
  if (n <= 12) return 'A'
  if (n <= 24) return 'B'
  if (n <= 36) return 'C'
  return 'D'
}
const lastZoneRow = computed(() => {
  const n = market.value?.trend.at(-1)?.special_number
  if (typeof n !== 'number' || !Number.isFinite(n)) return null
  return ZONE_HINTS.find(row => row.key === zoneKeyOf(n)) ?? null
})

const axisStyle = {
  axisLine: { lineStyle: { color: 'rgba(148,163,184,.22)' } },
  axisTick: { show: false },
  axisLabel: { color: '#718096', fontSize: 10 },
  splitLine: { lineStyle: { color: 'rgba(148,163,184,.08)', type: 'dashed' as const } },
}

function baseOption(): EChartsOption {
  return {
    backgroundColor: 'transparent',
    animationDuration: 450,
    textStyle: { fontFamily: 'Inter, ui-sans-serif, system-ui, sans-serif' },
    tooltip: {
      backgroundColor: 'rgba(5,10,24,.96)',
      borderColor: 'rgba(45,212,191,.25)',
      textStyle: { color: '#e2e8f0', fontSize: 12 },
      extraCssText: 'box-shadow:0 12px 36px rgba(0,0,0,.45);border-radius:10px;',
    },
  }
}

function trendOption(): EChartsOption {
  const rows = market.value?.trend ?? []
  const values = rows.map(row => row.special_number)
  return {
    ...baseOption(),
    color: ['#2dd4bf', '#f8fafc'],
    legend: {
      top: 0,
      right: 4,
      itemWidth: 16,
      itemHeight: 8,
      textStyle: { color: '#94a3b8', fontSize: 10 },
      data: ['号码走势', '开奖点'],
    },
    grid: { left: 44, right: 20, top: 42, bottom: 62 },
    xAxis: {
      type: 'category',
      data: rows.map(row => `${row.period}期`),
      boundaryGap: true,
      ...axisStyle,
      splitLine: { show: false },
      axisLabel: { color: '#718096', fontSize: 10, hideOverlap: true },
    },
    yAxis: {
      type: 'value',
      min: 1,
      max: 49,
      interval: 8,
      name: '号码',
      nameTextStyle: { color: '#64748b', fontSize: 10 },
      ...axisStyle,
    },
    dataZoom: [
      { type: 'inside', throttle: 40, minSpan: 20 },
      {
        type: 'slider',
        height: 18,
        bottom: 12,
        borderColor: 'rgba(148,163,184,.12)',
        backgroundColor: 'rgba(15,23,42,.45)',
        fillerColor: 'rgba(45,212,191,.12)',
        handleStyle: { color: '#2dd4bf' },
        moveHandleStyle: { color: '#155e75' },
        textStyle: { color: '#64748b', fontSize: 9 },
        dataBackground: {
          lineStyle: { color: 'rgba(45,212,191,.25)' },
          areaStyle: { color: 'rgba(45,212,191,.06)' },
        },
      },
    ],
    series: [
      {
        name: '号码走势',
        type: 'line',
        data: values,
        showSymbol: false,
        smooth: 0.12,
        lineStyle: { width: 2, color: '#2dd4bf', shadowColor: 'rgba(45,212,191,.65)', shadowBlur: 10 },
        markArea: {
          silent: true,
          data: [
            [{ yAxis: 1, itemStyle: { color: 'rgba(59,130,246,.045)' } }, { yAxis: 15 }],
            [{ yAxis: 30, itemStyle: { color: 'rgba(244,63,94,.04)' } }, { yAxis: 49 }],
          ],
        },
        markLine: {
          silent: true,
          symbol: 'none',
          label: { color: '#64748b', fontSize: 9, formatter: '{b}' },
          lineStyle: { color: 'rgba(148,163,184,.16)', type: 'dashed' },
          data: [
            { yAxis: 15, name: '小号区上沿 15' },
            { yAxis: 30, name: '大号区下沿 30' },
          ],
        },
      },
      {
        name: '开奖点',
        type: 'scatter',
        data: values,
        symbolSize: 8,
        itemStyle: {
          color: '#ecfeff',
          borderColor: '#06b6d4',
          borderWidth: 2,
          shadowColor: '#22d3ee',
          shadowBlur: 9,
        },
        emphasis: { scale: 1.65 },
      },
    ],
    tooltip: {
      ...baseOption().tooltip,
      trigger: 'axis',
      axisPointer: { type: 'line', lineStyle: { color: 'rgba(45,212,191,.35)' } },
      formatter: (params: any) => {
        const index = params?.[0]?.dataIndex ?? 0
        const row = rows[index]
        return row ? `第 ${row.period} 期<br/>开奖日期：${row.draw_date}<br/>特码：<b>${String(row.special_number).padStart(2, '0')}</b>` : ''
      },
    },
  }
}

function omissionColor(value: number): string {
  if (value > 80) return '#24a8ff'
  if (value < 7) return '#fb365f'
  if (value >= 20 && value <= 35) return '#475569'
  return '#20d9c2'
}

function omissionOption(): EChartsOption {
  const rows = market.value?.numbers ?? []
  return {
    ...baseOption(),
    grid: { left: 38, right: 8, top: 22, bottom: 38 },
    xAxis: {
      type: 'category',
      data: rows.map(row => String(row.number).padStart(2, '0')),
      ...axisStyle,
      splitLine: { show: false },
      axisLabel: { color: '#64748b', fontSize: 8, interval: 3 },
    },
    yAxis: { type: 'value', min: 0, name: '期', nameTextStyle: { color: '#64748b' }, ...axisStyle },
    series: [{
      name: '当前遗漏',
      type: 'bar',
      data: rows.map(row => row.current_omission),
      barMaxWidth: 10,
      itemStyle: {
        borderRadius: [3, 3, 0, 0],
        color: (params: any) => omissionColor(Number(params.value)),
      },
      emphasis: { itemStyle: { shadowBlur: 12, shadowColor: 'rgba(45,212,191,.45)' } },
    }],
    tooltip: {
      ...baseOption().tooltip,
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      formatter: (params: any) => {
        const index = params?.[0]?.dataIndex ?? 0
        const row = rows[index]
        if (!row) return ''
        const omission = row.seen ? `${row.current_omission} 期` : `≥ ${row.current_omission} 期（样本内未出）`
        return `号码 <b>${String(row.number).padStart(2, '0')}</b><br/>当前遗漏：${omission}<br/>样本开出：${row.appearances} 次`
      },
    },
  }
}

function zonesOption(): EChartsOption {
  const rows = market.value?.zones ?? []
  return {
    ...baseOption(),
    grid: { left: 38, right: 12, top: 22, bottom: 34 },
    xAxis: { type: 'category', data: rows.map(row => row.label), ...axisStyle, splitLine: { show: false } },
    yAxis: { type: 'value', min: 0, minInterval: 1, ...axisStyle },
    series: [{
      name: '近30期开出次数',
      type: 'bar',
      data: rows.map(row => row.count),
      barWidth: '48%',
      label: { show: true, position: 'top', color: '#cbd5e1', fontSize: 11 },
      itemStyle: {
        borderRadius: [5, 5, 0, 0],
        color: (params: any) => {
          const row = rows[params.dataIndex]
          if (row?.is_pressure) return '#fb365f'
          if (row?.is_support) return '#34d399'
          return '#8b5cf6'
        },
      },
    }],
    tooltip: {
      ...baseOption().tooltip,
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      formatter: (params: any) => {
        const row = rows[params?.[0]?.dataIndex ?? 0]
        if (!row) return ''
        const state = row.is_pressure ? '压力位（样本高频）' : row.is_support ? '支撑位（样本低频）' : '中间区间'
        return `${row.label} 区间<br/>开出：<b>${row.count}</b> 次<br/>${state}`
      },
    },
  }
}

function deviationOption(): EChartsOption {
  const rows = (market.value?.numbers ?? []).filter(row => row.deviation != null)
  return {
    ...baseOption(),
    grid: { left: 40, right: 12, top: 22, bottom: 36 },
    xAxis: { type: 'value', min: 1, max: 49, interval: 8, name: '号码', nameTextStyle: { color: '#64748b' }, ...axisStyle },
    yAxis: { type: 'value', min: 0, name: '倍', nameTextStyle: { color: '#64748b' }, ...axisStyle },
    series: [{
      name: '遗漏偏离度',
      type: 'scatter',
      data: rows.map(row => [row.number, row.deviation, row.current_omission, row.average_omission]),
      symbolSize: (value: any) => Math.min(24, 8 + Math.sqrt(Number(value[2])) * 1.35),
      itemStyle: {
        opacity: 0.88,
        borderColor: 'rgba(255,255,255,.35)',
        borderWidth: 1,
        color: (params: any) => {
          const value = Number(params.value[1])
          if (value > 3) return '#24a8ff'
          if (value < 0.5) return '#fb365f'
          return '#a78bfa'
        },
      },
      markLine: {
        silent: true,
        symbol: 'none',
        lineStyle: { type: 'dashed', color: 'rgba(148,163,184,.25)' },
        label: { color: '#94a3b8', fontSize: 9 },
        data: [{ yAxis: 3, name: '3倍' }, { yAxis: 0.5, name: '0.5倍' }],
      },
    }],
    tooltip: {
      ...baseOption().tooltip,
      formatter: (params: any) => {
        const value = params.value
        return `号码 <b>${String(value[0]).padStart(2, '0')}</b><br/>偏离度：<b>${Number(value[1]).toFixed(2)} 倍</b><br/>当前遗漏：${value[2]} 期<br/>历史平均：${Number(value[3]).toFixed(2)} 期`
      },
    },
  }
}

function zodiacOption(): EChartsOption {
  const rows = market.value?.zodiacs ?? []
  return {
    ...baseOption(),
    color: ['#22d3ee', '#c084fc'],
    legend: {
      bottom: 0,
      left: 'center',
      itemWidth: 14,
      itemHeight: 7,
      textStyle: { color: '#94a3b8', fontSize: 10 },
    },
    radar: {
      center: ['50%', '47%'],
      radius: '67%',
      splitNumber: 4,
      indicator: rows.map(row => ({
        name: row.zodiac_label,
        max: Math.max(5, row.recent_10, row.recent_30),
      })),
      axisName: { color: '#94a3b8', fontSize: 10 },
      axisLine: { lineStyle: { color: 'rgba(148,163,184,.16)' } },
      splitLine: { lineStyle: { color: 'rgba(148,163,184,.12)' } },
      splitArea: { areaStyle: { color: ['rgba(15,23,42,.08)', 'rgba(45,212,191,.025)'] } },
    },
    series: [{
      name: '生肖频次',
      type: 'radar',
      data: [
        {
          name: '近10期',
          value: rows.map(row => row.recent_10),
          lineStyle: { width: 2 },
          areaStyle: { color: 'rgba(34,211,238,.16)' },
          symbolSize: 4,
        },
        {
          name: '近30期',
          value: rows.map(row => row.recent_30),
          lineStyle: { width: 2 },
          areaStyle: { color: 'rgba(192,132,252,.10)' },
          symbolSize: 4,
        },
      ],
    }],
    tooltip: {
      ...baseOption().tooltip,
      formatter: (params: any) => {
        const row = rows.find(item => item.zodiac_label === params.name)
        if (!row) return params.name
        const omission = row.max_omission == null ? '—' : `${row.max_omission_lower_bound ? '≥ ' : ''}${row.max_omission} 期`
        return `${row.zodiac_label}肖<br/>近10期：<b>${row.recent_10}</b> 次<br/>近30期：<b>${row.recent_30}</b> 次<br/>当前最大遗漏：${omission}`
      },
    },
  }
}

function tailOption(): EChartsOption {
  const rows = market.value?.tails ?? []
  const latestTail = market.value?.same_tail?.tail ?? null
  return {
    ...baseOption(),
    color: ['#fb365f', '#24a8ff'],
    legend: {
      top: 0,
      right: 4,
      itemWidth: 16,
      itemHeight: 8,
      textStyle: { color: '#94a3b8', fontSize: 10 },
      data: ['近30期频次', '尾数最大遗漏'],
    },
    grid: { left: 44, right: 52, top: 48, bottom: 38 },
    xAxis: {
      type: 'category',
      data: rows.map(row => String(row.tail)),
      ...axisStyle,
      splitLine: { show: false },
    },
    yAxis: [
      {
        type: 'value',
        min: 0,
        minInterval: 1,
        name: '频次',
        nameTextStyle: { color: '#64748b', fontSize: 10 },
        ...axisStyle,
      },
      {
        type: 'value',
        min: 0,
        minInterval: 1,
        name: '最大遗漏',
        nameTextStyle: { color: '#64748b', fontSize: 10 },
        ...axisStyle,
        splitLine: { show: false },
      },
    ],
    series: [
      {
        name: '近30期频次',
        type: 'bar',
        data: rows.map(row => ({
          value: row.recent_30,
          itemStyle: {
            color: row.tail === latestTail ? '#facc15' : '#fb365f',
            borderRadius: [4, 4, 0, 0],
          },
        })),
        barMaxWidth: 32,
        label: { show: true, position: 'top', color: '#cbd5e1', fontSize: 10 },
      },
      {
        name: '尾数最大遗漏',
        type: 'line',
        yAxisIndex: 1,
        data: rows.map(row => ({
          value: row.max_omission,
          symbolSize: row.tail === latestTail ? 12 : 7,
          itemStyle: { color: row.tail === latestTail ? '#facc15' : '#24a8ff' },
        })),
        lineStyle: { width: 2, color: '#24a8ff' },
        itemStyle: { color: '#24a8ff' },
      },
    ],
    tooltip: {
      ...baseOption().tooltip,
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      formatter: (params: any) => {
        const row = rows[params?.[0]?.dataIndex ?? 0]
        if (!row) return ''
        const omission = `${row.max_omission_lower_bound ? '≥ ' : ''}${row.max_omission} 期`
        const highlight = row.tail === latestTail ? '<br/>上期同尾已高亮' : ''
        return `尾数 <b>${row.tail}</b><br/>近30期：<b>${row.recent_30}</b> 次<br/>当前最大遗漏：<b>${omission}</b>${highlight}`
      },
    },
  }
}

const optionBuilders: Record<ChartKey, () => EChartsOption> = {
  trend: trendOption,
  omission: omissionOption,
  zones: zonesOption,
  deviation: deviationOption,
  zodiac: zodiacOption,
  tail: tailOption,
}

function elementFor(key: ChartKey): HTMLDivElement | null {
  return {
    trend: trendEl.value,
    omission: omissionEl.value,
    zones: zonesEl.value,
    deviation: deviationEl.value,
    zodiac: zodiacEl.value,
    tail: tailEl.value,
  }[key]
}

function renderCharts() {
  if (!echartsModule) return
  for (const key of CHART_KEYS) {
    const element = elementFor(key)
    if (!element) continue
    const chart = instances[key] ?? echartsModule.init(element, undefined, { renderer: 'canvas' })
    instances[key] = chart
    chart.setOption(optionBuilders[key](), true)
  }
}

function resizeCharts() {
  for (const chart of Object.values(instances)) chart?.resize()
}

function syncFullscreenState() {
  if (document.fullscreenElement) fallbackFullscreen.value = false
  isFullscreen.value = Boolean(document.fullscreenElement) || fallbackFullscreen.value
  nextTick(() => requestAnimationFrame(resizeCharts))
}

async function toggleFullscreen() {
  if (document.fullscreenElement) {
    await document.exitFullscreen()
    return
  }
  if (fallbackFullscreen.value) {
    fallbackFullscreen.value = false
    syncFullscreenState()
    return
  }
  let requestTimer: number | undefined
  try {
    const root = rootEl.value
    if (!root?.requestFullscreen) throw new Error('Fullscreen API unavailable')
    await Promise.race([
      root.requestFullscreen(),
      new Promise<never>((_, reject) => {
        requestTimer = window.setTimeout(() => reject(new Error('Fullscreen request timed out')), 1200)
      }),
    ])
    syncFullscreenState()
  } catch {
    // 不支持、拒绝或一直未响应 Fullscreen API 时，使用等价的固定定位全屏。
    fallbackFullscreen.value = true
    syncFullscreenState()
  } finally {
    window.clearTimeout(requestTimer)
  }
}

function onFullscreenKeydown(event: KeyboardEvent) {
  if (event.key === 'Escape' && fallbackFullscreen.value) {
    fallbackFullscreen.value = false
    syncFullscreenState()
  }
}

watch(market, renderCharts)

onMounted(async () => {
  try {
    echartsModule = await import('echarts')
    renderCharts()
    if (rootEl.value && typeof ResizeObserver !== 'undefined') {
      resizeObserver = new ResizeObserver(resizeCharts)
      resizeObserver.observe(rootEl.value)
    }
    window.addEventListener('resize', resizeCharts, { passive: true })
    document.addEventListener('fullscreenchange', syncFullscreenState)
    window.addEventListener('keydown', onFullscreenKeydown)
  } catch {
    chartError.value = '图表引擎加载失败，请刷新重试。'
  }
})

onBeforeUnmount(() => {
  resizeObserver?.disconnect()
  window.removeEventListener('resize', resizeCharts)
  document.removeEventListener('fullscreenchange', syncFullscreenState)
  window.removeEventListener('keydown', onFullscreenKeydown)
  for (const chart of Object.values(instances)) chart?.dispose()
})
</script>

<template>
  <GlassPanel padding="lg" rounded="3xl" class="min-w-0 overflow-hidden">
    <div
      ref="rootEl"
      class="market-board-root space-y-4"
      :class="{ 'market-fallback-fullscreen': fallbackFullscreen }"
    >
      <header class="flex flex-wrap items-start justify-between gap-3">
        <div class="space-y-1.5">
          <div class="flex flex-wrap items-center gap-2">
            <h2 class="text-lg font-medium text-white">49码量化看盘</h2>
            <span class="rounded-md border border-aqua-300/20 bg-aqua-300/10 px-2 py-0.5 font-mono text-[9px] tracking-[.18em] text-aqua-200">
              MARKET MATRIX
            </span>
          </div>
          <p class="text-xs leading-relaxed text-slate-500">
            将01–49视作49个交易标的，观察号码震荡、遗漏温度、区间强弱、偏离振幅、生肖轮动与尾数追踪。
          </p>
        </div>
        <div class="flex flex-wrap gap-2 text-[10px]">
          <GlassButton size="sm" variant="ghost" :aria-pressed="isFullscreen" @click="toggleFullscreen">
            {{ isFullscreen ? '退出全屏' : '全屏看盘' }}
          </GlassButton>
          <span class="rounded-lg border border-white/10 bg-white/5 px-2.5 py-1.5 text-slate-300">
            最新 {{ latestPeriod ? `第 ${latestPeriod} 期` : '—' }}
          </span>
          <span class="rounded-lg border border-white/10 bg-white/5 px-2.5 py-1.5 text-slate-300">
            样本 {{ market?.sample_size ?? 0 }} 期
          </span>
        </div>
      </header>

      <div v-if="error || chartError" class="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-rose-400/20 bg-rose-400/10 px-3 py-2.5 text-xs text-rose-200" role="alert">
        <span>{{ chartError || '看盘数据读取失败，请稍后重试。' }}</span>
        <GlassButton size="sm" variant="ghost" @click="refresh()">重新加载</GlassButton>
      </div>

      <div class="market-grid">
        <section class="chart-card trend-card">
          <div class="chart-heading">
            <div>
              <span class="chart-index">01 / TREND</span>
              <h3>号码散点折线走势</h3>
            </div>
            <span class="chart-unit">1–49</span>
          </div>
          <div ref="trendEl" class="trend-chart" role="img" aria-label="按期数连接的特码散点折线走势图" />
          <div class="chart-foot flex flex-wrap gap-x-4 gap-y-1">
            <span><i class="bg-blue-400" />小号区 01–15</span>
            <span><i class="bg-rose-400" />大号区 30–49</span>
            <span class="ml-auto text-slate-600">拖动底部滑块缩放</span>
          </div>
        </section>

        <div class="market-side">
          <section class="chart-card">
            <div class="chart-heading">
              <div><span class="chart-index">02 / OMISSION</span><h3>遗漏天数热力柱</h3></div>
              <span class="chart-unit">单位：期</span>
            </div>
            <div ref="omissionEl" class="side-chart" role="img" aria-label="01到49号码当前遗漏柱状图" />
            <div class="chart-foot justify-between">
              <span><i class="bg-[#fb365f]" />&lt;7 极热</span>
              <span><i class="bg-[#475569]" />20–35 死温</span>
              <span><i class="bg-[#24a8ff]" />&gt;80 极寒</span>
            </div>
          </section>

          <section class="chart-card">
            <div class="chart-heading">
              <div><span class="chart-index">03 / SECTOR</span><h3>区间支撑与压力</h3></div>
              <span class="chart-unit">近30期</span>
            </div>
            <div ref="zonesEl" class="side-chart" role="img" aria-label="四个号码区间近30期频次柱状图" />
            <div class="chart-foot flex-col items-start gap-0.5">
              <span class="text-rose-300">压力：{{ pressureZones }}</span>
              <span class="text-emerald-300">支撑：{{ supportZones }}</span>
            </div>

            <!-- 连开提示：按上期开奖号所在区给一条明确动作 -->
            <div
              v-if="lastZoneRow"
              class="mx-3.5 mb-2 rounded-lg border px-2.5 py-2 text-[11px] leading-relaxed"
              :class="lastZoneRow.key === 'C'
                ? 'border-rose-400/40 bg-rose-500/10 text-rose-100'
                : lastZoneRow.key === 'B'
                  ? 'border-emerald-400/40 bg-emerald-500/10 text-emerald-100'
                  : 'border-white/10 bg-white/[0.04] text-slate-400'"
            >
              <span class="font-black">上期开在 {{ lastZoneRow.label }}</span>
              <span class="ml-1.5">连开率 {{ lastZoneRow.keep }} → 下期最高 {{ lastZoneRow.top }}</span>
              <span v-if="lastZoneRow.key === 'C'" class="ml-1.5 font-black">断：71.4% 落 01-12 / 37-49 两端，别续 25-36</span>
              <span v-else-if="lastZoneRow.key === 'B'" class="ml-1.5 font-black">顺：可续 13-24（基准 24.5%）</span>
              <span v-else class="ml-1.5">均分，无区间偏好</span>
            </div>

            <!-- 连开概率 / 下期概率小表（只读） -->
            <div class="mx-3.5 mb-3.5 overflow-hidden rounded-lg border border-white/10">
              <div class="grid grid-cols-[52px_52px_1fr_60px] gap-x-1 bg-white/[0.05] px-2 py-1 text-[10px] font-black text-slate-400">
                <span>上期区</span><span>连开率</span><span>下期最高</span><span>判定</span>
              </div>
              <div
                v-for="row in ZONE_HINTS"
                :key="row.key"
                class="grid grid-cols-[52px_52px_1fr_60px] items-center gap-x-1 border-t border-white/5 px-2 py-1 text-[10px]"
                :class="[
                  row.key === lastZoneRow?.key ? 'bg-white/[0.06]' : '',
                  row.key === 'C' ? 'text-rose-200' : row.key === 'B' ? 'text-emerald-200' : 'text-slate-400',
                ]"
              >
                <span class="num font-black">{{ row.label }}</span>
                <span class="num">{{ row.keep }}</span>
                <span class="truncate">{{ row.top }}</span>
                <span class="font-black">{{ row.verdict }}</span>
              </div>
              <p class="border-t border-white/5 px-2 py-1 text-[9px] leading-relaxed text-slate-500">
                289 期（70–358）回测；4 区 × 2 类检验存在多重比较，25-36 仅 4 次连开。
                只作单挑时的区间偏好，不改票面、不加注。
              </p>
            </div>
          </section>

          <section class="chart-card">
            <div class="chart-heading">
              <div><span class="chart-index">04 / DEVIATION</span><h3>遗漏偏离度气泡</h3></div>
              <span class="chart-unit">当前 / 均值</span>
            </div>
            <div ref="deviationEl" class="side-chart" role="img" aria-label="各号码当前遗漏与历史平均遗漏偏离度气泡图" />
            <div class="chart-foot justify-between">
              <span><i class="bg-[#fb365f]" />&lt;0.5 超买点</span>
              <span><i class="bg-[#24a8ff]" />&gt;3 超跌点</span>
            </div>
          </section>

          <section class="chart-card">
            <div class="chart-heading">
              <div><span class="chart-index">05 / ZODIAC</span><h3>生肖板块雷达</h3></div>
              <span class="chart-unit">10 / 30期</span>
            </div>
            <div ref="zodiacEl" class="side-chart" role="img" aria-label="十二生肖近10期与30期出现频次雷达图" />
            <div class="chart-foot justify-center text-slate-600">悬停查看各生肖当前最大遗漏</div>
          </section>
        </div>
      </div>

      <section class="chart-card">
        <div class="chart-heading">
          <div><span class="chart-index">06 / TAIL</span><h3>尾数热度与同尾追踪图</h3></div>
          <span class="chart-unit">近30期 / 当前遗漏</span>
        </div>
        <div ref="tailEl" class="tail-chart" role="img" aria-label="0到9尾数近30期频次柱状图与当前最大遗漏折线图" />
        <div class="chart-foot flex flex-wrap gap-x-4 gap-y-1">
          <span><i class="bg-[#fb365f]" />近30期频次</span>
          <span><i class="bg-[#24a8ff]" />尾数最大遗漏</span>
          <span><i class="bg-[#facc15]" />上期同尾</span>
        </div>
        <div
          v-if="market?.same_tail"
          class="mx-3.5 mb-3.5 flex flex-wrap items-center gap-2 rounded-xl border border-amber-300/20 bg-amber-300/5 px-3 py-2.5 text-[11px] text-amber-100"
          role="status"
        >
          <span>上期开出尾{{ market.same_tail.tail }}，同尾</span>
          <span
            v-for="number in market.same_tail.numbers"
            :key="number"
            class="rounded-md border border-amber-300/35 bg-amber-300/15 px-2 py-1 font-mono font-semibold text-amber-200"
          >{{ String(number).padStart(2, '0') }}</span>
          <span>已高亮；仅为历史形态提示。</span>
        </div>
      </section>

      <div v-if="pending" class="text-xs text-slate-500" role="status">正在计算六维样本指标…</div>
      <p class="border-t border-white/5 pt-3 text-[10px] leading-relaxed text-slate-600">
        {{ market?.scope || '本池样本' }}；遗漏按开奖期数计。压力/支撑、超买/超跌仅为技术形态标签，不代表真实概率，也不构成变盘或命中承诺。
      </p>
    </div>
  </GlassPanel>
</template>

<style scoped>
.market-grid {
  display: grid;
  min-width: 0;
  gap: 12px;
}

.market-side {
  display: grid;
  min-width: 0;
  gap: 12px;
}

.chart-card {
  min-width: 0;
  overflow: hidden;
  border: 1px solid rgba(148, 163, 184, .11);
  border-radius: 16px;
  background:
    radial-gradient(circle at 15% 0%, rgba(45, 212, 191, .045), transparent 42%),
    rgba(3, 8, 20, .68);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, .025), 0 14px 34px rgba(0, 0, 0, .12);
}

.chart-heading {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
  padding: 12px 14px 0;
}

.chart-heading h3 {
  margin-top: 2px;
  color: #dbe7f3;
  font-size: 12px;
  font-weight: 500;
}

.chart-index {
  display: block;
  color: #3f7380;
  font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  font-size: 8px;
  letter-spacing: .15em;
}

.chart-unit {
  flex-shrink: 0;
  padding-top: 6px;
  color: #526275;
  font-size: 9px;
}

.trend-chart {
  width: 100%;
  height: 410px;
}

.side-chart {
  width: 100%;
  height: 210px;
}

.tail-chart {
  width: 100%;
  height: 280px;
}

.chart-foot {
  display: flex;
  min-height: 30px;
  align-items: center;
  gap: 8px;
  padding: 0 14px 10px;
  color: #718096;
  font-size: 9px;
}

.chart-foot span {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.chart-foot i {
  display: inline-block;
  width: 5px;
  height: 5px;
  border-radius: 999px;
  box-shadow: 0 0 7px currentColor;
}

.market-board-root:fullscreen,
.market-board-root.market-fallback-fullscreen {
  box-sizing: border-box;
  min-width: 100vw;
  min-height: 100vh;
  overflow: auto;
  padding: clamp(12px, 2vw, 28px);
  background:
    radial-gradient(circle at 18% 0%, rgba(34, 211, 238, .08), transparent 34%),
    radial-gradient(circle at 88% 100%, rgba(139, 92, 246, .08), transparent 38%),
    #020617;
}

.market-board-root.market-fallback-fullscreen {
  position: fixed;
  inset: 0;
  z-index: 100;
}

@media (min-width: 1024px) {
  .market-board-root:fullscreen .market-grid,
  .market-board-root.market-fallback-fullscreen .market-grid {
    grid-template-columns: minmax(0, 1.25fr) minmax(520px, 1fr);
  }

  .market-board-root:fullscreen .trend-chart,
  .market-board-root.market-fallback-fullscreen .trend-chart {
    height: calc(100vh - 220px);
    min-height: 520px;
  }

  .market-board-root:fullscreen .side-chart,
  .market-board-root.market-fallback-fullscreen .side-chart {
    height: calc((100vh - 310px) / 2);
    min-height: 210px;
  }

  .market-board-root:fullscreen .tail-chart,
  .market-board-root.market-fallback-fullscreen .tail-chart {
    height: 320px;
  }
}

@media (min-width: 640px) {
  .market-side {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (min-width: 1280px) {
  .market-grid {
    grid-template-columns: minmax(0, 1.08fr) minmax(0, 1fr);
  }

  .trend-chart {
    height: 548px;
  }
}
</style>
