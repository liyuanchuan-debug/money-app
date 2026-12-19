# Context

用户不再需要独立「主线买入法」Tab，而是要求把刚实现的双极轮动算法直接用于现有「波浪买入法」8 码生成。保留原推荐页面、每注 5 元、推荐轮次、历史与 PnL；6/12/16 码模式不变。

# 实施方案

## 1. 撤销独立主线功能

- 删除 `frontend/pages/mainline.vue`，移除 `AppNav.vue` 桌面及移动端 `/mainline` 入口。
- 移除 `useApi.ts` 的 `MainlineResult` 与 `generateMainline()`。
- 删除 `lottery.py` 的 `POST /api/mainline/generate`，所有前端生成统一回到现有 `POST /api/recommend`。
- 保留 `services/mainline.py` 的 `generate_8_codes` 纯函数作为内部算法依赖，更新模块注释为波浪买入法双极轮动，不改算法本身。

## 2. 替换波浪 8 码规则引擎

- 在 `rule_engine.py` 的 8 码 `_select_pools()` 分支直接调用 `generate_8_codes(missing_days, latest_number)`，将结果映射为 `active_pool` 6 个与 `extreme_pool` 2 个；删除五铁律六阶段选择函数、旧池键和配额。
- 同步 `_pattern_priority_groups()`、理由生成和 8 码配置，保留现有 `defense` 平推结构、每注 5 元和最终升序。
- 8 码终检改为：必须完整 8 码、号码不重复、严格禁止 `40<=遗漏<80`；活跃池和极寒池数量必须为 6+2。移除 8 码旧同肖最多 2 个、同肖双温冷号替换及 `>=100` 剔除约束，且不影响其他模式的全局校验。
- 纯函数候选不足抛出的 `ValueError` 转为 `RuleEngineError`，由现有推荐路由返回 422；不再返回五铁律短票，也绝不以死水号或重复号补足。
- 更新 `rule_engine.py` 与 `lottery.py` 的市场判断、规则说明和回马枪状态，清除五铁律、动态热区、热尾、短票等旧文案。

## 3. 测试迁移

- `test_mainline.py` 保留给定 49 码样例、边界、同肖同尾、补位去重及候选不足等纯函数测试，删除独立主线 API 测试及无用 fixtures。
- `test_pattern_modes.py` 删除五铁律专属排序和冷号测试，新增波浪 8 码端到端双极轮动测试：样例号码、6+2、8 注 40 元、死水禁选、候选不足报错；保留 6/12/16 码原测试。
- `test_quick_entry.py` 将两个“不足历史返回短票”用例改为 422；新增旧 `/api/mainline/generate` 已下线的契约检查。

# 验证

1. 运行双极算法、模式、快捷录入、PnL 和权限回归，确认 6/12/16 码及结算不变。
2. 用真实开奖数据调用现有 `POST /api/recommend`，核对输出 `03、06、13、22、23、24、37、39`、每注 5 元及新规则文案。
3. 构建 Nuxt，浏览器验证 `/recommend` 原页面摇号生成和复制，确认导航无「主线买入法」、`/mainline` 不再可用。
4. 检查无 `/api/mainline`、`generateMainline` 或五铁律 8 码残留调用。
