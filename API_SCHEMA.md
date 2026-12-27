# Kep It Simple · Kepware 點位管理系統 — API Schema 參考文件

> 純 Kepware 架構，**不再整合 ThingsBoard**（見 `CLAUDE.md`）。本文件已於
> 2026-09 再次全面校正並同步至 commit `4f3422c`，補上四個未同步文件即
> 上線、曾造成「HTTP 200 但實際沒生效」事故的行為變更：
> - 全新端點 `POST /api/pg/staging/kw-override`（先前完全沒有文件）
> - `POST /api/kw/execute`、`POST /api/pg/execute/scale`、
>   `POST /api/kw/delete-batch` 當時新增的 Gateway 併發鎖（409；**2026-11 已改為排隊，見下方批次 2b**）
> - `POST /api/pg/derive/scale` / `POST /api/pg/execute/scale` 的
>   `scale_error`／`not_built_count`／`skip` 行為
> - CSV 匯入表頭不分大小寫、上傳大小/筆數上限、Collector 寫入結果欄位
>
> （上一次全面校正在 2026-07，移除已不存在的 TB 端點，並補上當時未記載的
> `/api/kw/delete-batch`、`/api/kw/gateways`。）
>
> **2026-11 多 Gateway 自動路由（基礎建設）**：新增 `/api/kw/routes` 三個端點（棟別/園區 → Gateway
> 對應表）；`/api/kw/derive`、`/api/pg/derive/scale` 每筆新增 `site` / `zone` / `route`；
> `POST /api/pg/staging/kw-override` 改為**部分更新**（沒送的欄位不再被洗掉）。
> 詳見第 7 節「Gateway 自動路由」。
>
> **2026-11 批次 2b（路由 × 排隊 × 取消 × 安全鎖，execute 端點行為變更）**：
> `POST /api/kw/execute`、`POST /api/pg/execute/scale`、`POST /api/kw/delete-batch`
> - **省略 `gateway_id` ＝ 自動依 channel 路由**（可跨多台，仍是單一 `task_id`）；無法判斷的列不送出（`blocked`）。
> - **同一台 Gateway 忙碌時不再回 409，改為排隊**（`200` + `queued: true`）；**移除 409**，新增 **422**（批次超過上限）、**429**（佇列已滿）。
> - 回應新增 `queued` / `queue` / `blocked` / `excluded` / `message`（`task_id` 保留）。
> - 新增 `POST /api/tasks/{id}/cancel`、`GET /api/kw/queue`；`GET /api/tasks/{id}` 新增 `status` / `cancelled` / `type` / `username` / `gateways`；
>   `summary` 新增 `gateways` / `blocked` / `cancelled` / `cancelled_remaining`，`errors[]` 新增 `gateway`，並**移除 `message`**。
> - 排隊的任務輪到時會重新檢查狀態、略過已被先前任務處理的列；排隊中的任務使用送出當下的推導快照（排隊期間改手動覆寫請取消重送）。
> - 批次刪除登入失敗現為 `fail = total`（舊為 0）。
>
> **2026-11 data_type 檢查／校正（後端）**：新增 `POST /api/kw/datatype-check`（背景任務，沿用同一套路由／排隊／取消／安全鎖）；
> 任務 `summary` 新增選填的 `details`（沒有時為 `[]`）；`type` 新增 `kw_datatype_check` / `kw_datatype_fix`。
> ✅ **PUT 只送 `data_type` 已用真實 Gateway 確認為部分更新**（2026-11-22：測試點與已設定 Scale 的正式點，描述／掃描週期／位址／讀寫權限／Scale 皆不受影響），讀取回應的欄位名稱也已確認；詳見第 7 節。
>
> **2026-11 Step 3 / Step 5 的 `not_applied` 警告（只記錄、不改判定）**：Kepware 逐屬性套用，HTTP 200 / `success:true` 時
> 回應的 `data.not_applied` 仍可能列出沒套用成功的屬性。Step 3（建點）與 Step 5（Scale）現在會把它記成警告，
> 放進 `summary.details`（`kind: "not_applied"`），**但不影響成功／失敗判定**（該列照常計入 `success`、狀態照常更新）。
> 欄位與範例見第 2 節「Step 3 / Step 5 的 `details`：未套用屬性警告」。

**Base URL**: `http://localhost:9000`  
**Content-Type**: `application/json`（除特別標註外）  
**認證方式**: JWT Bearer Token（登入後取得，放入 `Authorization: Bearer <token>` 標頭）

---

## 目錄

1. [認證與帳號](#1-認證與帳號)
2. [Kepware 匯入流程（6 步驟）](#2-kepware-匯入流程6-步驟)
3. [帳號管理（admin only）](#3-帳號管理admin-only)
4. [操作日誌（admin only）](#4-操作日誌admin-only)
5. [PG 參照表](#5-pg-參照表)
6. [IO Mapping](#6-io-mapping)
7. [Kepware Gateway 管理 + 批次刪除](#7-kepware-gateway-管理--批次刪除)
8. [設定管理（Config，legacy）](#8-設定管理configlegacy)
9. [系統總覽](#9-系統總覽)

---

## 1. 認證與帳號

### POST /api/user/login

使用者登入，取得 JWT Token。

**Request Body**

```json
{
  "username": "admin",
  "password": "admin"
}
```

| 欄位 | 型別 | 必填 | 說明 |
|------|------|------|------|
| username | string | ✓ | 帳號 |
| password | string | ✓ | 密碼 |

**Response 200**

```json
{
  "token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9...",
  "username": "admin",
  "role": "admin",
  "display_name": "管理員"
}
```

| 欄位 | 說明 |
|------|------|
| token | JWT Token，有效期 24 小時（可由 `JWT_EXPIRE_HOURS` 環境變數調整） |
| role | `admin` / `operator` / `user` |

**curl 範例**

```bash
curl -X POST http://localhost:9000/api/user/login \
  -H "Content-Type: application/json" \
  -d '{"username":"admin","password":"admin"}'
```

---

### GET /api/user/me

取得目前登入者資訊（需 JWT）。

**Response 200**

```json
{
  "sub": "admin",
  "role": "admin",
  "name": "管理員",
  "exp": 1746300000
}
```

**curl 範例**

```bash
TOKEN="eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9..."

curl http://localhost:9000/api/user/me \
  -H "Authorization: Bearer $TOKEN"
```

---

### POST /api/user/change-password

使用者自行修改密碼（需 JWT，任何角色均可使用）。

**Request Body**

```json
{
  "old_password": "oldpass",
  "new_password": "newpass123"
}
```

| 欄位 | 型別 | 必填 | 說明 |
|------|------|------|------|
| old_password | string | 否 | 舊密碼（填寫則驗證舊密碼） |
| new_password | string | ✓ | 新密碼 |

**Response 200**

```json
{ "success": true, "message": "密碼已更新" }
```

**curl 範例**

```bash
curl -X POST http://localhost:9000/api/user/change-password \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"old_password":"admin","new_password":"newpass123"}'
```

---

## 2. Kepware 匯入流程（6 步驟）

**權限要求**：所有執行類端點（import、execute）需要 `admin` 或 `operator` 角色。  
**完整流程**：CSV Upload → 匯入暫存表 → Kepware 建點 → PG 正式匯入 → Kepware Scale 設定 → Collector Reload。

> ⚠️ **本專案已於 Phase 4+ 完全脫離 ThingsBoard，改為純 Kepware 架構**（見 `CLAUDE.md`）。
> 舊版文件曾記載 `/api/pg/derive/tb`、`/api/pg/execute/tb`、`/api/auth/login`（TB 登入）等端點，
> 這些**在目前的 `main.py` 裡已不存在**，本節已全面校正為實際存在的端點；
> 若您手上的整合程式是照舊版文件寫的，請對照下方重新確認。

### 背景任務與輪詢（重要，共用契約）

`POST /api/kw/execute`、`POST /api/pg/execute/scale`、`POST /api/kw/delete-batch`
三個「真正呼叫 Kepware API」的端點（`POST /api/kw/datatype-check` 也是同一套背景任務機制，見第 7 節），因為批次執行動輒數分鐘，**都是背景任務**：
呼叫後立即回傳 `task_id`，**HTTP 200 只代表任務已建立（也可能正在排隊），
不代表已經執行完成、更不代表 Kepware 已經套用變更**。

必須接著輪詢 `GET /api/tasks/{task_id}` 直到 `done: true`，才能從 `summary` 得知真正結果。
**只看 HTTP 狀態碼或只看 `task_id` 回來就當作成功，是最容易誤判「已生效」的寫法。**

#### 三個執行端點的共通回應（HTTP 200）

```json
{
  "task_id": "abc12345",
  "queued": true,
  "queue": [
    { "gateway_id": 1, "gateway_name": "K8 廠區 GW",  "ahead": 1 },
    { "gateway_id": 2, "gateway_name": "K18 廠區 GW", "ahead": 0 }
  ],
  "blocked": 0,
  "excluded": { "other_gateway": 0, "blocked": 0 },
  "message": "Gateway「K8 廠區 GW」已有任務進行中，已進入佇列（前面 1 個）；輪到時會自動開始；Gateway「K18 廠區 GW」立即開始"
}
```

| 欄位 | 說明 |
|------|------|
| task_id | 單一任務編號；**一個請求不論涉及幾台 Gateway 都只有一個 `task_id`** |
| queued | 任一台 Gateway 前面還有任務（`ahead > 0`）時為 `true`：任務已進入佇列，輪到時自動開始，**不需要重送** |
| queue | 每台涉及的 Gateway 一筆：`ahead` = 送出當下排在它前面的任務數（0＝立刻開始）。手動憑證時 `gateway_id` 為 `null`、`gateway_name` 為去除帳密後的網址 |
| blocked | 自動模式下「無法判斷所屬 Gateway」而**不送出**的列數（這些列維持 `pending`，並計入最終 `summary` 的 `total` / `fail` / `errors`）；其他模式為 0 |
| excluded | **僅指定 `gateway_id` 時才有**：`other_gateway` = 屬於其他 Gateway 而被排除的列數、`blocked` = 無法判斷而被排除的列數。這些列不送出、**不計入** `total` |
| message | 給人看的一句話（排隊與否、blocked / excluded 的筆數） |

#### GET /api/tasks/{task_id}

查詢背景任務狀態。**需要 JWT（任何已登入角色）**。

```bash
curl http://localhost:9000/api/tasks/abc12345 -H "Authorization: Bearer $TOKEN"
```

```json
{
  "task_id": "abc12345",
  "done": false,
  "status": "running",
  "cancelled": false,
  "type": "kw_execute",
  "username": "admin",
  "progress": { "current": 60, "total": 120, "success": 58, "fail": 2, "skip": 0 },
  "gateways": [
    { "gateway_id": 1, "name": "K8 廠區 GW",  "state": "running", "total": 70, "current": 60,
      "success": 58, "fail": 2, "skip": 0, "position": null },
    { "gateway_id": 2, "name": "K18 廠區 GW", "state": "queued",  "total": 50, "current": 0,
      "success": 0, "fail": 0, "skip": 0, "position": 1 }
  ],
  "summary": null
}
```

| 欄位 | 說明 |
|------|------|
| task_id / done / progress / summary | 舊欄位，語意不變。`done: false` 時 `summary` 為 `null`；`progress` 是所有 Gateway 加總（含 `blocked`，視為已處理的失敗） |
| status | `queued`（全部 Gateway 都在排隊）／`running`／`done`／`cancelled`（已結束且是被取消的） |
| cancelled | 是否已收到取消要求（結束與否都可能為 `true`） |
| type | `kw_execute`（Step 3）／`pg_execute_scale`（Step 5）／`kw_delete`（批次刪除）／`kw_datatype_check`（data_type 檢查）／`kw_datatype_fix`（data_type 校正） |
| username | 送出者；查不到時為空字串 |
| gateways | 每台 Gateway 的即時狀態；沒有 Gateway 資訊的舊式任務為空陣列。`state`：`queued`（排隊中）／`running`／`done`（正常返回，含取消後提早返回）／`cancelled`（排隊中就被取消、完全沒執行）／`conflict`（建點衝突停送）／`failed`（worker 丟例外，該台全數記為失敗） |
| gateways[].position | 只有 `state=queued` 才有值：`n`＝前面還有 `n` 個任務（含正在執行的那個，所以排隊中通常 ≥ 1；`0` 只會出現在剛輪到、尚未切成 `running` 的瞬間）；其餘 state 為 `null` |

回應**刻意不含**佇列 key、憑證與網址（手動憑證的網址可能夾帶帳密）。找不到任務（例如伺服器重啟後記憶體中的任務已消失）回 404。

任務完成後（`done: true`）的 `summary`：

```json
{
  "total": 122, "success": 118, "fail": 4, "skip": 0,
  "errors": [
    { "name": "K8_2F_CHS_TAG099", "reason": "HTTP 500: ...", "gateway": "K8 廠區 GW" },
    { "name": "K20_1F_AC_T01", "reason": "找不到 channel，且棟別/園區未設定對應（...）", "gateway": null }
  ],
  "cancelled": false,
  "cancelled_remaining": 0,
  "blocked": 1,
  "gateways": [
    { "gateway_id": 1, "name": "K8 廠區 GW",  "state": "done", "total": 70, "success": 68, "fail": 2, "skip": 0 },
    { "gateway_id": 2, "name": "K18 廠區 GW", "state": "done", "total": 51, "success": 50, "fail": 0, "skip": 0 }
  ]
}
```

| 欄位 | 說明 |
|------|------|
| total / success / fail / skip | 全部 Gateway 加總。`total` 含 `blocked`；`fail` 含 `blocked` |
| errors | 失敗明細。每筆多一個 `gateway`：失敗發生在哪台（Gateway 名稱）；`blocked` 的列沒有 Gateway，為 `null`。Step 3 / 刪除的鍵是 `name`，Step 5 與 data_type 檢查／校正的鍵是 `tag_name`（blocked 一律用 `name`） |
| gateways | 每台的結果 `{gateway_id, name, state, total, success, fail, skip}` |
| blocked | 無法判斷所屬 Gateway 而未送出的列數 |
| cancelled | 任務是否被取消 |
| cancelled_remaining | 因取消而**尚未處理**的列數（排隊中就被取消的整批 + 執行中被取消時還沒做的列）。data_type 校正的**電路斷路器中止**也用這個欄位表示「未處理筆數」，但此時 `cancelled` 仍為 `false` |
| details | **選填、給前端顯示的清單**。**依任務類型而不同、不會混在一起**：① `kw_datatype_check`（檢查模式）：需校正的點位，**沒有 `kind` 欄位**，結構見第 7 節；② `kw_execute`（Step 3）與 `pg_execute_scale`（Step 5）：Kepware 回應 `data.not_applied` 非空的**警告**，`kind` 固定為 `"not_applied"`，見下方小節。各台 Gateway 的 details 依 Gateway 順序串接，每筆若沒有 `gateway` 欄位會補上該台名稱；沒有時為 `[]`。批次刪除回傳 `kind=delete` 的預演或執行結果，見第 7 節。data_type 校正（`apply=true`）回傳 `[]` |

> **相容性**：先前 `summary` 內的 `message`（例如「成功建立 58 筆 Tag」）已移除；請改讀 `success` / `fail` / `skip` / `errors`。
> `summary` 只有任務**整個結束**時才存在。

#### Step 3 / Step 5 的 `details`：未套用屬性警告（`kind: "not_applied"`）

Kepware 的 `POST`／`PUT /api/config/tags` 是**逐屬性套用**：即使回 HTTP 200 與 `success:true`，回應的 `data.not_applied`
（屬性名 → 目前值）仍可能列出「嘗試要改、但沒套用成功」的屬性，`data.message` 有說明
（原文：`Not all properties were applied. This could be due to active client reference or property is disallowed/disabled/read-only.`）。
真實回應範例：

```json
{"success": true, "message": "Tag 更新成功",
 "data": {"not_applied": {"servermain.TAG_SCALING_RAW_HIGH": 1000, "servermain.TAG_SCALING_UNITS": ""},
          "code": 200, "message": "Not all properties were applied. This could be due to active client reference or property is disallowed/disabled/read-only."}}
```

Step 3（建點）與 Step 5（Scale）呼叫成功後若 `data.not_applied` 為**非空 dict**，該台 Gateway 的摘要 `details` 會多一筆警告：

```json
"details": [
  {
    "kind": "not_applied", "step": "scale", "tag_name": "K8_2F_CHS_TAG050",
    "keys": ["servermain.TAG_SCALING_RAW_HIGH", "servermain.TAG_SCALING_UNITS"],
    "message": "Not all properties were applied. This could be due to active client reference or property is disallowed/disabled/read-only.",
    "id": 101, "gateway": "K8 廠區 GW"
  }
]
```

| `details[]` 欄位 | 說明 |
|------|------|
| kind | 固定 `"not_applied"`，用來和 data_type 檢查的 details（沒有 `kind`）區分 |
| step | `"create"`＝Step 3 建點、`"scale"`＝Step 5 Scale |
| tag_name | 暫存表的 tag 名稱（Step 5 也是這個，不是含 tag group 的 Kepware 全名） |
| keys | 沒被套用的屬性名稱，**已排序** |
| message | Kepware 的 `data.message` 說明，最多 200 字；回應沒有時為 `""` |
| id | 暫存列 id |
| gateway | 這筆是哪台 Gateway 回的（Gateway 名稱；由系統補上） |

> ⚠️ **僅為警告，不影響成功／失敗判定。** 有警告的列照常計入 `success`、`tb_status` / `scale_status` 照常更新為 `done`、
> `add_result` 與 `total` / `success` / `fail` / `skip` 計數都和沒有警告時完全一致，也不會出現在 `errors`。
> 目前先收集真實資料，之後再決定要不要改成失敗。同時也會寫一行任務日誌（`level: "warning"`）與伺服器日誌。
>
> - `data.not_applied` 為空 dict、`null`、list、`data` 不是 dict 等**格式不符**的回應不產生警告；沒有警告時 `details` 為 `[]`。
> - 只有「Kepware 回應成功」的列才會檢查：409（已存在）、HTTP 失敗、Scale 被跳過（`scale_enabled=false`）或資料不全的列都不產生警告。
> - 警告只在任務**結束後**的 `summary.details` 裡出現（任務進行中看任務日誌）；若該台 worker 中途丟出未預期的例外，該台已記的警告會一併遺失。
> - 對照：**data_type 校正**（`/api/kw/datatype-check`）仍把 `not_applied` 非空當成失敗（它只送 `data_type`，沒套用就代表沒改成）。

#### Gateway 判斷（三種模式）與排隊

三個執行端點都用同一套流程。**Gateway 的判斷方式依請求欄位而定**：

| 模式 | 觸發條件 | 行為 |
|------|---------|------|
| **自動**（建議） | 沒有 `gateway_id`、也沒有 `kw_gw_url` | 逐列依 channel 路由（見第 7 節「Gateway 自動路由」），依 Gateway 分組；一個請求可跨多台，仍是單一 `task_id`。**無法判斷的列（`conflict` / `conflict_channel` / `unrouted`）不送出**，維持原狀態（`pending`），以 `blocked` 回報並計入摘要。整批都無法判斷 → 400 |
| **指定 Gateway** | 有 `gateway_id` | 語意是「只處理屬於這台的列」：路由到其他台的列、無法判斷的列都排除在任務之外（不送、不計入 `total`），筆數回報在 `excluded`。這台沒有任何列 → 400。系統只有 1 台 Gateway 時，所有列都屬於它（與舊行為完全相同，不需要同步結構） |
| **手動憑證**（舊相容） | 沒有 `gateway_id`、有 `kw_gw_url` | 不做路由，整批送往該網址；佇列以**正規化後的網址**識別（尾斜線、大小寫不同的同一台共用同一個佇列） |

**排隊規則**：每台 Gateway 各有一條先進先出（FIFO）佇列——**同一台一次只跑一個任務**（Kepware 限速是每台各自計算，
同時跑只會讓速率疊加而更快撞 429），**不同台互相並行**。同一台忙碌時**不再回 409**，而是 `200` + `queued: true`，
輪到時自動開始。一個請求跨兩台時，兩台各自等自己的佇列（不需要同時取得兩把鎖，沒有死結）。
佇列存在伺服器記憶體中，**伺服器重啟會遺失排隊中與執行中的任務**。

**輪到時會重新檢查狀態**：排隊的任務輪到時，先重新查詢暫存列的狀態（Step 3 看 `tb_status`、Step 5 看 `scale_status`），
**不是 `pending` 的列（已被排在前面的任務處理過）直接略過**、不呼叫 Kepware，計入 `skip`——所以兩個任務處理同一批列不會重複送出。
批次刪除改查兩庫的點位、Job、路由和續作進度。同步下架須先預演，見第 7 節。

> ⚠️ **排隊中的任務使用「送出當下」的推導結果（快照），輪到時不會重新推導。**
> 排隊期間若修改了 Step 3 手動覆寫（`POST /api/pg/staging/kw-override`），已在排隊的任務不會套用；
> 請先 `POST /api/tasks/{task_id}/cancel` 取消，再重新送出。

#### 安全鎖（HTTP 422 / 429）

在建立任務**之前**先做上限檢查，超過就直接拒絕、不建立任務、不碰 Kepware：

| 狀況 | 回應 | 上限（環境變數，預設） |
|------|------|-------------------|
| 單次批次點數超過上限 | **422** `{"detail": "Kepware 建點單次最多處理 10000 點，本次要求 12000 點，已超過上限。請分批處理（以 ids 縮小範圍），或由管理者調整環境變數 KIS_LIMIT_KW_EXECUTE。"}` | `KIS_LIMIT_KW_EXECUTE`＝10000（Step 3；**data_type 檢查／校正共用此上限**，訊息中的操作名稱為「Kepware 資料型態校正」）、`KIS_LIMIT_SCALE`＝10000（Step 5）、`KIS_LIMIT_DELETE`＝2000（批次刪除） |
| 某台 Gateway 的佇列已滿（排隊中＋執行中） | **429** `{"detail": "Gateway「K8 廠區 GW」的任務佇列已滿（排隊中＋執行中共 5 個，上限 5 個）。請稍後再試，或取消排隊中的任務；若需提高上限，請由管理者調整環境變數 KIS_LIMIT_QUEUE_PER_GATEWAY。"}` | `KIS_LIMIT_QUEUE_PER_GATEWAY`＝5 |

點數 `N` = 套用 `ids` 篩選後的待處理列數（Step 3 / 5，路由之前）；批次刪除為 CSV 中同時有 `name` 與 `type` 的列數。
**等於上限允許，超過才拒絕。** 批次刪除的 `dry_run=true`（預演）不碰 Kepware，**不受批次上限限制、也不排隊**。
一個請求跨多台時，任一台的佇列已滿就整個請求回 429（原子：另一台也不會被加入）。

#### POST /api/tasks/{task_id}/cancel

取消任務（排隊中或執行中皆可）。**需要 JWT（admin / operator）**，會寫入操作日誌。

- **排隊中的 Gateway**：立刻離開佇列、完全不執行（該台 `state=cancelled`），後面的任務遞補。
- **執行中的 Gateway**：處理完**目前這一筆**後停止（所有等待——限速間隔、批次暫停、429 退避——都可被打斷，
  不必等整段睡完）；**已成功的列仍會照常寫回狀態**（`done` / `skip`），尚未處理的筆數記在 `summary.cancelled_remaining`。
- 取消不會回復已經送到 Kepware 的變更。

```json
{ "success": true, "status": "running" }
```

| 狀況 | 回應 |
|------|------|
| 成功（含**重複取消**，冪等） | 200 `{"success": true, "status": ...}`；取消生效後用 `GET /api/tasks/{id}` 輪詢到 `done` |
| 找不到任務 | 404 |
| 任務已結束 | **409** `{"detail": "任務已結束，無法取消"}` |
| 任務沒有 Gateway 資訊（非本機制產生的舊式任務） | 400 |
| 非 admin / operator | 403 |

#### GET /api/kw/queue

目前各 Gateway 的佇列內容。**需要 JWT（任何已登入角色）**。

```json
[
  {
    "gateway_id": 1,
    "gateway_name": "K8 廠區 GW",
    "tasks": [
      { "task_id": "abc12345", "type": "kw_execute", "username": "admin", "position": 0, "total": 70 },
      { "task_id": "def67890", "type": "pg_execute_scale", "username": "tester", "position": 1, "total": 12 }
    ]
  }
]
```

`position` 0＝執行中，其後為排隊中（先進先出）；`total` 是該任務在這台 Gateway 要處理的列數。
手動憑證的佇列 `gateway_id` 為 `null`、`gateway_name` 為去除帳密後的網址。沒有任何作業時回 `[]`。

**Python 輪詢範例**（三個背景任務端點通用）。呼叫時傳入已確認的執行 body。建點、Scale 需帶原推導的 ids 及 preview_token。預覽失效時請回到推導步驟，勿自動重送。

```python
import time, requests

def run_and_wait(url, body, headers, poll_interval=1, timeout=600,
                 full_wait=30, max_full_retries=5):
    """送出背景任務請求並等待完成，回傳 summary（請務必檢查其中的 fail / errors / cancelled）。

    - 200 且 queued=True：該 Gateway 忙碌，任務已進入佇列。印出提示後照常輪詢即可，
      輪到時會自動開始，**不需要重送**（不會有 409）。
    - 429（佇列已滿）：等 full_wait 秒後重送，最多 max_full_retries 次，仍滿就拋 RuntimeError。
      ⚠️ 不要寫成無上限的重試迴圈：佇列若一直被卡住，程式會永遠等下去且毫無錯誤訊息。
    - 422（批次點數超過安全鎖上限）：不重試，直接拋 RuntimeError（請用 ids 縮小範圍）。
    - timeout 是「輪詢等待」的總秒數上限（排隊的時間也算在內，排隊多個任務時請調大）；超過拋 TimeoutError。
    """
    base = url.rsplit('/api/', 1)[0]

    def wait_task(task_id):
        """輪詢直到 done 並回傳 summary；逾時拋 TimeoutError。
        查無任務（404，例如伺服器重啟後記憶體中的任務已消失）回傳 None。"""
        waited = 0
        while waited < timeout:
            r = requests.get(f"{base}/api/tasks/{task_id}", headers=headers)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            st = r.json()
            if st["done"]:
                return st["summary"]
            time.sleep(poll_interval)
            waited += poll_interval
        raise TimeoutError(f"task {task_id} 超過 {timeout} 秒仍未完成")

    for attempt in range(max_full_retries + 1):
        r = requests.post(url, headers=headers, json=body)
        if r.status_code == 422:
            raise RuntimeError(f"批次超過安全鎖上限，請縮小範圍：{r.json()['detail']}")
        if r.status_code == 429:
            if attempt == max_full_retries:
                raise RuntimeError(f"Gateway 佇列持續已滿，重送 {max_full_retries} 次後仍無法排入：{r.json()['detail']}")
            time.sleep(full_wait)         # 佇列已滿：等前面的任務做完一些再重送
            continue

        r.raise_for_status()
        resp = r.json()
        if resp.get("queued"):
            print("已進入佇列：", resp["message"])
        if resp.get("blocked"):
            print(f"注意：有 {resp['blocked']} 筆無法判斷所屬 Gateway，未送出")
        task_id = resp["task_id"]
        summary = wait_task(task_id)
        if summary is None:
            raise RuntimeError(f"task {task_id} 已遺失（伺服器可能重啟），請至網頁「歷史」分頁確認結果")
        return summary
```

---

### 步驟 0：上傳 CSV

#### POST /api/csv/upload

上傳 CSV 檔案並解析，回傳 `upload_id` 供後續步驟使用。  
**Content-Type**: `multipart/form-data`

**Request Form Data**

| 欄位 | 型別 | 說明 |
|------|------|------|
| file | File | CSV 檔案（支援 UTF-8-BOM / UTF-8 / Big5 / GB2312） |

**上傳限制**（超過回 **HTTP 400**）：

| 限制 | 環境變數 | 預設值 |
|------|---------|--------|
| 單檔大小上限 | `CSV_UPLOAD_MAX_BYTES` | `10485760`（10MB）——超過回 `檔案大小超過上限（10MB），請分批上傳` |
| 資料筆數上限 | `CSV_UPLOAD_MAX_ROWS` | `50000`——超過回 `資料筆數超過上限（50000 筆），請分批上傳` |

**Response 200**

```json
{
  "upload_id": "a1b2c3d4",
  "headers": ["name", "site", "system_code", "tag_name", "device_profile", "scale_enabled", "raw_low", "raw_high", "scaled_low", "scaled_high"],
  "preview": [
    {
      "name": "K8CHS-CHS-2F-TAG001",
      "site": "K8",
      "system_code": "CHS",
      "tag_name": "K8_2F_CHS_TAG001",
      "device_profile": "K8CHS-CHS-2F-CHS",
      "scale_enabled": "true",
      "raw_low": "0",
      "raw_high": "4000",
      "scaled_low": "0",
      "scaled_high": "100"
    }
  ],
  "total_rows": 250,
  "filename": "kepware_tags.csv",
  "unique_types": ["K8CHS-CHS-2F-CHS", "K8CHS-CHS-3F-CHS"],
  "duplicate_names": []
}
```

| 欄位 | 說明 |
|------|------|
| upload_id | 8 字元 hex，用於後續步驟 |
| preview | 前 10 筆資料預覽 |
| unique_types | CSV 中不重複的 `type`（DeviceProfile 名稱）清單 |
| duplicate_names | CSV 內 `name` 欄位重複的項目清單 |

**curl 範例**

```bash
curl -X POST http://localhost:9000/api/csv/upload \
  -H "Authorization: Bearer $TOKEN" \
  -F "file=@kepware_tags.csv"
```

> ⚠️ 需要 JWT（admin / operator）。

---

### 步驟 1：匯入暫存表

#### POST /api/pg/staging/import

將已上傳的 CSV 資料匯入 PG `scada_tag_config` 暫存表，以 `tag_name` 的 UNIQUE 限制搭配
`INSERT ... ON CONFLICT (tag_name) DO NOTHING` 去重。  
**需要 JWT（admin / operator）**

**CSV 表頭比對不分大小寫**：欄位比對先 `strip()` 再轉小寫比對，因此 `I/O Address`、
`io address`、`I/O ADDRESS` 都會對到 `io_address`（表頭大小寫變體先前會被靜默當成空欄位，
是 2026-07 那次 address 空白事故的根因，已修正）。各欄位接受的別名（snake_case 或
Excel 風格，擇一符合即可，皆不分大小寫）：

| snake_case | Excel 風格別名 |
|-----------|----------------|
| `tag_name` | `Tag Name` |
| `site` | `Site` |
| `system_code` | `System` |
| `scada_node_name` | `SCADA Node Name` |
| `io_device` | `I/O DEVICE` |
| `io_address` | `I/O ADDRESS` |
| `scale_enabled` | `SCALE Enabled` |
| `raw_low` / `raw_high` | `Raw Low` / `Raw High` |
| `scaled_low` / `scaled_high` | `Scaled Low` / `Scaled High` |
| `description` | `Description` |
| `project_name` | `專案名稱` |
| `data_owner` | `DataOwner` |
| `device_profile` | （同名） |
| `scan_group` | `Scan Group` |
| `unit` | `Unit` / `單位` |

**Request Body**

```json
{ "upload_id": "a1b2c3d4" }
```

**Response 200（有跳過時）**

```json
{
  "inserted": 240,
  "skipped": 5,
  "errors": [],
  "total": 245,
  "message": "新增 240 筆；5 筆因 tag_name 已存在（或 tag_name 空白）而跳過——既有資料內容不會被更新，如需修正請先刪除該批暫存資料後重新匯入"
}
```

**Response 200（全數成功、無跳過時）**

```json
{
  "inserted": 245,
  "skipped": 0,
  "errors": [],
  "total": 245,
  "message": "新增 245 筆"
}
```

| 欄位 | 說明 |
|------|------|
| inserted | 成功新增筆數（`ON CONFLICT DO NOTHING` 實際新插入的列數） |
| skipped | 跳過筆數：`tag_name` 已存在於暫存表，**或** `tag_name` 為空白。**`ON CONFLICT DO NOTHING` 語意是永遠跳過、不會更新既有列**——重複匯入同一批 CSV（即使其他欄位內容已修正過）不會覆蓋原本已在庫裡的髒資料，必須先刪除該批暫存資料（`POST /api/pg/staging/delete` 或 `DELETE /api/pg/staging/clear`）再重新匯入 |
| errors | 資料預處理階段失敗的錯誤清單 `[{"tag_name": "...", "reason": "..."}]`（注意鍵名是 `tag_name`，不是 `tagname`）；若整批 INSERT 失敗（如欄位型態不合），會出現單一項 `{"tag_name": "BULK_INSERT", "reason": "..."}` |
| message | `skipped > 0` 時會明確警示既有資料不會被更新，需先刪除再重新匯入；`skipped == 0` 時只回報新增筆數。**前端 Step 1 會以警示底色顯示此訊息**，呼叫端也應該檢查此欄位，不要只看 `inserted`/`skipped` 數字 |

**curl 範例**

```bash
curl -X POST http://localhost:9000/api/pg/staging/import \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"upload_id":"a1b2c3d4"}'
```

---

#### POST /api/pg/staging/query

分頁查詢暫存表。**需要 JWT**（任何已登入角色）。

**Request Body**

```json
{
  "page": 0,
  "page_size": 50,
  "tb_status": "pending",
  "pg_status": null,
  "scale_status": null
}
```

| 欄位 | 型別 | 預設 | 說明 |
|------|------|------|------|
| page | int | 0 | 頁碼（0-based） |
| page_size | int | 50 | 每頁筆數 |
| tb_status | string? | null | 篩選：`pending` / `done` / `skip` |
| pg_status | string? | null | 篩選：`pending` / `done` / `skip` |
| scale_status | string? | null | 篩選：`pending` / `done` / `skip` |

**Response 200**

```json
{
  "data": [
    {
      "id": 1,
      "tag_name": "K8_2F_CHS_TAG001",
      "site": "K8",
      "system_code": "CHS",
      "device_profile": "K8CHS-CHS-2F-CHS",
      "scada_node_name": "K8CHS",
      "scale_enabled": true,
      "raw_low": 0.0,
      "raw_high": 4000.0,
      "scaled_low": 0.0,
      "scaled_high": 100.0,
      "tb_status": "pending",
      "pg_status": "pending",
      "formal_status": "pending",
      "collector_status": "pending",
      "scale_status": "pending",
      "created_at": "2026-05-02T10:30:00"
    }
  ],
  "total": 250,
  "page": 0,
  "page_size": 50
}
```

---

#### POST /api/pg/staging/status

批次更新暫存表狀態欄位。**需要 JWT（admin / operator）**

**Request Body**

```json
{
  "ids": [1, 2, 3],
  "field": "tb_status",
  "status": "skip"
}
```

| field 可選值 | 說明 |
|-------------|------|
| tb_status | Kepware 建點狀態 |
| pg_status | Step 4 整體狀態。手動修改不會同步寫入兩庫、重設 `formal_status` 或 `collector_status`，也不會清除 Reload 待辦 |
| scale_status | Scale 設定狀態 |

**status 可選值**: `pending` / `done` / `skip`

**Response 200**

```json
{ "success": true, "updated": 3 }
```

---

#### POST /api/pg/staging/delete

刪除指定暫存資料（**admin only**）。

**Request Body**

```json
{ "ids": [1, 2, 3] }
```

**Response 200**

```json
{ "success": true, "deleted": 3 }
```

---

#### DELETE /api/pg/staging/clear

清空整個暫存表（**admin only**）。

**Response 200**

```json
{ "success": true, "deleted": 250 }
```

---

### Step 3～5 執行前必須核對預覽

**不相容變更**　直接呼叫 KIS 的整合程式也要先推導。舊版傳空物件執行所有 pending 的方式已停用。JWT 仍須放在 Authorization 標頭。下列憑證僅核對本次作業內容，不能取代登入。

| 網頁步驟 | 先 POST 推導 | 確認後 POST 執行 |
|---|---|---|
| 3 建點 | `/api/kw/derive` | `/api/kw/execute` |
| 4 PG Import | `/api/pg/derive/pg` | `/api/pg/execute/pg` |
| 5 Scale | `/api/pg/derive/scale` | `/api/pg/execute/scale` |

1. 推導可用 `ids` 指定範圍。核對回傳的 `data` 後，執行時帶同一使用者取得的 `preview_token` 與完整的 `data[].id` 陣列。要縮小範圍，先用目標 ID 重新推導。空陣列不會執行任何點。
2. Step 3、5 前後須使用相同的 Gateway 選擇及 Scale 的 `enabled_only`。手動連線模式推導時帶 `kw_gw_url`、`kw_gw_username`，到執行才加上 `kw_gw_password`。預覽後新增的列不送出。伺服器比對已選列的推導內容、路由與目的地後才排隊。排隊後仍沿用送出時的快照。
3. Step 4 啟用 Collector 時，`preview_token` 與 `routes_token` 必須取自同一次 `POST /api/pg/derive/pg`。選擇該次預覽中的目的地時保留這兩個值。`/api/collector/routes` 的回傳值無法替代 Step 4 的憑證。執行前核對原始推導、完整候選清單、Job 版本與先前的路由。
4. 缺少憑證、異動或重啟使舊預覽失效時回 HTTP 409。停止送出並重新推導，請操作人員核對新內容。此回應與 Kepware 執行中發生的 Tag 衝突分開處理。批次大小 `batch_size` 必須是正整數，否則回 422。Step 6 結清待辦另用 `pending_version`。

### 步驟 2：推導 Kepware 建點欄位

#### POST /api/kw/derive

從暫存表推導 Kepware 建點所需欄位（channel/device/tag_groups/address，預覽、不寫入）。
OPC、OPC-UA、IGS 的感測器地址取 CSV 的 I/O ADDRESS，只補一次 `ns=2;s=` 前綴，空值維持空白。IFIX-OPC 暫沿用 IFIX 的原始 I/O 地址。Channel、Device、Groups 分欄指定建點位置。覆寫位置會改變 Job 讀取路徑與 Scale 目標，感測器地址維持原值。
會比對 Gateway 的結構快取（`kepware_structure`，需先呼叫
`POST /api/kw/gateways/{id}/sync` 同步過）並回傳每筆的 `validation` 狀態：**帶 `gateway_id`** → 每一筆都對該台驗證；
**沒帶（自動模式）** → 每一筆對「它自己 `route.gateway_id` 所屬那台」驗證，無法判斷所屬 Gateway 的列（`route.gateway_id` 為 `null`）**沒有** `validation` 欄位。  
**需要 JWT（admin / operator）**

**Request Body**

```json
{
  "ids": null,
  "tb_status": "pending",
  "gateway_id": 1
}
```

| 欄位 | 型別 | 預設 | 說明 |
|------|------|------|------|
| ids | list? | null | 指定暫存表 id 清單；null = 全部符合條件的資料 |
| tb_status | string? | "pending" | 篩選 Step 3 建點狀態（null 不篩選） |
| gateway_id | int? | null | 指定＝每筆都對這台的結構快取驗證；省略＝每筆對它路由到的那台驗證（每台 Gateway 的結構快取每個請求只讀一次） |

**Response 200**

```json
{
  "preview_token": "<本次推導憑證>",
  "data": [
    {
      "id": 1,
      "tag_name": "K8_2F_CHS_TAG001",
      "tb_type": "K8CHS-CHS-2F-CHS",
      "channel_name": "K8CHS",
      "device_name": "CHS",
      "tag_groups": "2F.CHS",
      "address": "ns=2;s=PLC.A",
      "description": "K8_2F_CHS TAG001",
      "driver_type": "OPC",
      "profile_exists": true,
      "data_type": 8,
      "overridden": false,
      "site": "K8",
      "zone": "A",
      "route": {
        "gateway_id": 1,
        "gateway_name": "K8 廠區 GW",
        "status": "ok",
        "reason": "結構快取與棟別/園區對應表一致"
      },
      "validation": {
        "channel_exists": true,
        "device_exists": true,
        "group_exists": false,
        "group_auto_create": true
      }
    }
  ],
  "total": 245
}
```

| 欄位 | 說明 |
|------|------|
| data_type | Kepware tag 資料型別 enum（整數）。暫存列有手動覆寫（`kw_data_type` 非 NULL）就用覆寫值，否則預設 **8（Float）**——與是否需要 Scale 無關，任何 tag 都需要正確型別。enum 對照表見下方「步驟 3（可選）：手動覆寫」章節 |
| site / zone | 該筆的棟別（暫存列 `site`，已 strip）與園區（以 `site` 比對 `location_config` 取得的 `zone`）；缺值為空字串。Gateway 自動路由的判斷依據 |
| route | **Gateway 自動路由結果**（預覽），**不論請求是否帶 `gateway_id` 都會回傳**：`{gateway_id, gateway_name, status, reason}`。`status` 各值含意見第 7 節「Gateway 自動路由」；`reason` 為可直接顯示的繁體中文說明（衝突時已把 Gateway id 換成名稱）。`route` 是系統依 channel 與對應表判定「這筆該送哪台」；`validation`（見下表）在自動模式就是對這台驗證，在帶 `gateway_id` 時則固定對請求指定的那台 |
| overridden | 是否曾手動覆寫過（供 UI 標示）。條件：`channel`/`device` 覆寫值存在且與推導值不同、或 `tag_groups` 覆寫值（可為空字串）與推導值不同、或 `data_type` 有覆寫（`kw_data_type` 非 NULL，即使覆寫值恰好等於預設 8 也算） |

| validation 欄位 | 說明 |
|-----------------|------|
| group_exists=false 且 group_auto_create=true | 對應網頁 UI 的 `+G` 標記，執行時會自動建立 |
| channel_exists=false 或 device_exists=false | 對應網頁 UI 的 `▲` 標記，**不會自動建立**，需先在 Kepware 手動建好 |

**curl 範例**

```bash
curl -X POST http://localhost:9000/api/kw/derive \
  -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"tb_status":"pending","gateway_id":1}'
```

---

### 步驟 3（可選）：手動覆寫 Kepware 建點欄位

#### POST /api/pg/staging/kw-override

儲存 Step 3 手動覆寫的 Channel / Device / Groups / Data Type 到暫存表
（`scada_tag_config` 的 `kw_channel` / `kw_device` / `kw_tag_groups` / `kw_data_type` 欄位），
下次 `/api/kw/derive`、`/api/pg/derive/scale` 會優先採用覆寫值而非推導值。
**部分更新**：只有請求中「有送」的欄位會被更新，**沒送的欄位維持資料庫原值不動**。
**需要 JWT（admin / operator）**

**Request Body**（只改 data_type 的例子；四個欄位都可省略，但至少要送一個）

```json
{ "id": 1, "data_type": 8 }
```

| 欄位 | 型別 | 必填 | 說明 |
|------|------|------|------|
| id | int | ✓ | 暫存表 `scada_tag_config.id` |
| channel | string | | 覆寫的 Channel 名稱 |
| device | string | | 覆寫的 Device 名稱 |
| tag_groups | string | | 覆寫的 Tag Groups 路徑 |
| data_type | int \| null | | Kepware data_type enum |

**各欄位「沒送」與「送了空值」的語意對照**

| 欄位 | 沒送 | 送空值 | 送有值 |
|------|------|--------|--------|
| channel | 不動 | `""` → 存 **NULL**（清除覆寫，回到推導值） | 存該值 |
| device | 不動 | `""` → 存 **NULL**（清除覆寫，回到推導值） | 存該值 |
| tag_groups | 不動 | `""` → 存**空字串**（**不是 NULL**），等於把該 tag 覆寫到 **device 根層級**（不在任何 group 之下），不是「不覆寫」 | 存該值 |
| data_type | 不動 | `null` 或 `""` → 存 **NULL**（清除覆寫，回到預設 Float=8） | 存整數 |

- `channel` / `device` / `tag_groups` 不接受 `null`（回 422）；`data_type` 傳非整數字串（如 `"abc"`）也回 422。
  因此本端點**無法**把 `tag_groups` 還原成「未覆寫」(NULL)——送 `""` 代表根層級覆寫。
- 網頁 UI（`saveAllKwOverrides`）每次送完整四欄，行為與改版前相同（四欄全送 = 整組寫入）。

**Response 200**

```json
{ "success": true }
```

| 狀況 | 回應 |
|------|------|
| 四個可更新欄位一個都沒送（例如只送 `{"id":5}`） | **400** `{"detail": "至少需提供一個要更新的欄位"}`（不查 DB、不改任何資料） |
| 有送欄位但找不到該筆暫存資料 | **404** `{"detail": "找不到暫存列 id=999"}` |
| 欄位型別不合（`channel: null`、`data_type: "abc"`） | **422** |

> 改版前這是「整筆覆寫」：只送 `{"id":5,"data_type":1}` 會把 channel/device 清空、tag_groups 洗成空字串
> （＝根層級）。現已修正，直接呼叫 API 可以只送想改的欄位，不必再先查目前值、四欄全帶。

**curl 範例**

```bash
# 只把 data_type 改成 1（Boolean），channel/device/tag_groups 維持原樣
curl -X POST http://localhost:9000/api/pg/staging/kw-override \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"id":5,"data_type":1}'

# 把 tag 覆寫到 device 根層級（tag_groups 送空字串；其他欄位不動）
curl -X POST http://localhost:9000/api/pg/staging/kw-override \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"id":5,"tag_groups":""}'

# 清除 data_type 覆寫（回到預設 Float=8）
curl -X POST http://localhost:9000/api/pg/staging/kw-override \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"id":5,"data_type":null}'
```

**Kepware data_type enum 對照表**（`static/js/app.js` `KW_DATA_TYPES`）：

| 值 | 型別 | 值 | 型別 | 值 | 型別 |
|----|------|----|------|----|------|
| 1 | Boolean | 6 | Long | 11 | BCD |
| 2 | Char | 7 | DWord | 12 | LBCD |
| 3 | Byte | 8 | **Float（預設）** | 13 | Date |
| 4 | Short | 9 | Double | 14 | LLong |
| 5 | Word | 10 | String | 15 | QWord |

實務上 9 成點位皆為 Float（8），因此後端 `KW_DATA_TYPE_DEFAULT = 8` 為未覆寫時的預設值。

> ⚠️ **覆寫只影響之後送出的任務。** 已經在排隊的 `POST /api/kw/execute` / `POST /api/pg/execute/scale`
> 任務使用的是**送出當下的推導快照**，輪到時不會重新推導；排隊期間修改覆寫請先
> `POST /api/tasks/{task_id}/cancel` 取消該任務，再重新送出。

---

### 步驟 3：執行 Kepware 建點（背景任務）

#### POST /api/kw/execute

推導欄位 → 依 channel 自動判斷各列該送哪台 Gateway → 呼叫 Kepware API Gateway 建立 tag group + tag，
成功的列更新 `tb_status = done`。
**回傳 `task_id`，請依上方「背景任務與輪詢」章節輪詢結果，不要只看 HTTP 200。**
**同一台 Gateway 忙碌時不再回 409，而是排隊（回應 `queued: true`），見上方「Gateway 判斷（三種模式）與排隊」。**  
**需要 JWT（admin / operator）**

**Request Body**

```json
{
  "gateway_id": null,
  "preview_token": "<本次推導憑證>",
  "ids": [1],
  "delay": 1.1,
  "batch_size": 50,
  "batch_pause": 5.0
}
```

| 欄位 | 型別 | 預設 | 說明 |
|------|------|------|------|
| gateway_id | int? | null | **省略＝自動**：每一列依 channel 判斷所屬 Gateway（可跨多台，仍是單一 `task_id`），無法判斷的列不送出。**指定＝只處理屬於這台的列**（其他台與無法判斷的列排除，數量回報在 `excluded`）。系統只有 1 台 Gateway 時兩者行為相同 |
| kw_gw_url / kw_gw_username / kw_gw_password | string? | null | 沒有 `gateway_id` 但提供 `kw_gw_url` ＝ 手動憑證（不會存進 DB）：**不路由**，整批送往該網址；仍會依正規化後的網址排隊 |
| ids | list | 必填 | 推導的全部列 ID，套用後檢查批次上限 |
| preview_token | string | 必填 | 原推導憑證 |
| delay | float | **1.1** | 每筆間隔秒數。Kepware API Gateway 限速為滑動視窗 60 次/分鐘（per 帳號+路徑），1.1 秒 ≈ 每分鐘 48 筆留有餘裕；若 Gateway 端調高限速可調低加速 |
| batch_size | int | 50 | 批次大小（達到後暫停 `batch_pause`） |
| batch_pause | float | 5.0 | 批次暫停秒數；收到 429 時優先讀取 Kepware 回應的 `Retry-After` 決定實際等待秒數，讀不到才用此值，最多重試 3 次 |

**Response 200（立即回傳，非最終結果）**：見上方「三個執行端點的共通回應」。

```json
{
  "task_id": "abc12345", "queued": false,
  "queue": [{ "gateway_id": 1, "gateway_name": "K8 廠區 GW", "ahead": 0 }],
  "blocked": 0, "message": "任務已開始執行（Gateway 「K8 廠區 GW」，共 245 筆）"
}
```

**錯誤回應**

| 狀況 | 回應 |
|------|------|
| 沒有待建點資料 | 400 `無待建點資料` |
| 自動模式：全部列都無法判斷所屬 Gateway | 400（說明筆數、各狀態筆數與前 3 筆原因，不建立任務） |
| 指定 `gateway_id`：沒有屬於這台的待處理列 | 400（附被排除的「其他台／無法判斷」筆數） |
| `gateway_id` 不存在 | 404 |
| Gateway 密碼無法解密（`KW_ENCRYPT_KEY` 變更） | 400（在任何排隊之前就拒絕，不會留下殘留的佇列項目） |
| 批次點數超過 `KIS_LIMIT_KW_EXECUTE` | 422 |
| 該 Gateway 佇列已滿（`KIS_LIMIT_QUEUE_PER_GATEWAY`） | 429 |

**執行行為（`_kw_execute_worker`，每台 Gateway 各跑一次）**

1. **輪到時重新檢查**：`tb_status` 已不是 `pending` 的列（被排在前面的任務處理過）直接略過、不呼叫 Kepware，計入 `skip`；全部略過的任務連登入都不做。
2. 登入失敗＝這台待處理的列**全數記為失敗**（`fail`），`errors` 帶登入失敗原因。
3. 相同 Channel、Device 與完整群組路徑只檢查一次。逐層讀取實際群組，僅建立缺少的層級，建立成功或遇群組衝突時都須回查確認。例如 `6F.HVAC` 已有 `6F` 時，僅建立 `parent_group=6F` 下的 `HVAC`。不自動建立 Channel 或 Device。
   - 群組無法確認時，該路徑各列計入 `fail`，`summary.errors` 記錄原因，不送出 Tag，保留 `tb_status=pending`。其餘路徑繼續。
   - 已確認的群組補入該台已同步的 Device 快取，保留上次完整同步時間。手動憑證模式不更新快取。
   - 逐筆建點沿用 429 退避重試。新增 Tag 收到直接 409、已知 Gateway 包裝的 409 或明確的 already_exists 時，該點計入失敗，該台在本次任務停止送點，其他台繼續。衝突點及後續未送出的點維持 pending，先前成功的點照常寫回 done。無逐筆 GET。群組衝突仍回查確認。
   - 此時該台狀態為 `conflict`。總摘要另含 `conflicts`，每筆有 `gateway`、`name`、`path`、`reason`、`kind: "tag_conflict"` 和 `remaining`（衝突之後未送出筆數，不含衝突點）。請工程師判斷後重新推導。
4. **取消**：每筆之間檢查取消要求，停下時已成功的列照常寫回 `tb_status = done`。
5. **`not_applied` 警告（只記錄）**：建 tag 成功（HTTP 200）但回應的 `data.not_applied` 非空時，該列**仍算成功**、`tb_status = done`，
   並在 `summary.details` 多一筆 `kind: "not_applied"`、`step: "create"` 的警告（欄位見上方「Step 3 / Step 5 的 `details`：未套用屬性警告」）。
   衝突點不計入未套用警告。

**輪詢 `GET /api/tasks/abc12345` 取得的 `summary`（`done:true` 之後）**

```json
{
  "total": 245, "success": 240, "fail": 5, "skip": 0,
  "errors": [
    { "name": "K8_2F_CHS_TAG099", "reason": "HTTP 500: ...", "gateway": "K8 廠區 GW" }
  ],
  "cancelled": false, "cancelled_remaining": 0, "blocked": 0,
  "gateways": [
    { "gateway_id": 1, "name": "K8 廠區 GW", "state": "done", "total": 245, "success": 240, "fail": 5, "skip": 0 }
  ],
  "details": [
    { "kind": "not_applied", "step": "create", "tag_name": "K8_2F_CHS_TAG001",
      "keys": ["servermain.TAG_DESCRIPTION"], "message": "Not all properties were applied. ...",
      "id": 12, "gateway": "K8 廠區 GW" }
  ]
}
```
（`details` 只是警告，上面的 240 筆成功已包含這一筆；沒有警告時為 `[]`。）

**curl 範例**

使用下方「完整流程 curl 腳本範例」定義的函式與登入設定。核對預覽後再送出，並輪詢至結束。

```bash
preview_and_execute kw/derive kw/execute '{}'
```

---

### 步驟 4：推導 PG 欄位

#### POST /api/pg/derive/pg

admin、operator 登入後可預覽。以下以同一筆 K61 點位說明兩份設定的關係。TagSystem 正式表保留 Profile 原文及感測器地址。PG Job、Oracle Job 共用 Collector DB 的 `tags`，每個 Tag 只會有一筆訂閱。KIS 不直接寫入 Oracle 或歷史採集表。

**Request Body**

```json
{"ids":[1],"pg_status":"pending"}
```

**Response 200**

```json
{
  "preview_token": "<本次推導憑證>",
  "routes_token": "<本次推導的目標表對應憑證>",
  "data": [{
    "id": 1,
    "tagname": "K61_3F_PMSH_NC1_HV_203_PM_KWH_LO",
    "description": "電錶流動度數",
    "node_name": "K61P1PMS",
    "driver_type": "OPC",
    "address": "K61_3F_CUB_PM.NC1_HV_203.KWH_LO",
    "tabname": "Zone6_K61_PMS",
    "zone": "Zone6",
    "bu": "BU",
    "site": "K61P1",
    "floor": "3F",
    "system": "PMS",
    "owner": "",
    "department": "",
    "data_type": "float",
    "scan_group": "high_freq",
    "unit": "KWH",
    "profile_name": "K61P1PMS-PMS-3F-PMS",
    "target_source": "mapping",
    "mapping_key": "table:zone6_k61_pms",
    "target_table": "FACTORY.ZONE6_K61_PMS",
    "previous_target": "",
    "formal_status": "pending",
    "collector_status": "pending",
    "tag_address": "ns=2;s=K61P1PMS.PMS.3F.PMS.K61_3F_PMSH_NC1_HV_203_PM_KWH_LO"
  }],
  "total": 1,
  "collector_enabled": true,
  "unmapped_count": 0,
  "mapping_groups": [{
    "key": "table:zone6_k61_pms",
    "tabname": "Zone6_K61_PMS",
    "count": 1,
    "profiles": ["K61P1PMS-PMS-3F-PMS"],
    "options": [{
      "target_table": "FACTORY.ZONE6_K61_PMS", "db_type": "oracle",
      "endpoint_id": "ora1", "job_id": 7, "job_name": "Oracle-1", "revision": 3
    }],
    "selected": "FACTORY.ZONE6_K61_PMS",
    "warning": ""
  }],
  "collector_routes": {
    "factory.zone6_k61_pms": {
      "target_table": "FACTORY.ZONE6_K61_PMS", "db_type": "oracle",
      "endpoint_id": "ora1", "job_id": 7, "job_name": "Oracle-1", "revision": 3, "warning": ""
    }
  },
  "previous_routes": {}
}
```

**核對順序**

1. `profile_name` 必須在 `tb_device_profile.name` 找到有效的 `description`。`tabname` 保留原文，寫入 TagSystem 的 `tags.tablename`。此規則也適用於只寫 TagSystem 的站台。缺對照時 `target_source=missing`，計入 `unmapped_count`。系統不再用 BU 或 Zone 補表名。`target_source=mapping` 只代表有對照值，仍要檢查每組的 `warning`。
2. 用 `data[].mapping_key` 連到 `mapping_groups[].key`。表名忽略大小寫分組，缺對照者按 Profile 分組。啟用 Collector 時，從外部唯讀 `table_endpoint_map` 找出同名候選。PG 使用裸名，大小寫沿用 Profile。Oracle 取自對照表的 `SCHEMA.TABLE` 完整原文。若 Profile 本身帶 Schema，只允許該完整名。
3. 檢查表名格式、Endpoint 及啟用中的 Primary Job。名稱含空白、同一完整表名對應多個 Endpoint、Job 類型不符、同批同一 Endpoint 混用兩種資料庫、無法讀取對照或任一候選無效時，整組有 `warning`，請先修正再推導。即使另有可用候選，也不會自動改投。
4. `options` 只有一項時預填 `selected` 及各列 `target_table`。多項有效時兩者留空，須從該組選一個完整值。同批同一基礎表名跨 Profile 或 Schema 組也只能選一個目的地。這個選擇只套用到本批點位，不會批次搬移既有整張表。`collector_routes` 以候選完整表名小寫為鍵。移轉既有訂閱時，另核對 `previous_target` 與 `previous_routes`，若無法解析需重載的原 Job 則停止。
5. `scan_group` 與 `unit` 依序取 CSV、既有訂閱。群組預設 `high_freq`，另可選 `low_freq`。單位再查 Tag Name 的底線分段對照，長關鍵字優先，空白不會清除既有單位。Job 讀取地址以 `ns=2;s=` 開頭，尾段為完整 Tag Name。正式表 `data_type` 固定為 `float`。

### 步驟 4（執行）：寫入 PG 正式表與 Collector

#### POST /api/pg/execute/pg

需要 admin 或 operator。同步回傳結果，無須輪詢任務。

**Request Body**

```json
{
  "ids": [1],
  "preview_token": "<本次推導憑證>",
  "routes_token": "<本次推導的目標表對應憑證>",
  "collector": {
    "1": {"scan_group": "high_freq", "unit": "KWH", "target_table": "FACTORY.ZONE6_K61_PMS"}
  }
}
```

- `ids` 必須涵蓋同次推導的全部暫存列。提供 `collector` 時，各鍵也必須是這批暫存列的完整 ID 集合。群組、單位（最多 100 字）、完整表名（最多 255 字）都要提供。表名須逐字使用該組 `options[].target_table` 的值。
- 啟用 Collector 時兩個憑證均必填。僅在各組都有唯一合法目的地且沿用預覽值時才可省略 `collector`。未設定 `COLLECTOR_DB_DATABASE` 時省略 `collector` 與 `routes_token`。
- 預覽內容、Job 版本或任一候選異動、憑證過期、同名點未完成下架等情況回 409。對照有誤、未選目的地、同表分流、地址或群組無效等回 422。這些檢查在本次寫入兩庫前完成。

**Response 200**

```json
{
  "inserted": 1, "skipped": 0, "errors": [], "total": 1,
  "new_tagnames": ["K61_3F_PMSH_NC1_HV_203_PM_KWH_LO"],
  "formal_reused": 0,
  "collector_inserted": 1,
  "collector_errors": [],
  "collector_targets": {"FACTORY.ZONE6_K61_PMS": 1},
  "message": "TagSystem 寫入 1 筆，沿用已完成 0 筆，Collector 寫入 1 筆"
}
```

| 欄位 | 說明 |
|------|------|
| `inserted` / `skipped` / `errors` | 本次 TagSystem 寫入（含更新）、略過與逐筆錯誤。錯誤物件含 `tagname`、`reason` |
| `new_tagnames` | 有執行正式表寫入時，列出本次新增的 Tag 名稱 |
| `formal_reused` | 前次已寫入且本次重新比對內容仍一致，直接沿用的筆數 |
| `collector_inserted` / `collector_errors` | 有送 Collector 時回傳成功寫入筆數與逐筆錯誤 |
| `collector_targets` | 依實際寫入的完整表名統計本次成功訂閱，移轉前的 Job 待辦請另查 Step 6 |

**部分失敗與續作**

- 跨 Job 轉出會在正式寫入前、Collector 交易內分別核對原 Endpoint 的其他訂閱。若將歸零回 422。第二次檢查時 TagSystem 可能已完成，需保留暫存列續作。原 Job 識別資料保存在 `collector_origins`，直到 Step 6 待辦登記完成。

- HTTP 200 仍須檢查兩個錯誤清單。TagSystem 失敗列標 `formal_status=failed`，本次不送 Collector。已完成正式表但 Collector 失敗者保留 `formal_status=done`、`collector_status=failed`。整體 `pg_status` 維持 `pending`。
- 兩個資料庫各自提交。TagSystem 整批交易失敗或 Collector 整批寫入未確認可回 500，已完成的正式列保留。查明原因後重新推導待處理列，使用新憑證。原正式列若消失或內容改變會重新寫入。若跨庫提交期間中斷，請核對兩庫及新舊 Job 待辦。
- 兩側完成才將 `pg_status` 設為 `done`。若未啟用 Collector，正式表成功即完成且 `collector_status=skip`。遷移前已完成的歷史列為 `formal_status=done`、`collector_status=unknown`，不補發待辦。`pg_status=done` 不表示已 Reload。

---

### 步驟 5：推導 Scale 設定

網頁作業區在預覽與執行均送出 `enabled_only: true`，只處理啟用 Scale 的列。NO 或空白的列不參與路由、未建點提示、上限計數及任務，也不寫回狀態。YES 缺少範圍值仍會提示錯誤。直接呼叫 API 時此參數預設為 false，保留以下既有行為。

#### POST /api/pg/derive/scale

推導 Kepware Scale 設定所需欄位（預覽，不寫入）。  
**需要 JWT（admin / operator）**

**Request Body**

```json
{
  "scale_status": "pending",
  "ids": null
}
```

**Response 200（正常有效點位）**

```json
{
  "preview_token": "<本次推導憑證>",
  "data": [
    {
      "id": 1,
      "tag_name": "K8_2F_CHS_TAG001",
      "tb_type": "K8CHS-CHS-2F-CHS",
      "full_tag_name": "2F.CHS.K8_2F_CHS_TAG001",
      "channel_name": "K8CHS",
      "device_name": "CHS",
      "scale_enabled": true,
      "data_type": 8,
      "scale_error": null,
      "site": "K8",
      "zone": "A",
      "route": {
        "gateway_id": 1,
        "gateway_name": "K8 廠區 GW",
        "status": "ok",
        "reason": "結構快取與棟別/園區對應表一致"
      },
      "scaling_type": 1,
      "scaling_raw_low": 0.0,
      "scaling_raw_high": 4000.0,
      "scaling_scaled_low": 0.0,
      "scaling_scaled_high": 100.0,
      "scaling_clamp_low": false,
      "scaling_clamp_high": false,
      "scaling_scaled_data_type": 8
    }
  ],
  "total": 200,
  "not_built_count": 3
}
```

**Response 200（`scale_enabled=true` 但缺範圍值——資料不全，僅預覽提示，仍會在清單中）**

```json
{
  "id": 2,
  "tag_name": "K8_2F_CHS_TAG050",
  "channel_name": "K8CHS",
  "device_name": "CHS",
  "full_tag_name": "2F.CHS.K8_2F_CHS_TAG050",
  "scale_enabled": true,
  "data_type": 8,
  "scaling_type": 0,
  "scale_error": "scale_enabled 為 true 但缺少 scaled_low"
}
```

| 欄位 | 說明 |
|------|------|
| tag_groups / channel_name / device_name / full_tag_name | 與 `/api/kw/derive` 一致：若該筆在 Step 3 有手動覆寫（`kw_channel`/`kw_device`/`kw_tag_groups`），這裡套用的是**覆寫後**的路徑，確保 Step 3 建點路徑與 Step 5 設 Scale 的路徑一致（不會出現「點建在 A 路徑、Scale 卻設到推導出的 B 路徑」） |
| data_type | Kepware tag 資料型別 enum（整數）。套用 Step 3 的覆寫值（`kw_data_type`），未覆寫則預設 8（Float），與 `/api/kw/derive` 的 `data_type` 邏輯一致 |
| site / zone / route | 與 `/api/kw/derive` 相同：棟別、園區，以及 **Gateway 自動路由結果**（`{gateway_id, gateway_name, status, reason}`，status 含意見第 7 節「Gateway 自動路由」）。路由用的 channel 是套用 Step 3 覆寫後的 `channel_name`，所以同一筆在 Step 3 與 Step 5 的 `route` 一定一致 |
| scaling_scaled_data_type | **固定回傳 8**，不受上面 `data_type` 覆寫影響——這是 Scale 換算後輸出值的型別，Kepware 固定用 Float 儲存縮放結果，與 tag 本身的原始型別是兩件事 |
| scale_error | `null` 或字串。`scale_enabled=true` 但 `raw_low`/`raw_high`/`scaled_low`/`scaled_high` 任一缺值時，不會再靜默降級為「不設 Scale」，而是回傳此欄位說明缺哪些欄位；此時 `scaling_type` 仍是 0，但**不代表可以安全跳過**——執行時會被判定失敗（見下方執行端點） |
| scale_enabled=false（falsy） | 這是既有正常設計，`scaling_type=0` 且 `scale_error=null`——執行時會被跳過（`skip`），不算錯誤 |
| not_built_count（頂層） | 本批（推導結果的 `data`）中 `tb_status != done` 的筆數。Scale 對 Kepware 而言是**更新**操作（PUT），若該 tag 尚未在 Kepware 建點，執行時必然失敗；此欄位僅供**提示**，不會阻擋推導或執行——合法情境包括「Kepware 上已手動建好點位，只想補 Scale 設定」 |

**Scale 路徑推導說明**

`tb_type` 如 `K8CHS-CHS-2F-CHS` 拆解為：
- channel = `K8CHS`（第 1 段）
- device = `CHS`（第 2 段）
- groups = `2F.CHS`（第 3、4 段，以 `.` 連接）
- full_tag_name = `{groups}.{tag_name}`（若 groups 為空，則 `full_tag_name = tag_name`）

---

### 步驟 5（執行）：設定 Kepware Scale（背景任務）

#### POST /api/pg/execute/scale

可選布林欄位 `enabled_only` 與預覽相同，設為 true 且無啟用中的待處理列時回 400。

推導欄位 → 依 channel 自動判斷各列該送哪台 Gateway → 呼叫 Kepware API Gateway 設定 Scale，
成功後更新 `scale_status = done`。
**回傳 `task_id`，請依上方「背景任務與輪詢」章節輪詢結果，不要只看 HTTP 200。**
**同一台 Gateway 忙碌時不再回 409，而是排隊（回應 `queued: true`），見上方「Gateway 判斷（三種模式）與排隊」。**
> 這是最容易踩坑的端點：舊版文件曾記載此端點直接同步回傳 `{success, failed, ...}`，
> 但實際上早已改為背景任務，只回傳 `task_id`。若您的程式檢查 `response["success"]`
> 一類的欄位，會因為該 key 不存在而誤判、或直接吞掉 `KeyError`，
> 造成「HTTP 200 但 Kepware 沒有實際套用變更」的假象。  
> **需要 JWT（admin / operator）**

**Request Body**

```json
{
  "gateway_id": null,
  "preview_token": "<本次推導憑證>",
  "ids": [1],
  "delay": 1.1,
  "batch_size": 50,
  "batch_pause": 5.0
}
```

| 欄位 | 型別 | 預設 | 說明 |
|------|------|------|------|
| gateway_id | int? | null | 同 `/api/kw/execute`：**省略＝自動**依 channel 分到各台 Gateway；**指定＝只處理屬於這台的列**。手動 `kw_gw_url` 填錯會打到錯誤的 Kepware 實例而完全看不出來，建議用自動或 `gateway_id` |
| kw_gw_url / kw_gw_username / kw_gw_password | string? | null | 沒有 `gateway_id` 但提供 `kw_gw_url` ＝ 手動憑證，不路由 |
| ids | list | 必填 | 推導的全部列 ID，套用後檢查批次上限 |
| preview_token | string | 必填 | 原推導憑證 |
| delay | float | **1.1** | 同 `/api/kw/execute`，理由同上（60 次/分鐘限速） |
| batch_size | int | 50 | 批次大小 |
| batch_pause | float | 5.0 | 批次暫停秒數；429 時優先讀取 `Retry-After` |

**Response 200（立即回傳，非最終結果——這裡不會有 success/failed！）**：欄位同「三個執行端點的共通回應」。

```json
{
  "task_id": "def67890", "queued": true,
  "queue": [{ "gateway_id": 1, "gateway_name": "K8 廠區 GW", "ahead": 1 }],
  "blocked": 0,
  "message": "Gateway「K8 廠區 GW」已有任務進行中，已進入佇列（前面 1 個）；輪到時會自動開始"
}
```

**錯誤回應**：同 `/api/kw/execute`，另外：沒有待設定 Scale 的資料 → 400 `無待設定 Scale 的資料`；
全部都沒有啟用 Scale → 400 `無啟用 Scale 的資料（...）`；批次超過 `KIS_LIMIT_SCALE` → 422。
> 注意：自動模式下，`scale_enabled=false` 的列也要路由才知道歸哪台；channel 無法判斷的列即使不需要 Scale 也會被當成 `blocked`。

**執行行為（`_scale_worker`，每台 Gateway 各跑一次，逐筆判斷，三種結果）**

0. **輪到時重新檢查**：`scale_status` 已不是 `pending`（被排在前面的任務處理過）的列直接略過，計入 `skip`。
1. **`scale_error` 非空**（`scale_enabled=true` 但缺範圍值）→ **直接記為失敗，完全不呼叫
   Kepware API**（不浪費限速額度打一個註定失敗的請求）；計入 `summary.errors`
   （`[{"tag_name","reason"}]`，`reason` 就是 `scale_error` 的內容）；該筆 `scale_status`
   **維持 `pending`**，修正暫存資料（補齊範圍值）後可直接重跑本端點。
2. **`scale_enabled=false`**（`scaling_type=0` 且 `scale_error=null`）→ 這是正常情境（該點本
   來就不需要 Scale），**同樣不呼叫 Kepware**，直接把該筆 `scale_status` 標記為 **`skip`**，
   計入 `summary.skip`。
3. 其餘（`scale_enabled=true` 且範圍值齊全）→ 才真正呼叫 Kepware `set_tag_scaling` API；
   成功則 `scale_status = done`、計入 `summary.success`；HTTP 失敗則計入 `summary.errors`、
   `scale_status` 維持 `pending`。
   - **`not_applied` 警告（只記錄）**：HTTP 200 但回應的 `data.not_applied` 非空（例如 `servermain.TAG_SCALING_RAW_HIGH`
     沒套用）時，該列**仍算成功**、`scale_status = done`，並在 `summary.details` 多一筆 `kind: "not_applied"`、`step: "scale"` 的警告
     （欄位見上方「Step 3 / Step 5 的 `details`：未套用屬性警告」）。第 1、2 種結果（資料不全、未啟用 Scale）沒有呼叫 Kepware，不會有警告。

登入失敗＝這台待處理的列全數記為失敗。**取消**時已處理完的列（`done` / `skip`）照常寫回狀態。

**輪詢 `GET /api/tasks/def67890` 取得的 `summary`（`done:true` 之後）**

```json
{
  "total": 200, "success": 178, "fail": 12, "skip": 10,
  "errors": [
    { "tag_name": "K8_2F_CHS_TAG050", "reason": "scale_enabled 為 true 但缺少 scaled_low", "gateway": "K8 廠區 GW" },
    { "tag_name": "K8_2F_CHS_TAG099", "reason": "Tag not found in Kepware", "gateway": "K8 廠區 GW" }
  ],
  "cancelled": false, "cancelled_remaining": 0, "blocked": 0,
  "gateways": [
    { "gateway_id": 1, "name": "K8 廠區 GW", "state": "done", "total": 200, "success": 178, "fail": 12, "skip": 10 }
  ]
}
```

| 欄位 | 說明 |
|------|------|
| success | 成功呼叫 Kepware 並設定 Scale 的筆數，`scale_status` 已更新為 `done` |
| skip | `scale_enabled=false` 而跳過（不需要 Scale）的筆數，`scale_status` 已更新為 `skip`；加上「輪到時發現已被先前任務處理」而略過的筆數 |
| fail | `scale_error`（資料不全）+ 實際呼叫 Kepware 失敗 + `blocked`，三者合計；這些筆 `scale_status` 皆維持 `pending` |
| errors | `[{"tag_name","reason","gateway"}]`，資料不全與 Kepware 呼叫失敗混在同一個陣列裡，可用 `reason` 文字（`scale_enabled 為 true 但缺少 ...` 開頭）分辨是否為資料不全；`blocked` 的列用 `name` 鍵且 `gateway` 為 `null` |
| details | `kind: "not_applied"` 的警告清單（Kepware 回 200 但 `data.not_applied` 非空；**仍計入 `success`**，僅供參考）；沒有時為 `[]`。欄位見「Step 3 / Step 5 的 `details`：未套用屬性警告」 |

**curl 範例**

使用下方「完整流程 curl 腳本範例」定義的函式與登入設定。核對預覽後再送出，並輪詢至結束。

```bash
preview_and_execute pg/derive/scale pg/execute/scale '{"enabled_only":true}'
```

---

### 步驟 6　Collector Job 管理與 Reload

由 admin 管理 Job。admin 與 operator 可查詢清單、解析路由及執行 Reload。

| 方法和路徑 | 功能 |
|---|---|
| `GET /api/collector/jobs` | 清單含 id 和 revision，排除明文和密文 Token |
| `POST /api/collector/jobs` | 新增，回傳 id 與 success |
| `PUT /api/collector/jobs/{id}` | 更新完整設定，同網址時 token 留空可保留舊值。換網址必須重填 |
| `DELETE /api/collector/jobs/{id}` | 只刪 WebUI 的設定 |
| `POST /api/collector/routes` | 送出 `{"targets":["Zone1_K3B_PMS","zone8_k88_pms"]}`，回傳 jobs、routes、legacy_available 與主庫 Reload 待辦，查全部待辦可送 `{"targets":[]}` |
| `POST /api/collector/reload` | 一次重載一支 Job。選填 `revision` 供版本檢查。`source` 為 `manual`（預設）或 `test`。結清待辦時帶 `pending_version` |

Job 設定範例

```json
{
  "job_name": "Job-179", "endpoint_id": "kep179", "db_type": "postgresql",
  "reload_url": "https://collector.example.org/reload", "token": "<由管理員填入>",
  "role": "primary", "enabled": true, "description": ""
}
```

Job 名稱和完整網址各自唯一。每個 Endpoint 僅可有一支啟用的 primary。standby 僅供登記。新增 Token 要先設定 `KW_ENCRYPT_KEY`。Endpoint ID 必須與 Job 環境設定完全相同，包含英文字母大小寫。

`db_type` 可設為 `postgresql`（裸名）、`oracle`（Schema 加表名）、`auto`（Step 4 依完整表名格式判定）。新增省略時預設 `auto`，既有 Job 遷移後也先使用 `auto`。更新未傳該欄位則保留原設定。此欄位供 KIS 核對，不會變更 Job 的連線。

**核對及結清重載待辦**

1. 呼叫 `POST /api/collector/routes`。`routes` 包含要求查詢的表及待辦涉及的表，以修剪前後空白的小寫完整表名為鍵。每筆含 `endpoint_id`、`job_id`、`job_name`、`warning`。外部對照的表名或 Endpoint 含前後空白、對照衝突或缺少啟用中的 Primary 時無法確認 Job。此端點的 `routes_token` 不能用於 Step 4。
2. `pending_targets` 依原完整表名累加可核對的異動筆數，可能含其他人或先前批次，並非目前訂閱總數。更換到不同 Job 時原 Job 與新 Job 都要 Reload。若表名已改指其他 Endpoint、Job 更換或停用，原待辦保留，列入 `pending_warnings`，不自動轉交。
3. 核對目標後，用 `jobs` 中該 Job 的 `id`、`revision` 及 `pending_versions` 中以該 ID 為鍵的值，逐支送出。例如 `pending_versions["7"]` 對應下面的 `pending_version`。

```json
{"job_id":7,"revision":3,"source":"manual","pending_version":"<本次清單中 Job 7 的待辦憑證>"}
```

4. 清單變更回 409，需刷新後重新核對。手動重載成功才結清該次核對的待辦，呼叫期間新增的批次仍保留。失敗、測試 Reload、同步下架的 Reload 或未傳 `pending_version` 都不結清 Step 6 待辦。重新整理頁面、清空暫存或刪除 Job 設定不會清除主庫待辦。

已有 Job 時，省略 body、設定版本過期、停用或備援皆回 409。只有在 Job 表空白時，無 body 的舊呼叫才會使用 `COLLECTOR_RELOAD_URL` 和 `COLLECTOR_RELOAD_TOKEN`。前端只手動選取此模式。

上游請求為 POST，僅帶 `X-Reload-Token` 作驗證，無 body，逾時 30 秒，不跟隨轉址。204、200 純文字 OK、200 JSON 有成功旗標或有效的 total_tags 視為成功，明確失敗優先。其他回應（含空白 200）與連線錯誤回 502，請先查看 Job 日誌再決定是否重試。回應欄位有 `success`、`message`、`connection`（本次選用 `DIRECT` 或 `PROXY`）、`http_status`（上游 HTTP 狀態，可為 null）、`content_type`、`elapsed_ms`、`total_tags`。不轉發原始回應或 Token。管理員可在操作日誌查詢 `collector_reload`。

- `source=test` 標示管理頁測試，與手動重載使用相同的 admin／operator 權限和啟用中 Primary 限制，確認後**實際重載**。介面傳送所選 Job 的版本。測試不會結清待辦，也不改寫匯入進度。
- `COLLECTOR_USE_PROXY` 未設或為 false 時直接連線。設為 true、1、yes 或 on 時由 Requests 根據環境 Proxy 和 `NO_PROXY` 決定路徑，仍可能顯示 DIRECT。與 Gateway、資料庫連線設定獨立。修改後重啟 WebUI。
- 操作日誌保留操作者、時間、來源、Job、Endpoint、連線方式、HTTP、格式、耗時、點數及判定訊息。同步下架另記 task ID。尚未收到 HTTP 回應時狀態為空。HTTP 403 只表示上游拒絕，請依連線方式核對代理和 Job 端日誌。

### 完整流程 curl 腳本範例

使用 Bash、curl、jq，先由登入 API 取得 TOKEN 並設定 BASE。範例只處理已匯入暫存表且經核准的 ID，請自行設定 IDS 為 JSON 整數陣列。此範例用於啟用 Collector 的站台，只接受每組唯一合法目的地。若有多個候選或對照警示，請回網頁核對。每一步都會顯示預覽並等候確認。第 6 步請另行核對並選取要 Reload 的 Job。

```bash
set -euo pipefail
: "${BASE:?請設定 KIS 根網址}" "${TOKEN:?請先登入}" "${IDS:?請指定暫存列 ID 陣列}"

kis_post() {
  curl -fsS "$BASE/api/$1" -H "Authorization: Bearer $TOKEN" \
    -H "Content-Type: application/json" --data-binary @-
}

wait_task() {
  local result
  while true; do
    result=$(curl -fsS "$BASE/api/tasks/$1" -H "Authorization: Bearer $TOKEN")
    if jq -e '.done' <<<"$result" >/dev/null; then
      jq '.summary' <<<"$result"
      jq -e '.summary | .fail == 0 and (.cancelled | not)' <<<"$result" >/dev/null
      return
    fi
    sleep 1
  done
}

preview_and_execute() {
  local preview result reply
  preview=$(jq -nc --argjson ids "$IDS" --argjson opts "$3" '$opts + {ids:$ids}' | kis_post "$1")
  jq '{data, mapping_groups, collector_routes, previous_routes}' <<<"$preview"
  if jq -e '.data | length == 0' <<<"$preview" >/dev/null; then
    echo "沒有待處理列，請核對狀態。"
    return 1
  fi
  if [[ "$2" == pg/execute/pg ]]; then
    jq -e '
      .collector_enabled == true
      and (.preview_token | length > 0) and (.routes_token | length > 0)
      and (.mapping_groups | length > 0)
      and all(.mapping_groups[];
          .warning == "" and (.options | length == 1)
          and (.selected | length > 0) and .selected == .options[0].target_table)
      and all(.previous_routes[]; .warning == "")
      and all(.data[]; (.target_table | length > 0) and (.tag_address | length > 0))
    ' <<<"$preview" >/dev/null || {
      echo "目的地未確認或無法唯一判斷，停止寫入。請回 Step 4 核對。"
      return 1
    }
  fi
  read -r -p "已核對點位與目的地？輸入 YES 送出 $2 " reply
  [[ "$reply" == YES ]] || return 1
  result=$(jq -c --argjson opts "$3" '
    $opts + {ids:[.data[].id], preview_token}
    + (if .collector_enabled then {routes_token} else {} end)
  ' <<<"$preview" | kis_post "$2")
  if [[ "$2" == pg/execute/pg ]]; then
    jq . <<<"$result"
    jq -e '(.errors | length) == 0 and (.collector_errors | length) == 0' <<<"$result" >/dev/null
  else
    wait_task "$(jq -er .task_id <<<"$result")"
  fi
}

preview_and_execute kw/derive kw/execute '{}'
preview_and_execute pg/derive/pg pg/execute/pg '{}'
preview_and_execute pg/derive/scale pg/execute/scale '{"enabled_only":true}'
```

---

## 3. 帳號管理（admin only）

### GET /api/admin/users

取得所有使用者清單。

**Response 200**

```json
[
  {
    "id": 1,
    "username": "admin",
    "display_name": "管理員",
    "role": "admin",
    "is_active": true,
    "created_at": "2026-01-01T00:00:00"
  }
]
```

---

### POST /api/admin/users

新增使用者。

**Request Body**

```json
{
  "username": "operator01",
  "password": "pass1234",
  "display_name": "操作員甲",
  "role": "operator"
}
```

| role 可選值 | 說明 |
|------------|------|
| admin | 完整功能（含設定） |
| operator | 全功能，不含設定頁面 |
| user | 僅 TB 直接建點，不能使用 Kepware 匯入或設定 |

**Response 200**

```json
{
  "id": 2,
  "username": "operator01",
  "display_name": "操作員甲",
  "role": "operator",
  "is_active": true
}
```

---

### PUT /api/admin/users/{user_id}

更新使用者資訊（只更新填寫的欄位）。

**Request Body**

```json
{
  "display_name": "操作員乙",
  "role": "user",
  "is_active": false
}
```

| 欄位 | 型別 | 必填 | 說明 |
|------|------|------|------|
| display_name | string? | 否 | 顯示名稱 |
| role | string? | 否 | 角色 |
| is_active | bool? | 否 | 帳號是否啟用 |

**Response 200**

```json
{ "success": true }
```

---

### POST /api/admin/users/{user_id}/reset-password

管理員重設指定使用者密碼。

**Request Body**

```json
{ "new_password": "newpass123" }
```

**Response 200**

```json
{ "success": true, "message": "密碼已重設" }
```

---

### DELETE /api/admin/users/{user_id}

刪除使用者（不能刪除自己）。

**Response 200**

```json
{ "success": true }
```

---

## 4. 操作日誌（admin only）

### POST /api/admin/logs/query

查詢操作日誌（分頁 + 條件篩選）。

**Request Body**

```json
{
  "page": 1,
  "page_size": 50,
  "username": null,
  "action": null,
  "keyword": "task=abc12345"
}
```

| 欄位 | 型別 | 說明 |
|------|------|------|
| page | int | 頁碼（1-based） |
| page_size | int | 每頁筆數，至少 1 筆 |
| keyword | string? | 詳情包含指定文字，最多 256 字，不分大小寫。底線與百分比依字面搜尋，可搭配使用者與操作類型。 |
| username | string? | 篩選特定使用者 |
| action | string? | 篩選特定操作（見下表） |

**常見 action 值**

| action | 說明 |
|--------|------|
| login | 使用者登入 |
| create_user | 新增帳號 |
| update_user | 更新帳號 |
| staging_import | 匯入暫存表 |
| execute_tb | 每台 Gateway 建點摘要，含任務 ID、成功、失敗、略過、未執行筆數及耗時 |
| kw_tags | 建點成功或已存在的 Tag，依路徑每 25 個合併一列 |
| kw_group | 本次新增且回查確認的群組 |
| gateway_error | 背景作業失敗，含部分路由未送出、群組層級及可辨識的 HTTP 狀態碼 |
| gateway_warning | 建點或 Scale 屬性未套用警告 |
| delete_result | 下架預演或正式下架的執行摘要 |
| datatype_result | 型態檢查或校正摘要 |
| collector_reload | Collector Reload 診斷 |
| execute_pg | PG 寫入 |
| execute_scale | Scale 設定 |
| cleanup_logs | 手動清理日誌 |

任務日誌沿用 `activity_log` 清理政策。每台實際開始執行的 Gateway 作業結束時批次寫入，耗時不含等候佇列。手動指定 Gateway 不保存網址。尚未受理的請求（例如整批無法路由而回 400）沒有任務 ID，請看當次 API 回應。日誌寫入失敗不重送作業。

**Response 200**

```json
{
  "rows": [
    {
      "id": 1001,
      "username": "admin",
      "action": "execute_tb",
      "detail": "task=abc12345 Gateway=GW-A (ID=1) 建點 共 245 筆，成功 240，失敗 5，略過 0，未執行 0，耗時=310000ms",
      "ip_addr": "192.168.1.100",
      "created_at": "2026-05-02T10:35:00"
    }
  ],
  "total": 1,
  "page": 1,
  "page_size": 50
}
```

---

### POST /api/admin/logs/cleanup

手動清理過期日誌（預設清除 7 天前的記錄；可由 `LOG_CLEANUP_DAYS` 環境變數調整）。

**Response 200**

```json
{ "success": true, "deleted": 1234 }
```

---

## 5. PG 參照表

參照表提供 Kepware 匯入推導用的對照資料。**GET 需要 JWT（任何已登入角色）；POST 需要 JWT（admin / operator）。**

### GET /api/pg/ref/locations

```json
[
  { "id": 1, "bu": "CIM", "site": "K8", "zone": "A" }
]
```

### POST /api/pg/ref/locations

**需要 JWT（admin / operator）**

```json
{ "bu": "CIM", "site": "K8", "zone": "A" }
```

---

### GET /api/pg/ref/ownerships

```json
[
  { "id": 1, "department": "Facilities", "data_owner": "FM Team" }
]
```

### POST /api/pg/ref/ownerships

**需要 JWT（admin / operator）**

```json
{ "department": "Facilities", "data_owner": "FM Team" }
```

---

### GET /api/pg/ref/devices

```json
[
  {
    "id": 1,
    "device_name": "CHS",
    "driver_type": "OPC",
    "site": "K8",
    "system_code": "CHS",
    "ip_address": "192.168.1.10",
    "description": "冷凍主機"
  }
]
```

### POST /api/pg/ref/devices

**需要 JWT（admin / operator）**

```json
{
  "device_name": "CHS",
  "driver_type": "OPC",
  "site": "K8",
  "system_code": "CHS",
  "ip_address": "192.168.1.10",
  "description": "冷凍主機"
}
```

---

### GET /api/pg/ref/systems

```json
[
  { "id": 1, "system_code": "CHS", "system_name": "Chiller", "description": "冷凍主機系統" }
]
```

### POST /api/pg/ref/systems

**需要 JWT（admin / operator）**

```json
{ "system_code": "CHS", "system_name": "Chiller", "description": "冷凍主機系統" }
```

---

### GET /api/pg/ref/tb-profiles

```json
[
  { "id": 1, "name": "K8CHS-CHS-2F-CHS", "description": "" }
]
```

### POST /api/pg/ref/tb-profiles

**需要 JWT（admin / operator）**

```json
{ "name": "K61P1PMS-PMS-3F-PMS", "description": "Zone6_K61_PMS" }
```

同名會更新。`description` 是 TagSystem 的 `tablename` 原文，也是 Step 4 查詢 Collector 完整表名的依據。更新後請重新推導。

### GET /api/pg/ref/units

登入後可讀取單位對照。回傳陣列，元素包含 `id`、`keyword`、`unit`，依關鍵字長度遞減及 id 遞增排序。

### POST /api/pg/ref/units

admin 或 operator 可送出 `{"keyword":"KWH","unit":"KWH"}`。關鍵字會轉大寫並去掉首尾底線，同名會更新。成功時回傳 `{"success":true,"id":1}`。

---

### POST /api/pg/ref/delete

刪除任一參照表的指定資料列。**需要 JWT（admin / operator）**

```json
{
  "table": "location_config",
  "id": 3
}
```

**table 可選值**: `location_config` / `ownership_config` / `device_config` / `system_config` / `tb_device_profile` / `collector_unit_map`

---

### GET /api/pg/test

測試 PostgreSQL 連線狀態。**需要 JWT**（任何已登入角色）。

**Response 200**

```json
{
  "success": true,
  "message": "PG 連線正常",
  "db_version": "PostgreSQL 14.5"
}
```

---

## 6. IO Mapping

### POST /api/io-mapping/execute

上傳 IO List（A 檔）與 iFIX 導出表（B 檔），執行 Tag Name join mapping。  
**Content-Type**: `multipart/form-data`  
**需要 JWT（admin / operator）**

**Request Form Data**

| 欄位 | 說明 |
|------|------|
| a_file | IO List CSV（含 `Tag Name` 欄位） |
| b_file | iFIX 導出表（含 `A_TAG` 欄位，支援 `!` 前綴格式） |

**Response 200**

```json
{
  "mapping_id": "ab12cd34",
  "total": 500,
  "matched": 450,
  "unmatched": 50,
  "columns": ["Site", "System", "SCADA Node Name", "Tag Name", "I/O DEVICE", "I/O ADDRESS", "SCALE Enabled", "Raw Low", "Raw High", "Scaled Low", "Scaled High", "Description", "Scan Group", "Unit"],
  "data": [
    {
      "Site": "K8",
      "System": "CHS",
      "SCADA Node Name": "K8CHS",
      "Tag Name": "K8_2F_CHS_TAG001",
      "I/O DEVICE": "OPCDA.1",
      "I/O ADDRESS": "Server.Channel.Device.TAG001",
      "SCALE Enabled": "True",
      "Raw Low": "0",
      "Raw High": "4000",
      "Scaled Low": "0",
      "Scaled High": "100",
      "Description": "冷凍主機 TAG001",
      "_matched": true
    }
  ]
}
```

**curl 範例**

```bash
curl -X POST http://localhost:9000/api/io-mapping/execute \
  -H "Authorization: Bearer $TOKEN" \
  -F "a_file=@io_list.csv" \
  -F "b_file=@ifix_export.csv"
```

---

### GET /api/io-mapping/download/{mapping_id}

下載 mapping 結果 CSV（UTF-8 BOM，Excel 相容）。**需要 JWT**（任何已登入角色）。

```bash
curl http://localhost:9000/api/io-mapping/download/ab12cd34 \
  -H "Authorization: Bearer $TOKEN" \
  -o IO_Mapping_Result.csv
```

---

## 7. Kepware Gateway 管理 + 批次刪除

> Gateway 是 DB 管理的（`kepware_gateway` 表，密碼 Fernet 加密，見 `KW_ENCRYPT_KEY`），
> 可以自由命名、指定多組、其中一組設為 `is_default`。**這裡才是取得 `gateway_id` 的地方**
> ——第 2 節所有 execute 端點的 `gateway_id` 參數，都是指這裡的 id。

### GET /api/kw/gateways

列出所有 Gateway（**密碼不會回傳**）。**需要 JWT**（任何已登入角色）。

**Response 200**

```json
[
  { "id": 1, "name": "K8 廠區 GW", "url": "https://10.11.64.70:57412",
    "username": "admin", "zone": "A", "verify_ssl": true, "is_default": true }
]
```

---

### POST /api/kw/gateways

新增 Gateway。**admin only**

```json
{
  "name": "K8 廠區 GW",
  "url": "https://10.11.64.70:57412",
  "username": "admin",
  "password": "password",
  "verify_ssl": true,
  "zone": "A",
  "is_default": false
}
```

---

### PUT /api/kw/gateways/{gw_id} / DELETE /api/kw/gateways/{gw_id}

更新／刪除 Gateway。**admin only**（`PUT` 的 `password` 欄位留空代表不更新密碼）

---

### POST /api/kw/gateways/{gw_id}/test

測試 Gateway 連線（實際呼叫該 Gateway 的登入 API）。**需要 JWT**（任何已登入角色）。

**Response 200**

```json
{ "success": true, "message": "連線成功" }
```

---

### POST /api/kw/gateways/{gw_id}/sync

同步該 Gateway 的 channel/device/tag_group 結構到 `kepware_structure` 快取表，
供建點、Scale 和下架判斷歸屬。從 Gateway 回應的 `data` 讀取 `common.ALLTYPES_NAME`，用 `parent_group` 逐層取得子群組。獨立的 `tag_group` 和 `parent_group` 在送出 Gateway 時使用斜線，例如 `B1F/WWWT`。CSV、快取與 Collector 地址仍使用句點。空的 Device、Group 清單有效，整台 0 個 Channel、清單查詢失敗、格式錯誤或群組超過 16 層會回 502 並保留前次快取。**需要 JWT（admin / operator）**

**Response 200**

```json
{ "success": true, "channels": 2, "devices": 2, "groups": 4, "channel_names": ["K61P1PMS", "K61P1WWWT"] }
```

---

### Gateway 自動路由（棟別/園區 → Gateway 對應表）

由同一套 KIS 管理多台 Gateway 時，每筆點位該送哪一台由系統自動判斷（CSV 不需多一欄）。
判斷依據有二，**兩者交叉檢查、不一致就擋下，絕不退回預設 Gateway**（那會靜默建錯地方）：

1. **channel 名稱**：各 Gateway 的結構快取（`kepware_structure`，需先 `POST /api/kw/gateways/{id}/sync`）
   知道某 channel 在哪台。
2. **棟別/園區對應表**（`gateway_route_map`，由下方 `/api/kw/routes` 管理）：先查棟別（`site`），
   查不到才查園區（`zone`）——site 比 zone 具體，優先。

`POST /api/kw/derive` 與 `POST /api/pg/derive/scale` 的每筆結果都附帶 `route`
（`{gateway_id, gateway_name, status, reason}`），`status` 如下：

| status | 意義 | 可放行 | gateway_id |
|--------|------|:------:|------------|
| `single` | 系統**只有 1 台** Gateway，直接使用（不要求同步結構、不要求對應表，行為與多 Gateway 改版前一致） | ✓ | 該台 |
| `ok` | channel（結構快取）與對應表指向**同一台** | ✓ | 該台 |
| `channel_only` | 只有 channel 能判斷：棟別/園區未設定對應，未做交叉檢查 | ✓ | 結構快取那台 |
| `map_only` | 只有對應表能判斷：channel 不在任何 Gateway 的結構快取（尚未同步，或 Kepware 上尚未建立該 channel） | ✓ | 對應表那台 |
| `conflict` | channel 與對應表指向**不同台**（`reason` 寫明兩邊各是哪台） | ✗ | `null` |
| `conflict_channel` | 同一 channel 同時存在於多台 Gateway 且沒有可用的棟別或園區對應 | ✗ | `null` |
| `unrouted` | channel 與對應表都查不到 | ✗ | `null` |

單台直接使用。多台同名時，先查 site，查無才查 zone。對應到候選台為 `ok`，指向其他台為 `conflict`，沒有對應則為 `conflict_channel`。只有一台有此 channel 時也要核對既有對應。比對皆為精確字串比對（先去除前後空白；空值視為「沒有」）。

> **執行端點已依 `route` 分流**：`/api/kw/execute`、`/api/pg/execute/scale`、`/api/kw/delete-batch`
> 省略 `gateway_id` 時逐列路由並依 Gateway 分組（可放行的 status 才會送出，`conflict` / `conflict_channel` /
> `unrouted` 的列**不送出**、維持原狀態並以 `blocked` 回報）；指定 `gateway_id` 時只處理路由到該台的列。
> 詳見第 2 節「Gateway 判斷（三種模式）與排隊」。刪除以 `type` 的 Channel 及 WebUI 主庫同名 `tags` 正式列的 site、zone 判斷。沒有正式列時只依 Channel。

---

### GET /api/kw/routes

列出對應表，並列出 `location_config` 中尚未被涵蓋的棟別/園區。**需要 JWT**（任何已登入角色）。

**Response 200**

```json
{
  "routes": [
    { "id": 1, "match_type": "site", "match_value": "K18",
      "gateway_id": 2, "gateway_name": "K18 廠區 GW" },
    { "id": 2, "match_type": "zone", "match_value": "A",
      "gateway_id": 1, "gateway_name": "K8 廠區 GW" }
  ],
  "unmapped_sites": ["K20"],
  "unmapped_zones": ["B"]
}
```

| 欄位 | 說明 |
|------|------|
| routes | 依 `match_type`、`match_value` 排序；`match_type` 為 `site`（棟別）或 `zone`（園區） |
| unmapped_sites | `location_config` 出現的棟別中，**自己沒有 site 對應、其 zone 也沒有 zone 對應**者（與實際路由一致；同一 site 有多列時採最前面那列的 zone，同推導邏輯） |
| unmapped_zones | `location_config` 出現的園區中，**完全沒有 zone 對應**者（即使其下棟別已各自有 site 對應也會列出） |

---

### POST /api/kw/routes

新增或更新一筆對應（upsert）：同 `match_type` + `match_value` 已存在則改指向新的 Gateway。**admin only**

```json
{ "match_type": "site", "match_value": "K18", "gateway_id": 2 }
```

| 欄位 | 型別 | 必填 | 說明 |
|------|------|------|------|
| match_type | string | ✓ | `site` 或 `zone` |
| match_value | string | ✓ | 棟別或園區名稱（前後空白會去除；精確比對，區分大小寫） |
| gateway_id | int | ✓ | 目標 Gateway（見 `GET /api/kw/gateways`） |

**Response 200**：該筆對應（同 `routes[]` 的格式）

```json
{ "id": 1, "match_type": "site", "match_value": "K18", "gateway_id": 2, "gateway_name": "K18 廠區 GW" }
```

| 狀況 | 回應 |
|------|------|
| `match_type` 不是 `site`/`zone`、`match_value` 空白 | 400 |
| `gateway_id` 不存在 | 404 `{"detail": "Gateway 不存在"}` |
| 缺必填欄位 | 422 |
| 非 admin | 403 |

---

### DELETE /api/kw/routes/{route_id}

刪除一筆對應。**admin only**。成功回 `{"success": true}`；不存在回 404。
（刪除 Gateway 時，指向它的對應會連帶刪除。）

---

### POST /api/kw/delete-batch （背景任務）

`admin`、`operator` 使用。先從 `GET /api/templates/delete` 下載範例，再用 `POST /api/csv/upload` 取得 `upload_id`。每次預演和執行均回傳 `task_id`，請輪詢 `GET /api/tasks/{task_id}` 至 `done=true`，以 `summary` 判斷結果。

```csv
name,type
K66_B1F_WWWT_COD_TK302,K66P1WWWT.WWWT.B1F.WWWT
```

- 名稱欄可用 `name`、`TAGNAME`、`Tag Name`、`tag_name`，路徑欄可用 `type`、`DEVICE PROFILE`、`device_profile`、`DeviceProfile`。忽略表頭大小寫，每種用途只能有一欄。
- 上例的 `type` 也接受 `K66P1WWWT-WWWT-B1F-WWWT` 或 `K66P1WWWT-WWWT-B1F.WWWT`。前兩段是 Channel 和 Device，其餘是群組，可省略群組。請勿附加 Tag 名稱、`ns=2;s=` 或感測器地址。
- 若資料列缺值、Tag 重複、分隔不明、路徑與 Collector 不符、只有正式列卻缺少訂閱及續作資料，或找不到唯一的 Primary Job，整批停止並回報原因。

**網頁預演請求**

```json
{
  "upload_id": "a1b2c3d4",
  "gateway_id": null,
  "sync_only": true,
  "dry_run": true,
  "delay": 1.1,
  "batch_size": 50,
  "batch_pause": 5.0
}
```

**最後一筆訂閱保護**　若要解除 Collector 訂閱，預演與正式執行都會檢查每個受影響的 Endpoint。排除本批待移除點後，須至少剩下一筆啟用中的訂閱，否則整批停止。這可以避免空清單 Reload 後保留舊 Session。請由管理員先確認 Job 停用及解除訂閱方式。僅剩 Reload 或其後步驟的續作不會重刪訂閱。

1. 預演讀取兩庫，不登入 Kepware、不發 Reload、不排隊、不受批次上限限制。省略 `gateway_id` 依 Channel 路由，指定時只處理屬於該台的列。同步下架只接受已登錄的 Gateway。
2. 檢視 `summary.details` 中的 `gateway`、`tag_name`、`channel_name`、`device_name`、`tag_groups`、`target_table`、`job_name` 和各階段狀態。預演無失敗、未取消且有可執行資料時，經人員確認後將 `dry_run` 改為 `false`，並帶入 `preview_task_id`（該次預演的任務 ID）。請使用相同帳號、檔案、篩選及模式。預演只能使用一次，重啟後或資料變更時需重做。
3. `sync_only=true` 時兩庫皆無資料且沒有續作紀錄的列會略過。舊 API 預設 `false`，只有整批所選點位都未寫入兩庫，且使用舊版 `name,type` 連字號格式，才能省略預演直接刪除 Kepware。混合批次仍略過兩庫都查無的列。
4. 所有相關 Gateway 輪到後，先逐筆 GET 核對路徑與 Tag 名稱，再核對路由及資料版本。任一台核對失敗，整批停止，不解除任何新訂閱。預演、略過及只剩正式表清除的列不會呼叫 Kepware。依序刪除 Collector DB 訂閱、每個 Job 呼叫一次 Reload、刪除 Kepware Tag、刪除主庫正式列。新下架若讀不到 Tag 會停止。僅在 DELETE 當下或已到 `kepware` 階段的續作，收到 404 或 500 且 detail 明確指明同名 Tag 不存在，才視為已不存在。一般 404 或 500 保留錯誤。保留歷史採集值及暫存列。
5. `summary.details[]` 的 `collector`、`reload`、`kepware`、`formal` 顯示各步進度，`error` 列出原因，`resume` 表示續作。跨系統無單一交易，已提交的刪除不會自動復原。若失敗或取消，請用原檔重新預演，按 `tag_delete_pending` 進度續作。Reload 失敗會保留該 Job 的 Kepware 和正式列，其他成功的 Job 可繼續。

**錯誤回應**

| HTTP | 原因 |
|---|---|
| 400 | CSV、路徑、資料庫比對或路由無法確認 |
| 404 | 找不到上傳檔案或指定的 Gateway |
| 409 | 缺少有效預演、路由有阻擋或資料已變更 |
| 422 | 參數錯誤或超過 `KIS_LIMIT_DELETE`（預設 2000） |
| 429 | Gateway 佇列已滿 |
| 503 | 無法連線或核對兩庫 |

---

### POST /api/kw/datatype-check （背景任務：data_type 檢查／校正）

**背景**：7 月前的舊版程式把點位建成 `data_type = 0`（未指定）；之後改為預設 `8`（Float），並可逐筆覆寫（`kw_data_type`）。
本端點讀取 Kepware 上**已建點**的 Tag，與系統推導的預期資料型態比對，不一致的才讓使用者勾選校正。
**回傳 `task_id`，比照第 2 節「背景任務與輪詢」——不要只看 HTTP 200。**  
**需要 JWT（admin / operator）**，每次被接受的請求寫一筆操作日誌（`datatype_check` / `datatype_fix`）。

> ⚠️ **這會寫入正式環境，請務必注意：**
> 1. **`PUT /api/config/tags` 只送 `data_type` 已用真實 Gateway 確認為「部分更新」**（2026-11-22 使用者實測：測試點 PUT 前後
>    只有 `servermain.TAG_DATA_TYPE` 10→8 與 `PROJECT_ID` 變動，描述、掃描週期、位址、讀寫權限、Scale 全部不變；
>    已設定 Scale 的正式點也確認 Scale 不受影響）。本功能只送 `channel_name` / `device_name` / `tag_name` / `data_type`
>    （有群組才加 `tag_group`）。仍保留下面的**電路斷路器**作為保險（Gateway 行為日後改變時能立刻停下）。
>    **`PROJECT_ID` 是專案層欄位**（每次修改專案都會換一個值），比對時一律忽略，不算「其他欄位被動到」。
> 2. **「讀取單一 Tag」的回應格式已用真實回應確認**（2026-11）：外層為 `{"success", "message", "data"}` 外殼，Tag 內容在
>    `data`，資料型態是 `data["servermain.TAG_DATA_TYPE"]`（數字）；另有 `servermain.TAG_SCALING_SCALED_DATA_TYPE`
>    （縮放輸出型態）是不同的欄位，解析時不會混用。**判讀不出來的點仍一律失敗、絕不寫入**。
>    另外 PUT 的回應同樣有 `success` 外殼：HTTP 200 但 `success:false` 會被當成寫入失敗。
>    **Kepware 是逐屬性套用**：PUT 即使回 `success:true`，`data.not_applied` 仍可能列出沒被套用的屬性
>    （原因可能是有用戶端正在使用該點位、或屬性唯讀／被停用）。校正只送 `data_type`，所以 `not_applied` 非空
>    就代表型態沒改成，該筆記為失敗並在原因中列出未套用的屬性與 Kepware 的說明。
>
> **建議第一次只對 1 筆校正**（`apply=true` 且 `ids` 只放一筆），到 Kepware 確認該點只有 `data_type` 變了、其他欄位都還在，再擴大範圍。

**Request Body**

```json
{
  "gateway_id": null,
  "ids": [101, 102],
  "apply": false,
  "delay": 1.1,
  "batch_size": 50,
  "batch_pause": 5.0
}
```

| 欄位 | 型別 | 預設 | 說明 |
|------|------|------|------|
| gateway_id | int? | null | 同 Step 3：**省略＝自動依 channel 路由**；指定＝只處理屬於這台的列（其餘回報在 `excluded`）；有 `kw_gw_url` 無 `gateway_id`＝手動憑證，不路由 |
| kw_gw_url / kw_gw_username / kw_gw_password | string? | null | 手動憑證（舊相容），同 Step 3 |
| ids | int[]? | null | 暫存列 id。有給就把對象縮小到這些列；**必須是整數陣列**（含非整數 → 422）。`apply=true` 時**必填且不可為空** |
| apply | bool | false | `false`＝**檢查**（唯讀，只發 GET）；`true`＝**校正**（會 PUT 寫入 Kepware） |
| delay / batch_size / batch_pause | | 1.1 / 50 / 5.0 | 同 Step 3。共用 Kepware 限速額度，所以也走該台的佇列（不是 dry-run 專屬 key） |

**對象列與預期值**：暫存表 `tb_status = 'done'`（已建點）的列；`ids` 有給再縮小到這些列（指到 pending / skip / 不存在的 id 會被排除，
並在任務 log 留一行警告）。預期的 `data_type`、`channel` / `device` / `tag_groups` 都取 Step 3 的推導結果（**含逐筆覆寫**
`kw_data_type` / `kw_channel` / `kw_device` / `kw_tag_groups`）。與其他背景任務一樣，**排隊中的任務使用送出當下的推導快照**。

**兩種模式**

| | 檢查（`apply=false`，預設） | 校正（`apply=true`） |
|---|---|---|
| 對 Kepware 的呼叫 | 只有 `GET`（讀取單一 Tag） | `GET` 之後，**只對 actual≠expected 的點** `PUT`（`data_type` 一個欄位） |
| `ids` | 選填 | **必填、非空**（缺、`null`、`[]` 一律 400） |
| 任務 `type` / 歷史 `csv_filename` | `kw_datatype_check` / `(Kepware 資料型態檢查)` | `kw_datatype_fix` / `(Kepware 資料型態校正)` |
| 結果 | 不一致的點列在 `summary.details` | `summary.details` 為 `[]`；寫入結果看 `success` / `fail` / `skip` / `errors` |
| 暫存表狀態欄位（`tb_status` 等） | 不改 | **不改** |

> **為什麼校正一定要給 `ids`？** 這是刻意的設計：不允許「一鍵全部校正」。流程必須是「先檢查 → 使用者看過 `details`、勾選 →
> 把勾選的 `id` 送回來校正」，讓每一次寫入都對應一個人明確選定的點位範圍。校正模式輪到時還會**重新確認**每列的 `tb_status`
> 仍是 `done`（排隊期間被改回 pending 或被刪除的列略過，計入 `skip`）。

**Response 200（立即回傳，非最終結果）**：欄位同第 2 節「三個執行端點的共通回應」（`task_id` / `queued` / `queue` / `blocked` / `excluded` / `message`）。

**錯誤回應**

| 狀況 | 回應 |
|------|------|
| `apply=true` 但 `ids` 缺、為 `null` 或空 | **400** `校正必須明確指定要校正的點位（ids）` |
| 沒有符合條件的列（沒有 `tb_status=done` 的列，或 `ids` 全部不符） | **400** `沒有已建點的資料可檢查` |
| 全部列都無法判斷所屬 Gateway／指定的 Gateway 沒有屬於它的列／Gateway 密碼無法解密／沒有設定任何 Gateway | 400（同 Step 3） |
| `gateway_id` 不存在 | 404 |
| 批次點數 N（套用 `ids` 篩選後的列數）超過 `KIS_LIMIT_KW_EXECUTE`（兩種模式都受限；等於上限允許） | **422**；`ids` 不是整數陣列也是 422 |
| 該台 Gateway 佇列已滿 | **429** |
| 非 admin / operator | 403 |

**逐筆處理規則（`_datatype_worker`，每台 Gateway 一個）**

先 `GET /api/config/channels/{channel}/devices/{device}/tags/{tag}?tag_group=…` 讀取，取出目前的 `actual`，與預期的 `expected` 比對：

| 情況 | 檢查模式 | 校正模式 |
|------|---------|---------|
| 預期值不是 1–15 的整數（例如覆寫成 0 或亂填） | 該筆 `fail`（原因指向 Step 3 的覆寫），**不呼叫 Kepware** | 同左，絕不寫入 |
| `GET` 回 404 | 該筆 `fail`：`Kepware 上找不到此 Tag（channel/device/群組 是否與建點時一致？）` | 同左 |
| `GET` 其他 HTTP 錯誤／連線錯誤 | 該筆 `fail`（帶 HTTP 狀態；429 先依 `Retry-After` 退避重試最多 3 次） | 同左 |
| 回應判讀不出資料型態（找不到欄位、值怪異、候選欄位互相矛盾） | 該筆 `fail`：`無法判讀資料型態（回應欄位：…）` | 同左，**絕不猜測、絕不寫入** |
| `actual == expected` | 計入 `success`，**不**列入 `details` | 計入 `skip`（`已是預期型態，不需校正`），**不發 PUT** |
| `actual != expected` | 計入 `success`，並加入 `details` | `PUT` 寫入；成功計入 `success`（前 3 筆要讀回驗證，見下） |

**電路斷路器（校正模式）**：前 `3`（`_DATATYPE_VERIFY_FIRST`）筆**成功的 PUT** 會立刻再 `GET` 讀回驗證：讀回的資料型態必須等於 `expected`，
且與寫入前的回應相比**除資料型態欄位外沒有任何欄位變動**。任何一項不符——或讀回本身失敗，無法確認——該筆記為 `fail`
（原因含 `寫入後讀回不符` 或 `PUT 影響了其他欄位：<鍵路徑…>`，最多列 10 個），並**立即中止這一台 Gateway 其餘的筆數**
（`cancelled_remaining` ＝未處理筆數，任務 log 記一行 error）；其他台 Gateway 不受影響。
通過驗證的前 3 筆之後**不再逐筆讀回**（避免呼叫量變 3 倍）。
中止時 `summary.cancelled` 仍是 `false`（沒有人取消），前端請以「`cancelled_remaining > 0` 且 `cancelled == false`」辨識斷路器中止，
並顯示該筆 `errors` 的原因。

**輪詢 `GET /api/tasks/{task_id}` 取得的 `summary`（檢查模式）**

```json
{
  "total": 3, "success": 3, "fail": 0, "skip": 0,
  "errors": [],
  "cancelled": false, "cancelled_remaining": 0, "blocked": 0,
  "gateways": [
    { "gateway_id": 1, "name": "K8 廠區 GW", "state": "done", "total": 3, "success": 3, "fail": 0, "skip": 0 }
  ],
  "details": [
    {
      "id": 101, "tag_name": "K8_2F_CHS_A01", "channel_name": "K8CHS", "device_name": "CHS", "tag_groups": "2F.CHS",
      "gateway": "K8 廠區 GW",
      "actual": 0, "expected": 8, "actual_label": "未指定(0)", "expected_label": "Float"
    }
  ]
}
```

| `details[]` 欄位 | 說明 |
|------|------|
| id | 暫存列 id —— **校正時把它放進 `ids`** |
| tag_name / channel_name / device_name / tag_groups | 該點在 Kepware 的位置（推導結果，含覆寫）；`tag_groups` 為點分隔路徑，沒有群組時為空字串 |
| gateway | 這筆是哪台 Gateway 讀到的（Gateway 名稱；手動憑證時為去除帳密的網址） |
| actual / expected | Kepware 上目前的資料型態代碼／系統推導的預期代碼（0＝未指定，1–15 見 Step 3 覆寫的型態表） |
| actual_label / expected_label | 顯示名稱（如 `未指定(0)`、`Float`、`Boolean`） |

`errors[]` 的鍵是 `tag_name` / `reason` / `gateway`（登入失敗時 `tag_name` 為 `*`、該台所有列都計入 `fail`）。
`details` 只有檢查模式才有內容；校正模式的 `summary.details` 是 `[]`。

**範例（檢查 → 勾選 → 校正）**

```bash
# 1. 檢查（唯讀）
TASK=$(curl -s -X POST http://localhost:9000/api/kw/datatype-check \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" -d '{}' | jq -r .task_id)
# 務必輪詢到 done:true（見第 2 節），取得 summary.details
curl -s http://localhost:9000/api/tasks/$TASK -H "Authorization: Bearer $TOKEN" | jq '.summary.details[] | {id, tag_name, actual_label, expected_label}'

# 2. 第一次建議只校正 1 筆；確認 Kepware 上只有 data_type 變了，再擴大
curl -s -X POST http://localhost:9000/api/kw/datatype-check \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"apply": true, "ids": [101]}'
# 同樣輪詢；若 summary.cancelled_remaining > 0 且 cancelled=false ＝ 電路斷路器已中止，請先查 errors 的原因
```

---

## 8. 設定管理（Config，legacy）

本節管理 `data/config.json`（TB 直接建點用的下拉選項、預設值、映射規則；
v3 UI 已不使用此套設定，屬遺留端點）。**本節全部端點皆需要 JWT（admin only）。**

### GET /api/config

取得完整設定（包含 dropdowns + defaults + mapping）。

### GET /api/config/dropdown

取得所有下拉選項。

### PUT /api/config/dropdown

更新指定欄位的選項清單。

```json
{ "field": "bu", "values": ["CIM", "FM", "IT"] }
```

### POST /api/config/dropdown/add

新增一個選項值。

```json
{ "field": "bu", "value": "HR" }
```

### POST /api/config/dropdown/remove

移除一個選項值。

```json
{ "field": "bu", "value": "HR" }
```

### GET /api/config/defaults

取得欄位預設值。

### PUT /api/config/defaults

更新預設值。

```json
{ "defaults": { "bu": "CIM", "zone": "A" } }
```

### GET /api/config/mapping

取得映射規則。

### PUT /api/config/mapping

更新映射規則。

```json
{
  "rule_name": "bu_mapping",
  "mapping": { "K8": "CIM", "K9": "FM" }
}
```

### DELETE /api/config/mapping/{rule_name}

刪除映射規則。

---

## 9. 系統總覽

### GET /api/dashboard

需登入，無參數。快照只讀取 KIS 主庫與 Collector 設定庫，無建點、連線測試、同步結構或重載。近期任務另讀 `GET /api/history`。

| 欄位 | 意義 |
|---|---|
| `tag_count` | KIS 正式 tags 筆數。首次匯入前為 0。 |
| `pending` | `kw`、`pg`、`scale` 各自統計暫存表 pending 筆數，Scale 只計啟用列。`reload` 為待重載的不同 Job 數。各類可能重疊。 |
| `jobs[]` | 啟用的 Primary，含 `id, job_name, endpoint_id, db_type`。不含網址或憑證。 |
| `collector_status` | `ok` 已讀取、`disabled` 未設定、`unavailable` 讀取失敗、`restricted` 無權查看。此欄不代表採集狀態。 |
| `gateways[]` | `id, name, zone, synced_at, channels`，時間為快取最新 ISO 時間，無紀錄為 null。 |
| `channels[]` | `name, shared, devices, sites, targets, warnings`。`shared` 表示多台有同名頻道。`devices[]` 含 `name, groups`。 |
| `targets[]` | 已確認的 `target_table, endpoint_id, job_id, job_name, db_type`。PG 裸表名與 Oracle 完整表名分開核對。 |
| `warnings[]` | 頂層列出設定庫讀取問題或未能對應頻道的訂閱數。頻道內列出路由、路徑、表名或 Job 問題。 |

只有 admin、operator 可核對 Collector。其餘登入角色回傳 `restricted`、`pending.reload=null`、空的 jobs、sites、targets。主庫無法讀取回 503。設定庫讀取失敗仍回 200 與快取。未登入回 401。

對照會分批讀啟用的 Collector 訂閱，用正式表同名點的棟別與園區解析 Gateway，核對完整訂閱路徑及 `table_endpoint_map`。未確認的路徑不會推測目標。兩個資料庫各自使用唯讀快照，異動期間可能有時間差。

## 錯誤回應格式

所有 API 錯誤統一格式：

```json
{
  "detail": "錯誤說明文字"
}
```

| HTTP 狀態碼 | 說明 |
|------------|------|
| 400 | 請求格式錯誤或業務邏輯錯誤 |
| 401 | 未登入或 Token 無效/過期 |
| 403 | 角色權限不足 |
| 404 | 資源不存在 |
| 409 | 資源衝突（帳號重複、選項已存在、Gateway 名稱重複）；取消一個已結束的任務（`POST /api/tasks/{id}/cancel`）。Step 3～5 預覽失效或同步下架預演不符也會回 409。同台忙碌仍排隊。 |
| 422 | 批次點數超過安全鎖上限（執行端點）；或請求欄位格式不符 |
| 429 | Gateway 作業佇列已滿（執行端點）；或登入失敗次數過多被暫時鎖定 |
| 500 | 伺服器內部錯誤（PG/TB/Kepware 連線問題等） |

---

## 環境變數

| 變數名稱 | 預設值 | 說明 |
|---------|--------|------|
| `JWT_SECRET_KEY` | *(無公開預設值)* | JWT 簽名金鑰。**留空或未設定時，啟動會自動產生一組臨時隨機金鑰並記錄警告**——服務每次重啟都會換金鑰，導致所有既有 Token 失效（使用者需重新登入）。正式環境務必設定固定值。**注意**：`.env` 中若寫成 `JWT_SECRET_KEY=`（有此行但值為空），效果等同未設定，一樣會觸發臨時金鑰。 |
| `JWT_EXPIRE_HOURS` | `24` | Token 有效時數。`.env` 留空同樣視為未設定，套用預設值 24（不會因空字串而噴錯）。 |
| `KW_ENCRYPT_KEY` | `kepitsimple-default-encrypt-key`（不安全預設值，僅記錄警告，不會像 JWT 一樣自動產生隨機值） | 加密「已持久化在 DB 中的 Gateway 密碼」用的金鑰。**務必設定為隨機字串**；未設定時任何取得原始碼者皆可解密資料庫中已儲存的 Gateway 密碼。設定/變更此金鑰後，既有 Gateway 密碼需在設定頁重新輸入一次（金鑰不符時系統會回傳清楚的 400 提示，不是不明的 500）。 |
| `LOG_CLEANUP_DAYS` | `7` | 日誌保留天數（每週一 3AM 自動清理）。`.env` 留空視為未設定，套用預設值。 |
| `ADMIN_USERNAME` | `admin` | 初始管理員帳號（僅在資料庫尚無任何使用者時建立一次）。`.env` 留空視為未設定，套用預設值。 |
| `ADMIN_PASSWORD` | `admin` | 初始管理員密碼。**`.env` 中若寫成 `ADMIN_PASSWORD=`（有此行但值為空），現已視為未設定並套用預設值 `admin`**（先前版本會直接以空字串當密碼，屬安全性問題，已修正）。 |
| `PG_HOST` | `localhost` | PostgreSQL 主機 |
| `PG_PORT` | `5432` | PostgreSQL 端口。`.env` 留空視為未設定，套用預設值（不會因空字串而噴錯）。 |
| `PG_CONNECT_TIMEOUT` | `10` | PostgreSQL 連線逾時秒數。`.env` 留空同樣視為未設定。 |
| `PG_DATABASE` | — | 資料庫名稱 |
| `PG_USER` | — | 資料庫使用者 |
| `PG_PASSWORD` | — | 資料庫密碼 |
| `CSV_UPLOAD_MAX_BYTES` | `10485760`（10MB） | 單檔 CSV 上傳大小上限，超過回 400。`.env` 留空視為未設定，套用預設值。 |
| `CSV_UPLOAD_MAX_ROWS` | `50000` | 單檔 CSV 資料筆數上限，超過回 400。`.env` 留空視為未設定，套用預設值。 |
| `KIS_LIMIT_KW_EXECUTE` | `10000` | Step 3 建點單次批次點數上限，超過回 422（等於上限允許）。非正整數一律退回預設並記錄警告。 |
| `KIS_LIMIT_SCALE` | `10000` | Step 5 Scale 設定單次批次點數上限，超過回 422。 |
| `KIS_LIMIT_DELETE` | `2000` | 批次刪除（`dry_run=false`）單次點數上限，超過回 422；預演不受限。 |
| `KIS_LIMIT_QUEUE_PER_GATEWAY` | `5` | 單一 Gateway 同時允許的「排隊中＋執行中」任務數，已滿回 429。 |
| `CSV_UPLOAD_CLEANUP_DAYS` | `30` | 暫存 CSV 上傳檔（`data/csv_uploads/`）保留天數，超過即於每週一凌晨 3 點清理排程中刪除。`.env` 留空視為未設定，套用預設值。 |

> **關於「.env 有此行但值留空」**：`os.getenv("X", default)` 只在環境變數**完全不存在**時才回傳 `default`；
> 若 `.env` 寫了 `X=`（有這一行、但等號後面沒填值），`os.getenv` 會回傳**空字串**而非 `default`。
> 上表中標註「留空視為未設定」的變數，程式碼已額外處理這個情境（空字串一律視為未設定、套用預設值）；
> 未特別標註的變數（如 `PG_DATABASE`）目前仍會直接使用空字串。
