# Level 3 Graph RAG 升级方案

> 本文件是跨会话执行计划，供 Claude Code 下次会话继续执行时参考。
> 最后更新：2026-05-04（迭代 5 向量检索优化已完成）

---

## 总体目标

当前项目是基于规则抽取 + LLM 多 Agent 的 Graph RAG 企业文档智能问答演示系统。核心问题：
- **知识图谱不完整**：LLM 抽取关系召回率仅 31%，图谱残废限制问答天花板
- **多 Agent 架构浅**：6 个 Agent 串行调用，无并行、无自修正、无对抗协作
- **无持续优化能力**：所有 5 道测试题满分，但无对抗/边界测试、无 trace 持久化、无退化监控

目标：三个迭代将项目提升到面试可打的 **Level 3 多 Agent RAG 系统**。

---

## 已敲定的关键设计决策

| 维度 | 决策 |
|------|------|
| 知识图谱 | Few-shot 逐步推导（2 个最难 case），分步抽取（实体→关系→自检），JSON Schema 校验，DeepSeek-V4-Pro |
| 多 Agent 架构 | Level 3：ThreadPoolExecutor 并行检索 + Self-correcting loop（硬上限 2 轮 + 结构化 revision_plan） |
| Verifier | 融合模板：claims_check（三态：refuted/confirmed/unverifiable）+ issues_summary + round_comparison，全量输入（能看到 graph/vector 原始结果） |
| 防幻觉 | Strict Grounding 结构化引用输出（claim → source → evidence 三元组），JSON + Markdown 双模终端输出 |
| 可追踪性 | Trace SQLite DB + 趋势视图 + 终端可视化摘要 |
| 模型分层 | 建图 DeepSeek Pro / 问答 DeepSeek Flash / Fallback qwen-plus |
| 容错 | 分级重试（3 次指数退避）+ 降级链（Cypher 挂 → 纯 Vector；Verifier 挂 → 跳过标注） |
| Cypher 安全 | 黑名单保留 + 白名单新增（提取标签/关系类型对比 Schema） |
| Agent 抽象 | BaseAgent 基类（模板方法模式）+ AgentRegistry 注册表 + OpenAI SDK 统一 LLMClient |
| 并发 | ThreadPoolExecutor 并行 Graph + Vector 检索，等齐汇合 |
| 配置 | .env 放密钥 + config.yaml 放配置 |
| 代码组织 | V1 保留 `scripts/`，V2 在 `rag_core/` 新包，CLI `--mode v1\|v2` 切换 |
| 删除 | `graph_expansion_queries()` 硬编码补丁，由自修正循环接管 |
| 评估 | 迭代 3：11 题三维评估（5 正向 + 3 对抗 + 3 边界）+ 1 篇 Confluence 风格脏文档 |
| 脏文档 | 1 篇半结构化 Confluence 风格（术语混用） |

---

## 迭代 1：知识图谱重写 ✅ 已完成

**结果**: 93 nodes extracted, 109 relationships, 38 unique nodes imported to Neo4j, 76 unique relationships. Node recall 93.8%, relation recall 77.8% (vs V1's 31%).

### 文件清单
| 操作 | 文件 | 状态 |
|------|------|------|
| 新增 | `config.yaml` | ✅ 已完成 |
| 新增 | `rag_core/__init__.py` | ✅ 已完成 |
| 新增 | `rag_core/config.py` | ✅ 已完成 |
| 新增 | `rag_core/client.py` | ✅ 已完成 |
| 新增 | `rag_core/kg/__init__.py` | ✅ 已完成 |
| 新增 | `rag_core/kg/schema.py` | ✅ 已完成 |
| 新增 | `rag_core/kg/few_shot_selector.py` | ✅ 已完成 |
| 新增 | `rag_core/kg/extractor.py` | ✅ 已完成 |
| 新增 | `requirements.txt`（加 openai, pyyaml） | ✅ 已完成 |

### 验证方式
- 跑全量 6 篇文档，产出新 `llm_graph_output/` + 对比报告
- 对比报告显示节点/关系召回率 vs 规则 baseline
- 导入 Neo4j，跑 validation_queries.cypher 确认图完整性

---

## 迭代 2：Level 3 多 Agent 架构 ✅ 已完成

**结果**: 6-Agent Level 3 pipeline with parallel retrieval, self-correcting loop (2-round hard limit), Strict Grounding citations, and Cypher whitelist+blacklist validation.

### 文件清单
| 操作 | 文件 | 说明 |
|------|------|------|
| 新增 | `rag_core/base_agent.py` | BaseAgent + AgentRegistry |
| 新增 | `rag_core/agents/__init__.py` | |
| 新增 | `rag_core/agents/planner.py` | Query Planner Agent |
| 新增 | `rag_core/agents/cypher.py` | Cypher Agent + 白名单校验 |
| 新增 | `rag_core/agents/graph_tool.py` | Graph 检索工具（Neo4j Cypher 执行） |
| 新增 | `rag_core/agents/vector_tool.py` | Vector 检索工具（Chroma 查询） |
| 新增 | `rag_core/agents/answer.py` | Answer Agent（Strict Grounding citation JSON） |
| 新增 | `rag_core/agents/verifier.py` | Verifier Agent（粒度 C claims_check） |
| 新增 | `rag_core/trace/__init__.py` | |
| 新增 | `rag_core/trace/db.py` | Trace SQLite DB（趋势视图） |
| 新增 | `rag_core/trace/reporter.py` | 终端可视化摘要输出 |
| 新增 | `scripts/run_qa.py` | 统一 CLI：`--mode v1\|v2` 切换 |

### 验证方式
- `python scripts/run_qa.py --mode v2` 跑现有 5 道题
- `python scripts/run_qa.py --mode v1` 跑 V1 做 A/B 对比
- 检查 Trace DB 是否正确记录了 claims_check、round_comparison
- 检查并行检索延迟是否低于串行 V1

---

## 迭代 3：持续优化闭环 + 脏文档 ✅ 已完成（验证进行中）

**结果**: Trace SQLite DB with trend views, 11-question 3D evaluation set, dirty Confluence document, 2 profiles (fast/accurate). Evaluation running.

### 文件清单
| 操作 | 文件 | 说明 |
|------|------|------|
| 新增 | `enterprise_docs/07_运维手册_Confluence导出.md` | 脏文档（术语混用、半结构化） |
| 新增 | `eval/test_questions_v2.json` | 11 道三维测试题 |
| 新增 | `scripts/eval_hybrid_qa_v2.py` | 新版评估（含鲁棒性对比） |
| 新增 | `rag_core/eval/__init__.py` | |
| 新增 | `rag_core/eval/evaluator.py` | 评估框架（rule_score + verifier_score + 鲁棒性对比） |
| 新增 | `profiles/fast.yaml` | 单轮、Flash、不校验 |
| 新增 | `profiles/accurate.yaml` | 两轮、Pro、全校验 |

### 验证方式
- 跑 `eval_hybrid_qa_v2.py` 生成完整报告
- 对比标准文档 vs 脏文档的 score 差异
- 查询 Trace DB 生成趋势摘要
- 全量 `--profile accurate` 跑 11 题，确认平均 score > 0.85
- 对抗性测试题确认系统能诚实说"知识库未覆盖"

---

## 迭代 4：生产化增强（Schema 配置化 + 实体对齐 + 增量管道） ✅ 已完成

**目标**: 补齐三个缺失环节，使项目可复用到其他企业/领域。

### 4.1 Schema 配置化

将 NODE_LABELS、RELATIONSHIP_TYPES、KNOWN_ENTITIES 从硬编码 Python 移到 YAML 配置文件。
换企业时只需编辑 `profiles/kg_schema.yaml`，代码零改动。

### 4.2 Entity Resolution（实体对齐）

两层实体对齐：
- **规则层**：基于 `kg_schema.yaml` 中的 `entity_aliases` 别名表，零成本即时匹配
- **LLM 层**：对规则层未覆盖的实体，调用 LLM 识别中文/英文/缩写等别名关系

输出 `merge_map`，供抽取器和 Neo4j 导入使用。

### 4.3 增量抽取管道

通过文件哈希追踪已处理文档：
- **增量模式**（默认）：只抽取新/变更文档，合并到已有图谱
- **全量模式**（`--full`）：重抽全部文档，用于定期纠偏
- 向量库同步支持增量构建

### 文件清单

| 操作 | 文件 | 说明 |
|------|------|------|
| 新增 | `profiles/kg_schema.yaml` | 图谱 schema 配置（实体类型、关系类型、已知实体、别名表、Cypher 约束） |
| 重写 | `rag_core/kg/schema.py` | 从 YAML 动态加载，保持所有原有导出向后兼容 |
| 新增 | `rag_core/kg/entity_resolver.py` | 两层实体对齐（规则 + LLM） |
| 新增 | `rag_core/kg/pipeline.py` | 增量抽取管道（哈希追踪 + 合并 + entity resolution） |
| 新增 | `rag_core/kg/vector_builder.py` | 增量向量库构建 |
| 新增 | `scripts/run_kg_pipeline.py` | CLI 入口（`--full`、`--dry-run`、`--schema-check`） |

### 使用方式

```bash
python scripts/run_kg_pipeline.py --dry-run         # 查看哪些文档需要处理
python scripts/run_kg_pipeline.py                     # 增量抽取（只处理新文档）
python scripts/run_kg_pipeline.py --full              # 全量重抽
python scripts/run_kg_pipeline.py --schema-check      # 验证 schema 配置
```

### 换企业适配

只需编辑 `profiles/kg_schema.yaml`：
- 修改 `node_labels` 定义新的实体类型
- 修改 `relationship_types` 定义新的关系类型
- 修改 `known_entities` 填入领域已知实体
- 修改 `entity_aliases` 填入已知别名
- 代码零改动，`python scripts/run_kg_pipeline.py --full` 直接跑

---

## 迭代 5：向量检索优化（Phase 0-2） ✅ 已完成

**目标**: 提升向量检索召回率，建立可量化的检索评估体系。

### 5.1 Phase 0 — 评估框架

建立检索质量的量化评估能力：

- **Ground Truth 数据集**：11 道题的 chunk 级检索标注（relevant / partially_relevant）
- **检索指标模块**：Recall@K、Precision@K、MRR、nDCG@K
- **评估集成**：`EvalResult` 新增检索指标字段，报告自动输出检索质量段

### 5.2 Phase 1 — 快速修复

- **Cosine 距离**：ChromaDB collection 切换为 `hnsw:space: "cosine"`（原默认 L2），需全量重建
- **自纠错覆盖向量检索**：self-correction loop 新增 `vector_actions` 处理，修正 query 后走完整 HyDE + 多查询 + RRF 流程

### 5.3 Phase 2 — 查询变换

- **HyDE（假设性文档嵌入）**：生成 ~300 字假设文档，嵌入文档而非 query，桥接问答 embedding 不对称
- **多查询扩展**：生成 N 个语义等价的改写 query，各自独立检索
- **RRF 融合**：Reciprocal Rank Fusion 合并多路检索结果，score-free 且对不同距离尺度鲁棒
- **Profile 路由**：fast 跳过增强检索（低延迟），accurate 启用全部增强

### 文件清单

| 操作 | 文件 | 说明 |
|------|------|------|
| 新增 | `eval/retrieval_ground_truth.json` | 11 题 chunk 级 ground truth |
| 新增 | `rag_core/eval/retrieval_metrics.py` | Recall@K / Precision@K / MRR / nDCG |
| 新增 | `rag_core/agents/query_transformer.py` | HyDE + 多查询扩展 |
| 新增 | `rag_core/retrieval/rrf.py` | Reciprocal Rank Fusion |
| 重写 | `rag_core/agents/vector_tool.py` | 增加 HyDE / 多查询 / RRF 支持 |
| 修改 | `rag_core/config.py` | 新增 `profile_name` 字段 |
| 修改 | `rag_core/eval/evaluator.py` | 集成检索指标 |
| 修改 | `scripts/run_qa.py` | 自纠错向量重查 + profile 路由 |
| 修改 | `scripts/build_vector_db.py` | cosine 距离 |
| 修改 | `rag_core/kg/vector_builder.py` | cosine 距离 |
| 修改 | `scripts/eval_hybrid_qa_v2.py` | 传入 ground truth + qa_client |

### 使用方式

```bash
# 全量重建向量库（切换 cosine 距离后必须）
python scripts/build_vector_db.py

# fast 模式问答（跳过 HyDE/多查询，低延迟）
python scripts/run_qa.py --profile fast "问题"

# accurate 模式问答（启用 HyDE + 多查询 + RRF）
python scripts/run_qa.py --profile accurate "问题"

# 评估（报告自动包含检索指标）
python scripts/eval_hybrid_qa_v2.py --profile accurate
```
