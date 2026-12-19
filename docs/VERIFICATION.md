# 验证记录（VERIFICATION.md）

本文档记录「骑手招聘 Agent 化信息收集平台 · 任务 3/5：招聘工作台与业务服务」的可复现本地与 CI 验证命令、输入与实际输出。

## 1. 一条命令本地全量验证

执行命令：

```bash
bash scripts/verify.sh
```

实际验证步骤与结果：

1. **代码静态检查（Ruff）**
   - 命令：`ruff check app tests scripts`
   - 输出：`All checks passed!`
2. **自动化测试与覆盖率（Pytest）**
   - 命令：`pytest -v --cov=app --cov-report=term-missing`
   - 覆盖范围：
     - `tests/test_auth_and_security.py`（3 passed）：HS256 JWT 验签/过期/`alg=none`/前缀伪令牌拒绝、分接口 Scope `403 STAFF_SCOPE_FORBIDDEN`、`APP_ENV=production` 禁用演示登录与默认密钥、`REQUIRE_POSTGRES=true` 禁止 SQLite 降级
     - `tests/test_leads_import_ac1.py`（2 passed）：100 条合成 CSV / Excel（80 唯一 + 20 重复）批量导入去重、`by_station` / `by_area` / `round_robin` 分配规则验证
     - `tests/test_state_machine_ac2.py`（66 passed）：8×8 = 64 组候选人状态机单测与 HTTP API 全覆盖（合法通过、非法返回 `409 INVALID_STATE_TRANSITION`）
     - `tests/test_booking_concurrency_ac3.py`（2 passed）：站点推荐排序、跨站改约/取消回补、50 并发线程抢 5 名额零超卖
     - `tests/test_outbox_webhook_ac4.py`（1 passed）：契约 v1 全 6 类事件触发、HMAC-SHA256 正反验签、500 退避重试、幂等去重
     - `tests/test_workbench_privacy_ac5.py`（2 passed）：默认掩码、空理由 422 拦截、`detokenize` 审计日志、字段修改留痕、送模型前脱敏
     - `tests/test_contract_v1_ac7.py`（1 passed）：OpenAPI 3.1 路径与 CandidateOut 18 字段对齐、错误体 `{code, message}`、Task 1/5 Mock 契约校验
     - `tests/test_reconcile_sql.py`（3 passed）：验证跨页候选人分页对账、缺失/重复站点集合拦截、跨页分配分布篡改拦截
   - 结果：`80 passed`，整体覆盖率 `86%`。
3. **100 条合成线索导入 + 独立原生 SQL 对账（AC1）**
   - 输入：`docs/fixtures/leads_100_synthetic.csv`（100 行 = 80 唯一 + 20 重复）
   - 命令：
     ```bash
     python scripts/generate_leads_100.py
     DATABASE_URL="sqlite:///./workbench_verify.db" python scripts/reconcile_sql.py --database-url "sqlite:///./workbench_verify.db" --bootstrap-local
     ```
   - 输出：`RECONCILED_EXACT_MATCH`（`sql_total_candidates: 88` = 8 条初始示例 + 80 条导入去重，`sql_unique_phone_tokens: 88`，`sql_by_recruiter: {"rec_001": 38, "rec_002": 38, "rec_003": 12}`，`sql_by_assignment_rule: {"by_area": 11, "by_station": 68, "round_robin": 9}`）。
4. **生产依赖许可审计**
   - 命令：`python scripts/check_licenses.py --prod-from pyproject.toml --npm-lock web/package-lock.json --min-count 10`
   - 输出：Python 24 个生产依赖、NPM 72 个生产依赖，均符合 MIT / Apache-2.0 / BSD / ISC / PSF / PostgreSQL 策略，`violations=0`。
5. **OpenAPI 3.1 契约导出**
   - 命令：`python scripts/export_openapi.py`
   - 输出：`Exported OpenAPI schema (26 paths) -> docs/openapi.json`
6. **PC 前端构建（React 18 + Ant Design 5 + TypeScript）**
   - 命令：`cd web && npm run build`
   - 输出：`tsc -b && vite build` 零报错完成构建。

## 2. Docker Compose 真实 PostgreSQL 16 + Valkey 7.2 端到端压测（GitHub Actions CI）

在 `.github/workflows/ci.yml` 的 `docker-compose-pg-e2e` 任务中启动完整服务栈并执行：

1. `docker compose up -d --build`（启动 `pgvector/pgvector:pg16`、`valkey/valkey:7.2-alpine`、`workbench-api`、`workbench-web`）
2. 校验 `/healthz` 返回 `postgres_enabled: true`、`redis_enabled: true`，并检查 Nginx 前端页面正常返回
3. 容器内执行 `python scripts/check_licenses.py --all-installed --min-count 10`（全量容器依赖零 GPL/AGPL/LGPL/MPL）
4. 执行 `bash scripts/curl_smoke.sh`（在线导入 100 条 CSV 去重 80/20、默认掩码校验、无理由 detokenize 返回 422、填理由审计放行、无理由标记不合适返回 422、Outbox HMAC 派发）
5. 在真实 PostgreSQL 16 上执行 50 并发抢 5 名额压测：
   ```bash
   docker compose exec -T workbench-api python scripts/stress_booking_50x5.py \
     --api-base "http://127.0.0.1:8000" --concurrency 50 --quota 5
   ```
   期望输出：`http_201_created == 5`、`http_409_conflict == 45`、`final_open_quota == 0`、`persisted_booked_rows == 5`。
6. 在真实 PostgreSQL 16 上执行独立 SQL 对账：
   ```bash
   docker compose exec -T workbench-api python scripts/reconcile_sql.py \
     --database-url "postgresql+pg8000://rider:rider_demo_pass@postgres:5432/rider_workbench" \
     --api-base-url "http://127.0.0.1:8000"
   ```
   期望输出：`RECONCILED_EXACT_MATCH`。

## 3. PC 工作台与个人水印实测截图（AC6）

通过 `scripts/capture_screenshots.mjs`（Playwright + Chrome）在真实前后端联调下抓取，确认无控制台错误、无未捕获异常、无非预期 4xx/5xx 响应：

- `docs/screenshots/01_login.png`：员工账号密码登录页
- `docs/screenshots/02_candidates_watermark_masked.png`：我的候选人列表（默认姓名/手机号掩码 + 全局斜向个人水印 `张敏 · EMP-1001 · 2026-12-17`）
- `docs/screenshots/03_candidate_detail_drawer.png`：候选人详情抽屉（AI 建档可改字段、资格初筛 `✓ / !`、对话摘要、操作按钮）
- `docs/screenshots/04_detokenize_audited_once.png`：填写理由经保险箱审计后单次明文展示（附审计流水号，关闭即销毁）
- `docs/screenshots/05_reject_reason_required.png`：「标记不合适」未填理由时按钮禁用拦截
- `docs/screenshots/06_schedule_week_watermark.png`：面试日程日/周视图（含个人水印）
- `docs/screenshots/07_stations_quota_recommend.png`：站点名额管理与距离+余量推荐测算
