# 知识图谱 Schema 设计

## 1. 设计原则

本 Demo 的知识图谱用于支撑企业文档问答与排障验证。Schema 设计遵循以下原则：

1. 节点类型保持少量稳定，避免为了演示引入过多概念。
2. 关系类型服务于问答验证，优先覆盖“依赖、读写、影响、修复、负责”。
3. 每个节点和关系都保留来源文档，保证答案可追溯。
4. 图谱能够回答跨文档问题，而不只是复述单个文档片段。

## 2. 节点类型

### 2.1 Service

表示企业内部服务或系统模块。

示例：

- OrderService
- PaymentService
- InventoryService
- FulfillmentService

属性：

| 属性 | 说明 |
| --- | --- |
| name | 服务名称 |
| description | 服务描述 |
| owner | 负责人或负责团队 |
| domain | 所属业务域 |
| source_file | 来源文档 |

### 2.2 API

表示服务暴露的接口。

示例：

- `/api/order/create`
- `/api/order/status`
- `/api/payment/create`
- `/api/payment/callback`

属性：

| 属性 | 说明 |
| --- | --- |
| name | 接口路径 |
| description | 接口功能 |
| method | 请求方法，Demo 中可为空 |
| source_file | 来源文档 |

### 2.3 DatabaseTable

表示企业系统中的数据库表。

示例：

- `order_main`
- `order_status_history`
- `payment_order`
- `payment_callback_log`
- `inventory_reservation`

属性：

| 属性 | 说明 |
| --- | --- |
| name | 表名 |
| description | 表说明 |
| domain | 所属领域 |
| source_file | 来源文档 |

### 2.4 ErrorCode

表示接口或服务可能出现的错误码。

示例：

- `PAYMENT_CALLBACK_TIMEOUT`
- `PAYMENT_SIGNATURE_INVALID`
- `INVENTORY_RESERVE_FAILED`
- `ORDER_CREATE_PARAM_INVALID`

属性：

| 属性 | 说明 |
| --- | --- |
| name | 错误码 |
| description | 错误含义 |
| severity | 严重级别，Demo 中可为空 |
| source_file | 来源文档 |

### 2.5 Runbook

表示排障手册或标准操作流程。

示例：

- 支付回调失败排查手册

属性：

| 属性 | 说明 |
| --- | --- |
| name | 手册名称 |
| scope | 适用范围 |
| source_file | 来源文档 |

### 2.6 Incident

表示历史故障或事故复盘。

示例：

- INC-20260412-001
- 支付回调延迟导致订单状态未更新

属性：

| 属性 | 说明 |
| --- | --- |
| name | 故障名称 |
| incident_id | 故障编号 |
| start_time | 发生时间 |
| recovery_time | 恢复时间 |
| impact | 影响范围 |
| root_cause | 根因 |
| source_file | 来源文档 |

### 2.7 Solution

表示修复动作、补偿任务或处理方案。

示例：

- 重放支付回调
- 补偿订单状态
- 扩容 PaymentService 实例
- 增加队列削峰能力

属性：

| 属性 | 说明 |
| --- | --- |
| name | 方案名称 |
| description | 方案说明 |
| tool | 关联工具 |
| source_file | 来源文档 |

### 2.8 Team

表示组织团队、负责人或协作方。

示例：

- 交易研发组
- 支付研发组
- 供应链研发组
- SRE 值班组
- 数据平台组

属性：

| 属性 | 说明 |
| --- | --- |
| name | 团队名称 |
| responsibility | 责任范围 |
| source_file | 来源文档 |

## 3. 关系类型

### 3.1 OWNS

表示团队负责服务、数据表、Runbook 或故障处置。

示例：

```text
(:Team {name: "支付研发组"})-[:OWNS]->(:Service {name: "PaymentService"})
```

### 3.2 EXPOSES_API

表示服务暴露某个接口。

示例：

```text
(:Service {name: "PaymentService"})-[:EXPOSES_API]->(:API {name: "/api/payment/callback"})
```

### 3.3 DEPENDS_ON

表示服务依赖另一个服务。

示例：

```text
(:Service {name: "OrderService"})-[:DEPENDS_ON]->(:Service {name: "PaymentService"})
```

### 3.4 CALLS_API

表示接口调用另一个接口。

示例：

```text
(:API {name: "/api/order/create"})-[:CALLS_API]->(:API {name: "/api/payment/create"})
```

### 3.5 READS_TABLE

表示服务或接口读取数据库表。

示例：

```text
(:API {name: "/api/order/status"})-[:READS_TABLE]->(:DatabaseTable {name: "order_main"})
```

### 3.6 WRITES_TABLE

表示服务或接口写入数据库表。

示例：

```text
(:API {name: "/api/payment/callback"})-[:WRITES_TABLE]->(:DatabaseTable {name: "payment_callback_log"})
```

### 3.7 HAS_ERROR

表示服务或接口可能产生某个错误码。

示例：

```text
(:API {name: "/api/payment/callback"})-[:HAS_ERROR]->(:ErrorCode {name: "PAYMENT_CALLBACK_TIMEOUT"})
```

### 3.8 AFFECTS

表示错误码或故障影响某个服务、接口或数据表。

示例：

```text
(:ErrorCode {name: "PAYMENT_CALLBACK_TIMEOUT"})-[:AFFECTS]->(:DatabaseTable {name: "order_main"})
```

### 3.9 HAS_RUNBOOK

表示错误码、服务或故障关联某个排障手册。

示例：

```text
(:ErrorCode {name: "PAYMENT_CALLBACK_TIMEOUT"})-[:HAS_RUNBOOK]->(:Runbook {name: "支付回调失败排查手册"})
```

### 3.10 FIXED_BY

表示错误码、故障或排障手册可以通过某个方案修复。

示例：

```text
(:ErrorCode {name: "PAYMENT_CALLBACK_TIMEOUT"})-[:FIXED_BY]->(:Solution {name: "重放支付回调"})
```

```text
(:Runbook {name: "支付回调失败排查手册"})-[:FIXED_BY]->(:Solution {name: "补偿订单状态"})
```

### 3.11 RELATED_TO_INCIDENT

表示错误码、服务或表与历史故障相关。

示例：

```text
(:ErrorCode {name: "PAYMENT_CALLBACK_TIMEOUT"})-[:RELATED_TO_INCIDENT]->(:Incident {incident_id: "INC-20260412-001"})
```

## 4. 实体归一化规则

### 4.1 服务名称

服务统一使用英文服务名作为主键。

| 原文表达 | 归一化结果 |
| --- | --- |
| 订单服务 | OrderService |
| 支付服务 | PaymentService |
| 库存服务 | InventoryService |
| 履约服务 | FulfillmentService |

### 4.2 数据表

数据表统一保留小写下划线表名。

示例：

- `payment_callback_log`
- `order_status_history`

### 4.3 错误码

错误码统一保留大写下划线形式。

示例：

- `PAYMENT_CALLBACK_TIMEOUT`
- `PAYMENT_SIGNATURE_INVALID`

### 4.4 团队

团队名称使用中文原文。

示例：

- 支付研发组
- 交易研发组
- SRE 值班组

## 5. 最小图谱样例

以下是 Demo 中必须构建出的核心路径：

```text
支付研发组
  -[:OWNS]->
PaymentService
  -[:EXPOSES_API]->
/api/payment/callback
  -[:WRITES_TABLE]->
payment_callback_log

/api/payment/callback
  -[:HAS_ERROR]->
PAYMENT_CALLBACK_TIMEOUT
  -[:AFFECTS]->
order_main

PAYMENT_CALLBACK_TIMEOUT
  -[:HAS_RUNBOOK]->
支付回调失败排查手册
  -[:FIXED_BY]->
重放支付回调

PAYMENT_CALLBACK_TIMEOUT
  -[:RELATED_TO_INCIDENT]->
INC-20260412-001
```

## 6. 验证用 Cypher

### 6.1 查询某个错误码影响范围

```cypher
MATCH (e:ErrorCode {name: "PAYMENT_CALLBACK_TIMEOUT"})-[:AFFECTS]->(target)
RETURN labels(target) AS labels, target.name AS name
```

### 6.2 查询接口读写哪些表

```cypher
MATCH (api:API {name: "/api/payment/callback"})-[r:READS_TABLE|WRITES_TABLE]->(t:DatabaseTable)
RETURN type(r) AS relation, t.name AS table_name
```

### 6.3 查询故障对应的修复方案

```cypher
MATCH (e:ErrorCode {name: "PAYMENT_CALLBACK_TIMEOUT"})-[:FIXED_BY]->(s:Solution)
RETURN s.name AS solution, s.tool AS tool
```

### 6.4 查询服务依赖链路

```cypher
MATCH (s:Service {name: "OrderService"})-[:DEPENDS_ON]->(dep:Service)
RETURN s.name AS service, collect(dep.name) AS dependencies
```

### 6.5 查询历史故障影响对象

```cypher
MATCH (i:Incident {incident_id: "INC-20260412-001"})<-[:RELATED_TO_INCIDENT]-(n)
RETURN labels(n) AS labels, n.name AS name
```

## 7. 问答能力映射

| 用户问题 | 需要的图谱能力 |
| --- | --- |
| PAYMENT_CALLBACK_TIMEOUT 影响哪些接口和表？ | ErrorCode -> AFFECTS -> API / DatabaseTable |
| 支付回调失败时应该怎么排查？ | ErrorCode -> HAS_RUNBOOK -> Runbook |
| 哪些接口会写入 payment_callback_log？ | API -> WRITES_TABLE -> DatabaseTable |
| OrderService 依赖哪些服务？ | Service -> DEPENDS_ON -> Service |
| INC-20260412-001 的根因和修复方案是什么？ | Incident 属性 + RELATED_TO_INCIDENT + FIXED_BY |

## 8. 后续实现建议

后续可以基于该 Schema 实现三个脚本：

1. `extract_graph.py`：从 Markdown 文档抽取节点和关系。
2. `import_neo4j.py`：将节点和关系写入 Neo4j。
3. `verify_graph.py`：执行验证 Cypher，输出测试结果。
