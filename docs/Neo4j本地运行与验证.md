# Neo4j 本地运行与验证

## 1. 环境说明

使用 Docker 启动独立 Neo4j 5.18 容器。

端口：
- Neo4j Browser：`http://localhost:17474`
- Bolt：`bolt://localhost:17687`

账号：
- 用户名：`neo4j`
- 密码：`enterpriseRag2026`

## 2. 启动 Neo4j

```powershell
cd rag
docker compose up -d neo4j
```

## 3. KG 抽取与导入（推荐流程）

```powershell
# Step 1: LLM Few-shot 抽取（输出 llm_graph_output/）
python scripts/llm_extract_graph.py

# Step 2: 导入 Neo4j（自动清旧图→创建约束→导入→验证）
python scripts/import_neo4j_v2.py
```

导入结果：38 个唯一节点，76 个唯一关系。

## 4. 规则基线导入（保留）

```powershell
python scripts/extract_graph.py
powershell -ExecutionPolicy Bypass -File .\scripts\import_neo4j.ps1
```

## 5. 验证查询

可通过 Neo4j Browser 或命令行验证：

```cypher
-- 错误码影响范围
MATCH (e:ErrorCode {name: "PAYMENT_CALLBACK_TIMEOUT"})-[:AFFECTS]->(target)
RETURN labels(target) AS labels, target.name AS name

-- 接口读写表
MATCH (api:API {name: "/api/payment/callback"})-[r:READS_TABLE|WRITES_TABLE]->(t:DatabaseTable)
RETURN type(r) AS relation, t.name AS table_name

-- 修复方案
MATCH (e:ErrorCode {name: "PAYMENT_CALLBACK_TIMEOUT"})-[:FIXED_BY]->(s:Solution)
RETURN s.name AS solution, s.tool AS tool

-- 服务依赖链路
MATCH (s:Service {name: "OrderService"})-[:DEPENDS_ON]->(dep:Service)
RETURN collect(dep.name) AS dependencies

-- 排障手册完整方案
MATCH (r:Runbook)-[:FIXED_BY]->(s:Solution)
OPTIONAL MATCH (e:ErrorCode)-[:HAS_RUNBOOK]->(r)
RETURN r.name AS runbook, collect(DISTINCT e.name) AS errors,
       s.name AS solution, s.tool AS tool
```

也可通过 Python 直接查询：

```powershell
python -c "
from rag_core.agents.graph_tool import GraphTool
gt = GraphTool('neo4j', 'enterpriseRag2026')
print(gt.run('MATCH (n) RETURN count(n) AS total_nodes'))
"
```

## 6. 停止容器

```powershell
docker compose down
```
