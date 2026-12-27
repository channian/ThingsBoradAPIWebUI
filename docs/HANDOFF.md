# 交接文件（Handoff）— Kepware 點位管理系統（KIS）

> 本輪 `feat/kis-dashboard` 從 `94a2fbd` 分出，新增系統總覽、互動拓樸、搜尋與分類設定。請一起更新 app 與 static。相對於 `94a2fbd` 無新增資料表、環境變數或 Job 端變更。
> 前版 `feat/kis-table-mapping` 接續 `432a8af`，包含 Step 4 雙邊表名核對、兩庫續作、Step 6 跨批次待辦和最後一筆訂閱保護。部署需更新 KIS 主庫，見第五節 A。
> 前一版 `fix/kis-preview-consistency` 從現場測過的 `11f8dff` 分出。未合入 `53ddbd3` 的 PG 排版，本輪已在分類設定重做 PG 版面。
> 建點現場測試分支為 `fix/kis-step3-field-test`，以 `bcd59bd` 為基礎，未納入 IIS 分支的部署變更。
> 第二台 Gateway 回報後的修正分支為 `fix/kepware-collector-import`，從 `claude/kepware-web-interface-l3WXm` 的 `7a429b0` 分出。
> 給接手的模型／工程師：**先讀完「一、先做這些」與「七、必須遵守的工作方式」再動手。**
> 本文件描述「現在的真實狀態」；專案的程式結構與規則在 `CLAUDE.md`，歷史決策在 `docs/PLAN_optimization_roadmap.md`。

---

## 一、先做這些（15 分鐘內）

1. **確認 Git 狀態**。本輪功能在 `feat/kis-dashboard`。預設分支為 `claude/kepware-web-interface-l3WXm`。使用者沒要求就不要開 PR。
2. **重建測試環境**（容器重建後 `.venv`、資料庫、測試角色都不會保留，已實際驗證下列步驟可得到綠燈基線）：
   ```bash
   cd /home/user/ThingsBoradAPIWebUI
   python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
   pg_ctlcluster 16 main start                     # 容器重啟後 PostgreSQL 一定是停的
   su postgres -c "psql -c \"CREATE ROLE kis_test LOGIN CREATEDB PASSWORD 'kis_test_pw'\""
   su postgres -c "psql -c \"CREATE DATABASE kis_test OWNER kis_test\""
   .venv/bin/python -B -m pytest -q -p no:warnings   # 期望 848 passed
   ```
3. **⚠️ 看到「N skipped」就代表資料庫沒起來、DB 測試沒有真的跑**（我在這次工作中因此被騙過好幾次）。`pg_isready` 不通就先起資料庫，再重跑，**不要拿 skipped 當驗證**。
4. 讀：`CLAUDE.md`（架構、導出規則、所有機制的「為什麼」）→ 本文件 → `docs/PLAN_optimization_roadmap.md` 的 **§八、§九 與最後的「狀態總覽」**。
   - roadmap 前半（§二、§三）是 7 月的舊盤點，**數字已過時**（例如寫 main.py 1873 行，現在 3108 行）；以 §八 之後為準。
5. **不要主動開始任何會改變行為的修改。** 先問使用者要做哪一項（見「五、待辦」）。
6. 注意：這個 clone 可能是**淺層**的（`git rev-parse --is-shallow-repository` 為 true，目前只有 50 個 commit、最早到 6/30）。需要完整歷史時 `git fetch --unshallow`；文中提到的較早 commit（如 `154ac7b`）在淺層 clone 裡可能查不到。

---

## 二、專案一句話

純 Kepware 點位管理系統：FastAPI 後端 + Vue 3 單頁前端（無建置步驟）+ PostgreSQL + Kepware API Gateway + Collector。
六步驟匯入流程：CSV 上傳 → 暫存 → Kepware 建點 → PG 正式表（+Collector DB）→ Kepware Scale → Collector Reload，另有批次刪除、查詢、IO Mapping。
（專案曾是 ThingsBoard+Kepware 混合，已改純 Kepware，部分識別字仍帶 `tb_` 前綴，見 CLAUDE.md 的 glossary，**不是 bug**。）

### 系統總覽驗收

- 上一版使用者已確認現場建點連動及刪除成功。本輪畫面仍待現場驗收。登入後按 `1` 至 `7` 切換功能，`/` 搜尋。輸入框與對話框內停用這些快捷鍵。匯入步驟與待辦捷徑只負責導覽。
- 登入、回總覽或按更新時間重新整理。資料流向按 Gateway 分列，Channel 以「Gateway 與名稱」計數。跨台同名按名稱計組數。待核對涵蓋找不到已確認目標及部分路徑有警告的頻道，空頻道也可能出現。更新快取請到 Step 3 同步結構。
- 點選流向查 Channel，每頁 8 筆。可查棟別、Device、群組、Job、Endpoint 及目標表。從明細進拓樸圖可保留所選頻道，查看建點、重載、採集及監控路徑。原圖來自使用者提供的 `kepware-context-map.html`，僅保留 SVG。小螢幕預設連線清單。
- 「系統設定 → PG 連線與參照表」分開測試主庫與 Collector 設定庫。每個參照表獨立切換、搜尋，每頁 10 筆。編輯對照後，回 Step 4 重新推導。刪除確認會列出該列欄位。
- `python scripts/check_dashboard.py` 使用 Playwright 與離線 Chromium，攔截全部請求，涵蓋 50 個頻道、手機與桌面、權限、跳轉及模擬刪除。設定 `KIS_SCREENSHOTS` 可輸出範例畫面。資料庫驗收使用隔離 PostgreSQL，Reload 模擬回應。請在現場另核對跨台同名的棟別、完整表名及大量訂閱下的總覽載入時間。

本輪分支共有 35 個測試檔。首輪 847 項通過，增補異常訂閱位址案例後 848 項全數通過。隔離副本移除 Scale 啟用條件後，待辦計數測試如預期失敗。本次雲端環境使用 `/workspace/.kis-cloud/test.sh` 連到獨立測試用 PostgreSQL。

---

## 三、這一輪做了什麼（2026-09-25 ～ 2026-11-22）

**起因**：Kepware 原本只有單一網段（一台 Gateway），現在進入第二個網段（第二台 Gateway）的部署階段，所以回頭檢視系統。**使用者決定：同一套 KIS 管理多個網段／園區。**

| 主題 | 內容 | 主要 commit |
|---|---|---|
| 測試與文件 | 還原遺失的 7 月驗收測試成 pytest；API_SCHEMA.md、CLAUDE.md 同步；Step 3/5/刪除的行為測試（假 Kepware） | `8ac22e2` `0e362c1` `ae9e9ba` |
| 安全鎖 | `app/safety.py`：單次批次點數上限（建點/Scale 10000、刪除 2000）、每台 Gateway 佇列深度 5，環境變數 `KIS_LIMIT_*` 可調 | `e1f3420` |
| **自動路由** | `app/gateway_router.py`：依 **channel（各 Gateway 結構快取）× 棟別/園區對應表（`gateway_route_map`）** 交叉檢查決定每筆點位送哪台；兩者矛盾、同 channel 在多台、兩邊都查不到 → **擋下不送，絕不退回預設 Gateway**；只有 1 台 Gateway 時走 `single` 旁路（行為同舊版）。順手修 G7（`kw-override` 改部分更新） | `bc294a8` |
| **排隊／取消** | `app/gateway_queue.py`（每台一條 FIFO，同台排隊、不同台並行）、`app/gateway_jobs.py`（一個請求＝一個 task_id、每台一條執行緒）。**取代舊的 409 鎖**；可取消（排隊中立即退出、執行中處理完當前筆停止，已成功的點照常寫回狀態） | `083c02c` `08740ec` |
| 前端 | Gateway 選單新增「自動」（預設）、推導表 Gateway 欄與路由狀態、排隊／分台進度／取消／作業佇列面板、設定頁「Gateway 對應表」 | `7c4d171` |
| `not_applied` 警告 | Kepware 逐屬性套用，HTTP 200＋`success:true` 時 `data.not_applied` 仍可能列出沒套用的屬性。Step 3/5 **只記錄警告、不改判定**（`summary.details`，`kind=not_applied`），前端顯示黃色提示 | `22851da` |
| 資料型態下拉 | Step 3 的 data_type 下拉只把 **1(Boolean)、7(DWord)、8(Float)** 列為「已確認」，其餘標「未驗證」（只提醒不禁止；常數 `KW_DATA_TYPES_CONFIRMED`） | `22851da` |
| data_type 校正（後端） | `POST /api/kw/datatype-check`：檢查唯讀／校正需明確 ids／前 3 筆讀回斷路器。**已結案不做前端**（見「四」） | `a73cc11` `f9761fb` `5bbcfae` |
| 探測腳本 | `scripts/kw_probe_tag.py`：唯讀，登入後讀取單一 Tag 並原樣印出 | `c900b68` |

已解決的問題編號（roadmap §八）：G1（暫存資料不知屬於哪台）、G7、G8（手動 URL 鎖 key 未正規化）、G9（完成與釋放鎖的空窗）。

---

## 四、已用真實 Gateway 確認的事實

> 沙盒裡**沒有真的 Kepware**，所有自動測試都用 `tests/fake_kepware.py`。下列是目前**唯一**經真實環境確認過的行為；其他都只經假 Kepware 驗證。

- **第二台 Kepware Gateway** 已由使用者在現場完成建點。此次回報未指定使用自動路由或手選 Gateway，也尚未確認排隊、跨台並行、取消與分台進度。
- **讀取單一 Tag**：`GET /api/config/channels/{ch}/devices/{dev}/tags/{tag}?tag_group=…`，回應是 `{"success","message","data":{…}}` 外殼；資料型態在 `data["servermain.TAG_DATA_TYPE"]`（數字）。**`servermain.TAG_SCALING_SCALED_DATA_TYPE` 是縮放輸出型態，是不同欄位，絕不可混用。** 沒調整 Scale 時它的 Kepware 預設值是 9(Double)。
- **更新 Tag**：`PUT /api/config/tags`。**只送 `data_type`（加 channel/device/tag_name[/tag_group]）是部分更新**——描述、掃描週期、位址、讀寫權限、Scale 都不受影響（測試點與已設 Scale 的正式點都確認）。
- **`PROJECT_ID` 是專案層欄位，每次修改專案就換一個值**，不是 Tag 屬性。`diff_tag_payloads` 用 `IGNORED_KEYS` 忽略它（否則斷路器第一筆就誤判中止——這是使用者實測才揪出的錯誤）。
- **PUT 回 `success:true` 不代表都套用了**：看 `data.not_applied`（原因可能是有用戶端正在使用該點位、或屬性被停用/唯讀，例如縮放類型為無時縮放參數無法設定）。
- Step 5 的 PUT **一直都帶 `data_type`**：在 7/27 的 `5392d00`（data_type 預設 Float＋可覆寫）**之前就已經帶**，當時固定是 8（可用 `git show 5392d00^:app/main.py` 驗證；更早的歷史在淺層 clone 看不到，先前的完整 clone 曾追溯到 6/14）。所以 7/27 前用舊版建出來、data_type=0 的點，只要跑過 Step 5 就已被改成 8。使用者抽查兩個舊點（有 Scale／沒啟用 Scale）都是 8 → **「舊點 data_type=0 校正」結案**，沒有證據顯示還有 0 的點。
- **資料型態編號只有 1、7、8 經使用者實測確認**；Gateway 文件的 2–6、9–15 未驗證。（我印象中 Kepware 原生 API 的編號表與 Gateway 文件不同，Gateway 可能自己做了轉換——**這只是印象，沒驗證，不可當依據**。）
- Kepware Gateway 限速：滑動視窗約 60 次/分鐘（per 帳號+路徑），429 帶 `Retry-After`；系統預設 `delay=1.1s`。
- 使用者的 KWH 點 Scale 輸出型態是 9(Double)，是同事設定時沒調整（停在預設），Step 5 固定送 8 是正確標準，**不要改**。

---

## 五、待辦與未決事項（**每一項都要先問使用者，不要自行決定**）

### A. 第二台 Gateway 建點成功後的現場回報

#### Step 4 至 Step 6 同步作業（現場建點與下架連動已通過，個別案例待驗證）

- 使用者確認 TagSystem 只管理點位。PG 與 Oracle Job 共用 Collector 設定表、使用不同 Endpoint ID，Oracle 的完整表名含 Schema。依專案 channian/20190418 的 156b617 核對，沒有變更 Job。每次每張表只選一個目的地，未開放雙寫、備援自動接手或全站改版。
- 上線前先核對一筆 PG 和 Oracle 既有資料，尤其確認 TagSystem 的 tablename 是否與 Profile description 相符。現場尚未提供 Oracle 完整案例。KIS 保留 Profile 原文，不自行增刪正式表 Schema。Collector 用對照表中的完整名稱。先用只讀推導核對，再經現場授權用一筆測試點驗證。
- 應用程式需包含 app/migrations 下 001 至 004 SQL。備份 KIS 主庫，確認沒有排隊中或執行中的作業。既有 001、002 部署需按序補 003_collector_job_db_type.sql 與 004_pg_sync.sql。兩者只在 KIS 主庫執行，啟動及 PG 連線測試會自動檢查，權限不足時由遷移帳號先套用。不要在 Collector 設定庫或 Oracle 執行。舊資料不自動重載，留意舊版尚未送出的手動重載需求。前後端一起更新並重新整理，原預覽失效。
- Step 4 先驗證缺 Profile、缺 Primary、完整名對應多個端點等情形會阻擋兩庫寫入。使用相同表名的多個 Profile 只選一次，核對訂閱群組與單位仍可逐點調整。只看待處理不會縮小送出範圍。選擇後使用同一次推導的兩份憑證。
- 兩庫分別提交。測試單筆 Collector 失敗時，確認已成功的 TagSystem 記錄保留，重新推導並比對相同內容時只補送 Collector。請保留待續作暫存列。若發生跨庫提交中斷，先核對實際訂閱，續作可能再次更新 Collector。轉移前的 Job 儲存在暫存列的 collector_origins，成功後登記新舊兩邊待辦並清除該欄。
- 下架或跨 Job 轉出時，來源 Endpoint 將無啟用點會阻擋，因現有 Job 拒絕空清單並保留舊 Session。請管理員確認停用方式，勿為了通過檢查而新增無效點。
- 驗證環境使用隔離的兩個 PostgreSQL 測試庫、模擬 Gateway 及 Job HTTP。834 項測試連續通過兩輪，另在隔離副本逐一移除六項保護，對應測試均能攔截。用 Chromium 搭配 FastAPI TestClient 實測三點分兩表，兩個 Profile 共選一個 Oracle 完整表名，另一表使用 PG。查詢兩庫確認表名後重新整理，兩個 Job 待辦保留，模擬重載成功後結清。手冊匯入與刪除 CSV 也通過解析驗證。使用者後續回報建點連動與刪除成功。Oracle 實際寫入及訂閱狀態仍需個別確認。身分與權限整合另議。

#### Step 3～5 預覽核對與 Tag 衝突（前版 432a8af，待現場驗收）

- **部署時一起更新前後端並重新整理網頁**。從表名核對功能以前的版本升級，仍須套用該版主庫異動。服務重啟會讓既有預覽失效，先確認無執行中及排隊任務。KIS 直接呼叫端須依 `API_SCHEMA.md` 先推導再執行。外部 Gateway 的 API 維持不變。
- 預覽後再匯入的點留到下一批。已選列若消失、推導內容或實際目的地改變，執行前回 409。Step 4 只允許選取該次預覽的候選完整表名。Step 3、5 批次大小必須是正整數。
- **只停當次任務中衝突的 Gateway**。已經成功的 Tag 仍寫 done，衝突點計失敗，和該台後續未送出的點均保留 pending。其他 Gateway 照常工作，不暫停下一個獨立任務。既有群組及本次預先建立的群組均保留。從任務結果、歷史或管理員的作業失敗日誌核對路徑。先由工程師確認現場點位、地址與型態，再決定如何處理暫存列，避免對同一衝突點盲目重送。Step 4、5 有獨立的待處理狀態，衝突未釐清前請勿直接繼續該點。
- 建議只用核准的測試點。先推導一筆再新增一筆，執行後確認第二筆仍 pending。另以同名 Channel 變更測試用 Site 對應或覆寫，確認舊預覽被拒。驗證衝突時，A 台用已存在的測試 Tag 加一筆新點，B 台用一筆新點。確認 A 台兩筆都 pending、B 台成功，且日誌指出正確的台與完整路徑。
- 暫存表仍以 tag_name 去重。跨 100 列分頁的新增數改為合計每頁 RETURNING 的筆數。後續 IO Map、參照表維護與大量匯出列為另外一批。

#### K88 第四層群組未自動建立

**現場已確認既有 Channel、Device 下可自動補齊四層路徑。** 原問題如下。 目標為 `K88HVAC-HVAC-6F-HVAC`。現場已手動建立第三層 `6F`，第四層 `HVAC` 未自動建立。舊版會重建第三層，若收到 400 或衝突後無法回查，就不會送出第四層請求，仍會嘗試建 Tag。這是離線重現的情況，現場原因尚未確認。

- Step 3 逐層讀取實際群組，只建立缺少的層級。寫入後回查，未確認時不送該路徑的 Tag，保留 `pending`。其他路徑照常執行。
- 日後複驗請使用隔離測試批次，確認只剩一筆待建點、選對 Gateway 並儲存 Groups 為 `6F.HVAC`。若只有第三層存在，應只看到一筆新增群組，名稱為 `HVAC`、`parent_group=6F`。核對樹狀結構與任務結果。若失敗，核對層級、HTTP 狀態及同時段 Gateway 的 `CREATE TagGroup` 稽核紀錄。
- 使用者回報前置資料備妥時建點大致正常，已新增 Device Mapping 測試，並試過每筆間隔 0.3 秒。本輪不調整限速，也未驗證原廠上限。

#### 建點任務日誌

使用者已確認日誌與分類正常。

- 管理員從「歷史 → 任務日誌」帶入 Task ID，或到「設定 → 操作日誌」搜尋 Gateway、群組、Tag 或 HTTP 狀態。先查全部，再用「只看作業失敗」縮小範圍。Reload 另有「只看 Reload」。
- K88 驗收若發現第四層未建立，請核對 `kw_group`（新增且已確認）、`gateway_error`（失敗層級）與 `kw_tags`（建點成功）。已存在的群組不會記新增。新日誌只涵蓋更新後的作業，依 `LOG_CLEANUP_DAYS`（預設 7 天）清理，沿用現有 `activity_log`，無新增資料表。
- 取消尚未開始的任務可查 `cancel_task`。現場請勿傳送 Token、原始回應或密碼。

#### 其他現場回報與驗證進度

| 項目 | 現場觀察與待核對事項 |
|---|---|
| 暫存表 | 已修正換篩選條件後沿用舊頁碼的問題，並忽略較舊的查詢回應。Chromium 用模擬 API 從 86 筆第 2 頁切到建點 pending，確認 36 筆明細可見。 |
| Job API Reload | 現場確認 .env 沿用 localhost。原先對非 JSON 回應直接解析，會報 Expecting value 並顯示 502。已改成多 Job 管理，保留上游 HTTP 狀態與耗時。現場已驗證 Step 6 成功。 |
| 建點與 Collector 地址 | 現場確認 Collector Job 地址正確。修正 Step 3 多加建點路徑的問題。OPC、OPC-UA、IGS 僅對 CSV 的 I/O ADDRESS 補一次 `ns=2;s=`。IFIX-OPC 暫歸入 IFIX，建點用原始 I/O 地址，仍待現場範例確認。 |
| 同步下架 | K66 的句點路徑和舊連字號路徑皆可預演。直接刪除 Collector 訂閱、按 Job Reload、刪除 Kepware Tag 和主庫正式列，保留歷史與暫存。現場 K66 清單在修正代理設定後重新預演、續作成功。 |
| Scale | 網頁 Step 5 推導與執行都帶 `enabled_only=true`，NO 不進作業區，暫存狀態保持原樣。 |

**結構同步與下架修正（對照 KepwareAPIWeb 8bb55b3）**

- 升級後先逐台同步，展開「查看 Channel 清單」。舊版錯存的 data、message、success 會在該台同步成功時替換。若顯示同步失敗，請先排除原因，舊快取可能已失效。
- 現場已確認快取可同時辨識兩台的同名 Channel。依 Site／Zone 實際選台及跨台下架仍待現場各別核對。
- 現場確認為 Channel → Device → Group → Group。KIS 內部及 Collector 使用句點，獨立 Gateway 群組欄位用斜線。未變更資料庫結構，未啟用自動備援。
- 刪除讀取主庫正式列的 site、zone。多台同名時只允許對應到含該 Channel 的台，site 優先。正式下架前先讀回 Tag，任何一台核對失敗，本批不會解除新訂閱。一般 404／500 不可當作已刪除。
- 先在兩台核對 K61P1WWWT 的歸屬，再預演 K61 清單。其餘 Gateway 版本、群組讀取權限與跨 Job 案例仍需按部署環境驗收。

**同步下架驗收**

- 先確認 WebUI 帳號可讀寫主庫 `tag_delete_pending`，可查詢及刪除兩庫各自的 `tags`。只在已授權的測試點上驗收。預演只讀資料庫，無法確認現場 Gateway 是否真的存在該 Tag。
- 以 `K66_B1F_WWWT_COD_TK302`、`K66P1WWWT.WWWT.B1F.WWWT` 為格式範例。若下架中斷，請以原檔重新預演。不要清空進度表，避免遺失尚待 Reload 的 Endpoint 或重複刪除 Kepware。詳細行為見 [流程文件](FLOW_kepware_import.md)。

**使用者提供的 OPC 驗收範例（SCALE Enabled = NO）**

Channel 取 SCADA Node Name `K61P1PMS`，Device 取 System `PMS`，群組為 `3F.PMS`。樓層來自 Tag Name 的第二段，系統以 CSV 的 System 為準。`PMSH` 保留在原始 Tag Name，感測器地址內的 `CUB_PM` 也保留原樣。Channel、Device、Groups 指定 Tag 的建立位置，改動它們不會改寫感測器地址。既有點位不會自動更新。

| 用途 | 預期值 |
|---|---|
| Step 3 建點的 `tag.address` | `ns=2;s=K61_3F_CUB_PM.NC1_HV_203.KWH_LO` |
| Step 4 Collector 的 `tags.tag_address` | `ns=2;s=K61P1PMS.PMS.3F.PMS.K61_3F_PMSH_NC1_HV_203_PM_KWH_LO` |
| Step 4 正式表的 `tags.address`（沿用原始 I/O ADDRESS） | `K61_3F_CUB_PM.NC1_HV_203.KWH_LO` |

**Step 4 Collector Job**

- 群組可逐筆或整批選 `high_freq`（預設）、`low_freq`。單位可留空。CSV 沒填的欄位先沿用既有 Job，因此啟用 Collector 時預覽也需要讀取 Collector DB。
- 設定頁可維護單位與目標表對照。啟動時補暫存表 `unit` 並首次建立 `collector_unit_map`，預載 KWH、KW、TEMP、RH。Collector 舊表若缺 `unit`，首次寫入時補欄位。
- Profile 名稱查 `tb_device_profile.description`。找不到即整批阻擋。KIS 的目的資料庫預設 auto，依表名格式推定，現場請核對並指定實際類型，這不會變更 Job 的設定。
- 使用者提供的運行中點位 `K61_3F_PMS_NC1_MP108_PM_KWH_LO` 對應 `high_freq`、`KWH`、`Zone6_K61_PMS`。本次以 PostgreSQL 和假 Gateway 驗證，未部署或改寫既有現場點位。

**Step 6 多 Job 設定與驗收**

現場每台 Gateway 各有一支 Collector Job。共用 Collector DB，依 Zone 分工。

**現場已確認（2c63824）**　同一台開發機的 PowerShell 呼叫成功，WebUI 卻收到上游 403，Python 對該網址選用 PROXY。僅更新其他環境設定仍失敗，將 Job 主機加入 `NO_PROXY` 後，Step 6 與 K66 原清單重新預演、同步刪除續作均已分別驗證成功。未取得代理端日誌，無法判定 403 由哪一層產生。

**本次更新（待現場複驗）**　WebUI `COLLECTOR_USE_PROXY=false` 預設直連，所有 Job、舊版單機和下架共用。原本需要代理者升級前改為 `true`，按需求保留 `NO_PROXY`。部署環境已有同名變數時優先於 .env。確認沒有執行中工作再重啟。無需修改資料表或清除下架紀錄。

- 管理員、操作員在「設定 → Collector Job 管理」挑一支已啟用的 Primary，核對名稱與 Endpoint，按「測試 Reload」並確認。會實際重讀整份訂閱。確認回應的 DIRECT／PROXY、HTTP 狀態和點數，避免無故重複重載。
- 管理員到「操作日誌 → 只看 Reload」查詢管理頁測試、手動重載與同步刪除。下架紀錄含任務 ID，方便追查續作。測試按鈕不會推進下架進度。

**部署清單**

1. 升級時保留既有 `KW_ENCRYPT_KEY`。WebUI 啟動時在主庫建立 `collector_job`，需包含 `app/migrations/001_collector_job.sql` 和 `002_tag_delete_pending.sql`，後者建立主庫下架進度表。若服務帳號無建表權限，由部署時的遷移帳號事先套用。Collector DB 需要能查詢 `table_endpoint_map(target_table, endpoint_id)`，WebUI 不會改動對照表。
2. 管理員從「設定 → Collector Job 管理」填寫每支 Job 的實際名稱、對應 .env 中的 endpoint_id、完整 Reload URL、Token。不要推測 IP 對應哪個 Endpoint。每個 Endpoint 只允許一支啟用中的 Primary。Standby 只登記，未實作自動接手。
3. Step 4 以完整表名核對。表名忽略大小寫，外部對照有多餘空白即阻擋。Endpoint ID 必須完全相符。查無唯一啟用的 Primary Job 時不能送出。
4. Step 6 依主庫 collector_reload_pending 顯示全系統待辦。重新整理、清空暫存或其他批次寫入後仍保留。請核對後手動送出，僅成功且帶有效 pending_version 的操作會結清該批。管理頁測試、下架 Reload 及失敗均不清除。原對應被移除時保留警告，需管理員核對。
5. Job 清單為空時才保留舊版單機 .env 的手動呼叫。設定第一支 Job 後舊呼叫端需傳 job_id。建議核對現場回應格式，尤其是空白 HTTP 200，該情況顯示結果未確認，不自動重試。

後續雙 Gateway 驗證可依以下步驟進行。

1. 更新程式後**重啟伺服器**（`ensure_schema` 會自動建 `gateway_route_map` 表；注意佇列在記憶體，重啟會遺失執行中/排隊中的任務）。
2. 設定頁新增兩台 Gateway；**每台都要先按「同步全部 Gateway」**（結構快取是路由依據之一，沒同步時大量點位會顯示「無法判斷」）。
3. 設定「Gateway 對應表」（棟別優先於園區）。
4. Step 3 推導後，**看摘要列「無法判斷（不會送出）」是否為 0 或預期筆數**，再執行；**第一次只跑 1～3 筆**，到 Kepware 確認建在正確的那台。
5. 測試排隊（同一台連送兩個任務）與取消。
6. 改了對應表後要按「重新推導」才會更新預覽（會洗掉未儲存的編輯）。

### B. 使用者決定「暫緩／觀察」
| 項目 | 狀態 |
|---|---|
| Step 3/5 的 `not_applied` 是否要改判為失敗 | 目前只記錄。待使用者收集一陣子真實資料再決定（注意 Step 5 的 PUT 同時帶 `data_type`，可能常看到它被列為未套用，不一定是問題；也不確定重複送相同設定時 Kepware 會不會也列出 not_applied，直接判失敗可能誤殺） |
| 資料型態 2–6、9–15 | 使用者確認更多型態後，只改 `app.js` 的 `KW_DATA_TYPES_CONFIRMED` |
| G2：`.env` 的 `KW_GW_CA_BUNDLE`/`KW_GW_VERIFY_SSL` 對「DB 裡的 Gateway」無效（已實測：DB 的 `verify_ssl` 永遠是布林，client 只在收到 None 時才讀環境變數） | 降為低（兩台設定相同）。只有現場是靠「關閉 SSL 驗證」在連才值得補 |
| G4：主備切換 | 目前用共用 Collector DB 與不同 Job。備援接手、心跳及防重複採集需 Collector 配合，仍待設計。 |

### C. 已知小問題（都不急，無人要求就別動）
- `GET /api/history` 讀檔沒加鎖，任務剛結束瞬間理論上可能讀到寫到一半的 JSON。
- 總覽只顯示快取同步時間與啟用設定。現場可用性、採集結果與備份狀態請向各服務確認。
- Step 5 沒有「同步結構」按鈕（只有 Step 3 有）；分台進度的 `failed` 狀態沒有在瀏覽器驗證過。
- 取消的競態：取消發生在「建好總摘要之後、標記完成之前」時，端點回 200 但 `summary.cancelled` 為 false。取消也不會中斷進行中的那一次 Kepware HTTP 呼叫。
- `task.events` 佇列沒人消費，隨 log 無限成長（既有問題）。
- 推導表沒有分頁：3000 列約 7 秒、上限 10000 列會更慢。
- 直接呼叫 Scale API 且沒有啟用 `enabled_only` 時，若 channel 無法判斷，停用 Scale 的列仍可能被列為 blocked。網頁作業區在路由前已排除這些列。
- `ensure_schema` 是單一交易：全新資料庫若沒有預先建好 `scada_tag_config`，整批回滾，連使用者表都建不起來（只有 warning）。僅影響「新資料庫」情況。
- 測試過程中發現（未確認是否影響正式環境）：`PGClient.upsert_location` 在測試庫會失敗（找不到 `uq_location` 約束）、`upsert_ownership` 也會失敗（`ownership_config` 沒有 `data_owner` 欄）。
- FastAPI `on_event` 已棄用；`_cleanup_stop` 從不清除（正式環境無害）。

### D. roadmap 更早的待辦（7 月盤點，使用者沒決定要不要做）
P1-4 前端 `_apiFetch` 統一（目前用 monkey-patch `window.fetch`）、P2-2 `main.py` 拆 router（**現在 3108 行，比當初更值得拆**）、P2-3 `app.js` 模組化、P2-4 死代碼清理（`config_manager.py` 與 `/api/config/*` 是遺留，前端不呼叫）、P2-5 一致性小項、P3 功能候選（查詢條件儲存、暫存表 inline 編輯、匯入報告下載、使用者停用切換、Gateway 狀態偵測）。另有 `docs/DISCUSSION_kepware_gw_identity.md`（Gateway 身分 token 信任方式討論）尚未決定。

---

## 六、重要機制與「別踩」清單

（細節在 CLAUDE.md，這裡只列最容易出錯的）

1. **三個長任務端點的請求流程順序不可調換**：批次上限(422) → 推導(400 無資料) → 決定模式＋路由＋解析憑證（**必須在任何 enqueue 之前**）→ `create_task` → **同步** `enqueue_many`（`QueueFullError`→移除 task→429）→ `run_job`。enqueue 成功後、`run_job` 之前若出錯，**必須對每個 key `release` 並移除 task**，否則佇列頭永遠卡死。
2. **憑證只放 `PartSpec.payload`，不放 `task.params`**；`GET /api/tasks/{id}` 與 `GET /api/kw/queue` 不可回傳 key、憑證、URL 內帳密。
3. worker **不得呼叫 `push_complete`**；各 part 先 `release` 佇列再由最後一個 part `push_complete`（所以 `done=True` 時佇列必已清空，測試靠這個）。
4. 排隊中的任務用**送出當下的推導快照**，不重新推導（刻意設計；排隊期間改了手動覆寫要取消重送）。輪到時只重查狀態欄位，跳過已被前一個任務處理的列。
5. 路由：**絕不退回預設 Gateway**；`blocked` 的列維持 pending、不送出。
6. data_type 校正：**絕不猜測、絕不寫入 0**（0 是要被校正掉的狀態）；`apply=true` 必須給非空 `ids`；`_record_not_applied` **絕不可丟例外**（它在「該筆已記為成功」之後呼叫，丟了會把成功的列翻成失敗）。
7. `kw-override` 是**部分更新**（`model_fields_set`）：沒送的欄位不動；`tag_groups=""` 是「device 根層級覆寫」不是 NULL。
8. `tests/test_api_doc_example.py` 會**直接抽出 `API_SCHEMA.md` 裡的 `run_and_wait` 範例程式來執行**——改那段文件會影響這個測試。
9. **不要同時跑兩份 pytest**：共用 `kis_pytest` 資料庫，會互相 DROP。測試只會建立/刪除 `kis_pytest` 與 `kis_pytest_collector` 兩個庫（有護欄）。
10. 純邏輯模組（`gateway_router`/`gateway_queue`/`gateway_jobs`/`safety`/`tag_datatype`）刻意不依賴 FastAPI/DB，有測試檢查 import 乾淨；維持這個性質。

---

## 七、必須遵守的工作方式（使用者的偏好，已多次確認）

- **語言**：對話、程式註解、UI 文字一律**繁體中文**。
- **先討論、確認後才改行為**（使用者原話：「我們討論確認完再修改」）。要改行為前先講清楚選項與你的建議，等使用者點頭。純文件、測試、純記錄類的改動不在此限。
- **分工慣例**：使用者希望「由你指揮與驗收，Sonnet 執行作業」。若你有子代理可用，沿用此模式；**若沒有，就自己做，但驗收紀律不能省**：
  - 子代理的回報**不要照單全收**：自己重跑全套測試（連跑 2～3 次，並行相關的看有無間歇失敗）、自己讀核心 diff、自己抽驗突變。
  - 我實際靠獨立驗收抓到的問題（供參考）：子代理漏驗的「前後端串接」、測試因資料庫沒起來而被跳過卻被當成通過、`PROJECT_ID` 讓斷路器必然誤判。
- **突變測試**是這個專案的品質標準：把已修好的行為故意改壞，確認測試會失敗，再還原。做法：用字串替換改 `app/*.py`、`python -B -m pytest -x`、**每次前後清 `__pycache__`**（曾因兩份檔案大小相同又同一秒寫入，Python 沿用舊 `.pyc` 而得到假結果）、結束時 `cp` 備份還原並用 `cmp` 逐位元組確認、`git status` 無殘留。**做突變時不要同時跑別的 pytest。**
- **誠實回報**：測試失敗、被跳過、沒驗證到的部分都要明說。使用者很在意「哪些是真實驗證、哪些只是假資料驗證」。
- **對正式環境保守**：任何會寫入 Kepware 的新功能，預設要有「先預覽/先只做 1 筆/斷路器」。使用者自己也是這樣測的。
- **提交規範**：訊息用繁體中文、說明「為什麼」；結尾的 `Co-Authored-By` / `Claude-Session` 等歸屬行，依你這個 session 的系統提示指示加上。推送失敗（網路）才重試，退避 2/4/8/16 秒。
- 每完成一個項目，更新 `docs/PLAN_optimization_roadmap.md` 的「狀態總覽」與 `CLAUDE.md` / `API_SCHEMA.md`（行為變更時），讓下一個人能直接接手。

---

## 八、驗證能力與限制

**可以做的**
- `pytest`（848 項）：真實 PostgreSQL ＋ 假 Kepware（`tests/fake_kepware.py`，可注入 409/404/429/500、延遲、`threading.Event` 卡點、`get_tag`/`set_tag_data_type` 遠端 tag 表、`put_hook` 模擬 PUT 的副作用、`set_create_response`/`set_scaling_response` 模擬 `not_applied`）。
- **真實瀏覽器驗證**：沙盒預裝 Chromium（`/opt/pw-browsers/chromium`，**不要執行 `playwright install`**）。做法：另建一個 venv 安裝 playwright（不要動專案的 `.venv`）、在同一個行程內用 uvicorn 啟動 `app.main:app`、把 `KepwareGatewayClient` 換成 `make_fake_kepware_client({URL: state})`、測試庫**只能用 `kis_pytest_ui`**（用完刪除）。

**已經不在了（容器重建時遺失，因為當時放在暫存區、沒進 repo）**
- 我之前寫的 Playwright 情境腳本（約 170 項瀏覽器檢查：Gateway 選單、推導表路由欄、排隊/取消、對應表設定、資料型態下拉、`not_applied` 警告顯示、前後端串接）與突變測試腳本。**重做前端相關改動時，需要重建一套**（可參考上面的做法與 `tests/fake_kepware.py`）；不重建就只能靠 `node --check static/js/app.js` 與人工，驗證力會明顯下降。

**做不到的**
- 對真實 Kepware／Gateway 的任何驗證。只能請使用者在他的環境實測並貼回結果（他習慣用 Gateway 的網頁 API 工具測，貼 JSON 給你）。

---

## 九、機密與安全提醒

- 使用者在對話中貼過 **Gateway 的 admin JWT 與內網位址**。**沒有寫進 repo，也不要寫進任何文件或提交。** 若他又貼，提醒他 token 等同密碼。
- `.env`（含 `KW_ENCRYPT_KEY`、`JWT_SECRET_KEY`、各種密碼）在 `.gitignore` 內，不要提交；範例在 `.env.example`（含 `KIS_LIMIT_*`）。
- `data/` 目錄（CSV 上傳暫存、`history.json`、`config.json`）也被 `.gitignore`，是執行期資料。
- Gateway 密碼以 Fernet 加密存在 `kepware_gateway`；`KW_ENCRYPT_KEY` 換了會得到明確的 400（請使用者重新輸入密碼），不是 500。

---

## 十、使用者怎麼測、你怎麼配合

使用者的節奏：他在自己的環境測（網頁 API 工具或網頁介面），把原始 JSON／畫面結果貼回來，你據此修正。他的回報有時會有筆誤（例如曾把「Scale 輸出型態預設 9」說成「點位資料型態是 0」，**貼的 JSON 與文字矛盾時，先指出矛盾並請他釐清，不要猜**）。他的測試點 `K6A_3F_FMCS_TEST01` 是用完即丟的測試點（資料型態/Scale/描述已被他改過）。

第二台 Gateway 建點已確認，接續追蹤第五節 A 的現場問題。
