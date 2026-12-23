/**
 * 修复「移动端一打开推荐页就停在底部」。
 *
 * 成因：浏览器（尤其 iOS Safari / 微信内置）在刷新或从后台恢复页面时会还原上次滚动位置；
 * 推荐页票面、收益测算都是异步渲染的，页面高度在还原之后才变高，还原位置就被夹到最底部。
 *
 * 处理：关闭浏览器原生滚动恢复，并在应用挂载后把无 hash 的访问拉回顶部。
 * 站内前进/后退仍由 Nuxt 默认 scrollBehavior（savedPosition）管理，互不影响。
 */
export default defineNuxtPlugin((nuxtApp) => {
  if (import.meta.client && 'scrollRestoration' in history) {
    history.scrollRestoration = 'manual'
  }

  nuxtApp.hook('app:mounted', () => {
    if (import.meta.client === false) return
    if (window.location.hash) return
    requestAnimationFrame(() => {
      window.scrollTo({ top: 0, left: 0, behavior: 'auto' })
    })
  })
})
