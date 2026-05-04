# 运维手册：支付回调故障处理（Confluence 导出）

> 本文档模拟企业 Confluence Wiki 导出格式，包含术语混用、非标准格式、隐含上下文等真实噪音特征。

## 页面信息

- **创建者**: 老王（支付研发组）
- **最后修改**: zhangwei 于 2026-03-15
- **所属空间**: 交易中台运维手册

---

## 1. 回调失败怎么办？

支付回调出问题时，运维通常会查 **回调日志表**（也叫 payment_callback_log 或 callback 记录表），看看支付渠道有没有真的发过回调过来。

### 常见错误码

| 错误码 | 意思 | 怎么办 |
|--------|------|--------|
| PAYMENT_CALLBACK_TIMEOUT | 回调超了 | 见下文"超时处理" |
| SIGNATURE_INVALID | 签名没过 | 检查支付渠道的 key 配对了没，有时候是对方换了密钥我们没同步 |
| `NETWORK_ERROR` | 网络炸了 | 重试一般能好，超过 3 次还不行就找 SRE |

> 注：SIGNATURE_INVALID 和 PAYMENT_SIGNATURE_INVALID 在旧文档里混着用的，其实是一个东西。

## 2. 超时处理流程

**Step 1**: 先查支付单表（payment_order），确认这笔单子到底付成功了没。`status=SUCCESS` 说明钱收到了但是回调没处理完。

**Step 2**: 去回调日志表搜 `error_code=PAYMENT_CALLBACK_TIMEOUT`，找到对应的 traceId。

**Step 3**: 用 traceId 去订单主表和状态历史表（order_main + order_status_history）看订单走到了哪一步。卡在 `WAIT_PAY` 就说明回调没通知到位。

**Step 4**: 执行补偿：
- 工具 1: `payment-callback-replay-job`，用法参考排班手册第 3 节
- 工具 2: 如果 replay 后订单状态还是不对，需要**手动跑 order-status-compensation-job**（注意这个 job 需要交易组的审批，直接找小王就行）

**Step 5**: 补偿完了去 `/api/order/status` 查一下订单状态，确认变成 PAID。

## 3. 关键接口

支付相关的接口主要有这几个：
- 创建支付单的：`/api/payment/create`
- 接收回调的：`/api/payment/callback`（**注意这个接口挂了的话很多功能会连锁出问题**）
- 查询订单的：`/api/order/status`

回调接口的 SLA 是 99.9%，超过这个阈值会触发 SRE 告警。

## 4. 涉及的团队

- **支付组**: 负责 PaymentService 和支付回调相关 bug。联系人老王（跳槽了找小张）
- **交易组**: 订单状态补偿需要他们审批。之前他们处理过类似的超时问题。
- **SRE 组**: 接告警的，24 小时值班，找不到人可以升级到支付组或交易组。
- **数据组**: 需要批量修复数据的时候才用到，一般问题不涉及。

> 客服那边如果接到用户投诉说"付了钱但订单没更新"，告诉他们等 5 分钟，系统会自动补偿。如果 5 分钟还没好，再让他们升级到支付组。

## 5. 历史问题

上一次大面积的超时故障是去年的事，后来老王他们把 PaymentService 的线程池调大了（具体调了多少不记得了，大概翻了一倍）。还加了一个**削峰队列**，缓解高峰期压力。

另外 pay-callback-replay（就是重放工具）经历了几次版本更新，现在可以自动识别超时回调并重放，不需要人工盯着了。

---

*本文档由 Confluence 自动导出，格式可能和原始 Markdown 有偏差。*
