# 骑手招聘 Agent 化信息收集平台 · 任务 3/5：招聘工作台与业务服务

本仓库为「骑手招聘 Agent 化信息收集平台」**任务 3/5：招聘工作台与业务服务**的完整可运行交付成果，严格遵循**共用接口契约 v1**，采用 `Python 3.12 + FastAPI`、`PostgreSQL 16 (pgvector)`、`Valkey 7.2` 与 `React 18 + Ant Design 5`（Nginx 反向代理），支持 `docker compose up` 一键启动、100 条合成线索去重与规则分配（CSV / Excel / JSON）、8×8 全 64 组候选人状态机、高并发无超卖预约扣减（真实 PostgreSQL 50 并发抢 5 名额压测通过）、事务型 Outbox + HMAC-SHA256 Webhook 重试幂等、默认掩码与填理由保险箱审计单次展示、PC 端个人水印及 OpenAPI 3.1 契约文档。

> 合规声明：全部候选人、线索、站点、预约与员工账号均为 100% 合成数据，不含任何真实个人信息，不调用任何境外大模型。全部 Python 与前端生产依赖仅使用 MIT / Apache-2.0 / BSD / ISC / PSF / PostgreSQL 许可（零 GPL / AGPL / LGPL / MPL）。

## 目录结构

```text
.
├── docker-compose.yml              # 一键启动 postgres(pgvector:pg16) + valkey(7.2) + workbench-api(:8000) + workbench-web(:8080)
├── Dockerfile                      # Python 3.12-slim 后端生产镜像
├── pyproject.toml                  # 零 GPL/AGPL/LGPL/MPL 生产依赖声明
├── app/
│   ├── main.py                     # FastAPI /api/v1/* REST 接口 + {code, message} 错误体 + 契约 Mock
│   ├── auth.py                     # 标准库 HS256 员工 JWT 鉴权与按接口 Scope 校验（生产禁用演示登录与默认密钥）
│   ├── config.py                   # 环境变量配置（DATABASE_URL / REQUIRE_POSTGRES / STAFF_JWT_SECRET / LLM_BASE_URL 等）
│   ├── database.py                 # SQLAlchemy 2 引擎与 PostgreSQL 严格模式（REQUIRE_POSTGRES=true 禁静默降级）
│   ├── models.py                   # 候选人、站点、预约、字段修改审计、Outbox、Webhook、保险箱 Mock、Agent 会话表
│   ├── schemas.py                  # 共用接口契约 v1 完整请求/响应模型
│   ├── state_machine.py            # 8 状态候选人状态机（64 组流转矩阵）+ 资格初筛建议（✓ / !）
│   ├── seed.py                     # 合成站点、演示候选人与默认 Webhook 接收器初始化
│   └── services/
│       ├── leads_service.py        # 线索池分配规则（by_station / by_area / round_robin）+ CSV/XLSX 批量导入按 phone_token 去重
│       ├── booking_service.py      # 站点推荐（距离+余量）+ FOR UPDATE 行锁与条件原子扣减防超卖 + 改约/取消回补
│       ├── outbox_service.py       # 事务型 Outbox + HMAC-SHA256 签名 + 指数退避重试 + 幂等投递
│       ├── vault_mock.py           # 任务 5 保险箱契约 Mock（确定性 token、掩码、必填理由 detokenize 审计、送模型前脱敏）
│       └── agent_mock.py           # 任务 1 Agent 会话契约 Mock + 脱敏对话摘要生成
├── web/                            # PC 端招聘工作台（React 18 + Ant Design 5 + Vite + TypeScript + Nginx）
├── scripts/
│   ├── generate_leads_100.py       # 生成 100 条合成线索（80 条唯一 + 20 条重复）CSV 与 Excel (.xlsx)
│   ├── stress_booking_50x5.py      # AC3 50 并发抢同一站点最后 5 个名额压测脚本（断言恰好 5 成功、45 冲突、quota=0）
│   ├── reconcile_sql.py            # 独立原生 SQL 与接口对账脚本（核对去重总数、专员分配分布、站点余量零超卖、审计日志）
│   ├── curl_smoke.sh               # 容器端到端 curl 冒烟验证（100 条导入去重、掩码、detokenize、拒绝理由、Outbox）
│   ├── check_licenses.py           # Python + NPM 生产依赖严格 SPDX 许可审计
│   ├── export_openapi.py           # 导出 docs/openapi.json
│   ├── capture_screenshots.mjs     # 无头浏览器端到端截图验证（含个人水印、单次明文展示、拒绝理由弹窗）
│   └── verify.sh                   # 一条命令运行全部校验（ruff + pytest + 100条导入SQL对账 + 许可 + OpenAPI + Web构建）
├── tests/                          # 80 项自动化测试（64 组状态机、导入去重、50x5 并发、Outbox/HMAC、隐私审计、JWT/Scope、SQL 分页与全站点对账）
└── docs/
    ├── openapi.json                # OpenAPI 3.1 完整接口规范（26 条路径）
    ├── VERIFICATION.md             # 可复现验证记录（命令、输入、期望输出）
    ├── fixtures/                   # 100 条合成线索夹具（CSV + XLSX）
    └── screenshots/                # PC 工作台关键页面与个人水印截图
```

## 一键启动（Docker Compose）

```bash
docker compose up -d --build
```

- PC 端招聘工作台（含个人水印）：`http://127.0.0.1:8080`
- 后端交互式 OpenAPI 文档：`http://127.0.0.1:8000/docs`
- 健康检查（验证 PostgreSQL 16 + Valkey 7.2）：`curl -sf http://127.0.0.1:8000/healthz`

停止并清理：
```bash
docker compose down -v
```

## 一条命令运行全部自动化测试与 SQL 核对

```bash
bash scripts/verify.sh
```

## 安全、鉴权与并发控制说明

- **HS256 Staff JWT 与分接口 Scope（`app/auth.py`）**：全部业务接口校验签名合法、未过期的 HS256 JWT 及对应 Scope（`candidates:read`、`candidates:write`、`leads:import`、`stations:read`、`stations:write`、`bookings:read`、`bookings:write`、`outbox:read`、`outbox:dispatch`、`vault:tokenize`、`vault:detokenize`、`vault:audits:read`）。`APP_ENV=production` 下强制禁止内置演示账号登录（返回 `403 DEMO_AUTH_DISABLED`）与默认密钥启动。
- **高并发防超卖与状态并发锁（`app/services/booking_service.py` & `app/main.py`）**：预约扣减在 PostgreSQL 上对候选人与目标站点按固定顺序加 `FOR UPDATE` 行锁，并配合条件原子更新 `WHERE open_quota > 0`；跨站点改约按有序站点 ID 加锁防死锁，取消与 `no_show` 幂等回补名额。候选人状态流转与字段修改在 PostgreSQL 上同步加行锁串行化。
- **数据库严格模式（`app/database.py`）**：`docker-compose.yml` 默认开启 `REQUIRE_POSTGRES=true`，PostgreSQL 初始化失败直接抛出 `RuntimeError`，禁止静默降级至 SQLite。
- **个人隐私与大模型脱敏（`app/services/vault_mock.py`）**：候选人列表与详情响应仅含 `name_token` / `phone_token` 与掩码（`王**`、`138****8000`）；查看完整手机号必须填写 ≥2 字理由调用 `/api/v1/vault/detokenize` 并记录审计日志，前端弹窗仅本次展示且关闭/超时即销毁，不落 `localStorage`/`sessionStorage`。送入大模型前统一经过 `redact_text_for_llm` 脱敏。

## 验收标准（AC0–AC7）逐条对应

| 验收项 | 实现与验证证据 |
| --- | --- |
| **AC0 可运行成果** | 公开源码仓库 + `docker-compose.yml`（PG16 + Valkey 7.2 + FastAPI + React/AntD）一键启动 + GitHub Actions 三 Job 全绿 CI（含真实 PG 容器端到端压测） |
| **AC1 100 条线索导入去重与分配规则** | `scripts/generate_leads_100.py` 生成 100 条合成线索（80 唯一 + 20 重复）的 CSV 与 `.xlsx`；`test_leads_import_ac1.py` 与 `scripts/reconcile_sql.py` 验证去重后数量=80、`by_station` / `by_area` / `round_robin` 分配规则生效且原生 SQL 与 API 完全一致 |
| **AC2 候选人状态机全 64 组测试** | `app/state_machine.py` 定义 8 状态流转矩阵；`tests/test_state_machine_ac2.py` 在单测与 HTTP API 层全量覆盖全部 8×8 = 64 组有序状态对（合法通过、非法返回 `409 INVALID_STATE_TRANSITION`） |
| **AC3 50 并发抢 5 名额零超卖** | `scripts/stress_booking_50x5.py` 使用 50 并发线程 + `Barrier` 同步撞击预约接口，断言恰好 5 次 `201 Created`、45 次 `409 QUOTA_EXHAUSTED`、最终 `open_quota=0`；CI 在真实 PostgreSQL 16 容器中实时执行并通过 `reconcile_sql.py` 核对 |
| **AC4 事件 Outbox + HMAC + 重试幂等** | `app/services/outbox_service.py` 覆盖契约 v1 全部 6 类事件；`tests/test_outbox_webhook_ac4.py` 验证 HMAC-SHA256 正反验签（篡改返回 401）、500 失败退避重试至成功、以及 `X-Idempotency-Key` 重复投递幂等去重 |
| **AC5 掩码默认、保险箱查看与拒绝理由** | `tests/test_workbench_privacy_ac5.py` 验证默认全量掩码、空/空白理由调用 `detokenize` 或标记 `rejected` 均返回 422、合法调用写入 `vault_audit_logs` 与 `candidate_field_audits`；PC 前端弹窗仅单次展示明文并提示不可缓存 |
| **AC6 页面个人水印（附截图）** | PC 端使用 Ant Design `<Watermark>` 全局渲染 `姓名 · 工号 · 日期` 斜向水印及顶栏个人标识，实测截图见 `docs/screenshots/02_candidates_watermark_masked.png`、`04_detokenize_audited_once.png`、`06_schedule_week_watermark.png` 等 |
| **AC7 OpenAPI 文档与一条命令全绿** | `docs/openapi.json`（26 条路径）+ `tests/test_contract_v1_ac7.py` + `bash scripts/verify.sh` 一条命令全绿（80 passed），复现记录见 [`docs/VERIFICATION.md`](docs/VERIFICATION.md) |
