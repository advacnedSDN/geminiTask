# 01_api_design_v1.md — 订单同步接口设计规范（v1.0）

## 1. 接口定义
- Endpoint: `POST /api/v1/orders/sync`
- 鉴权方式: `Authorization: Bearer <JWT>`
- 请求超时时间: **3000ms（3秒）**

## 2. 请求体字段
| 字段名 | 类型 | 必填 | 说明 |
| --- | --- | --- | --- |
| `order_id` | string | 是 | 全局唯一订单号，用作幂等键 |
| `amount_cents` | integer | 是 | 订单金额，单位：**分（整数）** |
| `retry_count` | integer | 否 | 最大重试次数：**3 次** |
| `callback_url` | string | 是 | 异步回调通知地址 |

## 3. 幂等与错误处理
- 重复提交相同 `order_id` 时，服务端应返回 `200 OK` 与原始处理结果，严禁重复扣款或报错。
- 下游超时统一返回 `504 Gateway Timeout`。
