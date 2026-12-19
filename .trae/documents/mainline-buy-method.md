# Context

用户需要新增全站 Tab「主线买入法」，页面只提供摇号生成、8 码展示和复制。选号必须独立采用“双极轮动过滤阵型”：严格排除 40–79 期死水区，极寒防守 2 个、活跃主攻 6 个，并支持 26–39 期温号兜底。现有五铁律推荐、推荐轮次和收益结算不能受影响。

# 实施方案

## 1. 独立算法与接口

- 新增 `backend/services/mainline.py`，实现纯函数 `generate_8_codes(omission_data, last_win_num=None)`，添加中文注释，不读取数据库、不使用随机数。
- 极寒池：遗漏 `>=80`，上期同肖（号码相差 12）或同尾优先，其余按遗漏降序、号码升序选 2 个。
- 活跃池：遗漏 `<=25`，按 `5–15 → 0–4 → 16–25` 分组选取 6 个；同组按号码升序，保证结果可复现。
- 两池依次使用 `25<d<40` 的剩余温号补足各自配额，全局去重；任何阶段都禁止 `40<=d<80`。
- 返回 `active_pool`、`extreme_pool`、`final_8_codes`，最终号码升序。合法号码总数不足 8 个时抛出明确 `ValueError`，接口返回 422，不以重复号或死水号凑数。
- 在 `backend/routers/lottery.py` 新增 `POST /api/mainline/generate`，复用 `require_vip` 和 `draws` 数据源，按现有自然日遗漏口径构造 1–49 输入，并自动把最新开奖特码作为 `last_win_num`。接口只读，不创建推荐轮次、不写设置、不参与结算。

## 2. 前端 Tab 与单功能页面

- 修改 `frontend/components/AppNav.vue`：桌面导航在「波浪买入法」后加入 `/mainline`；移动底栏同样增加 VIP 入口，沿用现有角色门控。
- 新增 `frontend/pages/mainline.vue`：仅保留标题、摇号按钮、8 个号码球和复制按钮。点击后才请求，展示加载/错误/空状态；号码以两位数字和顿号组成复制文本，复用现有 `navigator.clipboard.writeText` 与成功/失败反馈模式。
- 修改 `frontend/composables/useApi.ts`：新增主线结果类型及 `generateMainline()` 调用，不扩展旧 `RecommendResult` 或 `pattern_mode`。

## 3. 测试

- 新增 `backend/tests/test_mainline.py`，使用用户给定的 49 码样例和 `last_win_num=27` 验证完整结果。
- 覆盖 0、5、15、16、25、26、39、40、79、80 边界，同肖/同尾极寒优先、温号补位去重、合法候选不足、重复调用一致性。
- 增加接口测试：正常返回三字段、无开奖数据报错、严格过滤 40–79；确认不调用旧五铁律生成器。

# 验证

1. 运行 `test_mainline.py`，再运行 `test_pattern_modes.py`、`test_quick_entry.py`、`test_pnl.py` 完整回归。
2. 用真实开奖数据调用 `POST /api/mainline/generate`，核对 8 码、池配额、排序和死水区硬过滤。
3. 运行前端 Nuxt 构建；浏览器验证桌面和移动 Tab、VIP 可见性、摇号、复制及错误状态。
4. 检查现有「波浪买入法」输出与旧推荐回归，确认没有交叉影响。
