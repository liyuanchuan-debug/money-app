# Context

当前推荐链路由 DeepSeek 先分档、Python 再补位和终检，两套分配顺序会互相挤占候选号码，已真实出现 `defense 无法填充` 并触发连续 5 次无效重试。用户已确认改为纯后端 Python：选号、档位、金额和理由均由本系统确定性生成，不再调用大模型。

目标是保留现有前端、推荐落库、快捷录入和盈亏契约，同时做到同输入同结果、无网络依赖、无 AI 重试，并继续严格执行 6 码规则及 8/12/16 码四象限配额。

## 实施方案

### 1. 建立唯一的本地规则引擎

新建 `backend/services/rule_engine.py`，迁移并复用 `deepseek.py` 中的确定性部分：`PATTERN_CONFIG`、遗漏区间、四象限候选排序、ABA 优先、同肖上限、金额配置、终检和 `build_pattern_payload`。

提供同步 `generate_recommendation(...)` 入口，直接返回现有 `picks / formation / market_judgment` 结构；不使用随机数、网络或当前时间参与选号。删除提示词、API Key、HTTP 调用及 AI 重试逻辑，避免形成两套平行规则。

### 2. 用确定性约束分配取代 AI 解析和贪心补位

- 6 码按现有主攻、中坚、防守及极寒/浅温/深水约束建立类型化槽位。
- 8/12/16 码分别严格执行 2/2/2/2、4/3/3/2、5/4/4/3；每个象限内部先选非近 3 期 ABA 生肖，不足时再回补。
- 使用确定性回溯分配：优先处理合法候选最少的槽位，同步维护已用号码、同肖计数和剩余象限配额，并做剩余容量检查；候选顺序沿用遗漏排序和号码升序，首个完整解即为稳定输出。
- 只允许按既定顺序放弃软偏好，不突破 20–35 天禁区、档位数量、金额、同肖上限或多码硬配额。
- 真正无可行解时返回明确的规则缺口错误，由路由映射为 422，不再包装成 DeepSeek 502。
- 理由按号码象限、遗漏天数、角色、ABA 避让/回补和同肖关系由模板生成。

### 3. 原位替换推荐路由

修改 `backend/routers/lottery.py`：将 `call_deepseek()` 调用替换为本地引擎，保留现有开奖上下文计算及后续 `picks_out`、复制串、逻辑简述、统计、落库和盈亏流程。

保持响应字段兼容：`source` 改为 `local_rules`，`ai_attempts=0`、`ai_violations=[]`、`ai_context=""`；现有前端会自动隐藏 AI 拦截信息和提示词复制按钮，无需改变页面结构。快捷录入继续复用 `post_recommend()` 生成四种阵型。

### 4. 清理旧实现并迁移测试

路由和测试全部切换后删除 `backend/services/deepseek.py`，其他模块统一从 `services.pnl` 获取 `normalize_pattern_mode`。保留 `httpx`，因为测试客户端仍在使用。

更新 `backend/tests/test_pattern_modes.py`，从测试“修复 AI 输出”改为测试公开本地生成入口，并覆盖：
- 四种阵型的注数、档位、金额、死温区和四象限配额。
- 当前真实 `defense` 失败场景、同肖冲突回溯和 ABA 不足回补。
- 相同输入重复生成的号码、理由、金额及投注串完全一致。
- 真无解时返回可诊断错误，不静默放松硬规则。

## 验证

在 `backend/` 运行：

```powershell
python -m pytest tests/test_pattern_modes.py tests/test_quick_entry.py tests/test_pnl.py -q
python -m pytest tests/test_auth.py -q
```

随后完整重启后端，在真实推荐页分别生成 6/8/12/16 码，每种连续生成两次并确认结果一致；检查三档数量、四象限配额、金额、复制串和理由，页面不再出现 DeepSeek 重试或 `defense 无法填充`。通过自动化测试验证快捷录入后四种阵型仍全部生成并正确落库、结算。
