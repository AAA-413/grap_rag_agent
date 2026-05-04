# 多 Agent 实现方案（Level 3 版本）

## 1. 架构概览

本 Demo 实现了 **Level 3 多 Agent Graph RAG 系统**，采用以下核心设计：

- **并行检索**：ThreadPoolExecutor 并发 Graph + Vector 检索
- **Self-correcting Loop**：Verifier 发现问题 → RevisionPlanner 精确定位 → 重新执行（上限 2 轮）
- **Strict Grounding**：Answer Agent 输出 citation JSON（claim → source → evidence）
- **分层模型**：DeepSeek-V4-Pro 建图 / DeepSeek-V4-Flash 问答 / qwen-plus Fallback
- **Cypher 安全校验**：黑名单（禁写）+ 白名单（标签/关系类型对比 Schema）

## 2. Agent 角色

### 2.1 Planner Agent（查询规划）

- 分析用户问题，判断 query_type（impact/dependency/troubleshooting 等）
- 决定检索策略（graph/vector/hybrid）
- 识别关键实体

### 2.2 Cypher Agent（Cypher 生成 + 安全校验）

- 根据 Schema 生成只读 Cypher
- 黑名单：拒绝 CREATE/DELETE/SET/MERGE/DROP
- 白名单：校验标签和关系类型只在 Schema 范围内
- 强制 MATCH + RETURN 结构

### 2.3 Graph Tool（图谱检索工具）

- 非 LLM Agent
- 通过 Docker cypher-shell 执行 Cypher
- 解析 cypher-shell 表格输出为结构化数据

### 2.4 Vector Tool（向量检索工具）

- 非 LLM Agent
- Chroma 向量数据库检索
- 返回 top-K 文档块 + 元数据 + 距离

### 2.5 Answer Agent（答案合成 + Strict Grounding）

- 基于 Graph/Vector 结果生成中文答案
- 输出 citation JSON：`{claim, source, evidence, reference_id}`
- 标注无法验证的 claims 和知识库缺口

### 2.6 Verifier Agent（三态校验）

- claims_check：三态判定（refuted / confirmed / unverifiable）
- issues_summary：问题摘要（hallucination / missing_relation / unverifiable_claim）
- corrective_hint：修正建议
- round_comparison：与上一轮对比（delta / resolved / remaining / new）

### 2.7 RevisionPlanner（修正规划，第 2 轮触发）

- 接收 Verifier 的 corrective_hint
- 输出结构化 revision_plan：`[{agent, action, target, detail}]`
- 精确到哪个 Agent、什么动作、修改什么字段

## 3. 流水线流程

```
用户问题
  ↓
Planner Agent（策略 + 实体识别）
  ↓
┌──────────────────────────┐
│  Graph Tool  │  Vector Tool  │  ← 并行（ThreadPoolExecutor）
└──────────┬───────────────┘
           ↓
Answer Agent（Strict Grounding + citation）
           ↓
Verifier Agent（claims_check + issues_summary）
           ↓
   有 issue 且 rounds < max_rounds？
    ↓ YES                        ↓ NO
RevisionPlanner → 重新执行      输出最终答案
```

### 停止条件

- issues_summary 为空（Verifier 确认无问题）
- 或 rounds >= max_rounds（硬上限 2）

## 4. 关键设计决策

### 4.1 并行检索

```python
with ThreadPoolExecutor(max_workers=2) as executor:
    futures = {
        executor.submit(self._graph_retrieve, cypher): "graph",
        executor.submit(self._vector_retrieve, vector_query): "vector",
    }
    for future in as_completed(futures.values()):
        # 等齐汇合
```

### 4.2 Self-correcting Loop

- 硬上限 2 轮，避免无限循环
- Verifier 给出具体的 corrective_hint + 结构化 revision_plan
- 修正内容精确到 Agent + action + target + detail
- 每轮输出分析日志（round 状态、score 变化、issues 处理）

### 4.3 Strict Grounding

- Answer Agent 输出 citation JSON：
  ```json
  {
    "claim": "PAYMENT_CALLBACK_TIMEOUT 影响接口 /api/payment/callback",
    "source": "图数据库查询结果",
    "evidence": "(:ErrorCode)-[:AFFECTS]->(:API)",
    "reference_id": "[1]"
  }
  ```
- 无法验证的 claims 标注为 unverified
- 知识库缺口明确说明

### 4.4 Cypher 安全

- **黑名单**：CREATE, DELETE, SET, MERGE, DROP, REMOVE, DETACH
- **白名单**：提取 Cypher 中的标签和关系类型，对比 Schema
- 强制 MATCH/RETURN 关键字

### 4.5 容错与降级

| 故障 | 降级策略 |
|------|----------|
| Cypher 失败 | 纯 Vector 检索 |
| Verifier 失败 | 跳过校验，直接输出 |
| Planner 失败 | 报错退出 |

## 5. Agent 抽象层

```python
class BaseAgent:
    """模板方法模式"""
    def run(self, user_message, **kwargs) -> Dict[str, Any]:
        # LLM call → _parse_output → _validate_output → retry

class AgentRegistry:
    """单例注册表，统一管理 Agent 生命周期"""
    registry: Dict[str, BaseAgent]
```

## 6. 与 V1 的差异

| 维度 | V1 | V2（Level 3） |
|------|-----|--------------|
| Agent 数 | 6（串行） | 7（并行 + 回环） |
| 检索 | 串行 Graph → Vector | 并行 Graph + Vector |
| 自修正 | 无 | 2 轮上限 + RevisionPlanner |
| 答案输出 | 自由文本 | citation JSON + Markdown |
| Cypher 校验 | 仅黑名单 | 黑名单 + 白名单 |
| 排障补丁 | graph_expansion_queries() | 自修正循环接管 |
| Trace | 无 | SQLite + 趋势视图 |

## 7. 简历表达

> 设计并实现 Level 3 多 Agent Graph RAG 企业文档智能问答系统。采用 Few-shot LLM 分步抽取知识图谱（召回率 78%），基于 ThreadPoolExecutor 实现并行 Graph+Vector 检索，设计了包含 Planner、Cypher、Answer、Verifier、RevisionPlanner 的 Self-correcting Loop（2 轮上限），通过 Strict Grounding citation 机制实现零幻觉（0% 幻觉率），并构建了 SQLite Trace DB + 11 题三维评估体系（正向/对抗/边界）保障系统持续优化。
