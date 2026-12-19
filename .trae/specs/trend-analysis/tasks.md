# Tasks: 庄家手法枚举 + 高盈亏比布阵分析

## Task 1: 庄家手法枚举器（P1-P8 定量实现）

**Priority**: high  
**Depends on**: 无  

### Work
在 `backend/services/trend_patterns.py`（新建）中实现：

1. **OmissionTracker**：维护 274 期特码的完整遗漏轨迹
   - 每期每号的当前遗漏天数
   - 每期生肖、尾数、大小号、奇偶的映射

2. **8 种手法检测器**（每种一个函数，签名 `def detect_Pn(draws, window_size=...) -> list[Signal]`）
   - Signal = `(period_start, period_end, pattern_id, pattern_name, severity_score)`
   - severity_score: 0~1 反映手法强度（如极寒连 3 次 score=0.5，连 4 次 score=0.75）

3. **每种手法的前后特征分析**
   - 手法触发前 5 期 vs 手法触发后 5 期的：遗漏分布直方图、生肖集中度、跳变平均值、尾数熵
   - 输出：手法出现频次表

### 手法定义（spec AC-1）
| ID | 函数 | 核心条件 |
|----|------|---------|
| P1 | `detect_warm_kill` | 近 5 期全部 ∉ [20,40] 天温区 |
| P2 | `detect_ultra_cold_streak` | 连续 ≥3 期 omissions[current] > 80 |
| P3 | `detect_cold_break_revert` | 上期 omissions 前开出时 >80 → 本期特码落在最新 6 肖 |
| P4 | `detect_zodiac_chase` | 同生肖连续 ≥2 期 |
| P5 | `detect_remote_jump` | 近 3 期中 |diff|≥20 占比 ≥ 2/3 |
| P6 | `detect_tail_lock` | 近 5 期集中在 ≤ 3 个尾数 |
| P7 | `detect_big_small_rev` | 连续 3 大 → 小 或 3 小 → 大 |
| P8 | `detect_converge` | 近 5 期全部落在同一遗漏区间（≤10 或 60-80） |

### Test Requirements
- **rule**: 对每种手法，跑 274 期历史，能输出非空的 Signal 列表（至少 P1-P5 各 ≥ 10 次触发）
- **rule**: `_test_against_manual_check.py` 脚本对抽样 10 期人工核对手法判定正确性

---

## Task 2: 条件回测引擎

**Priority**: high  
**Depends on**: Task 1（需要 Signal 列表）

### Work
在 `backend/services/trend_backtest.py`（新建）中实现：

1. **BacktestConfig**: 封装阵型 (6/8/12/16/24) × 金额分配 (ladder/even/weighted)
2. **run_conditional_backtest(config, signals, draws)**:
   - 对每个 draw period，判断属于哪种手法状态（P1~P8）
   - 复用 `rule_engine.generate_recommendation` 在该 period 生成推荐
   - 用实际特码结算：`hit = picks 中包含 special_number`
   - 分组统计：每个手法下的 ROI、命中率、平均注数、总盈亏
3. **反事实模拟**：假设当时用了别的阵型/金额分配，对比 ROI
4. 汇总输出回测矩阵：`手法 × 阵型 × 金额分配 → {触发次数, ROI, 命中率, 总盈亏}`

### 关键设计
- **无未来泄露**：每期生成推荐时只用该期之前的数据
- **复用现有引擎**：直接 import `rule_engine.generate_recommendation`，参数传 mode / pattern_mode
- **settlement**: odds=47, 命中 payout=cost×47, 未命中 payout=0

### Test Requirements
- **rule**: 对至少 3 种阵型跑完整回测，每种手法下触发次数统计正确（至少等于 Task 1 输出的 Signal 数量）
- **rule**: 回测总盈亏 = Σ(payout - cost)，计算方法与现有 `pnl.py` 一致

---

## Task 3: 布阵决策树提炼

**Priority**: high  
**Depends on**: Task 2（需要回测矩阵）

### Work
在 `backend/services/trend_decision.py`（新建）中实现：

1. **从回测矩阵自动提炼规则**：
   - 对每种手法，找出 ROI 最高的阵型/金额分配组合
   - 如果某手法下所有组合 ROI < 0，输出建议 "空仓（不买）"
2. **多手法冲突解决**：
   - 同时触发 P1+P4 时的优先级（P1 杀温号优先 → 避开温号；P4 同肖追杀 → 避开同肖）
   - 定义 3 个优先级 tier：Tier-1（强制避坑）> Tier-2（调阵型）> Tier-3（微调金额）
3. **DecisionRule 数据类**：
   ```
   condition: str          # 可计算条件表达式
   action_pattern: int     # 推荐阵型
   action_mode: str        # 推荐金额分配
   min_confidence: float   # 规则生效最低置信度
   evidence: {             # 回测证据
       triggers: int,
       roi: float,
       hit_rate: float
   }
   ```

### Test Requirements
- **rule**: 输出 ≥ 10 条 DecisionRule，每条 evidence.triggers ≥ 5
- **rubric**: 规则可计算性（规则触发条件能被代码独立验证，不是凭感觉）

| 0 | 1 | 2 |
|---|---|---|
| 规则模糊无法计算 | 基本可计算但有歧义 | 每条规则都有明确可测试的布尔条件 |

**Pass threshold**: rubric score ≥ 1

---

## Task 4: 分析报告输出

**Priority**: medium  
**Depends on**: Task 1, 2, 3

### Work
1. 在 `backend/scripts/run_trend_analysis.py`（新建）中串联 Task 1-3
2. 输出 Markdown 到 `.trae/documents/trend-analysis-report.md`
3. 报告结构：
   - **第一章**：庄家手法全景（每种手法的频率、持续期、特征对比）
   - **第二章**：回测矩阵（手法 × 阵型 × 金额 的 ROI / 命中率热力表）
   - **第三章**：布阵决策树（每条规则的条件 + 推荐动作 + 回测证据）
   - **第四章**：风险提示（赔率硬约束、样本量限制、置信度分级）
   - **附录**：全部原始数据表格（CSV 或 JSON 输出到 `backend/data/trend_analysis_*.json`）

### Test Requirements
- **rule**: 报告存在 4 个章节 + 附录
- **rule**: 报告中的数字与 Task 1-3 脚本输出一致（允许 ±0.01 浮点误差）

---

## Task 5: 验证与 Review

**Priority**: high  
**Depends on**: Task 1-4

### Work
1. 跑端到端脚本 `run_trend_analysis.py` 完整输出报告
2. 人工抽查 3-5 种手法的 Signal 是否合理（比如 P6 尾数锁定的触发期确实尾数集中）
3. 确认回测矩阵里"手法触发时 vs 未触发时"的 ROI 差异是否有统计学意义（用 Fisher 精确检验或卡方检验，p < 0.05 标注"显著"）
4. 生成 review.md

### Test Requirements
- **rule**: 端到端脚本无报错，报告完整生成
- **rule**: 至少 3 种手法下"触发 vs 未触发"的 ROI 差异有统计显著性标注
- **rubric**: 方法严谨性（spec AC-5）

| 0 | 1 | 2 |
|---|---|---|
| 有明显泄露或错误 | 基本正确有小瑕疵 | 严谨，置信度分级清晰 |

**Pass threshold**: rubric score ≥ 1

---

## Queue Status Legend
| Status | Meaning |
|--------|---------|
| pending | 未开始 |
| in_progress | 进行中 |
| completed | 全部 TR 通过 + Completion Evidence |
| blocked | 被阻塞，需记录 Blocked By 和 Unblock Condition |
| cancelled | 用户批准的范围外移除 |
