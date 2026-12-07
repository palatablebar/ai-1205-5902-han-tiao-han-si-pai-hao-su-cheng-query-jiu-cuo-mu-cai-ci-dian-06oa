# 数据字典 (`DATA-DICTIONARY.md`)

## 1. 核心领域数据结构

### 1.1 `ElectrodeToken` (M1)
| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `token_id` | `str` | 词元序号标识，如 `tok_01` |
| `category` | `TokenCategory` | `FILLER_CODE` / `BASE_METAL` / `WELDER_SHORTHAND` / `COATING_HINT` / `TEMPERATURE_HINT` / `PREHEAT_TEMP` / `INTERPASS_TEMP` / `PROCESS_HINT` |
| `normalized_text` | `str` | NFKC 规范化后的匹配片段 |
| `canonical_hint` | `str` | 映射后的标准焊材或钢号线索 |
| `raw_slice` | `str` | 原始字符串对应切片 |
| `raw_byte_start` / `raw_byte_end` | `int` | 原始 UTF-8 字节起止偏移，满足 `raw_bytes[s:e].decode('utf-8') == raw_slice` |
| `raw_char_start` / `raw_char_end` | `int` | 原始 Unicode 码点起止偏移 |

### 1.2 `NormalizedBaseMetal` (M2)
| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `canonical_grade` | `str` | 等价类选举代表元（如 `Q355B`、`Q460D`、`S355J2`） |
| `standard` | `str` | 所属现行标准（`GB/T 1591` / `EN 10025` / `ASTM A572`） |
| `yield_mpa` | `int` | 最小屈服强度保证值（MPa） |
| `default_impact_temp_c` | `int` | 钢号对应默认夏比冲击试验温度（℃） |
| `equivalence_fingerprint` | `str` | 全部等价类的顺序无关 SHA-256 指纹 |

### 1.2a `DissimilarJointNormalization` (M2)
| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `side_a` / `side_b` | `NormalizedBaseMetal` | 两侧母材各自归一结果，按高强优先确定性排序 |
| `joint_label` | `str` | 接头标签，如 `Q460D/Q355B`（与输入顺序无关） |
| `governing_yield_mpa` | `int` | 等强匹配使用的接头屈服目标（取高强侧） |
| `governing_default_impact_temp_c` | `int` | 取两侧较严的默认冲击温度 |
| `strength_mismatch_mpa` | `int` | 两侧屈服强度差（MPa） |
| `cold_crack_risk` | `bool` | 大强度差 + 高强侧/低温引起的冷裂风险标志 |
| `require_low_hydrogen` | `bool` | 接头级低氢约束（任一侧、冷裂风险或低温服役触发） |

### 1.2b `thermal_conditions`（M1/M0 编排）
| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `service_temp_c` | `int` | 服役最低冲击试验温度，仅由 `service_temp_c`/裸温度或母材默认决定 |
| `preheat_temp_c` | `int \| None` | 预热温度，独立识别，不进入冲击/氢门槛 |
| `interpass_temp_c` | `int \| None` | 道间/层间温度，独立识别，不进入冲击/氢门槛 |

### 1.3 `RewriteGraphResult` (M3)
| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `config_hash` | `str` | 当前绑定词典配置摘要 |
| `scc_cycles_broken` | `list[BrokenCycleRecord]` | Tarjan SCC 检测并折叠的互引环记录 |
| `blocked_downgrades` | `list[DowngradeBlockedEdge]` | 受限束搜索拦截的低氢向酸性焊条降级边 |
| `candidates` | `list[RewriteCandidate]` | 通过安全约束的候选焊材及路径得分 |

### 1.4 `ToughnessBlockTicket` (M4)
| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `ticket_id` | `str` | 阻断单编号（`BLK-...`） |
| `filler_code` | `str` | 被阻断焊材牌号 |
| `actual_kv2_joules` / `required_kv2_joules` | `float` | 实测保证冲击功与策略要求下限（J） |
| `actual_hydrogen_ml` / `max_hydrogen_ml` | `float` | 熔敷金属扩散氢含量与策略上限（mL/100g） |
| `violation_codes` | `tuple[str, ...]` | 违例代码：`LOW_KV2_IMPACT_ENERGY` / `EXCESS_DIFFUSIBLE_HYDROGEN` / `NON_LOW_HYDROGEN_COATING` / `UNDERMATCHED_YIELD_STRENGTH` |

### 1.5 `CalibrationReport` (M5)
| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `decision` | `CalibrationDecision` | `ACCEPT` / `LOW_CONFIDENCE_REVIEW` / `REJECT_OOD` |
| `free_energy` | `float` | Helmholtz 自由能 $E(x; T) = -T \cdot \text{LogSumExp}(\text{logits}/T)$ |
| `max_decimal_error` | `float` | float64 Softmax 与 64 位 `Decimal` 参考值最大绝对误差（须 `< 1e-6`） |

## 2. SQLite WAL 持久化表 (`welding_query.db`)

| 表名 | 主键 | 用途 |
| --- | --- | --- |
| `dict_active_state` | `slot_key` | 记录当前生效词典 `revision`、`version_tag`、`config_hash` 与 `canary_percent` |
| `dict_rollout_revisions` | `revision` | 灰度发布、回退与熔断不可变版本审计链（含 `parent_revision`） |
| `cache_invalidation_events` | `event_id` | 记录每次变更向 `filler_alias_graph`、`toughness_floor_gate`、`weld_audit_ledger` 的失效广播 |
| `audit_ledger_entries` | `trace_id` | 每次查询改写的全链路决策流水与阻断计数 |
