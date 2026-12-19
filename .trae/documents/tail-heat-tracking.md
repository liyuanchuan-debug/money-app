# 尾数热度与同尾追踪图

## Context

现有“49码量化看盘”已有走势、号码遗漏、区间、偏离度和生肖五图。用户需要补充0–9尾数的近30期热度、当前最大遗漏及上期同尾高亮，以便在同一面板观察尾数形态。警报采用中性历史提示，不表达命中提升或追号建议。

## 实施方案

### 1. 扩展后端聚合，不新增接口

修改 `backend/services/analytics.py` 的 `market_overview_stats`，复用现有 `series`、`current_by_number` 和 `seen_by_number`：

- `tails`：固定按0–9返回，每项包含 `tail`、`recent_30`、`max_omission`、`max_omission_lower_bound`。
- 尾数号码只从01–49过滤，尾0为10、20、30、40；近30期频次为该尾所有号码开出次数之和。
- 最大遗漏取组内号码当前遗漏最大值；任一组员在样本内未出现时，沿用样本期数下界并标记 `max_omission_lower_bound=true`。
- `same_tail`：返回 `latest_number`、`tail`、`numbers`；取最新期特码尾数，号码升序且排除上期原号。例如14只返回04、24、34、44。
- `tail_window={requested:30, used:min(30,sample_size)}`；空数据返回 `tails=[]`、`same_tail=null`、`used=0`。
- 同步把相关注释和说明中的“五维”更新为“六维”，原 `/api/stats/market-overview` 路由保持不变。

### 2. 补齐前端类型

修改 `frontend/composables/useApi.ts`：

- 新增 `MarketTailStat`、`MarketSameTail` 类型。
- 在 `MarketOverview` 中加入 `tails`、`same_tail`、`tail_window`。

### 3. 新增第六张柱线混合图

修改 `frontend/components/QuantMarketBoard.vue`：

- 按现有 `CHART_KEYS / optionBuilders / elementFor` 模式注册 `tail` 图表，复用动态ECharts加载、resize、全屏和资源释放逻辑。
- X轴为0–9；左Y轴为近30期频次，红色柱；右Y轴为当前最大遗漏，蓝色折线，两个轴均从0开始。
- 最新期尾数使用独立强调色；tooltip展示频次、最大遗漏及“≥N期”下界语义。
- 新卡置于现有 `market-grid` 后通栏展示，保留原五图布局；图下以两位数chips高亮其他同尾号码。
- 使用 `role=status` 显示中性提示，例如“上期开出尾4，同尾 04、24、34、44 已高亮；仅为历史形态提示”。空数据不显示警报。
- 将加载文案等“五维”表述同步为“六维”，不修改选号引擎。

## 验证

1. 在 `backend/tests/test_analytics.py` 增加已知答案测试：序列 `[10,20,30,40,14]` 应得到尾0近30期4次、最大遗漏4期且非下界，同尾号码仅 `[4,24,34,44]`。
2. 补充空数据契约，并在真实200期HTTP测试中断言10个尾数、频次总和30、遗漏非负及同尾原号排除。
3. 运行看盘专项pytest及相关规则回归测试。
4. 执行Nuxt生产构建；浏览器验证双轴柱线图、最新尾高亮、chips与中性提示、tooltip下界、响应式布局及全屏resize，并确认控制台无新增错误。
