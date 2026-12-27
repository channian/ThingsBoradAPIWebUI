# KIS v3 優化調整計畫書（模型交接文件）

> **文件目的**：本文件為 AI 助理交接文件。由 Fable 5 於 2026-07-03 完成全專案盤點後撰寫，
> 供後續模型（Sonnet / Opus 等）依此持續優化。每完成一項請在對應項目打勾並註記 commit hash，
> 讓下一個接手的 session 能快速掌握進度。
>
> **開始工作前必讀**：`CLAUDE.md`（專案總覽 + 舊命名詞彙表）、`docs/FLOW_kepware_import.md`（匯入流程規格）。

---

## 一、現況總覽

| 項目 | 狀態 |
|------|------|
| 後端 | FastAPI 單體 `app/main.py`（1873 行，67 個路由），port 9000 |
| 前端 | Vue 3 無建置流程：`static/index.html`（1030 行）+ `static/js/app.js`（943 行，單一 setup()） |
| 資料庫 | PostgreSQL（暫存表 `scada_tag_config` 需預先存在）+ Collector DB |
| 測試 | **無任何測試**，全靠手動 UI 驗證 |
| 部署 | `python run.py`（uvicorn hot-reload）；Windows `start.bat` |

**功能面已完成**：6 步匯入流程、多 Gateway 管理（Fernet 加密）、結構同步驗證、批次刪除（含限速 UI + CSV 範例）、Tags 多條件查詢/匯出、IO Mapping、Step 3 Channel/Device/Groups 覆寫（批次儲存按鈕）、暫存表勾選刪除/清空、PG 自動連線測試、JWT 三角色權限、操作日誌。

**環境限制備註**：雲端開發沙箱**無法連 PostgreSQL 與 Kepware**，只能做語法檢查
（`node --check static/js/app.js`、`python -c "import ast; ast.parse(...)"`）。
實際行為需請使用者在 `10.10.51.81:9087` 環境驗證。修改 Python 後**必須重啟伺服器**
（`nohup python run.py >> /tmp/server.log 2>&1 &`），hot-reload 不一定會生效。

---

## 二、問題盤點（附證據位置）

### 🔴 P0-1：Step 3 / Step 5 執行時凍結整個伺服器（最嚴重）

`/api/kw/execute`（main.py:1356）與 `/api/pg/execute/scale`（main.py:1579）是
**`async def` handler 內直接呼叫 `time.sleep()`**（main.py:1433、1436、1638、1641）。
`time.sleep` 會阻塞 uvicorn 的 event loop——批次建點跑幾分鐘，**期間所有使用者的所有請求全部卡死**
（包含登入、查詢、甚至靜態檔案）。

對照組：批次刪除（main.py:880 `/api/kw/delete-batch`）已正確使用 `task_manager.py`
背景執行緒 + 前端輪詢 `/api/tasks/{id}`（app.js `executeDelete` 的 poll 迴圈），是現成的正確範本。

**修法（擇一，建議 A）**：
- **A（正解）**：將兩個 execute 遷移到 `task_manager` 背景任務，回傳 `task_id`，
  前端改成與 `executeDelete` 相同的輪詢模式（可直接複用該 poll 邏輯，抽成共用函式）。
  順帶解決「長請求被 proxy 斷線、結果遺失」的問題，還能顯示進度。
- **B（止血）**：把 `async def` 改成 `def`（FastAPI 會丟進 threadpool），一行修掉阻塞。
  若時程緊可先做 B，之後再做 A。

**驗收**：執行 500 筆建點期間，另開視窗操作查詢分頁應完全不卡。

### 🔴 P0-2：大量端點無認證保護

以下端點**完全沒有** `Depends`（對照 main.py 路由表逐一確認過）：

| 端點 | 行號 | 風險 |
|------|------|------|
| `POST /api/csv/upload` | 598 | 未登入可上傳、寫檔到 `data/csv_uploads/`（磁碟塞爆向量） |
| `GET/DELETE /api/history` | 687/692 | 未登入可**清空**歷史 |
| `GET /api/tasks/{id}` | 698 | 任務內容外洩 |
| `POST /api/pg/staging/query` | 1089 | 未登入可讀暫存表 |
| `POST /api/pg/staging/status` | 1167 | 未登入可**改寫狀態**（mutating！） |
| `GET/POST /api/pg/ref/*` + `POST /api/pg/ref/delete` | 1200–1298 | 未登入可**增刪參照表**（直接影響推導結果！） |
| `/api/config/*`（11 個） | 988–1057 | 遺留端點，UI 已不用，仍可未登入讀寫 |
| `POST /api/kw-gw/test` | 1545 | 可拿伺服器當跳板探測內網 Kepware |
| `GET /api/collector/test` | 1663 | 資訊外洩（`/api/collector/reload` 1675 有保護，test 沒有） |
| `POST /api/io-mapping/execute`、`GET /api/io-mapping/download/{id}` | 1784/1855 | 未登入可用運算資源/下載結果 |
| `GET /api/pg/test`、`GET /api/templates/*` | 1062/714 | 低風險，但一併補上 |

**修法**：讀取類至少加 `Depends(get_current_user)`；mutating 類（staging/status、ref 增刪、history 清除）
加 `require_role("admin", "operator")` 或 `require_admin`（比照既有同類端點的權限層級）。
`/api/config/*` 見 P2-4（建議直接移除）。
**注意**：前端呼叫這些端點的地方（app.js）有些沒帶 `_headers()`（如 `loadHistory`、`loadRefTable`、
`deleteRefRow`、`testPgConn`、`testCollector`），加認證後**必須同步補上 headers**，否則功能會壞。

**驗收**：未帶 token 呼叫上述任一端點回 401；UI 各分頁功能登入後全部正常。

### 🔴 P0-3：安全預設值問題

1. **JWT 預設密鑰**：`auth.py:23` `SECRET_KEY = os.getenv("JWT_SECRET_KEY", "kepitsimple-default-secret-change-me")`。
   預設值是公開的（在 git 裡），拿到原始碼即可偽造任意 admin token。
   **修法**：未設定環境變數時，啟動即產生隨機密鑰並在 log 大聲警告（token 會隨重啟失效，屬可接受），
   或直接拒絕啟動並提示設定 `JWT_SECRET_KEY`。
2. **Token 走 query string**：`auth.py:92` 接受 `?token=`，會被 access log / proxy log 記錄。
   確認前端只有下載類需要（目前 `downloadIoMapping` 用 `window.open` 且該端點無認證）；
   收斂為「僅下載端點接受 query token」或改用一次性下載 ticket。
3. **登入無防暴力破解**：`/api/user/login`（main.py:464）無限次嘗試。
   加簡單的 in-memory 計數器：同帳號/IP 5 次失敗鎖 5 分鐘，失敗寫入操作日誌。

### 🟠 P1-1：`page_size=9999` 靜默截斷

main.py:1362、1586（以及 derive 端點同模式）用 `get_staging_list(page=0, page_size=9999)` 撈 pending。
**超過 9999 筆時默默漏掉**，且一次全載記憶體。修法：pg_client 加 `get_staging_all(status_filter)`
不分頁版本（或 `page_size=None` 語意），execute 迴圈內分批撈。

### 🟠 P1-2：`data/csv_uploads/` 無清理機制

上傳檔永久累積（main.py:117–128 只有 put/get，無 TTL）。已有週期性日誌清理排程
（main.py 啟動時註冊「每週一凌晨 3 點」），**掛進同一排程**：刪除超過 N 天（建議 30）的 upload JSON；
另在 upload 端點加單檔大小上限（如 10MB / 50,000 列）。

### 🟠 P1-3：PG 連線無 pool

`pg_client.py:31` 每個操作開新連線。目前規模可接受（已有 connect_timeout），
但 execute 迴圈中每次 `update_staging_status` 都重連。
**低優先**：改用 `psycopg2.pool.SimpleConnectionPool`（min=1, max=5），注意 thread 安全
（task_manager 背景執行緒也會用）。P0-1 做完後再評估。

### 🟠 P1-4：前端 `window.fetch` monkey-patch

app.js:50 覆寫全域 fetch 處理 401。可運作但脆弱（影響第三方腳本、疊加覆寫）。
改成顯式 `_apiFetch()` wrapper（自動帶 `_headers()` + 統一 401/錯誤處理），全檔替換呼叫點。
順帶統一「`if (!resp.ok) { const e = await resp.json(); throw ... }`」這段在 app.js 重複 20+ 次的樣板。

### 🟠 P1-5：Step 3/5 限速參數前端寫死

app.js `executeKw` / `executeScale` 寫死 `delay: 0.2, batch_size: 50, batch_pause: 5`。
刪除分頁已有限速設定 UI（delState.delay/batchSize/batchPause），比照抽成共用元件/區塊加到 Step 3 與 Step 5。
（若 P0-1 選方案 A，一起做最省事。）

### 🟡 P2-1：零測試

建議引入 pytest，**從純邏輯開始**（不需要 DB）：
1. `pg_client.py` 的 `_derive_base_fields`（~1112 行）——推導規則是本專案核心且規則繁多
   （nodename fallback 鏈、BF→B1F、IFIX 分支、tb_type 拆解），最容易回歸也最值得測。
   現在它依賴查表結果傳入，把 ref 資料做成 fixture 即可離線測。
2. `auth.py` token 產生/驗證/過期/竄改。
3. CSV 解析（編碼偵測、BOM、欄位別名）。
4. 之後：FastAPI TestClient + 假 pg_client 測權限矩陣（每個端點 × 三角色 × 未登入）。
   加 `requirements-dev.txt`（pytest）；在 README/CLAUDE.md 記錄 `pytest` 指令。

### 🟡 P2-2：main.py 單檔 1873 行

拆成 APIRouter 模組：`routers/auth_users.py`、`routers/gateways.py`、`routers/staging.py`、
`routers/derive_execute.py`、`routers/ref_tables.py`、`routers/iomapping.py`、`routers/misc.py`。
**純搬移不改邏輯**，一次一個 router 一個 commit，方便驗證。共用的 request models 移到 `app/schemas.py`，
`_resolve_gw_credentials` / `_decrypt_gw_password` / CSV store 移到 `app/deps.py` 或各自模組。

### 🟡 P2-3：app.js 單檔 943 行

無建置流程是刻意設計（**不要引入 npm/vite，除非使用者同意**）。可接受的整理方式：
拆成多個 plain script（`static/js/modules/auth.js`、`import-flow.js`、`query.js`…），
每個檔案輸出一個 `window.KIS.xxx = function(ctx){...}` 工廠，`app.js` 的 setup() 內組裝。
效益中等、風險中等——**優先級低於後端拆分**，若做請務必逐分頁手動驗證。

### 🟡 P2-4：遺留死代碼清理

| 項目 | 證據 | 動作 |
|------|------|------|
| `static/css/style.css`（287 行） | index.html 只引 v3.css，全案無引用 | 刪除（連同 `.claude/skills/check-css` 中的提及一併更新） |
| `app/config_manager.py` + `/api/config/*` 11 個端點 | CLAUDE.md 已標記 legacy，v3 UI 不呼叫 | 與使用者確認後移除；若保留則補 admin 認證（見 P0-2） |
| `data/config.json` | 同上 | 隨 config_manager 一併處理 |
| 假聊天機器人（index.html chat widget + app.js `_chatReplies`） | 寫死 4 組關鍵字回覆 | 問使用者：接真 LLM API、或標示「離線 FAQ」、或移除 |

**禁止**：不要重命名 `tb_status`/`tb_type`/`tb_device_profile` 等 DB 欄位/表（CLAUDE.md 詞彙表有完整說明，
改名要動 DB migration，風險高收益低）。

### 🟡 P2-5：操作一致性小項

- `except (UnicodeDecodeError, Exception)`（main.py:615）→ `except Exception` 即可。
- 錯誤處理慣例：凡 route 內會呼叫 `_decrypt_gw_password`/`_resolve_gw_credentials` 者，
  generic handler 前要有 `except HTTPException: raise`（CLAUDE.md 慣例，新端點常漏）。
- 暫存表勾選刪除的「全選」只選當頁 50 筆（行為合理，但 UI 可加註「僅本頁」）。
- `loadStaging` 失敗只 console.error（app.js），改成顯示錯誤橫幅（PG 斷線時使用者只看到空表）。

### 🟢 P3：功能候選（先問使用者再做）

1. Step 3/5 執行進度條（P0-1 方案 A 完成後，task 已有 progress 資料，前端顯示即可）。
2. 查詢分頁：常用條件儲存、結果欄位挑選、依欄位排序。
3. 暫存表：單筆欄位 inline 編輯（比照 Step 3 覆寫模式）。
4. 匯入報告下載（每步驟成功/失敗明細 CSV——task_manager 已有 `results` 與 `add_result`，缺匯出端點）。
5. 使用者停用（is_active）切換 UI（後端 PUT /api/admin/users/{id} 已存在）。
6. Gateway 連線狀態實際偵測（topbar 的 ONLINE/OFFLINE 目前依賴 `selectedGw.status`，確認資料來源是否即時）。

---

## 三、建議執行順序（Phase 規劃）

```
Phase 1「止血」（P0，建議一個 session 內完成）
  1.1 P0-1 方案 B：async def → def（2 行，先解凍結）      [S]
  1.2 P0-2：補齊全部端點認證 + 前端補 headers               [M]
  1.3 P0-3：JWT 密鑰啟動檢查 + 登入鎖定 + query token 收斂   [S]
  → 交付使用者驗證一輪

Phase 2「補強」
  2.1 P0-1 方案 A：execute 遷移 task_manager + 前端輪詢+進度 [L]
  2.2 P1-5：Step 3/5 限速 UI（與 2.1 同批做）               [S]
  2.3 P1-1：page_size=9999 截斷                            [S]
  2.4 P1-2：csv_uploads 清理排程 + 上傳上限                 [S]
  → 交付使用者驗證一輪

Phase 3「體質」
  3.1 P2-1：pytest + 推導規則測試（最優先的測試標的）        [M]
  3.2 P2-2：main.py 拆 router（一 router 一 commit）        [L]
  3.3 P1-4：_apiFetch wrapper 統一前端請求                   [M]
  3.4 P2-4：死代碼清理（先與使用者確認 config/chat 去留）    [S]

Phase 4「打磨」：P2-5 小項 + P3 依使用者需求挑選
```

尺寸：S ≈ 半小時內、M ≈ 一至數小時、L ≈ 需要跨多次驗證。

---

## 四、接手模型執行守則

1. **語言**：後端註解與 UI 文字一律繁體中文；與使用者對話用繁體中文。
2. **驗證限制**：沙箱無 PG/Kepware。每次改完：跑 `node --check` / `ast.parse` 語法檢查 →
   commit + push → 請使用者在他的環境測試。**改 Python 要提醒使用者重啟伺服器**。
3. **瀏覽器快取**：使用者曾遇過舊 app.js 被快取（伺服器停掉時）。若使用者回報「改了沒反應」，
   先確認伺服器有跑、再請他 Ctrl+Shift+R。
4. **Git**：一律開發並推送到 `claude/kepware-web-interface-l3WXm`；一個主題一個 commit；
   未經要求不開 PR。
5. **不做的事**：不引入前端建置流程；不改 tb_* 命名；不自行 `CREATE TABLE scada_tag_config`
   （它必須預先存在，程式只 ALTER 補欄位）；不在未告知的情況下刪除使用者資料。
6. **每完成一項**：回到本文件對應項目打勾（`- [x]`）並附 commit hash，維持交接鏈完整。

---

## 五、進度追蹤

- [x] P0-1B 解除 event loop 阻塞（kw/execute、pg/execute/scale 改同步 def）— commit `e84ce8f`
- [x] P0-2 端點認證補齊（65 路由稽核，僅 / 與 login 公開）— commit `e84ce8f`
- [x] P0-3 JWT 密鑰 / 登入鎖定 / query token 移除 — commit `e84ce8f`
- [x] P0-1A execute 遷移背景任務 + 進度輪詢 — 後端 commit `2814206`，前端 commit `9d444ae`
- [x] P1-1 page_size 截斷 — commit `2814206`
- [x] P1-2 csv_uploads 清理 — commit `cd6d5ad`
- [ ] P1-4 _apiFetch 統一
- [x] P1-5 Step 3/5 限速 UI — commit `9d444ae`
- [x] P2-1 pytest + 推導測試 — 基礎 41 項 commit `0e362c1`；Step 3/5/刪除執行流程行為測試（假 Kepware client）隨本次提交，共 46 項。突變測試 24/24 抓到
- [ ] P2-2 main.py 拆 router
- [ ] P2-3 app.js 模組化（低優先，需評估）
- [ ] P2-4 死代碼清理（需使用者確認範圍)
- [ ] P2-5 一致性小項
- [x] P3-1 Step 3/5 執行進度條 — 已隨 P0-1A 前端完成（commit 9d444ae）
- [ ] P3 其餘功能候選（查詢條件儲存、暫存表 inline 編輯、匯入報告下載、使用者停用切換、Gateway 狀態偵測）

---

## 六、Phase 1 交付紀錄（commit `e84ce8f`，2026-07-03）

**已完成**：P0-1B、P0-2、P0-3 三項（見上方勾選）。

**沙箱已驗證**：Python/JS 語法檢查通過；伺服器乾淨啟動（Application startup complete，
可服務 `/`、CSS、JS）；路由稽核 65 條僅 `/` 與 `/api/user/login` 公開。

**⚠️ 需使用者在正式環境（`10.10.51.81:9087`）驗證的行為**（沙箱無法常駐伺服器做 HTTP 測試）：
1. **重啟伺服器**後（改了 Python），未帶 token 呼叫任一受保護端點應回 **401**。
2. 各分頁登入後功能全部正常（特別是：**歷史**分頁、**設定 > 參照表**讀取/刪除、
   **Collector 測試**、**PG 測試**、**IO Map 下載結果**、**刪除分頁的「下載 CSV 範例」**——
   這些先前沒帶 token，本次已補；若有一個壞掉代表 headers 沒補到）。
3. **登入鎖定**：同帳號連續打錯密碼 5 次後，第 6 次應回 **429**（約 5 分鐘後自動解除）。
4. **JWT 金鑰**：若環境未設 `JWT_SECRET_KEY`，啟動 log 會出現警告且重啟後需重新登入；
   正式環境**務必設定** `JWT_SECRET_KEY`（否則每次重啟所有人被登出）。
5. CSV 上傳、IO Mapping 上傳（multipart）仍正常（改用 `_authHeader()` 只帶 Authorization）。

**下一步**：Phase 2 從 **P0-1A**（execute 遷移 task_manager + 前端輪詢/進度）接續，
與 **P1-5**（Step 3/5 限速 UI）同批做最省事。

---

*盤點基準：commit `9615529`，2026-07-03。Phase 1 完成：commit `e84ce8f`。*

---

## 七、2026-09 狀態盤點

- **時間軸**：本專案（分支 `claude/kepware-web-interface-l3WXm`）自 7/27（commit `4f3422c`）後至 9/25 無新作業，進度停在上方第五節所示狀態。
- **舊分支說明**：遠端另有一條 `claude/kepware-tag-creation-l3WXm`，時間範圍約 2/8–5/7，與本分支**無共同祖先**——它是本專案改寫（ThingsBoard + Kepware hybrid → pure Kepware）**之前**的舊歷史，不代表目前程式碼的演進路徑，**不需要、也不應該合併**進本分支。
- 該舊分支中曾做過前端 ES modules 拆分（`static/js/components/*`），可作為日後執行 **P2-3**（app.js 模組化）時的參考範例，但不可直接套用（架構已改為 pure Kepware，欄位/API 皆不同）。
- **重新盤點原因**：9 月起 Kepware 部署擴展至第二個網段（新增第二台 Gateway）。先前所有驗收都在**單一 Gateway** 前提下進行，多 Gateway 情境從未驗證過。
- **9 月盤點時發現**：7/27 的 88 項驗收測試原本只放在 session 暫存區，已隨容器回收遺失；9 月已從對話紀錄還原並轉為 repo 內的 `tests/`（pytest）。API_SCHEMA.md 落後 4 個 commit（缺 409 併發鎖、`kw-override` 端點等），已同步。

## 八、多網段（第二台 Gateway）就緒度審查（2026-09-25）

> 狀態：**審查結果，待使用者確認部署拓樸後決定修法**。以下皆經程式碼核對，標「已實測」者另以實際執行驗證。

### 已具備、可正常運作的部分

- Gateway 為 DB 管理，可新增多台；**併發鎖以 Gateway 為單位**，Kepware 限速額度也是每台 Gateway 獨立計算 → **兩網段的任務可以並行**，不會互相搶額度。
- 結構同步快取（`kepware_structure`）以 `gateway_id` 區分，Step 3 推導可對所選 Gateway 驗證 ✓/+G/▲。

### 發現的問題

| # | 問題 | 影響 | 嚴重度 |
|---|------|------|--------|
| **G1** | **暫存資料不記錄所屬 Gateway**。Step 3/5 執行時會把「全部 pending」送往畫面上**目前選取**的 Gateway；Step 3、Step 5、刪除三處共用同一個 Gateway 選單，登入時自動選 `is_default` | 同一批暫存資料若混有兩個網段的點位，會全部送往同一台。channel 名稱不同時→大量失敗（吵但不致命）；**channel 名稱相同時→靜默建錯地方**。Step 5 也不知道 Step 3 當初用哪台 | 高 |
| **G2** | **`.env` 的 `KW_GW_CA_BUNDLE`、`KW_GW_VERIFY_SSL` 對設定頁建立的 Gateway 完全無效**（已實測）。DB 的 `verify_ssl` 永遠是布林值，client 只在收到 `None` 時才讀環境變數 | 新網段 Gateway 若用自簽/內部 CA 憑證，唯一能連上的方式是在設定頁**關閉 SSL 驗證**；設定好的自訂 CA 形同虛設。`.env.example` 的說明（「全域預設，個別 Gateway 可在 DB 中覆蓋」）與實際不符 | 中 |
| **G3** | Proxy 只有全域設定 `KW_GW_USE_PROXY` | 若兩個網段一個要走 Proxy、一個不用，無法各自設定 | 視拓樸 |
| **G4** | Collector 為全域單一設定（`COLLECTOR_DB_DATABASE` / `COLLECTOR_RELOAD_URL` / `COLLECTOR_RELOAD_TOKEN`）；Collector `tags` 表**沒有欄位標示該點位在哪台 Kepware** | 若新網段有自己的 Collector，本系統無法寫入/Reload 第二台；若共用一台 Collector，需確認它如何得知每個點該去哪台 Kepware 讀（`scan_group` 是否承擔此角色？） | 視拓樸 |
| **G5** | `kepware_gateway.zone` 欄位只存不用，未參與任何路由 | 看起來曾打算用 zone 對應 Gateway（`location_config` 也有 zone），但沒實作。可作為 G1 的解法素材 | 資訊 |
| **G6** | 啟動 schema 遷移為**單一交易**：新資料庫若尚未預先建立 `scada_tag_config`，整批回滾——連使用者表都不會建立，啟動只留一行警告，**之後無法登入** | 僅影響「新網段另外部署一套 KIS、配新資料庫」的情況 | 視拓樸 |
| **G7** | `POST /api/pg/staging/kw-override` 為整筆覆寫：只送部分欄位（例如只想改 `data_type`）會把 `tag_groups` 覆寫成 device 根層級、並清除其他覆寫 | 同事的 Agent 若直接呼叫會靜默改錯路徑。已在 API_SCHEMA.md 加警語，修法（改為部分更新）待議 | 中 |
| **G8** | **手動輸入 URL 的鎖 key 未正規化**：`http://x:57412` 與 `http://x:57412/` 算成兩把鎖；同一台 Gateway 以「選 gateway_id」和「手動填 URL」各送一次，也是兩把不同的鎖 | 這兩種情況下同一台 Gateway 可能被兩個任務同時打，合計超過 60 次/分限速而觸發 429（有自動退避，不致失敗，但會變慢）。網頁 UI 走 gateway_id 不受影響，主要影響直接呼叫 API 的 Agent | 低 |
| **G9** | **任務顯示「完成」與釋放 Gateway 鎖之間有極短空窗**：背景函式先 `push_complete`（`done=True`，並執行 `on_complete` 寫歷史紀錄），之後才在 `finally` 釋放鎖 | Agent 看到 `done` 後**立刻**送下一批，可能拿到一次 409。API_SCHEMA.md 的 `run_and_wait` 範例遇 409 會等待重送，不受影響；網頁 UI 為人工操作也不受影響。9 月測試曾因此間歇失敗（15 次約 3 次），測試已改為等待鎖釋放；程式端修法（先釋放鎖再標記完成）屬行為變更，待議 | 低 |

### 使用者回覆（2026-11-02，答案見第九節）

1. 兩個網段由**同一套 KIS** 管理，還是新網段另外部署一套？
2. Collector 是一台統一輪詢兩台 Kepware，還是每個網段各一台？
3. 兩個網段的 channel 名稱（nodename）有沒有可能重複？
4. 新網段的 Gateway 需要不同的 Proxy / SSL 憑證設定嗎？
5. 一份 CSV 會不會同時包含兩個網段的點位？

## 九、拓樸確認與 G1 修法提案（2026-11-02）

> 狀態：**提案，待使用者確認後才實作**（尚未修改任何程式行為）。

### 使用者回覆

1. 希望**同一套 KIS** 管理所有網段。
2. Collector 比照第一台，**依點位數拆分**（超過 20 萬點再分第二套），並非依網段拆。
3. 兩網段 channel 名稱**基本不會重複**；兩邊採相同模式，由 IT 程式（Collector 端）自行判斷讀哪一邊。
4. 兩網段 **Proxy / SSL 設定相同**。
5. **一份 CSV 會同時包含兩個網段的點位**。

### 對各項問題的影響

| # | 結論 |
|---|------|
| G1 | **必修**（第 5 點讓它從「風險」變成「必然發生」）。見下方提案 |
| G2 | 降為低：兩台設定相同，行為一致；僅在現行是「關閉 SSL 驗證」在用時才值得補 |
| G3 | 不成立（Proxy 相同） |
| G4 | 目前不需處理：Collector 由 IT 程式自行判斷讀哪邊，KIS 不必標示 Kepware 來源。未來超過 20 萬點要分第二套 Collector 時再設計「Collector 設定檔」（比照 kepware_gateway） |
| G6 | 不成立（同一套 KIS、同一資料庫） |
| G7 | 仍建議在第二網段上線前修（部分更新） |

### G1 提案：依 channel 自動路由（不新增欄位、不要求 CSV 多一欄）

- **原理**：channel 名稱不重複 + channel 必須事先存在於 Kepware（系統不會自動建 channel）→ 各 Gateway 的 `kepware_structure` 快取就能回答「這個 channel 屬於哪台 Gateway」。
- **路由函式**（純函式，輸入 channel 與各 Gateway 的結構快取）：找到 1 台 → 路由；找不到 → ▲ 不送；找到多台 → ▲ 衝突不送。**不得退回預設 Gateway**（那正是靜默建錯地方的來源）。
- **Step 3 / Step 5 / 批次刪除**皆以同一函式依 channel 分組，各自送往所屬 Gateway；Step 5 不需記錄 Step 3 用了哪台（channel 決定一切，無狀態、不改 schema）。
- **執行**：一個請求維持回傳單一 `task_id`（網頁與 Agent 的呼叫契約不變）；內部對每台 Gateway 開一條執行緒並行，先一次鎖住所有涉及的 Gateway（任一台忙碌即整體 409）。Kepware 限速是每台 Gateway 各自計算，兩台並行吞吐量約為單台的兩倍。
- **UI**：Gateway 下拉新增「自動（依 channel）」並設為預設；選定單一 Gateway 時語意改為「只處理屬於這台的點」，屬於其他台的點跳過而非硬送。**只有一台 Gateway 時行為與現在完全相同**（不要求同步結構）。
- **前提**：兩台都要先「同步結構」；Kepware 端新增 channel 後需重新同步，否則該點顯示 ▲。預計加「同步全部 Gateway」按鈕。
- **順帶發現**：`/api/kw/execute` 目前**不做結構驗證**（✓/+G/▲ 只在 derive 預覽顯示），▲ 的列照樣會被送出、由 Kepware 回錯。路由上線後，找不到 channel 的列會在執行前就被擋下。

### 待確認

1. 上述「自動路由」方向是否同意？
2. 「選定單一 Gateway = 只處理屬於它的點」這個語意是否可接受？
3. 一個請求內兩台並行（單一 task）是否同意，或寧可分成兩個獨立 task？
4. 7 月前建立、data_type 可能為 0 的舊點，現場是否已確認過？

### 使用者決定與設計修正（2026-11-02 第二輪）

- **方向確認**：Gateway 要**自動判斷**；實際是依園區拆分（部分園區同時也是獨立網段）。
- **同 Gateway 同時作業改為排隊**：不再回 409 拒絕，而是鎖住該 Gateway、新任務進入佇列，並提示「已有任務進行中，已進入佇列」。此決定**取代**上方「任一台忙碌即整體 409」的設計。
- **修正後的執行模型**（待確認）：
  - 每台 Gateway 各有一條 FIFO 佇列；不同 Gateway 並行。
  - 一個請求跨兩台時仍是單一 `task_id`，內部每台各自等自己的佇列（不需同時取兩把鎖，無死結風險）；畫面顯示每台的狀態（執行中 / 排隊中，前面 N 個）。
  - 輪到排隊任務時，**重新檢查狀態，跳過已被前一個任務完成的列**，避免重複送出。
  - 佇列存在記憶體：伺服器重啟會遺失排隊與執行中的任務（與現況一致）。
  - 排隊任務可取消（`Task.cancelled` 旗標已存在但尚未被使用）— 待確認是否需要。
  - API 契約：不再回 409；Agent 的 `run_and_wait` 照常運作（只是輪詢較久）；需同步更新 API_SCHEMA.md。
- **路由鍵**：以 channel（結構快取）為主。園區（`location_config.zone` ↔ `kepware_gateway.zone`）可作為交叉檢查警示，不作為路由依據（因部分園區跨網段時 zone 無法唯一決定 Gateway）。
- **G7 釐清**：指 `POST /api/pg/staging/kw-override` 為整筆覆寫（channel/device/tag_groups/data_type 四欄一起寫入）。網頁每次送完整四欄故不受影響；僅直接呼叫 API 只送部分欄位者會洗掉其他覆寫。與 Step 5 的 `scaling_scaled_data_type`（固定 8）無關。


### 批次 2b 實作紀錄（2026-11-02）：路由 × 排隊 × 取消 × 安全鎖已接進三個背景任務端點

- `POST /api/kw/execute`、`/api/pg/execute/scale`、`/api/kw/delete-batch` 改走同一套流程（`main.py` 的 `_plan_gateway_parts` → `_dispatch_gateway_job`，底層 `gateway_queue.py` / `gateway_jobs.py` / `safety.py`）：省略 `gateway_id`＝自動依 channel 路由；指定＝只處理屬於該台的列；`kw_gw_url`＝手動憑證不路由。無法判斷的列不送出（`blocked`）。
- **取代 409**：同一台忙碌改為 FIFO 排隊（`queued: true`），不同台並行；單一 `task_id`；新增 `POST /api/tasks/{id}/cancel`、`GET /api/kw/queue`；批次超限 422、佇列已滿 429。
- 順帶解決 **G8**（手動 URL 鎖 key 未正規化：現以正規化網址排隊）與 **G9**（done 與釋放鎖的空窗：現為先釋放佇列、最後一個 part 才 `push_complete`）。
- 已知限制：佇列在記憶體（重啟遺失）；排隊中的任務用送出當下的推導快照（排隊期間改覆寫請取消重送）。前端尚未接（下一批）。

### 狀態總覽

| 項目 | 狀態 |
|------|------|
| Step 4 表名核對 | TagSystem 依 Profile，Collector 依完整表名選擇 PG 或 Oracle。相同表名依整批擇一。Job 端保持原狀。實際 Oracle 表名及現場寫入待驗證。 |
| Step 4 兩庫續作 | 主庫保留兩邊狀態，重新比對後只重試缺項。既有正式列變動需重新核對。 |
| Step 6 共用待辦 | 主庫保存跨批次待辦，驗證版本後手動重載。下架、移轉可避免清空原 Job 的啟用清單。 |
| Step 3～5 預覽一致性 | 送出須核對已預覽的 ID、內容、路由與 Collector Job 版本。Step 3、5 排隊前拒絕無效批次大小。待現場驗收。 |
| 建點衝突 | 只停止本次任務該台後續建點，保留 pending 供工程師判斷。已修正跨頁 CSV 的重複與新增統計。 |
| Dashboard 與系統拓樸 | `feat/kis-dashboard` 按 Gateway 摘要資料流向、跨台同名與待核對頻道，提供 8 節點 10 條連線及手機清單。待現場核對快取與資料量。 |
| 系統設定 | 分類導覽、雙庫連線測試與 6 張參照表搜尋分頁，明確對應刪除表名。 |
| 下一批功能 | IO Map 同名異址、其餘 PG 參照表維護、匯出 10,000 筆截斷待處理。 |
| 作業與錯誤紀錄 | 管理員可從歷史跳至任務日誌，查詢每台摘要、建點成功清單、新增群組、作業失敗與警告。日誌與分類已通過現場測試。 |
| K88 建點未自動補第四層群組 | 已改為逐層查詢、補缺及回查。未確認的路徑暫停建點，保留待建狀態。[現場已確認可補齊四層路徑](HANDOFF.md#k88-第四層群組未自動建立)。 |
| Gateway 結構與重名路由 | 已處理清單外層、四階層路徑、同步失敗保留快取與重名時 Site／Zone 選台。現場已確認快取可辨識兩台同名 Channel。重名選台與跨台下架待現場複驗。 |
| 批次同步下架 | 已支援句點與連字號路徑、預演、刪除兩庫設定及 Kepware Tag、依 Job 合併 Reload、失敗續作。K66 現場已完成重新預演與同步刪除。 |
| 第二台 Gateway 現場驗證 | 使用者確認 Job 地址正確，建點的感測器地址多帶了 Kepware 路徑。已改為 OPC 只補 `ns=2;s=`，待現場複驗。IFIX-OPC 規則待現場核對，Step 6 已由現場確認單支 Job 重載成功，詳見 [交接文件第五節 A](HANDOFF.md)。 |
| G1 暫存資料不知屬於哪台 Gateway | ✅ 已解決：channel × 棟別/園區對應表交叉檢查自動路由（commit `bc294a8`、`08740ec`、`7c4d171`） |
| G7 kw-override 整筆覆寫 | ✅ 已解決：改為部分更新（`bc294a8`） |
| G8 手動 URL 鎖 key 未正規化 | ✅ 已解決：佇列 key 以正規化網址（`083c02c`） |
| G9 完成與釋放鎖的空窗 | ✅ 已解決：先釋放佇列再 push_complete（`083c02c`） |
| 同一台忙碌改排隊、可取消、安全鎖 | ✅ 完成（後端 `08740ec`、前端 `7c4d171`） |
| G2 自訂 CA 憑證對 DB Gateway 無效 | ⏸ 降為低（兩台設定相同）；若現場是「關閉 SSL 驗證」在用才需補 |
| G3 / G6 | ❎ 不成立（Proxy 相同、同一套 KIS） |
| Collector Reload 連線與診斷 | 舊版加入 NO_PROXY 後現場驗證通過。新版預設直連，支援獨立代理設定、管理頁實際重載與三個入口共用操作日誌。新版待現場驗收。 |
| G4 多 Collector Job | 共用 Collector DB，讀取 table_endpoint_map，WebUI 主庫管理 collector_job。已完成分流、結果及重試，主備切換與同表雙寫留待後續。 |
| 資料型態編號對照 | ⚠️ **只有 1=Boolean、7=DWord、8=Float 經使用者在實務上確認**；其餘（2–6、9–15）來自 Gateway 的 PUT 文件，未驗證。前端 Step 3 的 data_type 下拉目前列出全部 1–15（`KW_DATA_TYPES`），後端覆寫端點不限制範圍。建議：預設只提供已確認的型態，其餘標示「未驗證」。（11/22 已完成：Step 3 下拉分「已確認／未驗證」兩組，常數 `KW_DATA_TYPES_CONFIRMED = [1, 7, 8]`，選到未驗證型態只提醒、不禁止；確認視窗會提示筆數） |
| 舊點 data_type=0 校正 | ✅ **結案（11/23）：目前沒有證據顯示還有資料型態為 0 的點。** 實測抽查：有設定 Scale 的舊點（K27_2F_PMS_PL2_KWH）與沒啟用 Scale 的舊點（K27_2F_HVAC_MAU201_PM_I_C）的 `TAG_DATA_TYPE` 都是 8；使用者先前說的「0」是說錯——實際上是「沒調整 Scale 時，Scale 輸出型態 `TAG_SCALING_SCALED_DATA_TYPE` 的 Kepware 預設值為 9(Double)」，與點位本身的資料型態是各自獨立的欄位。原因也吻合：Step 5 的 PUT 一直都帶 `data_type`（6/14 起；7/27 前固定 8），舊點跑過 Step 5 即已修正。**已完成並保留的後端**（不做前端；萬一日後發現有 0 的點可直接使用）：`POST /api/kw/datatype-check`（檢查唯讀／校正需明確 ids／讀回斷路器）。實測確認：只送 `data_type` 的 PUT 是部分更新（描述／掃描週期／位址／讀寫權限／Scale 皆不受影響）；`PROJECT_ID` 為專案層欄位，每次修改都會變，比對時忽略（已修正）。限制：只能處理暫存表 `tb_status=done` 的列（舊點暫存紀錄已刪除）；若日後真有 0 的點且量大，需另行決定目標清單來源（Gateway 若有「列出 tag」端點，或改用 CSV）。 |

**已知小問題（暫不處理）**：`GET /api/history` 讀檔未加鎖；Step 5 沒有「同步結構」按鈕；`failed` 狀態的分台顯示未經瀏覽器驗證。

