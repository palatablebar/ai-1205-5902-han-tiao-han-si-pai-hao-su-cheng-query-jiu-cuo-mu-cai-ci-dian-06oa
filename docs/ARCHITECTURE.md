# 架构与核心设计 · 焊条焊丝牌号俗称查询纠错与母材词典灰度 (`welding_rod_query`)

- **运行栈**：Python 3.11 标准库（CLI + HTTP JSON API + SQLite WAL）

## 子系统与模块边界

| 子系统 | 核心职责 | 核心源码 | 单元测试 |
| --- | --- | --- | --- |
| `electrode_code_lexer` | AWS/GB 焊材牌号与俗称切词，全角/Emoji 字节级 Offset 还原 | `src/welding_rod_query/electrode_code_lexer/__init__.py` `src/welding_rod_query/electrode_code_lexer/contracts.py` `src/welding_rod_query/electrode_code_lexer/code_tokenizer.py` `src/welding_rod_query/electrode_code_lexer/service.py` | `tests/test_electrode_code_lexer.py` |
| `base_metal_norm` | Q355B/Q460D/S355J2 母材别名并查集归并与顺序无关代表元选举 | `src/welding_rod_query/base_metal_norm/__init__.py` `src/welding_rod_query/base_metal_norm/contracts.py` `src/welding_rod_query/base_metal_norm/steel_grade_norm.py` `src/welding_rod_query/base_metal_norm/service.py` | `tests/test_base_metal_norm.py` |
| `filler_alias_graph` | Tarjan SCC 消除焊材互引环、受限束搜索防低氢降级与 `config_hash` 缓存失效 | `src/welding_rod_query/filler_alias_graph/__init__.py` `src/welding_rod_query/filler_alias_graph/contracts.py` `src/welding_rod_query/filler_alias_graph/alias_rewriter.py` `src/welding_rod_query/filler_alias_graph/service.py` | `tests/test_filler_alias_graph.py` |
| `toughness_floor_gate` | `-40℃ KV2` 冲击功下限与扩散氢上限门禁阻断，随灰度版本更新刷新 | `src/welding_rod_query/toughness_floor_gate/__init__.py` `src/welding_rod_query/toughness_floor_gate/contracts.py` `src/welding_rod_query/toughness_floor_gate/impact_guard.py` `src/welding_rod_query/toughness_floor_gate/service.py` | `tests/test_toughness_floor_gate.py` |
| `arc_spec_calibrator` | 稳定 LogSumExp/Softmax（`±500` 对标 `Decimal`）与自由能 OOD 拒识 | `src/welding_rod_query/arc_spec_calibrator/__init__.py` `src/welding_rod_query/arc_spec_calibrator/contracts.py` `src/welding_rod_query/arc_spec_calibrator/arc_scorer.py` `src/welding_rod_query/arc_spec_calibrator/service.py` | `tests/test_arc_spec_calibrator.py` |
| `weld_dict_rollout` | SQLite WAL `BEGIN IMMEDIATE` 乐观锁灰度放量/回退与跨模块失效广播 | `src/welding_rod_query/weld_dict_rollout/__init__.py` `src/welding_rod_query/weld_dict_rollout/contracts.py` `src/welding_rod_query/weld_dict_rollout/canary_store.py` `src/welding_rod_query/weld_dict_rollout/service.py` | `tests/test_weld_dict_rollout.py` |
| `weld_audit_ledger` | 查询改写审计落账、汇总缓存失效与原子 JSON 快照落盘 | `src/welding_rod_query/weld_audit_ledger/__init__.py` `src/welding_rod_query/weld_audit_ledger/contracts.py` `src/welding_rod_query/weld_audit_ledger/ledger_writer.py` `src/welding_rod_query/weld_audit_ledger/service.py` | `tests/test_weld_audit_ledger.py` |

## 关键工程约束与不变量

| 约束编号 | 边界场景与工程实现 | 实现位置 | 回归测试 |
| --- | --- | --- | --- |
| INV-01 | 焊材俗称与标准牌号互引环（`J507 <-> 结507 <-> E5015`）导致图遍历死循环；采用 Tarjan SCC 缩点为有向无环图 | `src/welding_rod_query/filler_alias_graph/alias_rewriter.py:21` | `tests/test_filler_alias_graph.py::TestFillerAliasGraph::test_tarjan_scc_breaks_mutual_reference_cycles` |
| INV-02 | 母材别名输入顺序变化导致等价类代表元漂移；采用并查集与确定性标准优先级元组选举代表元 | `src/welding_rod_query/base_metal_norm/steel_grade_norm.py:101` | `tests/test_base_metal_norm.py::TestBaseMetalNorm::test_shuffled_alias_pairs_produce_identical_classes` |
| INV-03 | 灰度版本并发发布/回退出现丢更新或只写半截；采用 SQLite WAL + `BEGIN IMMEDIATE` 修订号乐观锁及原子写盘 | `src/welding_rod_query/weld_dict_rollout/canary_store.py:89` | `tests/test_weld_dict_rollout.py::TestWeldDictRollout::test_begin_immediate_optimistic_lock_rejects_stale_revision` |
| INV-04 | 极端分值 `±500` logits 触发 `exp` 溢出或下溢归零；采用最大平移稳定 LogSumExp/Softmax 并以 64 位 `Decimal` 校验误差 `<1e-6` | `src/welding_rod_query/arc_spec_calibrator/arc_scorer.py:22` | `tests/test_arc_spec_calibrator.py::TestArcSpecCalibrator::test_extreme_positive_and_negative_logits_precision` |
| INV-05 | 非焊接分布外文本强行匹配默认焊条；采用 Helmholtz 自由能阈值检测与域信号门控执行 `REJECT_OOD` 拒识 | `src/welding_rod_query/arc_spec_calibrator/arc_scorer.py:69` | `tests/test_arc_spec_calibrator.py::TestArcSpecCalibrator::test_free_energy_rejects_ood_non_welding_query` |
| INV-06 | 4 字节 Emoji、变体选择符与全角字母数字导致 NFKC 切片 Offset 偏移；构建字符到原始 UTF-8 字节跨度映射表精确还原 | `src/welding_rod_query/electrode_code_lexer/code_tokenizer.py:107` | `tests/test_electrode_code_lexer.py::TestElectrodeCodeLexer::test_emoji_and_fullwidth_byte_offsets` |
| INV-07 | 低氢碱性焊材（`E7018`/`E5015`）被误改写降级为酸性钛钙型焊条（`J422`/`E4303`）；受限束搜索施加氢级硬掩码并记录拦截边 | `src/welding_rod_query/filler_alias_graph/alias_rewriter.py:169` | `tests/test_filler_alias_graph.py::TestFillerAliasGraph::test_blocks_low_hydrogen_to_acidic_downgrade` |
| INV-08 | 词典灰度放量或回退后下游缓存仍沿用旧版规则；由 M6 统一计算 `config_hash` 并广播失效 M3/M4/M7，过期哈希请求返回冲突错误 | `src/welding_rod_query/weld_dict_rollout/service.py:62` | `tests/test_end_to_end.py::TestEndToEndWeldingQuery::test_canary_publish_propagates_across_three_modules_in_engine` |
| INV-09 | 异种钢对接两侧母材强/韧要求冲突，仅按单侧选材会欠强或过强引发冷裂；两侧先各自归一，再合并为接头级门禁（KV2 取严、氢取紧、低氢取并），等强以高强侧为准 | `src/welding_rod_query/base_metal_norm/service.py:118` `src/welding_rod_query/toughness_floor_gate/impact_guard.py:67` | `tests/test_base_metal_norm.py::TestBaseMetalNorm::test_dissimilar_pair_normalizes_each_side_then_governs_high_strength` `tests/test_toughness_floor_gate.py::TestToughnessFloorGate::test_dissimilar_joint_gate_takes_stricter_side` |
| INV-10 | 异种钢两侧输入顺序不同导致接头标签/推荐漂移；按确定性侧序（高强优先、钢号次之）排序后再生成 `joint_label` | `src/welding_rod_query/base_metal_norm/service.py:169` | `tests/test_end_to_end.py::TestEndToEndWeldingQuery::test_dissimilar_joint_is_input_order_invariant_end_to_end` |
| INV-11 | 预热/道间温度被误当作服役温度进入冲击门槛；切词阶段分别识别 `PREHEAT_TEMP`/`INTERPASS_TEMP`，仅裸温度作为服役温度 | `src/welding_rod_query/electrode_code_lexer/code_tokenizer.py:222` | `tests/test_electrode_code_lexer.py::TestElectrodeCodeLexer::test_preheat_and_interpass_are_separate_from_service_temp` |
