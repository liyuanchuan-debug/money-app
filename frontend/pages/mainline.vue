<script setup lang="ts">
import type { MainlineResult } from '~/composables/useApi'

definePageMeta({ role: 'VIP' })

const api = useApi()
const result = ref<MainlineResult | null>(null)
const generating = ref(false)
const errorMessage = ref('')
const copyState = ref<'success' | 'error' | ''>('')

const codes = computed(() => result.value?.final_8_codes ?? [])
const copyText = computed(() => codes.value.map(formatCode).join('、'))

function formatCode(value: number): string {
  return String(value).padStart(2, '0')
}

async function generate() {
  if (generating.value) return
  generating.value = true
  result.value = null
  errorMessage.value = ''
  copyState.value = ''
  try {
    result.value = await api.generateMainline()
  } catch (error: unknown) {
    const requestError = error as { data?: { detail?: string }, message?: string }
    errorMessage.value = requestError.data?.detail || requestError.message || '摇号失败，请稍后重试'
  } finally {
    generating.value = false
  }
}

async function copyCodes() {
  if (!copyText.value || generating.value) return
  try {
    await navigator.clipboard.writeText(copyText.value)
    copyState.value = 'success'
  } catch {
    copyState.value = 'error'
  }
}

useHead({ title: '主线买入法 · 四叶沙盘' })
</script>

<template>
  <main class="relative px-5 py-10 text-slate-100 sm:py-14">
    <div class="mx-auto flex w-full max-w-3xl flex-col gap-7">
      <header class="flex flex-wrap items-start justify-between gap-4">
        <div class="space-y-2.5">
          <div>
            <BrandMark size="sm" />
          </div>
          <h1 class="text-gradient text-3xl font-semibold tracking-tight sm:text-4xl">
            主线买入法
          </h1>
          <p class="max-w-xl text-sm leading-relaxed text-slate-400">
            根据活跃与极寒号码生成一组 8 码候选结果。点击摇号后，按最新遗漏数据重新计算。
          </p>
        </div>
        <AppNav />
      </header>

      <GlassPanel variant="strong" padding="lg" rounded="3xl" glow tone="aqua">
        <div class="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h2 class="text-lg font-medium text-white">主线 8 码</h2>
            <p class="mt-1 text-xs text-slate-500">每次点击按最新开奖数据重新计算</p>
          </div>
          <GlassButton
            variant="primary"
            size="lg"
            class="min-h-[48px] w-full sm:w-auto"
            :loading="generating"
            :disabled="generating"
            @click="generate"
          >
            {{ generating ? '摇号中…' : '摇号' }}
          </GlassButton>
        </div>

        <hr class="glass-hairline my-6">

        <div aria-live="polite">
          <div v-if="generating" class="space-y-5 text-center">
            <div class="grid grid-cols-4 justify-items-center gap-4 sm:grid-cols-8">
              <SpecialBall
                v-for="index in 8"
                :key="index"
                :number="null"
                size="md"
                tone="aqua"
                rolling
              />
            </div>
            <p class="text-sm text-slate-400">正在生成主线号码…</p>
          </div>

          <p
            v-else-if="errorMessage"
            class="rounded-2xl border border-bloom-400/40 bg-bloom-400/10 px-4 py-3 text-sm text-bloom-200"
            role="alert"
          >
            {{ errorMessage }}
          </p>

          <div v-else-if="!result" class="py-6 text-center">
            <SpecialBall :number="null" size="lg" tone="aqua" />
            <p class="mt-3 text-sm text-slate-500">尚未生成号码，点击上方“摇号”开始。</p>
          </div>

          <p v-else-if="!codes.length" class="py-6 text-center text-sm text-slate-500">
            本次没有生成号码，请重新摇号。
          </p>

          <div v-else class="space-y-6">
            <div class="grid grid-cols-4 justify-items-center gap-x-3 gap-y-5 sm:grid-cols-8" aria-label="主线 8 码结果">
              <SpecialBall
                v-for="(number, index) in codes"
                :key="`${number}-${index}`"
                :number="number"
                size="md"
                tone="aqua"
              />
            </div>

            <div class="flex flex-col items-center gap-2">
              <GlassButton
                variant="glass"
                class="min-w-28"
                :disabled="generating"
                @click="copyCodes"
              >
                {{ copyState === 'success' ? '已复制' : '复制号码' }}
              </GlassButton>
              <p v-if="copyState === 'success'" class="text-xs text-aqua-300">
                已复制：{{ copyText }}
              </p>
              <p v-else-if="copyState === 'error'" class="text-xs text-bloom-300" role="alert">
                复制失败，请手动记录上方号码。
              </p>
            </div>
          </div>
        </div>
      </GlassPanel>
    </div>
  </main>
</template>
