# 企业文档知识图谱自动构建与智能问答验证系统

本目录用于放置一个小型 Graph RAG Demo。Demo 主题从原项目的食谱问答迁移为企业内部文档场景，重点展示 Agentic Coding 如何完成文档理解、知识图谱构建、Cypher 查询生成、智能问答和结果验证。

## 目录结构

```text
rag/
├── docs/
│   └── 产品功能与场景说明.md
├── scripts/
│   ├── extract_graph.py
│   ├── build_vector_db.py
│   ├── import_neo4j.ps1
│   ├── llm_graph_qa.py
│   ├── llm_extract_graph.py
│   ├── multi_agent_hybrid_qa.py
│   └── eval_hybrid_qa.py
├── docker-compose.yml
├── .env.example
├── eval/
│   └── test_questions.json
├── graph_output/
│   ├── nodes.csv
│   ├── relationships.csv
│   ├── import.cypher
│   └── validation_queries.cypher
└── enterprise_docs/
    ├── 01_平台概览.md
    ├── 02_订单服务接口说明.md
    ├── 03_支付回调失败排查手册.md
    ├── 04_核心数据表说明.md
    ├── 05_FAQ与权限流程.md
    └── 06_历史故障复盘.md
```

## Demo 范围

本 Demo 使用虚构企业“星河零售”的订单履约与支付中台作为业务背景。文档规模刻意控制较小，但覆盖企业知识库中常见的服务说明、接口文档、数据库表、排障手册、FAQ、权限流程和事故复盘。

后续系统可以从这些文档中抽取实体和关系，写入 Neo4j，并结合向量检索完成问答验证。

## 生成图谱导入数据

```bash
python rag/scripts/extract_graph.py
```

脚本会读取 `rag/enterprise_docs`，输出 `rag/graph_output/nodes.csv`、`relationships.csv`、`import.cypher` 和 `validation_queries.cypher`。

## 启动 Neo4j 并导入

```powershell
powershell -ExecutionPolicy Bypass -File .\rag\scripts\import_neo4j.ps1
```

Neo4j Browser 地址：`http://localhost:17474`。

## 大模型增强问答

复制并填写百炼配置：

```powershell
copy .\rag\.env.example .\rag\.env
```

运行：

```powershell
python .\rag\scripts\llm_graph_qa.py "PAYMENT_CALLBACK_TIMEOUT 会影响哪些接口和表？" --show-cypher
```

## 向量数据库 + 图数据库混合问答

构建 Chroma 向量数据库：

```powershell
python .\rag\scripts\build_vector_db.py
```

运行多 Agent 混合问答：

```powershell
python .\rag\scripts\multi_agent_hybrid_qa.py "支付回调失败应该怎么修复？"
```

调试完整 Agent trace：

```powershell
python .\rag\scripts\multi_agent_hybrid_qa.py "支付回调失败应该怎么修复？" --debug
```

## LLM 图谱抽取与批量评估

运行 LLM Extraction Agent：

```powershell
python .\rag\scripts\llm_extract_graph.py --limit 2
```

运行混合问答批量评估：

```powershell
python .\rag\scripts\eval_hybrid_qa.py --limit 3
```

完整运行命令见 [运行命令清单](./docs/运行命令清单.md)，测试结果见 [测试与验证结果](./docs/测试与验证结果.md)。
