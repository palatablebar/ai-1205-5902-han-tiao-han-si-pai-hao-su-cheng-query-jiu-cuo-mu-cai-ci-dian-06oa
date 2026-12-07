# 接口与契约规范 (`SPEC.md`)

## 1. 服务契约概览

`welding_rod_query` 对外暴露纯标准库 `ThreadingHTTPServer` HTTP JSON 接口与命令行工具，端口默认为容器内 `8000`（Compose 映射宿主机 `18702`），状态存储通过环境变量 `WELD_DB_PATH` 指定（默认 `/app/var/welding_query.db`）。

## 2. HTTP API 规范

### 2.1 `GET /healthz`
- 返回 `200 OK`：
```json
{
  "status": "ok",
  "service": "welding-rod-query",
  "revision": 1,
  "version_tag": "dict-v2026.12.01-base",
  "config_hash": "4d3c...",
  "journal_mode": "wal"
}
```

### 2.2 `GET /routes`
- 返回 `200 OK`，列出所有受支持路由及方法摘要。

### 2.3 `POST /api/v1/welding/query`
- 请求体字段：
  - `query` (string, 必填)：焊工原始查询文本（允许包含全角字符、Emoji 与车间俗称）。
  - `base_metal` (string, 可选)：母材钢号，未提供时从查询文本提取。
  - `base_metal_b` (string, 可选)：异种钢对接第二侧母材钢号；与 `base_metal` 同时出现时进入异种钢对接流程。仅提供单侧且查询文本含另一侧钢号时自动补全。
  - `service_temp_c` (integer, 可选)：服役最低冲击试验温度（℃），未提供时取查询提取温度或母材默认温度。
  - `preheat_temp_c` (integer, 可选)：预热温度（℃）。与服役温度独立识别，永不参与冲击/氢门槛计算。
  - `interpass_temp_c` (integer, 可选)：道间/层间温度（℃）。与服役温度独立识别。
  - `expected_config_hash` (string, 可选)：调用方期望命中的词典 `config_hash`，不匹配时返回 `409 Conflict`。
  - `override_logits` (array[float], 可选)：校准探针原始 logits，用于 `±500` 极端数值稳定性检验。
- 异种钢对接语义：
  - 两侧母材先各自归一为等价类代表元，再以确定性顺序（高强侧优先）输出 `joint_label`（如 `Q460D/Q355B`），两侧输入换序结果一致。
  - 等强匹配以高强侧为强度目标；门禁 KV2 取两侧较严者，扩散氢上限取两侧较紧者；任一侧或接头冷裂风险开启低氢约束。
  - 低温服役（`service_temp_c <= -20`）时改写图启用低氢硬掩码，阻断酸性/纤维素焊条（`E4303`/`J422`/`E6010`）。
  - 预热与道间温度单独出现在 `thermal_conditions` 中，相同工况下输入顺序变化不改变服役温度。
- 成功响应 `200 OK`：返回 `trace_id`、`config_hash`、`version_tag`、`effective_service_temp_c`、`effective_preheat_temp_c`、`effective_interpass_temp_c`、`thermal_conditions`、`dissimilar_joint`、`lexer`、`base_metal`、`rewrite_graph`、`toughness_gate`、`calibration`、`final_recommendations` 与 `ledger_entry`。

### 2.4 `POST /api/v1/welding/canary/publish`
- 请求体字段：
  - `expected_revision` (integer, 可选，默认当前修订号)
  - `version_tag` (string, 默认 `dict-v2026.12.05-arctic`)
  - `canary_percent` (integer, `[0, 100]`)
  - `policy_overrides` (object, 可选)
- 乐观锁冲突响应 `409 Conflict`：当数据库当前 `revision != expected_revision` 时拒绝提交。

### 2.5 `POST /api/v1/welding/canary/revert`
- 请求体字段：`expected_revision` (integer)、`operator` (string)、`reason` (string)。
- 将激活策略恢复为修订号 `1` 的基线策略并递增修订号，同时向 M3/M4/M7 广播失效。

### 2.6 `GET /api/v1/welding/ledger/summary`
- 返回 `WeldAuditLedgerService` 汇总快照，包含 `active_config_hash`、`total_queries`、`ood_rejected_count`、`blocked_tickets_total`、`top_grades` 与 `cache_hit`。

## 3. CLI 子命令规范

- `demo`：运行 `sample_data/welder_queries.json`，输出 JSON 结果摘要。
- `degraded`：运行 `sample_data/dirty_welding_cases.json`，校验字节 Offset 还原、环路消除、降级拦截、低温阻断、极端 logits 与 OOD 拒识。
- `normalize --query ... [--metal ...] [--metal-b ...] [--temp ...] [--preheat ...] [--interpass ...]`：执行单条查询改写并输出完整决策 JSON。`--metal-b` 指定异种钢对接第二侧母材，`--preheat`/`--interpass` 指定预热与道间温度。
- `rollout --action status|publish|revert [--version ...] [--canary-pct ...] [--expected-revision ...]`：查看或变更词典灰度版本。
