# 知识图谱 Schema 设计（Level 3 版本）

## 1. 设计原则

1. 节点类型保持少量稳定（8 种），避免为了演示引入过多概念。
2. 关系类型服务于问答验证（11 种），优先覆盖"负责、暴露、依赖、读写、影响、修复"。
3. 每个节点和关系保留来源文档（source_files / evidence），保证答案可追溯。
4. Schema 定义作为 Cypher 白名单校验的依据。

## 2. 节点类型（8 种）

| 标签 | 说明 | 示例 | 属性 |
|------|------|------|------|
| Service | 企业服务或系统模块 | OrderService, PaymentService | name, description, domain |
| API | 服务暴露的接口 | /api/payment/callback | name, description, method |
| DatabaseTable | 数据库表 | payment_callback_log, order_main | name, description, domain |
| ErrorCode | 错误码 | PAYMENT_CALLBACK_TIMEOUT | name, errorDescription, severity |
| Runbook | 排障手册或 SOP | 支付回调失败排查手册 | name, scope |
| Incident | 历史故障/事故 | INC-20260412-001 | name, incident_id, impact, root_cause |
| Solution | 修复动作/补偿任务 | 重放支付回调, 补偿订单状态 | name, description, tool |
| Team | 组织团队 | 支付研发组, 交易研发组 | name, team_responsibility |

所有节点继承 `Entity` 基标签，共享 `node_id` 唯一约束。

## 3. 关系类型（11 种）

| 关系 | from | to | 说明 |
|------|------|-----|------|
| OWNS | Team | Service/Table/Runbook/Incident | 团队负责 |
| EXPOSES_API | Service | API | 服务暴露接口 |
| CALLS_API | API | API | 接口间调用 |
| DEPENDS_ON | Service | Service | 服务依赖 |
| READS_TABLE | API/Service | DatabaseTable | 读表 |
| WRITES_TABLE | API/Service | DatabaseTable | 写表 |
| HAS_ERROR | API/Service | ErrorCode | 可能产生错误 |
| AFFECTS | ErrorCode/Incident | Service/API/Table | 影响范围 |
| HAS_RUNBOOK | ErrorCode/Service/Incident | Runbook | 关联排障手册 |
| FIXED_BY | ErrorCode/Runbook | Solution | 修复方案 |
| RELATED_TO_INCIDENT | ErrorCode/Service/Table | Incident | 与故障关联 |

## 4. 核心查询路径

```text
支付研发组 → OWNS → PaymentService
PaymentService → EXPOSES_API → /api/payment/callback
/api/payment/callback → WRITES_TABLE → payment_callback_log
/api/payment/callback → HAS_ERROR → PAYMENT_CALLBACK_TIMEOUT
PAYMENT_CALLBACK_TIMEOUT → AFFECTS → order_main
PAYMENT_CALLBACK_TIMEOUT → HAS_RUNBOOK → 支付回调失败排查手册
支付回调失败排查手册 → FIXED_BY → 重放支付回调
PAYMENT_CALLBACK_TIMEOUT → RELATED_TO_INCIDENT → INC-20260412-001
```

## 5. 验证用 Cypher

```cypher
-- 查询错误码影响范围
MATCH (e:ErrorCode {name: "PAYMENT_CALLBACK_TIMEOUT"})-[:AFFECTS]->(target)
RETURN labels(target) AS labels, target.name AS name

-- 查询接口读写表
MATCH (api:API {name: "/api/payment/callback"})-[r:READS_TABLE|WRITES_TABLE]->(t:DatabaseTable)
RETURN type(r) AS relation, t.name AS table_name

-- 查询故障修复方案
MATCH (e:ErrorCode {name: "PAYMENT_CALLBACK_TIMEOUT"})-[:FIXED_BY]->(s:Solution)
RETURN s.name AS solution, s.tool AS tool

-- 查询服务依赖链路
MATCH (s:Service {name: "OrderService"})-[:DEPENDS_ON]->(dep:Service)
RETURN collect(dep.name) AS dependencies

-- 查询排障手册下的完整修复方案
MATCH (r:Runbook)-[:FIXED_BY]->(s:Solution)
OPTIONAL MATCH (e:ErrorCode)-[:HAS_RUNBOOK]->(r)
RETURN r.name AS runbook, collect(DISTINCT e.name) AS errors,
       s.name AS solution, s.tool AS tool
```

## 6. 问答能力映射

| 用户问题 | 图谱能力 |
|----------|----------|
| PAYMENT_CALLBACK_TIMEOUT 影响哪些接口和表？ | ErrorCode → AFFECTS → API / Table |
| 支付回调失败怎么修复？ | ErrorCode → HAS_RUNBOOK → Runbook → FIXED_BY → Solution |
| OrderService 依赖哪些服务？ | Service → DEPENDS_ON → Service |
| /api/payment/callback 写入哪张表？ | API → WRITES_TABLE → Table |
| PaymentService 涉及哪些接口和表？ | Service → EXPOSES_API + WRITES_TABLE/READS_TABLE |
| INC-20260412-001 关联了哪些？ | Incident ← RELATED_TO_INCIDENT |

## 7. Cypher 安全机制

基于 Schema 的双重校验：

1. **黑名单**：拒绝 CREATE, DELETE, SET, MERGE, DROP, REMOVE, DETACH
2. **白名单**：
   - 标签必须来自 8 种节点类型 + Entity
   - 关系类型必须来自 11 种定义
   - 未知标签/关系 → 拒绝执行
