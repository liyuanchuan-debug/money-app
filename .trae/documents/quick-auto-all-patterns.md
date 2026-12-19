# 快捷录入后自动生成全部阵型

## Context

目前快捷录入开奖后只会结算已有推荐并重算预测带，6/8/12/16 码仍需手动逐个生成。用户确认：**仅快捷录入触发**，开奖先返回，随后在后台生成下一期全部阵型；批量导入和开奖纠正不触发。

## 实施方案

1. **复用现有推荐链路**
   - 在 `backend/routers/lottery.py` 增加异步批处理函数，按 `services.pnl.PATTERN_MODES` 的顺序依次调用现有 `post_recommend`，显式传入 `RecommendRequest(pattern_mode=...)` 和当前管理员。
   - 保留现有 DeepSeek 参数准备、硬校验、结果组装和 `upsert_recommend_round` 快照逻辑，不复制算法，也不搬移现有长函数。
   - 每个阵型独立捕获失败并记录 `user_id / base_period / pattern / reason`，继续处理后续阵型；失败不影响开奖及其他阵型，不伪造号码或放宽无解规则。
   - 批处理开始时记录基准期；每个阵型生成前确认最新期未变化，若期间又录入了新期，则停止旧批任务，避免同一批号码混到不同目标期。新一次录入自己的批任务仍正常执行。

2. **快捷录入成功后调度后台任务**
   - 在 `backend/routers/draws.py` 的 `quick_add_draw` 注入 FastAPI `BackgroundTasks`，在 `add_draw` 完成当期结算、预测带计算后注册四阵型批处理。
   - `DrawQuickOut` 增加 `auto_recommend` 回执：`status="queued"`、`base_period`、`target_period`、`patterns=[6,8,12,16]`。 queued 只表示已排队，不提前宣称生成成功。
   - 批量导入、开奖纠正、删除及手动单阵型推荐保持现状。

3. **测试隔离与覆盖**
   - 在 `backend/tests/conftest.py` 默认将自动批处理替换为异步空操作，避免既有大量快捷录入测试访问真实 DeepSeek；专项测试可覆盖为自己的 stub。
   - 在 `backend/tests/test_quick_entry.py` 增加：快捷录入返回 queued 且调度四种阵型；部分阵型失败仍继续；旧批任务遇到更新期号会停止；导入/纠正不调度。
   - 复用现有阵型快照及结算测试，不新增无关服务抽象或前端页面。

## 验证

- 运行 `tests/test_quick_entry.py`、`tests/test_pattern_modes.py`、`tests/test_pnl.py`、`tests/test_draw_correct.py`。
- 检查 OpenAPI 中快捷录入回执包含 `auto_recommend`，并确认 `/api/stats/pnl` 的阵型筛选保持正常。
- 使用内存存储和模拟推荐函数验证后台任务及快照，不向真实开奖表插入测试期，也不调用真实 DeepSeek。
