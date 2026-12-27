# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

> **Picking this project up?** Read **`docs/HANDOFF.md` first** — current state, how to rebuild the test environment (PostgreSQL + role are not persistent), what is verified on a real Gateway vs only on the fake, open items, and the working rules the user expects (Traditional Chinese; discuss before changing behavior; verify independently).

**Pure-Kepware** point management system integrating PostgreSQL + Kepware API Gateway + Collector. A FastAPI backend serves a Vue 3 SPA frontend (no build step) for a 6-step Kepware import flow plus batch delete, DB query, and IO mapping.

> **This project no longer integrates with ThingsBoard.** It was migrated from a "ThingsBoard + Kepware hybrid" to pure Kepware. Several identifiers still carry a `tb_` / `tb-` prefix from that era but now refer to **Kepware** concepts — see **Legacy naming glossary** below. There is no TB runtime code, client, env var, URL, or token left (`app/tb_client.py` was removed).

The 6-step import flow: **CSV Upload → Staging → Kepware 建點 (Tag Creation) → PG Formal Import (+ Collector DB) → Kepware Scale Configuration → Collector Reload.**

## Step 3～5 預覽與重複點處理

- `app/import_preview.py` 核對登入使用者、作業類型、推導結果與目的地。KIS 的三個執行 API 都必須先推導，回送完整 `ids`、`preview_token`。Step 4 啟用 Collector 時，須使用同一次 `/api/pg/derive/pg` 的兩個憑證。`routes_token` 涵蓋整組候選、Job 版本及舊路由。切換候選沿用原憑證，`/api/collector/routes` 無法替代 Step 4 推導。簽章金鑰在程序啟動時建立，沿用單程序部署。重啟後請重新推導。
- 暫存表同名略過，正式表與 Collector 以 tagname 更新。Step 3 無逐點 GET。Tag 建立衝突時只停該台在本次任務的後續列，分台狀態為 `conflict`，摘要加上 `conflicts`。衝突列與未送出列維持 pending。群組建立衝突仍回查，避免把兩者混用。
- 直接測試未預覽的請求請使用 TestClient。流程測試的 `tests/exec_helpers.py` 會先呼叫推導取得實際憑證，預覽一致性的回歸案例見 `tests/test_import_preview.py`。

## Running the Project

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python run.py               # Starts on http://localhost:9000 with hot-reload
```

Windows shortcut: `start.bat` (auto-creates venv + installs deps).

**Tests** (pytest):
```bash
pip install -r requirements-dev.txt
pytest                        # from repo root
```
DB-backed tests need a PostgreSQL role with `CREATEDB`, configured via `KIS_TEST_PG_HOST` / `KIS_TEST_PG_PORT` / `KIS_TEST_PG_USER` / `KIS_TEST_PG_PASSWORD` (default `localhost:5432`, role/db `kis_test`/`kis_test_pw`). They only ever create/drop the `kis_pytest` and `kis_pytest_collector` databases, with a guard that refuses to touch any other database; if PostgreSQL is unreachable, DB tests auto-skip and pure-logic tests still run. There is no real Kepware to test against: Step 3/5/batch-delete execution is tested end-to-end with a fake client (`tests/fake_kepware.py`, monkeypatched over `KepwareGatewayClient`), so manual verification via the web UI is still recommended alongside pytest. To make a task "running" without sleeping, block a fake call with a `threading.Event` (`state.add_gate("create_tag", tag)` → `gate.wait_entered()` … `gate.open()`); `make_fake_kepware_client({url: state, ...})` keeps one `FakeKepwareState` per Gateway URL. For data_type tests the fake also has `get_tag` / `set_tag_data_type` over a settable remote-tag table (`state.set_remote_tag(...)`, `put_applies_data_type` / `put_side_effects` / `put_hook` to simulate a PUT that misbehaves, `queue_get_tag_error(tag, None, err)` where `None` = let that call pass). `state.set_create_response(tag, payload)` / `state.set_scaling_response(kepware_full_name, payload)` make `create_tag` / `set_tag_scaling` return a given payload (e.g. a `data.not_applied` response). `wait_lock_released()` now just checks `gateway_queue.snapshot()` is empty: each part releases its queue slot *before* the last one calls `push_complete`, so once `done=True` the queue is already empty (the short timeout only guards against hanging on a regression). The `api_client` fixture also redirects `HISTORY_FILE` to a temp dir and fails the test at teardown if the queue still holds jobs.

## Architecture

```
Browser (Vue 3 SPA: static/index.html templates + static/js/app.js logic)
    ↕ HTTP
FastAPI Backend (app/main.py, port 9000)
    ↕                       ↕                          ↕
PostgreSQL              Kepware API Gateway        Collector
(staging + formal       (REST: tag/group CRUD,     (Collector DB `tags`
 + reference tables)     structure, scaling)        write + Reload webhook)
```

**Backend modules:**

| Module | Role |
|--------|------|
| `app/main.py` | FastAPI routes, request models, CSV parsing, Fernet password crypto, task orchestration |
| `app/pg_client.py` | PostgreSQL ops: staging/formal/reference/gateway/structure CRUD, and field derivation (module-level `_derive_base_fields` shared by methods `derive_kw_fields`, `derive_pg_fields`, `derive_scale_fields`) |
| `app/gateway_router.py` | **Pure-logic** (no DB / FastAPI) Gateway auto-routing: `resolve_gateway`, `group_by_gateway`, `build_channel_index`, `find_unmapped`, `localize_reason`. Callers load the data (channel index, route maps) and pass it in. |
| `app/gateway_queue.py` | **Pure-logic** per-Gateway FIFO job queue (`GatewayQueue`: `enqueue_many` / `wait_turn` / `release` / `wake` / `position` / `snapshot`) and `gateway_key` (`gw:<id>`, or normalized URL `url:<url>` for manual credentials). Queue head = running, the rest = waiting; cancellable. |
| `app/gateway_jobs.py` | **Pure-logic** multi-Gateway job runner `run_job(task, parts, worker, queue, blocked=...)`: one request = one `Task` (single `task_id`) = one `PartSpec`/thread per Gateway (different Gateways in parallel, same Gateway FIFO). Builds the summary (`gateways`/`blocked`/`cancelled`/`cancelled_remaining`, plus optional worker-supplied `details` list, concatenated per Gateway with `gateway` filled in) and calls `push_complete` exactly once. Workers must **not** call `push_complete`. |
| `app/safety.py` | **Pure-logic** safety limits from env vars: `check_batch_size(op, n)` (`KIS_LIMIT_KW_EXECUTE` / `KIS_LIMIT_SCALE` / `KIS_LIMIT_DELETE`, default 10000/10000/2000, `n > limit` rejected; op `"datatype"` reuses `KIS_LIMIT_KW_EXECUTE`) and per-Gateway queue depth (`KIS_LIMIT_QUEUE_PER_GATEWAY`, default 5). |
| `app/tag_datatype.py` | **Pure-logic** (stdlib only) Kepware `data_type` helpers: `DATA_TYPE_NAMES`/`data_type_label`, `extract_tag_data_type(payload)` (lenient but never guesses: ambiguous/unrecognized → `None`; **field names confirmed against a real GET response**: envelope `{success, message, data:{…, "servermain.TAG_DATA_TYPE": 8, …}}`; `servermain.TAG_SCALING_SCALED_DATA_TYPE` is a different field and is never used — adjust `DATA_TYPE_KEYS`/`WRAPPER_KEYS` if the Gateway changes), `describe_payload_keys`, `diff_tag_payloads` (what else changed after a PUT). |
| `app/kw_gw_client.py` | Kepware API Gateway wrapper (Bearer auth; channel/device/group listing, tag-group + tag CRUD, `get_tag` (read one tag), `PUT /api/config/tags` for scaling and `set_tag_data_type` (body = channel/device/tag/data_type[/tag_group] only)) |
| `app/table_mapping.py` | Step 4 按 Profile 表名分組，核對外部完整表名、Endpoint、Job 類型及版本。 |
| `app/pg_sync.py` | 推導與執行共用的兩庫核對、狀態追蹤及失敗續作。 |
| `app/collector_jobs.py`、`app/reload_queue.py` | Job 管理、完整表名路由、HTTP Reload 及主庫共用的手動重載待辦。 |
| `app/tag_delete.py` | 同步下架。WebUI 先預演再確認，依 Collector 訂閱與正式表版本核對。主庫 `tag_delete_pending` 只保留未完成進度，依序處理 Collector 訂閱、每支 Job 的 Reload、Kepware、正式表。預演及刪除前確認每個受影響 Endpoint 至少留一個啟用點位，刪除交易按 Endpoint 加鎖。保留暫存與歷史。 |
| `app/task_manager.py` | Background task execution — used by all long-running endpoints: `/api/kw/execute` (Step 3), `/api/pg/execute/scale` (Step 5), `/api/kw/delete-batch`, and `/api/kw/datatype-check`. Each returns a `task_id` immediately; callers poll `GET /api/tasks/{task_id}` for progress/result. Progress tracking, batch throttling, 429 retry. Tasks capped at 100 (oldest-completed evicted). |
| `app/config_manager.py` | `data/config.json` CRUD for dropdown options/defaults/mapping rules — **legacy, not used by the current UI or the Kepware import** (see Key Data Flow). |
| `app/auth.py` | JWT auth, PBKDF2-SHA256 passwords, role checks (admin/operator/user). |

**Frontend:** Vue 3 Composition API, local scripts (no build system):
- `static/index.html` — shell and workflow templates (login, top bar, 6-step stepper, delete/query/iomap/history/settings tabs, modals incl. the 作業佇列 queue panel, chat widget) plus the `#task-panel-tpl` x-template (placed *outside* `#app`).
- `static/js/app.js` — workflow state + API logic in one `setup()`, plus one small presentational component `TaskPanel` (registered with `.component('task-panel', TaskPanel)`; it only renders a task-state object and emits `cancel`/`queue`/`resume`/`history`). Plain `<script>` (no ES modules).
- Vue 3.5.13 loaded locally from `static/vue.global.prod.js`. 全站配色在 `static/css/theme.css`，原作業流程沿用 `v3.css`。字型、SVG、Vue 皆由本機提供。
- `app/dashboard.py` 提供雙庫唯讀快照，`static/js/dashboard.js` 負責總覽與搜尋，`topology.js` 呈現固定架構與流程篩選。圖示由 `art.js` 組合，動態資料一律用 Vue 文字插值。`scripts/check_dashboard.py` 可離線驗收。
- **Gateway selection (Step 3 / Step 5 / Delete share `selectedGwId`)**: `null` = 自動 (default; request omits `gateway_id` or sends null, each row goes to its routed Gateway), a value = only that Gateway's rows (others are skipped, reported in `excluded`). Step 3's sync button is 「同步全部 Gateway」 in auto mode (sequential, a failing Gateway doesn't stop the rest). Derive preview tables show `route` (Gateway column + badge + summary chips, ✗ rows are never sent).
- **Background tasks (`_runGatewayTask` → `_startTask` + `_trackTask`)**: one task-state object per flow (`kwDerive.task` / `scaleDerive.task` / `delState.task`, built by `_newTask()`); polls `GET /api/tasks/{id}` every 1 s **until `done`** (no attempt cap; 404 → "任務已遺失"; 10 consecutive failures → `stalled` with a 「繼續追蹤」 button); `queued:true` shows the queue banner; cancel via `POST /api/tasks/{id}/cancel` (409 treated as normal); 422/429/400 show the backend `detail`. `executing` stays true from submit to done (queued counts). Settings has the 「Gateway 對應表」 card (`/api/kw/routes`, write = admin); `routeDataVersion` bumps after sync/route/gateway edits so already-derived previews show a warning and disable execution.
- **Step 3 data type / task warning**: only `data_type` 1/7/8 are confirmed on a real Gateway (`KW_DATA_TYPES_CONFIRMED` in `app.js`; edit that constant when more are verified) — the other numbers are marked 「未驗證」 (⚠ on the row + confirm warnings in 儲存覆寫/執行建點; warn only, never blocked). `TaskPanel` shows `summary.details` items with `kind === "not_applied"` as a yellow warning (informational; does not change success/fail counts).

## Legacy naming glossary (TB-era names that now mean Kepware)

These are **not bugs** — they are the main source of confusion when comparing against the old TB-bound version. All are safe; renaming is optional and risky (DB columns/tables).

| Identifier | Where | What it means NOW |
|-----------|-------|-------------------|
| `tb_status` (staging column) | `scada_tag_config`, main.py, app.js | **Step 3 Kepware 建點 status** (pending/done/skip) |
| `tb_type` (derived field/var) | pg_client derivation | **Kepware DeviceProfile string** e.g. `K8CHS-CHS-2F-CHS`, decomposed into channel/device/tag_groups |
| `tb_device_profile` (table) | PG reference tables | **Kepware DeviceProfile** lookup table (its `description` → `tablename`) |
| `/api/pg/ref/tb-profiles`, `get_tb_profiles`, `RefTbProfileRequest`, UI "TB Profile" | main.py, app.js | CRUD for the Kepware DeviceProfile reference table |
| `device_profile` (CSV column) | CSV input | Genuine input field — the CSV's DeviceProfile value (Kepware concept) |

## Key Data Flow

### Two independent configuration systems

1. **`data/config.json`** (local file, via `config_manager.py`) — dropdown options/defaults/mapping rules. **Legacy**: it fed an old manual "direct add" form that no longer exists in the v3 UI. The `/api/config/*` endpoints still exist but the frontend does not call them.
2. **PG reference tables** (`location_config`, `ownership_config`, `device_config`, `system_config`, `tb_device_profile`) — **this is what the Kepware import uses** for field derivation (Steps 3-5). Managed via Settings > PG Reference Tables.

### Kepware import derivation (pg_client.py — `_derive_base_fields`)

`tag_name` is split on `_` into `parts`; many fields index into it. All rules below include the actual fallbacks:

- **nodename**: `scada_node_name` with all `_` removed → else `site + system_code` (concatenated, no separator) → else `parts[0] + system`. *(No IFIX suffix — IFIX only affects `tb_type` below.)*
- **system**: CSV `system_code` → else `parts[2]` (3rd `_` segment).
- **floor**: `parts[1]` (2nd `_` segment); then normalized **`BF` → `B1F`**.
- **driver_type**: from CSV **`io_device`** via `device_config` lookup → heuristic on the value: `OPC_UA/OPCUA→OPC_UA`, `OPC/IGS→OPC`, `IFIX→IFIX`, else passthrough.
- **DeviceProfile (`tb_type`)** — three branches:
  1. CSV `device_profile` if present, else
  2. if driver_type is **IFIX** → `{nodename}-{zone}-{site_prefix}-{system}`, else
  3. `{nodename}-{system}-{floor}-{system}`.
- **channel / device / tag_groups**: split `tb_type` on `-` → `channel=tp[0]`, `device=tp[1]`, `tag_groups=".".join(tp[2:])`. E.g. `K8CHS-CHS-2F-CHS` → channel `K8CHS`, device `CHS`, groups `2F.CHS`.
- **Sensor address** for OPC, OPC-UA and IGS uses the CSV I/O ADDRESS with a single `ns=2;s=` prefix. The Channel, Device and Groups are separate placement fields and never modify this address. IFIX-OPC currently follows the IFIX branch with raw I/O address, pending field verification.
- **Collector Reload** 透過唯讀 `table_endpoint_map` 查詢完整表名，表名忽略大小寫，Endpoint 精確匹配單一啟用的 Primary。外部欄位前後空白視為無效。僅 Job 清單空白時可手動用單機環境設定。每個成功批次按 Job、Endpoint 和完整表名建立 `collector_reload_pending` 待辦，換至另一支 Job 時也會記錄原 Job。`POST /api/collector/routes` 回傳全站待辦與 `pending_versions`。路由不再吻合的待辦保留且警示。Step 6 手動 Reload 帶該 Job 的 `pending_version`，成功後只結清本次已確認的事件。測試、下架、無待辦憑證或失敗均不結清。
- **Reload 連線與紀錄** 使用 `COLLECTOR_USE_PROXY=false` 預設直連。啟用後依環境 Proxy 與 NO_PROXY 選路，保留 TLS 信任鏈設定。Step 6、管理頁「測試 Reload」及同步下架共用 `_logged_reload` 和 `send_reload`。管理頁測試需確認，會重載單一啟用中的 Primary，維持 Step 6 結果獨立。日誌沿用 `collector_reload`，不可記錄 Token、代理網址、原始回應或原始例外。
- **Collector Job** reads `ns=2;s={channel}.{device}.{groups}.{tag_name}` for all drivers. Omit empty groups. Steps 3, 4 and 5 share saved path overrides. Formal PG keeps the raw I/O address.
- **Collector 訂閱** 的群組及單位優先取 CSV，再取既有訂閱。群組預設 `high_freq`，單位查 `collector_unit_map`，可逐列調整。PG 與 Oracle Job 共用一份 Collector `tags`，每個 `tagname` 只有一列，不支援本次同表雙寫。
- **location match** (`location_config` by `site`) → `zone`, `bu`; **ownership** (`ownership_config` by `data_owner`) → `department`.
- **表名核對** 使用 `tb_device_profile.description` 原文作為 TagSystem `tags.tablename`。即使只寫正式表也須有對照，禁止以 BU 或 Zone 自動補值。Collector 的裸名候選沿用 Profile 拼法，Oracle 取對照表中含一層 Schema 的完整原文。Profile 已含 Schema 時只允許完整名。Job 的 `db_type` 可設 `postgresql`、`oracle` 或 `auto`（按完整名判定）。同批 Endpoint 不可混用兩種資料庫。任何候選無效則阻擋，多個有效候選需選一個。同批同一基礎表名跨組仍須選同一目的地，後端逐列比對允許清單。移轉訂閱須核對舊路由。

**Step 3 manual override columns** (`scada_tag_config.kw_channel` / `kw_device` / `kw_tag_groups` / `kw_data_type`): when set on a staging row, both `derive_kw_fields` (Step 3) and `derive_scale_fields` (Step 5) use them in place of the derived channel/device/tag_groups/data_type, so the two steps stay consistent for a given tag. `POST /api/pg/staging/kw-override` is a **partial update** (`model_fields_set`): fields not sent are left untouched; sent values keep their semantics (`channel`/`device` `""` → NULL, `tag_groups` `""` → empty string = device-root override, *not* NULL, `data_type` null/`""` → NULL); sending none of the four → 400.

**`data_type`**: Kepware tag data type defaults to `8` (Float, `KW_DATA_TYPE_DEFAULT` in `pg_client.py`), overridable per-row via `kw_data_type`; `scaling_scaled_data_type` sent for Step 5 scaling is fixed at `8`. See `API_SCHEMA.md` for the full data-type enum.

See **`docs/FLOW_kepware_import.md`** for the full line-referenced spec (data flow, every derivation rule, matching rules, validation, throttling).

### Status tracking

暫存表 `scada_tag_config` 有三個獨立的主要狀態欄，Step 4 另追蹤兩庫進度。
- `tb_status` → Step 3 Kepware 建點; set `done` after tag creation.
- `pg_status` → Step 4 整體結果。先寫 TagSystem，`formal_status=done` 後才送 Collector。單筆失敗標記該側 `failed`，整體仍為 `pending`。重新推導後比對正式表實際內容，相符才略過已完成的寫入。Collector 失敗時保留成功的正式列，禁止補償刪除。成功時 `collector_status=done`，停用時為 `skip`，此時 `pg_status=done`。Reload 另行確認。
- `scale_status` → Step 5 Kepware scale config; set `done` after scaling.

### Multi-Gateway + structure validation

- Gateways are DB-managed (`kepware_gateway` table, free naming, optional `zone`, one `is_default`). Passwords are **Fernet-encrypted** (`KW_ENCRYPT_KEY`); a key change yields a clear 400 ("re-enter password"), not a 500.
- Step 3 can **sync structure** from a gateway (`/api/kw/gateways/{id}/sync`) into the `kepware_structure` cache, then derive validates each row: **✓** path exists / **+G** group auto-created on execute / **▲** channel or device missing (not auto-created). `/api/kw/derive` validates against the request's `gateway_id` when given (every row), otherwise (auto mode) each row against **its own `route.gateway_id`'s** structure (unroutable rows get no `validation`); each Gateway's structure is read once per request.
- **Gateway job queue (replaces the old 409 lock)**: `/api/kw/execute`, `/api/pg/execute/scale` and `/api/kw/delete-batch` share one request flow in `main.py` (`_plan_gateway_parts` → `_dispatch_gateway_job`), then `gateway_jobs.run_job` runs one thread per Gateway. **Same Gateway = FIFO queue, different Gateways = parallel**; a busy Gateway no longer returns 409 — the response is `200` with `queued: true` and a message ("已有任務進行中，已進入佇列"). The single `task_id` is kept; poll `GET /api/tasks/{id}` (adds `status`/`gateways[].state`/`position`). The queue lives in memory (`gateway_queue` in `main.py`): a restart loses queued/running jobs.
  - **Request order (do not reorder)**: preview IDs → batch limit (`422`) → derive rows (`400` if none) → verify preview → pick mode + route + resolve credentials (`400/404`, **before any enqueue**) → `create_task` → **synchronous** `enqueue_many` with `queue_max_per_gateway` (`QueueFullError` → drop the task, `429`) → `run_job`. If anything raises between enqueue and `run_job`, release every key and drop the task, or the queue head is stuck forever. Credentials live in `PartSpec.payload`, never in `task.params`.
  - **Three modes**: *manual* (no `gateway_id`, has `kw_gw_url`: one part, no routing, queue key = normalized URL so `http://x:1/` and `http://X:1` share a queue) / *filter* (`gateway_id` given: only rows routed to that Gateway are processed; other-Gateway and unroutable rows are excluded — not sent, not counted in `total` — and reported in `excluded`) / *auto* (neither: route every row, group by Gateway). In auto mode **unroutable rows (`conflict`/`conflict_channel`/`unrouted`) are never sent**: they stay `pending`, and are reported as `blocked` (counted in `total`/`fail`/`errors`). Nothing routable at all → `400`. With only 1 Gateway all modes behave as before (`single`, no structure sync needed).
  - **Workers** (`_kw_execute_worker` / `_scale_worker`, called once per Gateway as `worker(view, part)`): re-check `tb_status`/`scale_status` via `PGClient.get_staging_statuses` when their turn comes and skip rows that are no longer `pending` (processed by an earlier queued task; counted in `skip`); login failure = every pending row of that Gateway is `fail`; poll `view.cancelled` between rows and use `_sleep_interruptible` for every wait (delay, batch pause, 429 back-off); succeeded rows are written back in a `finally` so cancel/exception never loses them. **A queued task runs on the derivation snapshot taken at submit time (it is not re-derived)** — if you change Step 3 overrides while a task is queued, cancel it and resubmit.
  - **Cancel**: `POST /api/tasks/{id}/cancel` (admin/operator) sets `task.cancelled`, then `gateway_queue.wake()`; queued parts leave the queue at once, running parts stop after the current row (`summary.cancelled_remaining`). Idempotent; `409` once finished. `GET /api/kw/queue` lists every Gateway's queue.
  - **Safety limits** (`app/safety.py`, env `KIS_LIMIT_*`): batch size `422` (N = rows after the `ids` filter, before routing; delete `dry_run=true` is exempt and never queues — it uses a private `dry:<task_id>:<i>` queue key); queue depth `429`.
  - **data_type check/fix** (`POST /api/kw/datatype-check`; task types `kw_datatype_check` / `kw_datatype_fix`; worker `_datatype_worker`): same flow/queue/limits (`datatype` op → `KIS_LIMIT_KW_EXECUTE`; shares the normal Gateway queue key, no dry key). Targets `tb_status='done'` rows; expected = `derive_kw_fields` `data_type` (incl. override). `apply=false` (default) is **read-only** (GET only; mismatches → `summary.details` for the UI to tick). `apply=true` **requires non-empty `ids`** (never "fix all"), re-checks `tb_status` on its turn, PUTs only actual≠expected rows. Fails closed: unreadable/ambiguous/404/HTTP error → row `fail`, never written. **Circuit breaker**: the first 3 successful PUTs are read back (data_type == expected and `diff_tag_payloads` empty); any miss → that row `fail` and the rest of *that Gateway* is dropped (`cancelled_remaining`, `cancelled` stays false). Never changes staging status columns. PUT with only `data_type` is **confirmed a partial update on a real Gateway** (11/22: description/scan rate/address/read-write/Scale untouched; `PROJECT_ID` changes on every project modification and is ignored by `diff_tag_payloads` via `IGNORED_KEYS`, otherwise the breaker would always trip on the first row); GET field names are confirmed too; `set_tag_data_type` also treats HTTP 200 with `success:false` **or a non-empty `data.not_applied`** (Kepware applies per property and returns success even when it could not apply some — e.g. an active client reference or a read-only property; raised as `TagNotAppliedError`) as a failed write. Step 3/5 only **record** `not_applied` as warnings (`summary.details`, `kind=not_applied`; still counted as success — record-only by the user's decision while real data is collected; `_record_not_applied` in `main.py` never raises and never changes success/fail/skip, status columns or counts; the shared helpers are `kw_gw_client.not_applied_keys` / `not_applied_message`). Note Step 5's PUT also carries `data_type`, so old tags that went through Step 5 may already be corrected — first real run: 1 row (the breaker stays on as insurance).
  - `_append_history` is guarded by `_history_lock` (several parts/tasks can finish at once); `started_at` falls back to `ended_at` when every part was cancelled while queued; the record has a `cancelled` flag.
- **背景作業日誌**。`app/gateway_audit.py` 在每台 worker 結束時批次寫入 `activity_log`，只保存識別資料與固定診斷分類。不要將請求、上游原文或完整例外寫入日誌。管理員經 `POST /api/admin/logs/query` 以 keyword 搜尋詳情。
- **Step 3 群組確認**。預覽使用結構快取，執行時依實際父層逐層讀取。只補缺少的群組，建立或衝突後須回查。無法確認時只阻擋該路徑，點位維持 `pending`。僅將已確認的完整路徑及其上層補入已同步裝置的快取，不改路由或完整同步時間。
- **Gateway 結構與下架**。同步解開 `data` 並讀取 `common.ALLTYPES_NAME`，以 `parent_group` 逐層取得群組。Gateway 獨立的群組欄位用斜線，KIS 與 Collector 路徑用句點。遇到重名 Channel 時以 Site 優先，其次 Zone，僅能選中有該 Channel 的台。刪除以同名正式列取得 Site 和 Zone。預演只讀 DB，正式執行各台先逐筆 GET 核對 Tag，跨台全部通過才解除訂閱。
- **Gateway auto-routing** (`app/gateway_router.py`, pure logic): with several Gateways, which one a tag belongs to is decided automatically by cross-checking two sources — (1) the **channel** in each Gateway's `kepware_structure` cache, (2) the **`gateway_route_map`** table (棟別 `site` → Gateway, else 園區 `zone` → Gateway; site wins). They must agree, otherwise the row is blocked — **never fall back to the default Gateway**. `route.status`: `single` (only 1 Gateway exists → bypass, no sync/map needed, same as pre-multi-GW behavior) / `ok` / `channel_only` / `map_only` are routable; `conflict` (channel vs map disagree) / `conflict_channel` (shared channel with no site/zone mapping) / `unrouted` are blocked. Managed via `GET/POST/DELETE /api/kw/routes` (read = any login, write = admin); `/api/kw/derive` and `/api/pg/derive/scale` attach a `route` (plus `site`/`zone`) to every item, computed from data loaded once per request (`_load_route_context` / `_route_for` in `main.py`). The three execute endpoints use the same routing to split work per Gateway (see *Gateway job queue* above).
- **Rate limiting**: Kepware API Gateway enforces a sliding-window limit (~60 calls/minute). Step 3/5 default `delay=1.1s`, `batch_size=50`, `batch_pause=5s`; on `429` the client backs off using the `Retry-After` header and retries up to 3 times (`_kw_call_with_429_retry`).
- **Scale behavior (Step 5)** — The web workspace excludes disabled rows before routing and leaves their status unchanged. Direct API calls without `enabled_only=true` retain the legacy worker behavior of marking disabled rows as `skip`. Enabled rows with incomplete ranges (`raw_low`/`raw_high`/`scaled_low`/`scaled_high`) are recorded as `scale_error` failures.

## Database Tables

- **`scada_tag_config`** must exist with a UNIQUE constraint on `tag_name`. Startup adds missing columns for `scale_status`, `scan_group`, `unit` and Step 3 overrides (`kw_channel`, `kw_device`, `kw_tag_groups`, `kw_data_type`). The Scale workspace sends `enabled_only=true` for preview and execution.
- **`tags`** — formal table, auto-created via `_ensure_formal_table`. Columns: `tag_id`, `tagname` (UNIQUE), `description`, `node_name`, `driver_type`, `address`, `tablename`, `zone`, `bu`, `site`, `floor`, `system`, `owner`, `department`, `data_type`, `created_date`, `updated_date`. *(No `project_name` / building column — `project_name` lives only in staging.)*
- **Collector `tags`** — separate Collector DB (same host, DB name from `COLLECTOR_DB_DATABASE`), auto-created via `_ensure_collector_tags_table`: `tagname`, `tag_address`, `scan_group`, `unit`, `description`, `enable`, `target_table`. The `enable` column's type (boolean vs. smallint) is detected at write time since an externally pre-created Collector DB may use either, and the value is coerced accordingly.
- **`*_config` / `tb_device_profile` / `kepware_gateway` / `kepware_structure` / `gateway_route_map`** — auto-created via `_ensure_ref_tables`. `gateway_route_map` (`match_type` `site`|`zone`, `match_value`, `gateway_id` → `kepware_gateway` ON DELETE CASCADE, UNIQUE(`match_type`,`match_value`)) must be created after `kepware_gateway`.

啟動與 `GET /api/pg/test` 都呼叫 `PGClient.ensure_schema()`。主庫遷移 `003_collector_job_db_type.sql` 補 `collector_job.db_type`，既有值預設 `auto`。舊客戶端更新未提供此欄時沿用現值。`004_pg_sync.sql` 補兩個進度欄、跨庫中斷用的 `collector_origins` 和 `collector_reload_pending`。歷史 `pg_status=done` 遷移為 `formal_status=done`、`collector_status=unknown`，不推測先前是否啟用 Collector，也不補發 Reload。兩份 `tags` 由各寫入流程建立，外部 `table_endpoint_map` 只讀。

## Conventions

- **Language**: Backend comments and UI text in Traditional Chinese.
- **API endpoints**: kebab-case (e.g. `/api/kw/gateways/{id}/sync`, `/api/pg/ref/tb-profiles`).
- **Python**: snake_case functions, PascalCase classes. **DB tables**: lowercase_underscore.
- **CSV encoding**: auto-detects UTF-8-BOM → UTF-8 → Big5 → GB2312 (tries in order). Headers accept snake_case OR Excel-style names (e.g. `tag_name` or `Tag Name`), matched case-insensitively (`_row_get_ci` in `pg_client.py`, stripped + lower-cased) so header case variants (e.g. `I/O Address` vs `I/O ADDRESS`) aren't silently dropped.
- **File-based persistence**: CSV uploads stored as `data/csv_uploads/{upload_id}.json` (survive restarts); reused by both staging import and Kepware batch delete.
- **Error pattern**: `except Exception as e: log.error(...); raise HTTPException(status_code, detail=str(e))`. When a route may raise its own `HTTPException` (e.g. via `_decrypt_gw_password` or `_resolve_gw_credentials`), add `except HTTPException: raise` before the generic handler so 4xx isn't masked as 500.
- **Throttling pattern**: per-item `delay` (default `1.1s`) + `batch_size` (default `50`) + `batch_pause` (default `5s`) + 429 auto-retry (Steps 3 & 5, and `task_manager.py`).
- **Gateway credentials**: resolve via `_resolve_gw_credentials(gateway_id | manual url/user/pass)`; decrypt via `_decrypt_gw_password`.
- **Static caching**: all `/static/` files served with `Cache-Control: no-cache, no-store, must-revalidate` (middleware) to prevent stale CSS/JS.
- **Background task endpoints**: an HTTP `200` from `/api/kw/execute`, `/api/pg/execute/scale`, or `/api/kw/delete-batch` only means the background task was *created* (and possibly queued) — the response is `{"task_id", "queued", "queue", "blocked", "message", ["excluded"]}` and the caller must poll `GET /api/tasks/{task_id}` for actual progress/result. Any docs or integration examples for these endpoints must show the polling loop, not just the initial call. A stale or missing synchronized delete preview returns `409`. Busy → `queued: true`; `429` = queue full; `422` = batch over the safety limit.
