# 企业风险情报 agent：架构与路线

## 1. 场景边界

风险不止发生在公司层面。两条主线：

| 维度 | 证据来源 | 典型风险 |
|---|---|---|
| 主体风险 | 公告、处罚决定书、裁判文书、执行信息、工商 | 股权冻结、实控人被执行、违规担保、关联交易输送 |
| 交易风险 | 合同、订单、发票、物流单、验收单 | 合同标的与实际交付不一致、三流不一致、关联方交易定价异常 |

同一个 agent 要在两条线上取证，并且能把两边串起来：合同对方是关联方，或者处罚主体恰好是供应商。

不是单公司 demo。目标是一个可扩展的多源、多域风险情报系统。

## 2. 分层

```
L6 接口       CLI / HTTP API / 报告导出
L5 编排       主 agent（调查） + subagents（本体、抽取质检、报告）
L4 能力       实体解析 · 图谱查询 · 混合检索 · 规则引擎 · 一致性校验
L3 知识       RDF（本体/事实/证据） + LPG（遍历投影） + 向量索引
L2 抽取       本体约束下的实体关系抽取 · 置信度
L1 采集解析   抓取 · PDF/HTML 解析 · 章节切块
L0 数据源     巨潮 · 裁判文书 · 执行信息 · 信用中国 · 工商 · 企业合同/发票
```

每一层只依赖下一层的接口，不反向依赖。

## 3. 模块组织

```
risk-agent/
  core/                     内核，不含具体域
    ontology.py             本体模块加载与合并（owl:imports）
    evidence.py             证据编号、校验、渲染
    actions.py              动作分级、权限、执行
    audit.py                审计落盘
    runtime.py              组装依赖
  domains/                  领域模块，可独立启停
    corporate/              ontology.ttl · shapes.ttl · queries.py
    penalty/                ontology.ttl · shapes.ttl · queries.py
    contract/               ontology.ttl · shapes.ttl · queries.py
    risk/                   ontology.ttl · rules.py
  sources/                  数据源适配器
    cninfo.py               巨潮资讯网公告
    court.py                裁判文书、执行信息
    credit.py               信用中国、工商
    erp.py                  企业侧合同/订单/发票（接口预留）
  extraction/
    schema.py               从本体生成抽取 schema
    llm.py                  抽取调用
    confidence.py           置信度与人工复核分流
  retrieval/
    chunker.py              按章节/条款切块
    index.py                向量 + BM25 双索引
    hybrid.py               RRF 融合检索
  rules/
    engine.py               规则注册与执行
    consistency.py          合同-订单-发票-物流 四单比对
  agents/
    investigator.py         主 agent 循环
    subagents/
      ontology_scout.py     本体缺口发现
      extract_reviewer.py   抽取结果抽检
      report_writer.py      报告生成
  interfaces/
    cli.py
    api.py
  tests/
  docs/
```

目录按「内核 / 域 / 适配器 / 能力 / 编排」切，新增数据源或领域不碰内核。

## 4. 领域模型

本体拆成五个模块，`core` 只放主体、证据、动作、审计；其余按域独立。

| 模块 | 核心类 | 主要关系 |
|---|---|---|
| core | 主体、公司、自然人、证据、动作、审计记录 | 来源、执行动作 |
| corporate | 股权、任职、担保、关联交易 | 持股人→被投公司、任职人→任职公司 |
| penalty | 行政处罚、监管措施、司法案件、执行案件 | 涉及主体、决定文书 |
| contract | 合同、合同标的、订单、发票、物流单、验收单 | 合同含标的产品、订单引用合同、发票对应订单 |
| risk | 风险信号、规则、评分 | 信号关联主体/合同、信号由规则产生 |

模块之间只通过 `owl:imports` 组合，不相互联网内部类。

一致性校验落在 `contract`：合同标的、订单、发票、物流四份单据的 产品标识、数量、单价、金额 必须对齐，偏差超阈值产出 `:不一致` 信号。

## 5. 接口契约

四个协议，扩展点都从这里进：

```python
class SourceAdapter(Protocol):
    name: str
    def fetch(self, subject: str) -> list[RawDocument]: ...
    def parse(self, doc: RawDocument) -> list[Chunk]: ...

class Rule(Protocol):
    id: str
    def evaluate(self, graph) -> list[RiskSignal]: ...

class SubAgent(Protocol):
    name: str
    tools: list[ToolSpec]
    output_schema: dict
    def run(self, task: Task) -> SubAgentResult: ...
```

新增数据源＝实现 `SourceAdapter`；新增规则＝注册 `Rule`；新增 subagent＝实现 `SubAgent`。内核不改。

## 6. 能力层

| 能力 | 实现 | 备注 |
|---|---|---|
| 实体解析 | 信用代码 → 别名 → 归一化 → 相似度，阈值 0.85 | 已有，扩到跨源（工商名 vs 公告名） |
| 图谱查询 | RDF 语义查询 + LPG 深遍历 | 已有，LPG 换 Kùzu 或保留 networkx |
| 混合检索 | E5 向量 + BM25 + RRF | 复用第 2 章 RAG 的结论：两路召回交集只有 2–3/5 |
| 规则引擎 | Python 规则 + SPARQL CONSTRUCT | 一致性校验、阈值判断 |
| 动作层 | 分级 + 角色 + 确认 + 审计 | 已有 |

## 7. Subagent

三个都受限：固定工具集、固定输出 schema、结果必须过人审闸。

| Subagent | 输入 | 输出 | 审核 |
|---|---|---|---|
| `ontology-scout` | 新采集的一批文档 | 候选类/属性（Turtle 补丁）+ 缺口理由 | 人审批准后合入，拒绝留记录 |
| `extract-reviewer` | 随机抽样的抽取结果 | 对/错判定 + 置信度校准 | 错误样本回流到抽取提示词 |
| `report-writer` | 调查上下文（图谱事实 + 检索片段） | 结构化报告，证据编号 | 引用校验，缺失即作废 |

`ontology-scout` 是本体维护的闭环：抽取发现「合同里有个概念本体没有」→ 提候选 → 人审 → 合入 TBox → 下次抽取能识别。这是把本体工程从手工维护变成半自动。

## 8. 数据方案

| 来源 | 内容 | 获取 |
|---|---|---|
| 巨潮资讯网 | 年报、公告、问询函 | 公开 PDF，按公司代码批量下载 |
| 裁判文书网 / 执行信息公开网 | 诉讼、执行 | 公开，有限流 |
| 信用中国 | 行政处罚 | 公开 |
| 国家企业信用信息公示系统 | 工商、股东 | 公开，反爬 |
| 企业 ERP | 合同、订单、发票、物流 | 内部数据，用脱敏样例或自建模拟 |

公开源覆盖主体风险；交易风险依赖内部数据，没有真实企业数据时用结构化模拟数据，字段和校验逻辑照真实做。

## 9. 路线

三块并行推进，但按依赖排序。每阶段都有可运行产出。

| 阶段 | 内容 | 产出 | 估时 |
|---|---|---|---|
| P0 地基 | 模块拆分为 core/domains/sources；数据源适配器；真实公司接入 | 一家真实公司的图谱 + 调查报告 | 3 天 |
| P1 能力 | RAG 双索引 + 混合检索；四单比对规则 | 检索工具可用；一致性信号出得来 | 4 天 |
| P2 编排 | 三个 subagent + 审核闸 | 本体缺口清单、抽取质检报告 | 4 天 |
| P3 规模 | 扩到 10–20 家公司；批量管道；评测集 | 覆盖报告 + 指标 | 3 天 |
| P4 材料 | 架构图、案例复盘、踩坑记录、面试稿 | 可讲的完整故事 | 2 天 |

P0 不做完，P1 的检索没有真实语料；P2 不做完，本体扩展只能手工。三块都要，但顺序不能反。

## 10. 验收指标

| 项 | 指标 |
|---|---|
| 覆盖 | N 家公司、M 份公告入库 |
| 抽取准确率 | 人工抽检 100 条，实体 ≥90%，关系 ≥80% |
| 检索 | 20 个问题人工标注，recall@5 ≥0.8 |
| 一致性校验 | 已知差异全部命中，误报 ≤2 例 |
| 本体扩展 | scout 提出 ≥5 个候选，人审通过率 ≥50% |
| 证据可回溯 | 报告里每条结论都能定位到文档页码或图谱路径，100% |
| 端到端 | 单公司调查 ≤3 分钟（不含采集） |

## 11. 合规边界

- 只用公开披露的信息，内部数据用脱敏样例或模拟。
- 报告标注来源和取得日期，不做投资建议，不做主体定性。
- 涉及负面信息时只陈述官方公示内容，不推断动机。
- 证据链必须可回溯到原文，否则不进报告。
