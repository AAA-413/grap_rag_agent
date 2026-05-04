# Graph RAG 企业文档智能问答系统（Level 3 Multi-Agent）

基于 Few-shot LLM 知识图谱抽取 + 并行检索 + Self-correcting Loop + Strict Grounding 的企业文档智能问答系统。

## 架构概览

```
用户问题 → Planner（策略规划）
              ├──→ GraphTool（Neo4j Cypher 查询）  ──┐
              └──→ VectorTool（Chroma 向量检索）  ──┤  并行
                                                    ↓
              Answer Agent（Strict Grounding 带引用）
                                                    ↓
              Verifier（claims_check 三态校验）
                                                    ↓
              有 issue？→ RevisionPlanner → 重新执行（上限 2 轮）
              无 issue → 输出最终答案
```

### 核心能力

- **知识图谱抽取**：Few-shot 分步抽取（实体→关系→自检），Schema 校验，召回率 78%+
- **Schema 配置化**：图谱 schema 从 YAML 加载，换企业只需编辑 `profiles/kg_schema.yaml`
- **实体对齐**：两层 Entity Resolution（规则别名表 + LLM 识别），跨文档实体自动合并
- **增量抽取**：文件哈希追踪，只处理新/变更文档，向量库同步增量构建
- **并行检索**：ThreadPoolExecutor 并发 Graph + Vector，等齐汇合
- **向量检索增强**：HyDE（假设性文档嵌入）+ 多查询扩展 + RRF 融合，accurate profile 自动启用
- **检索评估体系**：Recall@K、Precision@K、MRR、nDCG 指标，11 题 ground truth 数据集
- **Self-correcting Loop**：Verifier 输出结构化 claims_check（refuted/confirmed/unverifiable），RevisionPlanner 精确定位修复目标，向量检索同步修正重查
- **Strict Grounding**：Answer Agent 输出 citation JSON（claim → source → evidence 三元组）
- **Cypher 安全**：黑名单 + 白名单双重校验，拒绝非只读操作
- **Trace 持久化**：SQLite 全量 trace 记录 + 趋势视图（score 趋势、幻觉率、回合分布）
- **三维评估**：11 题（5 正向 + 3 对抗 + 3 边界），含鲁棒性对比

## 快速开始

### 1. 环境准备

```bash
pip install -r requirements.txt
```

### 2. 配置 API Key

```bash
cp .env.example .env
# 编辑 .env，填入 DeepSeek API Key 和 Bailian API Key
```

### 3. 启动 Neo4j

```bash
docker compose up -d neo4j
```

### 4. 知识图谱抽取

```bash
# 增量抽取（只处理新/变更文档，推荐）
python scripts/run_kg_pipeline.py

# 全量重抽
python scripts/run_kg_pipeline.py --full

# 导入 Neo4j
python scripts/import_neo4j_v2.py

# 构建向量数据库（cosine 距离）
python scripts/build_vector_db.py
```

### 5. 运行问答

```bash
# Level 3 完整流水线
python scripts/run_qa.py "支付回调失败怎么修复？"

# 快速模式（单轮）
python scripts/run_qa.py --profile fast "PAYMENT_CALLBACK_TIMEOUT 影响哪些接口和表？"

# 交互式模式
python scripts/run_qa.py -i

# 查看 Trace 统计
python scripts/run_qa.py --stats
```

### 6. 批量评估

```bash
# 11 题三维评估
python scripts/eval_hybrid_qa_v2.py --profile accurate --dirty-doc
```

## 项目结构

```
rag/
├── rag_core/                        # 核心包
│   ├── config.py                    # 配置加载（config.yaml）
│   ├── client.py                    # 统一 LLMClient（OpenAI SDK，多 provider 可插拔）
│   ├── base_agent.py                # BaseAgent 基类（模板方法模式）
│   ├── kg/
│   │   ├── schema.py                # KG Schema（从 YAML 动态加载）
│   │   ├── few_shot_selector.py     # Few-shot 自动选取（覆盖率 + 复杂度排序）
│   │   ├── extractor.py             # 分步抽取器（实体→关系→自检）
│   │   ├── entity_resolver.py       # 实体对齐（规则 + LLM 两层）
│   │   ├── pipeline.py              # 增量抽取管道（哈希追踪 + 合并）
│   │   └── vector_builder.py        # 增量向量库构建
│   ├── agents/
│   │   ├── planner.py               # Query Planner + RevisionPlanner
│   │   ├── cypher.py                # Cypher 生成 + 黑/白名单校验
│   │   ├── graph_tool.py            # Neo4j Cypher 执行器
│   │   ├── vector_tool.py           # Chroma 向量检索（支持 HyDE/多查询/RRF）
│   │   ├── query_transformer.py     # 查询变换（HyDE + 多查询扩展）
│   │   ├── answer.py                # Strict Grounding Answer
│   │   └── verifier.py              # claims_check 三态校验
│   ├── retrieval/
│   │   └── rrf.py                   # Reciprocal Rank Fusion 多路融合
│   ├── trace/
│   │   ├── db.py                    # Trace SQLite（趋势视图）
│   │   └── reporter.py              # 终端可视化
│   └── eval/
│       ├── evaluator.py             # 评估框架（含检索指标集成）
│       └── retrieval_metrics.py     # 检索质量指标（Recall/Precision/MRR/nDCG）
├── profiles/
│   ├── kg_schema.yaml               # 图谱 Schema 配置（实体类型/关系类型/别名）
│   ├── fast.yaml                    # 快速模式配置
│   └── accurate.yaml                # 准确模式配置
├── scripts/
│   ├── extract_graph.py             # 规则抽取 baseline
│   ├── llm_extract_graph.py         # LLM 抽取
│   ├── import_neo4j_v2.py           # Neo4j 导入
│   ├── build_vector_db.py           # Chroma 向量库构建
│   ├── run_kg_pipeline.py           # 增量抽取管道 CLI
│   ├── run_qa.py                    # 统一 CLI（--mode v1|v2）
│   ├── eval_hybrid_qa_v2.py         # 批量评估
│   └── multi_agent_hybrid_qa.py     # V1 多 Agent（保留）
├── config.yaml                      # 多模型 + Agent 配置
├── docker-compose.yml               # Neo4j Docker
├── enterprise_docs/                 # 7 篇企业文档（含 1 篇脏文档）
├── eval/
│   ├── test_questions.json          # V1 5 题
│   ├── test_questions_v2.json       # 11 题三维测试集
│   └── retrieval_ground_truth.json  # 检索 Ground Truth（chunk 级标注）
├── graph_output/                    # 规则抽取结果
├── llm_graph_output/                # LLM 抽取结果
└── vector_db/                       # Chroma 向量库
```

## 模型配置

| 场景 | 模型 | 说明 |
|------|------|------|
| KG 抽取 | DeepSeek-V4-Pro | 离线，质量优先 |
| 问答 | DeepSeek-V4-Flash | 在线，延迟优先 |
| Fallback | qwen-plus | Flash 不可用时降级 |
| Embedding | text-embedding-v4 | Bailian，向量检索 |

配置见 `config.yaml`，支持 `--profile fast|accurate` 切换。

Profile 差异：

| 能力 | fast | accurate |
|------|------|----------|
| 自修正轮次 | 1（跳过） | 2 |
| HyDE 假设文档 | 跳过 | 启用 |
| 多查询扩展 | 跳过 | 启用 |
| RRF 融合 | 跳过 | 启用 |

## 评估基准

11 题三维评估（profile: accurate, max_rounds=2）：

| 指标 | 值 |
|------|-----|
| 成功率 | **11/11 (100%)** |
| 平均 Verifier 分 | **0.991** |
| 平均 Rule 分 | 0.765 |
| 平均回合数 | 1.73 |
| 平均延迟 | 45.5s |
| 幻觉率 | **0.0%** |
| 低风险率 | 100% |
| 对抗通过率 | 100% |

分维度：

| 类别 | 数量 | Rule | Verifier |
|------|------|------|----------|
| Happy Path | 5 | 0.917 | 0.990 |
| Adversarial | 3 | 0.500 | 1.000 |
| Boundary | 3 | 0.778 | 0.983 |

脏文档鲁棒性对比：dirty doc score **1.00**（与标准文档一致，无退化）。

### 检索策略对比实验

PlannerAgent 根据问题语义自主选择检索策略。11 题中 7 题选择 graph，4 题选择 hybrid。

| 指标 | 纯向量 (11题) | 纯图谱 (7题) | 混合 (4题) |
|------|:---:|:---:|:---:|
| Vector Recall@6 | 0.192 | 0.107 | **0.341** |
| Vector Precision@6 | 0.182 | 0.071 | **0.375** |
| Vector MRR | 0.167 | 0.036 | **0.396** |
| Graph Confirmed Ratio | N/A | **1.000** | 0.944 |
| Verifier Score | 0.991 | **1.000** | 0.975 |

关键发现：
- **图谱类问题**（实体查询、依赖追溯、表 IO）：Cypher 关系遍历完美覆盖，向量几乎无贡献
- **混合类问题**（错误码排查、修复方案、开放问答）：向量捕捉文档上下文，图谱提供结构化事实，互补效果最佳
- **纯向量不足**：embedding 相似度无法替代 Cypher 关系遍历，图谱类问题 recall 仅 0.107

评估命令：`python scripts/eval_hybrid_qa_v2.py --profile accurate`

## 技术栈

- **LLM**：OpenAI SDK（DeepSeek + Bailian）
- **知识图谱**：Neo4j 5.18（Docker）
- **向量数据库**：ChromaDB（本地持久化）
- **Trace**：SQLite + 趋势视图
- **并发**：ThreadPoolExecutor
