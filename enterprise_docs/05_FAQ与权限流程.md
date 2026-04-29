# FAQ 与权限流程

## 文档信息

- 文档类型：FAQ
- 所属领域：交易中台
- 维护团队：SRE 值班组
- 最近更新：2026-04-17

## FAQ

### Q1：用户支付成功，但订单仍然显示待支付怎么办？

先查询 `payment_order` 表确认支付单状态是否为 `SUCCESS`。如果支付成功，再查询 `payment_callback_log` 表确认回调是否被 PaymentService 正常处理。如果错误码为 `PAYMENT_CALLBACK_TIMEOUT`，执行 `payment-callback-replay-job`。如果回调已成功但订单仍为 `WAIT_PAY`，执行 `order-status-compensation-job`。

### Q2：如何判断是库存问题还是支付问题导致下单失败？

查看 `/api/order/create` 返回的错误码。如果错误码是 `INVENTORY_RESERVE_FAILED`，优先检查 InventoryService 和 `inventory_reservation` 表。如果错误码是 `PAYMENT_ORDER_CREATE_FAILED`，优先检查 PaymentService 和 `payment_order` 表。

### Q3：如何查询某个订单完整状态流转？

使用订单号查询 `order_main` 获取当前状态，再查询 `order_status_history` 获取历史状态。必要时结合 `payment_order` 和 `payment_callback_log` 确认支付状态。

### Q4：支付回调重放需要谁审批？

测试环境不需要审批。预发环境需要支付研发组负责人审批。生产环境需要支付研发组负责人和 SRE 值班负责人共同审批。

## 权限申请流程

### 生产只读数据库权限

申请人需要在权限平台提交生产只读权限申请，填写业务原因、查询表名和预计使用时间。

审批链路：

1. 直属负责人审批。
2. 数据平台组审批。
3. SRE 值班负责人审批。

可申请表：

- `order_main`
- `order_status_history`
- `payment_order`
- `payment_callback_log`
- `inventory_reservation`

### 生产补偿任务执行权限

补偿任务包括 `payment-callback-replay-job` 和 `order-status-compensation-job`。

审批链路：

1. 业务系统负责人审批。
2. SRE 值班负责人审批。
3. 变更窗口确认。

执行要求：

- 必须记录工单号。
- 必须记录执行人。
- 必须在执行后回填验证结果。

