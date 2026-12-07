> 本地环境准备见 [RUNNING.md](RUNNING.md)。当前执行环境不提供 Docker，不要先尝试 `docker compose`。

# 焊条焊丝牌号俗称查询纠错与母材词典灰度 (`welding_rod_query`)

面向钢结构施工与焊接工艺评审场景的焊材俗称改写、母材等价归一、低温冲击韧性门禁与词典灰度发布系统。全工程仅使用 Python 3.11 标准库实现，零第三方依赖，内嵌 SQLite WAL 乐观锁、Tarjan 强连通分量破环、受限束搜索与 Helmholtz 自由能分布外拒识。

## 模块划分

- `electrode_code_lexer` (M1)：AWS/GB 焊条焊丝牌号及车间俗称切词，支持全角字符、Emoji 与零宽字符下的 UTF-8 字节级 Offset 还原。
- `base_metal_norm` (M2)：基于并查集（Union-Find）的 Q355B / Q460D / S355J2 等国内外母材别名等价类合并与代表元顺序无关归一；支持异种钢对接两侧母材分别归一后合并为接头级约束。
- `filler_alias_graph` (M3)：Tarjan SCC 消除焊材俗称互引环、受限束搜索阻断低氢向酸性焊条错代，并绑定灰度词典 `config_hash`。
- `toughness_floor_gate` (M4)：`-40℃ KV2` 低温冲击功下限与扩散氢 `[H]` 上限门禁校验，输出结构化低冲击韧性阻断单，随灰度版本更新刷新阈值。
- `arc_spec_calibrator` (M5)：最大平移稳定 LogSumExp / Softmax（`±500` logits 相对 `Decimal` 误差 `< 1e-6`）与 Helmholtz 自由能 OOD 拒识。
- `weld_dict_rollout` (M6)：基于 SQLite WAL `BEGIN IMMEDIATE` 乐观锁的词典灰度发布、回退与熔断，并向 M3/M4/M7 广播 `config_hash` 失效。
- `weld_audit_ledger` (M7)：全链路改写追踪落账、汇总缓存失效与原子 JSON 快照导出（`tempfile` + `os.replace`）。

## 快速验证

```bash
# 运行全部单元测试与端到端测试
PYTHONPATH=src python3 -m unittest discover -s tests -p "test_*.py" -v

# 运行标准业务查询演示
PYTHONPATH=src python3 -m welding_rod_query.cli demo

# 运行脏数据与退化边界验证
PYTHONPATH=src python3 -m welding_rod_query.cli degraded

# 单条查询改写
PYTHONPATH=src python3 -m welding_rod_query.cli normalize --query "Q345B用507焊条" --temp -20

# 异种钢对接（两侧母材 + 预热/道间温度独立输入）
PYTHONPATH=src python3 -m welding_rod_query.cli normalize --query "异种钢对接 507焊条" \
  --metal Q355B --metal-b Q460D --temp -40 --preheat 150 --interpass 200

# 启动 HTTP 服务（默认端口 8000，Compose 映射宿主机 18702）
PYTHONPATH=src python3 -m welding_rod_query.server --host 0.0.0.0 --port 8000
```

## 容器部署

```bash
docker compose up --build -d
curl -s http://127.0.0.1:18702/healthz
```

## HTTP 接口

- `GET /healthz`：服务健康检查与当前激活 `revision` / `config_hash` / `journal_mode`。
- `GET /routes`：查询可用接口路由列表。
- `POST /api/v1/welding/query`：执行切词、母材归一、图改写、冲击韧性门禁、校准拒识与审计落账。
- `POST /api/v1/welding/canary/publish`：带 `expected_revision` 乐观锁发布灰度词典版本。
- `POST /api/v1/welding/canary/revert`：带 `expected_revision` 乐观锁回退至基线词典版本。
- `GET /api/v1/welding/ledger/summary`：获取审计汇总缓存结果。
