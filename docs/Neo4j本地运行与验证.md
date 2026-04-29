# Neo4j 本地运行与验证

## 1. 环境说明

本 Demo 使用 Docker 启动一个独立 Neo4j 容器，避免和原项目中的 Neo4j 配置冲突。

端口：

- Neo4j Browser：`http://localhost:17474`
- Bolt：`bolt://localhost:17687`

账号：

- 用户名：`neo4j`
- 密码：`enterpriseRag2026`

## 2. 一键生成并导入图谱

在项目根目录执行：

```powershell
powershell -ExecutionPolicy Bypass -File .\rag\scripts\import_neo4j.ps1
```

脚本会自动完成：

1. 读取 `rag/enterprise_docs`。
2. 生成 `nodes.csv`、`relationships.csv`、`import.cypher`。
3. 启动 Neo4j Docker 容器。
4. 导入节点和关系。
5. 执行验证查询。

## 3. 手动执行

如果需要分步执行：

```powershell
cd rag
python .\scripts\extract_graph.py
docker compose up -d
docker compose exec -T neo4j cypher-shell -u neo4j -p enterpriseRag2026 -f /import/import.cypher
docker compose exec -T neo4j cypher-shell -u neo4j -p enterpriseRag2026 -f /import/validation_queries.cypher
```

## 4. 验证查询

### 查询错误码影响范围

```cypher
MATCH (e:ErrorCode {name: "PAYMENT_CALLBACK_TIMEOUT"})-[:AFFECTS]->(target)
RETURN labels(target) AS labels, target.name AS name;
```

### 查询支付回调接口写入的表

```cypher
MATCH (api:API {name: "/api/payment/callback"})-[r:READS_TABLE|WRITES_TABLE]->(t:DatabaseTable)
RETURN type(r) AS relation, t.name AS table_name;
```

### 查询错误码修复方案

```cypher
MATCH (e:ErrorCode {name: "PAYMENT_CALLBACK_TIMEOUT"})-[:FIXED_BY]->(s:Solution)
RETURN s.name AS solution, s.tool AS tool;
```

## 5. 停止容器

```powershell
cd rag
docker compose down
```

