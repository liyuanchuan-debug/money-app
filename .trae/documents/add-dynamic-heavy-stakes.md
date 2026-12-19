# 财富密码增加动态重炮加注

## Context

现有 8/12/16/24 码双极轮动均为每注 5 元平推，缺少对高题材联动号码的独立加仓表达。此次在不改变 `QuantLotterySelector` 的平推号码、顺序和死水禁选规则之上，增加四类动态重炮，并让最终金额、复制投注单及 PnL 使用同一份合计金额。

用户已确认：某类在当前平推票中没有合格号码时宁缺毋滥，不为凑满 4 个修改平推票或放宽标准。金额以实战单为准：绝杀主攻、极寒接力各额外 10 元，同尾奇兵、明牌妖王各额外 5 元。

## Implementation

### 1. 后端动态筛选与金额合并

在 [rule_engine.py](file:///d:/myproject/wave-money/backend/services/rule_engine.py) 的 `generate_recommendation()` 内、取得 `selection["final_codes"]` 后新增纯函数 `_select_heavy_picks()`：

- 所有候选必须属于当前 `final_codes`，按下列顺序全局去重；缺槽直接跳过。
- **绝杀主攻 +10**：活跃区且遗漏 5–15 天；用 `latest_number + previous_numbers[:5]` 和 `zodiac_map` 统计近 6 期生肖频次，只取频次至少 2 次的主线生肖，按生肖频次降序、遗漏接近 10 天、号码升序选 1 个。
- **极寒接力 +10**：遗漏 >=80 天且与上期同肖或同尾；同肖优先于同尾，再按遗漏降序、号码升序选 1 个。
- **同尾奇兵 +5**：遗漏 26–39 天且与上期同尾；优先接近 37 天，再按号码升序选 1 个。
- **明牌妖王 +5**：当前平推票内遗漏最大且 >=80 天；若该号已被前面的重炮占用则留空，不选“第二冷”冒充全场最冷。
- 原 `picks` 保持 `role=defense`，增加 `heavy_label`、`base_amount=5`、`add_amount`，最终 `amount=5+add_amount`；推荐理由追加对应题材。
- 返回 `heavy_picks`，每项含号码、类别、生肖、基础金额、加注金额、合计金额和理由；返回完整 `heavy_copy_text`，分别列出基础平推、额外加注、加注小计与总成本。
- `ai_context` 同步使用最终金额并附重炮清单。

### 2. 路由、复制与 PnL

在 [lottery.py](file:///d:/myproject/wave-money/backend/routers/lottery.py) 的 `picks_out` 映射中透传重炮字段，并输出 `heavy_picks/heavy_copy_text`。

- 继续复用 `build_copy_text()`，按最终金额分组，避免加注重复计算。
- `staked_total`、快照和收益结算继续取最终 `pick.amount`；PnL 无需另加一套成本逻辑。
- 阵型说明从统一“每码 5 元”改为“基础平推 + 重炮加注 + 总成本”。

### 3. 前端展示与复制

在 [useApi.ts](file:///d:/myproject/wave-money/frontend/composables/useApi.ts) 扩展 `Pick`、`RecommendResult` 和重炮项类型。

在 [recommend.vue](file:///d:/myproject/wave-money/frontend/pages/recommend.vue)：

- 平推区显示基础 5 元、重炮加注合计与总成本，不再用第一注金额冒充全部注码金额。
- 为重炮号码显示类别、`+N 元` 和合计金额；增加“重炮加注”清单及“复制重炮单”按钮。
- 重炮复制内容随用户自定义勾选同步，未勾选的号码不得出现在重炮单中。
- 原复制按钮仍复制最终合计金额，AI 数据复制保持兼容。

### 4. 回归测试

更新 [test_pattern_modes.py](file:///d:/myproject/wave-money/backend/tests/test_pattern_modes.py)、[test_quick_entry.py](file:///d:/myproject/wave-money/backend/tests/test_quick_entry.py) 和 [test_pnl.py](file:///d:/myproject/wave-money/backend/tests/test_pnl.py)：

- 用 `last=27`、样例遗漏及近期 `02/14` 主线历史验证四类动态选择、全局去重、缺槽留空及 29 不在平推时绝不加注。
- 验证重炮注最终为 15/15/10/10 元，非重炮仍为 5 元，总成本 = `模式数×5 + 实际加注小计`。
- 验证完整投注串和重炮单金额一致，重炮命中时 PnL 按合计金额派彩。
- 跑相关后端回归、权限回归和 `npm run build`；浏览器切换 16 码，检查重炮展示、复制内容、总金额与页面无旧金额文案。

## Expected sample

按当前给定样例及近期蛇生肖主线历史，29 不在平推票中，因此不会硬加 29；明牌妖王应在实际平推票内重新选择（样例为遗漏 125 天的 37）。若某期主线频次或其他题材条件不足，对应槽位留空。
