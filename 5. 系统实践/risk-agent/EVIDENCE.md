# 证据包

这份文件是讲这个项目时的稿子。每一条都对应一个能跑的命令，不是概括。

接手时提交 `93e24e97`，最新 `80a5f09`。

---

## 一、架构与运行入口

```
输入                  转换                    计算                   输出
────────────────────────────────────────────────────────────────────────────
JSON-LD 披露      →   sources/jsonld.py   →   data/*/graph.ttl   →   报告
本地 Markdown     →   core/canonical.py        同文号归一            信号
年报 PDF          →   core/ingest.py           指标观测              轨迹
                      │
                      ├─ core/documents.py     版本（内容哈希）
                      ├─ core/locate.py        原文定位（行号 + 片段）
                      ├─ core/events.py        事件查询（唯一入口）
                      └─ rules/                规则 → 信号
                      │
                      └─ agents/investigator.py   工具循环 → 轨迹
                         core/tasks.py            检查点（SQLite）
```

分层：

| 层 | 内容 | 为什么单独一层 |
|---|---|---|
| `sources/` | 外部格式 → RDF | 源格式会变，映射要能单独换 |
| `domains/` | 本体 + SHACL | 域的知识，与代码分离 |
| `core/` | 图、事件、文档、定位、任务、轨迹 | 与域无关的机制 |
| `rules/` | 确定性判定 | 不调模型，可单测 |
| `agents/` | 调查循环、报告 | 需要模型的部分收敛在这里 |

运行入口：

```bash
# 启动
.venv/bin/python agent.py "招商银行有哪些处罚记录？"          # 离线回放
.venv/bin/python agent.py "..." --live --data data/.../graph.ttl

# 导入
.venv/bin/python -m sources.jsonld <jsonld 文件...>

# 校验
.venv/bin/python -m scripts.validate data/cninfo/2025/graph.ttl

# 评测
.venv/bin/python -m scripts.verify_case      # 七场景口径验证
.venv/bin/python -m scripts.baseline         # 固定基线
.venv/bin/python -m scripts.agent_run        # Agent 侧
.venv/bin/python -m scripts.compare          # 对照表

# 故障注入
.venv/bin/python -m scripts.crash_test       # 真 SIGKILL 后恢复
.venv/bin/python -m scripts.replay_correction # 更正前后并列
```

测试 105 个：

```
.venv/bin/python -m unittest discover -s tests -p "test_*.py"
Ran 105 tests in 11.5s
OK
```

---

## 二、可回放的案卷

`data/cases/huaxin/` —— 一组虚构材料，从原文到结论全链路可查。

```
docs/A_amount.md        总行处罚 80 万，决定 2025-03-15
docs/A_reprint.md       同文号转载
docs/A_correction.md    同文号更正为 60 万
docs/B_branch.md        深圳分行 120 万
docs/C_namesake.md      同名集团 50 万（不是同一法人）
docs/D_nodate.md        分行第二份，缺金额缺决定日
facts.json              候选事实（机器读，不含预期）
expected.json           预期答案（只在验证时读）
```

**从原文到一个结论**：

```
1. 原始文件     docs/A_amount.md 第 4 行
                → 「罚款金额人民币捌拾万元整（800,000 元）。」
2. 候选事实     facts.json → {reference: 金罚决字〔2025〕001号, amount: 800000, ...}
3. 采信依据     core/locate.py 读第 4 行存片段，verify 核对原文未改
4. 归一         core/canonical.py 同文号归一，更正覆盖为 60 万
5. 规则输出     rules/exposure.py → 处罚频次信号（中建八局 2 份 116 万）
6. 更正前后     80 万 → 60 万，份数不变
```

命令与实测：

```bash
$ .venv/bin/python -m scripts.replay_correction
更正前  1 份，已知 80 万
更正后  1 份，已知 60 万
份数未增，只有金额被替换——这正是更正该有的样子

D-A             docs/A_amount.md      第 4 行「罚款金额人民币捌拾万元整」
D-A-correction  docs/A_correction.md  第 4 行「罚款金额更正为人民币陆拾万元整」
```

**证据不能编**：`submit_fact` 写入前会读一遍原文那一行，片段从文件取。传一个不存在的行号直接报错。

---

## 三、对照表与两条轨迹

### 对照表

九组虚构案例，同一份输入喂两条流程。

```bash
$ .venv/bin/python -m scripts.compare
```

```
案例            预期    基线      判定           Agent   判定
clean          无风险   无记录    正确           无风险   正确
conflict       待核     仅一次    应待核却给结论    待核     正确
huaxin         有风险   仅一次    漏报           待核     过度谨慎
missing-amount 有风险   重复受罚   正确           有风险   正确
multi-party    无风险   仅一次    正确           无风险   正确
namesake       无风险   无记录    正确           无风险   正确
orphan         待核     仅一次    应待核却给结论    待核     正确
period-edge    无风险   重复受罚   误报           有风险   误报
reprint-cluster 无风险  仅一次    正确           无风险   正确

正确数：基线 6/9，Agent 8/9
成本：   基线 0.4 秒，Agent 265 秒 / 97354 tokens
```

### 哪类案件固定流程足够

**判断「有没有记录」**。基线 6/9，那三个错不在判断力，在它压根不处理的情况：金额冲突、期间边界、材料不足。

`clean`、`namesake`、`multi-party`、`reprint-cluster` 四个案例，基线和 Agent 结论一致，成本差 662 倍。

### 哪类有证据表明 Agent 补证有用

**判断「材料够不够」**。`orphan` 是全套材料里唯一基线必错、Agent 能对的：

```
图谱里一条记录：金罚决字〔2025〕099号，缺决定日、缺金额
语料检索零命中
基线：仅一次（它不问这份记录能不能算）
Agent：材料不足，无法判断
```

`conflict` 同理：两个来源报 50 万和 80 万，基线挑了一个用，Agent 标待核。

### 轨迹一：成功

`data/traces/last.json`，真实图谱，10 轮 17 步：

```
T1 resolve_entity           3ms
T2 list_risk_signals       10ms  0 条        ← 先看有没有信号
T2 investigation_gaps      14ms  5 个字段     ← 没有信号就查缺口
T3 find_by_reference     5931ms  ×3           ← 按文号查
T5 fetch_annual_report  28892ms              ← 图里没有就抓年报
T6 search_disclosure       96ms  ×5
T9 related_events           1ms  3 条
```

顺序说明它在根据结果调整：信号为空才去查缺口，按文号查不到才去抓年报。

### 轨迹二：放弃

`data/traces/orphan.json`，7 轮 12 步：

```
resolve → investigation_gaps → entity_profile → list_risk_signals(0)
→ related_events → find_by_reference → ownership_chain(0)
→ search_disclosure ×2 → execute_action(请求复核 → approved)
```

结论原话：

> 现有材料不足以支撑「存在重复受罚风险」的结论，但也未发现「仅被罚一次」的充分证据。

执行的动作是「请求复核」，不是「标记风险」。这个区别是能不能上生产的分界线——查不到材料还敢下结论的系统，比不查的更危险。

---

## 四、故障演练与事务边界

```bash
$ .venv/bin/python -m scripts.crash_test
第一步：跑到第 3 轮前强制终止
  退出码 -9（负数表示被信号终止）| 任务 d6294caa893c
  终止前完成 2 次工具调用
第二步：用同一任务恢复
  恢复提示出现 1 次 | 命中检查点 7 次
  退出码 0
库里检查点 7 个，任务状态 done
通过
```

真 SIGKILL，不是模拟异常。没有 finally，没有 flush 保证。

### 事务边界

| 操作 | 能否重试 | 靠什么保证 |
|---|---|---|
| 只读工具（查图、读原文、检索） | 能 | 检查点键 = 工具 + 参数哈希，命中直接返回 |
| 候选事实提交（`submit_fact`） | 不能 | 写入前读原文，写入进待核队列 |
| 报告发布 | 不能 | `reports` 表按版本追加，不覆盖 |
| 模型请求 | 能 | 无副作用，重跑即可 |

检查点幂等靠 `INSERT OR IGNORE`，主键 `(task_id, step_key)`。**只缓存成功结果**——失败可能是暂时的，缓存下来重试就永远拿到旧错误。

恢复语义是「模型重跑、工具不重跑」。对话从第一步重新开始，已提交的调用直接取缓存。

### 这一路踩的两个坑

**一、并发**。`TaskStore` 第一版没加锁，工具并行跑时多个线程同时查 SQLite，抛 `InterfaceError`。表现是「模型这次没有放弃」——差点被读成模型不稳定。加锁后同一案例三次全部放弃。

**二、幂等键的键怎么定**。一开始按「任务 + 轮次」，重跑时轮次会变，缓存全失效。改成「工具 + 排序后的参数哈希」——参数变了才是新调用。

---

## 五、项目陈述

### 做了什么

五阶段，每个阶段一个可执行验证：

```
1  固定基线与材料        六份虚构材料，七场景口径验证
2  打通证据到计算        SHACL 接入口 / 同文号归一 / 文档版本 / 原文定位
3  调查 Agent 决策空间    四个工具 / 轨迹 / 成功与放弃两种终点
4  恢复与更正回放        SQLite 检查点 / 真 SIGKILL 恢复 / 更正并列
5  对照实验              九案例 / 两版判定 / 自评
```

接手时 56 个测试，五阶段做完 105 个。

### 谁做的

**我定口径和验收，代码主要由大模型协作实现。**

具体分工：

- 我定：处罚的归属、粒度、期间三个口径；证据要能还原原文；判定标准写死在提示词里；哪些错误算阻断哪些算警告
- 模型做：大部分实现代码、测试、重构
- 我核：每一处口径改动的实测数字，发现不对就返工

### 一个被拒绝的实现

第一版想用「按 SPARQL 行数计数」算处罚次数。看起来简单，实测把一条决定挂两个事由算成了两次，招行被写成「3 次 380 万」。

拒绝理由：**行数不是决定数**。改成先按决定 IRI 去重再计数，同一个案例变成「1 份 60 万」。

### 一个「AI 实现看似通过但违反业务语义」的例子

同文号归一那一版，测试全绿，真实数据跑出来 `cash.unpaid_ratio` 信号消失。

查下去：它把所有带 `:公开文号` 的节点都当同类合并，合同和发票也有文号，凭证链被并掉了。测试没发现，因为测试只造了处罚记录。

修法是限定在事件类上。这条记下来是因为——**通过测试不等于正确，测试的构造本身就带着假设**。

### 什么是构造的，什么是实测的

| 项 | 性质 |
|---|---|
| 十个虚构案例 | 我编的，机构、文号、金额全部虚构 |
| 105 个测试 | 本地实跑 |
| 对照表 | 本地实跑，自评非盲评 |
| 故障演练 | 本地实跑，真 SIGKILL |
| 真实图谱 5117 三元组 | 巨潮公开披露，10 家上市公司年报与处罚记录 |
| 生产流量、真实业务收益 | **没有，不做外推** |

### 没做到的

- **盲评**：出题、判定、提示词都是同一人所为
- **真实数据规模**：1000 家企业 × 日增 500 份文档没有跑过，单机抓取会被限流
- **身份体系**：「正式结论由授权人签发」只有本地状态机，没有组织身份支撑
- **并发热切换**：现在的发布是离线重建，承诺零停机需要另一套方案

---

## 面试时的讲法

按三个决策讲，每个带一样能看的凭据：

1. **字段级证据与历史追溯** —— 拿 `huaxin` 一组讲：两个来源不同说法怎么存、采纳哪个、更正后怎么复现上次结论。凭据是数据模型 + 可回放案卷。
2. **可恢复且受约束的调查 Agent** —— 拿 `crash_test` 的输出讲：工具成功后进程被 kill、恢复时从哪个检查点继续、哪个副作用由幂等键消除。凭据是演练记录 + 两条轨迹。
3. **可解释的增量风险计算** —— 拿 `replay_correction` 讲：一份更正怎么定位受影响范围、为什么转载只加证据、怎么用全量校验增量。凭据是输入版本 + 差异 + 回归测试。

最后一句要说清楚：**本项目是构造场景下的工程验证，不是生产系统。实际服务规模与业务收益，在取得记录后才能陈述。**
