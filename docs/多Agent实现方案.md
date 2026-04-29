# 多 Agent 实现方案

## 1. 当前结论

本 Demo 推荐采用“轻量编排器 + 多个 LLM Agent + 工具函数”的实现方式，而不是直接引入复杂多 Agent 框架。

原因：

1. Demo 规模小，引入 LangGraph、AutoGen 或 CrewAI 会增加环境和解释成本。
2. 任务要求重点是展示 Agentic Coding 价值，不是展示框架 API 使用。
3. 轻量编排器更容易在视频中解释每个 Agent 的输入、输出和协作边界。
4. 每一步都可以落日志，方便生成验证报告。

## 2. 推荐架构

系统分为两个阶段：图谱构建阶段和智能问答阶段。

### 2.1 图谱构建阶段

图谱构建阶段用于体现 Agentic Coding 对数据工程任务的帮助。

推荐 Agent：

| Agent | 是否使用大模型 | 职责 |
| --- | --- | --- |
| Document Parser Agent | 可规则，可 LLM 增强 | 读取 Markdown，拆分章节和候选实体 |
| Schema Agent | LLM | 根据企业文档归纳节点类型、关系类型和属性 |
| Extraction Agent | LLM + 规则校验 | 抽取实体和关系，输出结构化 JSON |
| Cypher Import Agent | LLM + 模板 | 生成 Neo4j 导入脚本和验证查询 |
| Build Verifier Agent | 规则 + LLM 总结 | 检查节点、关系和关键路径是否完整 |

当前项目已经完成了规则版图谱构建基线。下一步可以把 Extraction Agent 从规则版升级为 LLM 版，但保留规则基线做对比。

### 2.2 智能问答阶段

智能问答阶段用于体现用户可见的产品能力。

推荐 Agent：

| Agent | 是否使用大模型 | 职责 |
| --- | --- | --- |
| Query Planner Agent | LLM | 判断问题类型、涉及实体、需要图谱还是文档证据 |
| Cypher Agent | LLM | 根据 Schema 生成只读 Cypher |
| Graph Tool | 非 LLM | 执行 Neo4j 查询 |
| Evidence Agent | 规则 + LLM 可选 | 从原始企业文档中检索支撑片段 |
| Answer Agent | LLM | 基于图谱结果和证据生成中文答案 |
| QA Verifier Agent | LLM + 规则 | 检查答案是否命中预期实体、关系和证据 |

当前项目已经实现了 Cypher Agent、Graph Tool 和 Answer Agent 的最小链路。

## 3. 为什么不是“一个 Prompt 解决”

如果只让一个大模型直接回答问题，项目会退化成普通知识库问答，无法体现 Graph RAG 和多 Agent 的价值。

多 Agent 的必要性在于：

1. 查询理解和答案生成要分离，避免模型直接编造答案。
2. Cypher 生成必须受到 Schema 和只读安全规则约束。
3. 图谱查询结果必须成为答案依据。
4. 验证 Agent 必须独立检查答案是否命中预期。

## 4. 最小可实现版本

为了保证 Demo 小而完整，建议下一步实现 `multi_agent_qa.py`。

运行流程：

```text
用户问题
  -> Query Planner Agent
  -> Cypher Agent
  -> Graph Tool
  -> Evidence Agent
  -> Answer Agent
  -> QA Verifier Agent
  -> 输出答案 + Cypher + 图谱结果 + 证据 + 验证评分
```

输出结构：

```json
{
  "question": "...",
  "plan": {
    "query_type": "impact",
    "entities": ["PAYMENT_CALLBACK_TIMEOUT"],
    "strategy": "graph_first"
  },
  "cypher": "MATCH ... RETURN ...",
  "graph_result": "...",
  "evidence": [
    {
      "source_file": "03_支付回调失败排查手册.md",
      "snippet": "..."
    }
  ],
  "answer": "...",
  "verification": {
    "score": 0.9,
    "hit_entities": ["PAYMENT_CALLBACK_TIMEOUT", "payment_callback_log"],
    "missing_entities": [],
    "risk": "low"
  }
}
```

## 5. 简历表达

可以写成：

> 设计并实现企业文档知识图谱自动构建与多 Agent 智能问答验证系统，基于百炼大模型完成查询规划、Cypher 生成、图谱结果解释与答案验证；使用 Neo4j 建模服务、接口、数据表、错误码和故障处置关系，通过测试集验证 Graph RAG 对跨文档关系型问题的命中效果。

## 6. 当前挑战点

要避免“伪多 Agent”，必须满足以下条件：

1. 每个 Agent 有独立输入输出。
2. Agent 之间传递结构化中间结果。
3. Cypher Agent 的结果必须真的执行 Neo4j。
4. Answer Agent 只能基于 Graph Tool 和 Evidence Agent 的结果回答。
5. Verifier Agent 必须给出评分或缺失项，而不是简单说“答案正确”。

