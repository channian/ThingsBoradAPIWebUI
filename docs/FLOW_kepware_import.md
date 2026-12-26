# Kepware 加點全流程規格（逐環節核對版）

> **基準 commit `0c11094`**（2026-07-20 重新追過全部程式碼路徑後改寫，行號皆為當下實際位置）。
> **狀態更新**（2026-07-26）：待確認事項 #1/#2/#3/#11（`726fc48`）、#8/#10（`262f648`）、#6（`5392d00`）已修正、#4/#9/#7 已確認不成立或無需求——**清單已全數處理完畢**，
> 詳見文末分區；本文正文中對這些項目的描述已標註修正後行為，但**行號未重新校準**（修正後有位移）。
> 用途：**逐環節核對資料如何流動、每個欄位從哪來、狀態何時改變**。
> 命名沿革（`tb_status`/`tb_type`/`tb_device_profile` 現在都是 Kepware 概念）見 `CLAUDE.md`；
> API 呼叫格式見 `API_SCHEMA.md`。

---

## 0. 總覽

Step 3～5 要先推導。送出時帶推導回傳的完整列 ID 與 `preview_token`。Step 4 啟用 Collector 時另帶同一次 `/api/pg/derive/pg` 的 `routes_token`。切換已核對的候選保留兩個憑證，切勿用 `/api/collector/routes` 的憑證代替。新增的 pending 不會併入本批，已預覽資料或目的地變更時回 409，需重新核對。KIS 回應的預覽過期與下表中的 Gateway 建點衝突屬不同階段。

```
CSV 檔案
  │ ① POST /api/csv/upload         → 記憶體解析 → data/csv_uploads/{upload_id}.json
  ▼
upload_id
  │ ② POST /api/pg/staging/import  → 寫入暫存表 scada_tag_config
  ▼
暫存表（三個主狀態 tb_status / pg_status / scale_status，另有 formal_status / collector_status）
  ├─ ③ /api/kw/derive（預覽）  → /api/kw/execute      建 Kepware group+tag → tb_status=done
  ├─ ④ /api/pg/derive/pg（預覽）→ /api/pg/execute/pg   寫 PG 正式表 + Collector → pg_status=done
  └─ ⑤ /api/pg/derive/scale（預覽）→ /api/pg/execute/scale  設 Kepware Scale → scale_status=done
  ▼
⑥ POST /api/collector/routes → 核對待辦 → POST /api/collector/reload → 成功後結清確認過的事件
```

**三個狀態欄彼此獨立、沒有前後 gating**——程式不會阻止在未建點（`tb_status=pending`）時直接跑 Step 4 或 5，順序由使用者/呼叫端自行保證。<br>（Step 5 推導會回傳 `not_built_count` 並在畫面提示，但**刻意不阻擋**，因為「Kepware 上已手動建好點位」是合法用法。）

### 同步 vs 背景任務（呼叫端最容易誤判之處）

| 端點 | 型態 | 回傳 |
|------|------|------|
| `/api/csv/upload`、`/api/pg/staging/import` | 同步 | 最終結果 |
| 三支 `derive`（`/api/kw/derive`、`/api/pg/derive/pg`、`/api/pg/derive/scale`） | 同步 | 預覽資料，**不寫入任何地方** |
| **`/api/kw/execute`** | **背景任務** | `{task_id}` ← 必須輪詢 |
| `/api/pg/execute/pg` | **同步** | 最終結果（**只有這支 execute 是同步的**） |
| **`/api/pg/execute/scale`** | **背景任務** | `{task_id}` ← 必須輪詢 |
| **`/api/kw/delete-batch`** | **背景任務** | `{task_id}` ← 必須輪詢 |

背景任務一律輪詢 `GET /api/tasks/{task_id}`（`main.py:828`）直到 `done:true`，再讀 `summary`（含 `success`/`fail`/`errors`）。**HTTP 200 只代表任務已建立，不代表已執行完成。**

---

## ① CSV 上傳 `POST /api/csv/upload`

`main.py:715` · 權限 **admin / operator** · `multipart/form-data`

| 環節 | 行為 |
|------|------|
| 大小上限 | `CSV_UPLOAD_MAX_BYTES`（預設 10MB），超過 → 400 |
| 編碼偵測 | 依序 `utf-8-sig` → `utf-8` → `big5` → `gb2312`，第一個能解析且有表頭者採用；全失敗 → 400 |
| 筆數上限 | `CSV_UPLOAD_MAX_ROWS`（預設 50000），超過 → 400 |
| 清理 | 表頭與每欄值皆 `strip()`；濾掉空白表頭；**整列全空則丟棄** |
| 落地 | `data/csv_uploads/{upload_id}.json`（`upload_id` = 8 字元 hex），撐過重啟；超過 `CSV_UPLOAD_CLEANUP_DAYS`（預設 30 天）由每週一 3AM 排程刪除 |

**回傳**：`upload_id`、`headers`、`preview`（前 10 筆）、`total_rows`、`filename`、`unique_types`（不重複的 `type` 值）、`duplicate_names`（CSV 內部 `name` 重複清單）。

> 此步驟**只解析、不驗證欄位齊全度**——缺 `io_address` 之類不會有任何警告。存的是**原始 CSV 欄位**，尚未對應 DB 欄位。Kepware 批次刪除也共用這份檔案。

---

## ② 匯入暫存表 `POST /api/pg/staging/import`

`main.py:1215` → `import_staging`（`pg_client.py:184`）· 權限 **admin / operator**

### 欄位對映（表頭比對**不分大小寫**，`_row_get_ci` @ `pg_client.py:1364`）

| 暫存表欄位 | 接受的 CSV 表頭（任一，忽略大小寫與前後空白） | 轉換 |
|-----------|--------------------------------------------|------|
| `tag_name` | `tag_name` / `Tag Name` | **空值 → 整列跳過並計入 skipped** |
| `site` | `site` / `Site` | strip |
| `system_code` | `system_code` / `System` | strip |
| `scada_node_name` | `scada_node_name` / `SCADA Node Name` | strip |
| `io_device` | `io_device` / `I/O DEVICE` | strip |
| `io_address` | `io_address` / `I/O ADDRESS` | strip |
| `scale_enabled` | `scale_enabled` / `SCALE Enabled` | `_parse_bool`：`true/1/yes/on/enabled` 為真 |
| `raw_low` / `raw_high` | `raw_low`·`Raw Low` / `raw_high`·`Raw High` | `_parse_num`：空或非數字 → **NULL** |
| `scaled_low` / `scaled_high` | 同上規則 | 同上 |
| `description` | `description` / `Description` | strip |
| `project_name` | `project_name` / `專案名稱` | strip（**僅存暫存表，不進正式表**） |
| `data_owner` | `data_owner` / `DataOwner` | strip |
| `device_profile` | `device_profile` | strip |
| `scan_group` | `scan_group` / `Scan Group` | strip |
| `unit` | `unit` / `單位` | strip |

> 2026-07 修正前此處為**大小寫敏感的精確比對**，表頭變體（如 `I/O Address`）會被靜默對成空字串——這是 address 空白髒資料事故的第一因。

### 寫入行為（核對重點）

- `INSERT ... ON CONFLICT (tag_name) DO NOTHING`（`pg_client.py:239`）——**純新增、永不更新**
- `tag_name` 已存在 → 跳過並計入 skipped，**新 CSV 的內容不會覆蓋既有暫存資料**
- 回傳含 `message`：`skipped > 0` 時明示「既有資料內容不會被更新，如需修正請先刪除該批暫存資料後重新匯入」（前端 Step 1 以警示底色顯示）
- 整批 `execute_values` 一次送出；整批失敗（表結構/型別問題）→ 拋錯 rollback，`errors` 記一筆 `BULK_INSERT`
- `skipped` = 空 `tag_name` 列 + 被衝突丟棄的列（含**同批內重複**）

> ⚠️ **`scada_tag_config` 必須預先存在於 DB**——程式沒有 `CREATE TABLE`，只 `ALTER` 補欄位
> （`_ensure_extra_columns` @ `pg_client.py:129`：`scale_status`、`scan_group`，以及 `kw_channel`+`kw_device`+`kw_tag_groups` 三欄一起加，
> 由「是否存在 `kw_channel`」單一條件把關）。需要 `tag_name` 的 UNIQUE 約束，否則 ON CONFLICT 無法運作。
>
> ⚠️ **這些 ALTER 只在 `test_connection()` 內執行**（`pg_client.py:172`），而 `test_connection` 只有 `GET /api/pg/test` 會呼叫。
> 網頁登入時前端會自動打這支（Phase 1 加的），所以網頁使用者不會遇到問題；但**純 API 呼叫端若從未打過 `/api/pg/test`，
> 這些欄位永遠不會被建立**。**已於 commit 726fc48 修正**：改為啟動時亦執行一次（見待確認 #11）。

**三個狀態欄**：值域 `{pending, done, skip}`，預設 `pending`（`update_staging_status` @ `pg_client.py:330`）。

---

## 推導核心 `_derive_base_fields`（`pg_client.py:1264`）

模組級共用函式，Step 3/4/5 三個 `derive_*` 各自對每列呼叫一次。`tag_name` 為空 → 回 `None`（該列略過）。
`parts = tag_name.split("_")`。快取由 `_load_derive_caches` 提供：`devices`（`device_config`，key = `device_name`）、`profiles`（`tb_device_profile`，key = `name`）、`locations`（`location_config` 原始 list）。

| 推導欄位 | 規則（依序 fallback） |
|---------|---------------------|
| `site_prefix` | `parts[0]` |
| `floor` | `parts[1]`；**`BF`（不分大小寫）→ 正規化為 `B1F`** |
| `system` | CSV `system_code` → 否則 `parts[2]` |
| `driver_type` | `_resolve_driver_type`（`pg_client.py:1338`）：先用 `io_device` 查 `device_config` → 查不到則關鍵字判斷（`OPC_UA`/`OPCUA`→`OPC_UA`；`OPC`/`IGS`→`OPC`；`IFIX`→`IFIX`）→ 都不中則原值 |
| `nodename` | `scada_node_name` **去除所有 `_`** → 否則 `site + system_code`（直接串接無分隔）→ 否則 `site_prefix + system` |
| `matched_loc` | `location_config` 中第一個 `site` 等於本列 `site` 者 → 提供 `zone`、`bu` |
| **`tb_type`**（= Kepware DeviceProfile） | ① CSV `device_profile` 有值就用 → ② `driver_type` 為 IFIX：`{nodename}-{zone}-{site_prefix}-{system}` → ③ 其他：`{nodename}-{system}-{floor}-{system}` |
| `channel_name` / `device_name` / `tag_groups` | `tb_type.split("-")` → `tp[0]` / `tp[1]` / `".".join(tp[2:])` |
| 建點 `address` | OPC、OPC-UA、IGS 使用 `ns=2;s={io_address}`。已含前綴時直接沿用，空值不補。建點路徑分欄傳送。IFIX-OPC 暫按 IFIX 處理，使用原始感測器地址，待現場核對。 |
| `profile_exists` | `tb_type` 是否存在於 `tb_device_profile` |
| `tabname` | 該 profile 的 `description` |

> 範例：`tb_type = K8CHS-CHS-2F-CHS` → channel `K8CHS`、device `CHS`、tag_groups `2F.CHS`

---

## ③ Kepware 建點

### 3-0. Gateway 與結構同步（前置）

- Gateway 存於 DB `kepware_gateway`：`id, name(UNIQUE), url, username, password_enc(Fernet), verify_ssl, zone, is_default`
- 密碼以 `KW_ENCRYPT_KEY` 經 SHA-256 → Fernet 加密；解密失敗（金鑰變更）由 `_decrypt_gw_password` 轉成 **400 清楚訊息**而非 opaque 500
- `get_gateways` 不回傳 `password_enc`；`is_default` 唯一（create/update 前先清空其他）
- 憑證解析 `_resolve_gw_credentials`：帶 `gateway_id` 用 DB 的，否則用手動 `kw_gw_url/username/password`
- `POST /api/kw/gateways/{id}/sync` 先登入，讀取 Channel、Device、群組的 `data[].common.ALLTYPES_NAME`，逐層用 `parent_group` 讀取子群組。全部完成才在同一筆交易取代該台快取。回應包含計數及 `channel_names`，用「查看 Channel 清單」核對。升級後請重新同步每台，以清除舊版錯存的 data、message、success。
- WebUI 與 Collector 用 `B1F.WWWT`，Gateway 的獨立群組欄位使用 `B1F/WWWT`。Scale 使用完整的句點式 tag_name，維持原格式。

### 3-1. 推導預覽 `POST /api/kw/derive`（`main.py:1450`）

`derive_kw_fields`（`pg_client.py:1114`）在 base 之上處理**手動覆寫**：

```
channel_name = kw_channel     or base.channel_name
device_name  = kw_device      or base.device_name
tag_groups   = kw_tag_groups（非 None 就用，含空字串）or base.tag_groups
overridden   = 上述任一與 base 推導值不同
```

覆寫值由 Step 3 畫面編輯後按「儲存覆寫」寫入暫存表（`POST /api/pg/staging/kw-override` @ `main.py:1244`；前端只送出**有變更**的列）。

每列附 `validation`（比對 `kepware_structure`）：帶 `gateway_id` 時對該台驗證；沒帶（自動模式）時每列對自己 `route.gateway_id` 那台驗證（無法判斷所屬 Gateway 的列不附，每台 Gateway 每個請求只讀一次）。計算方式：

```
ch_exists  = ch in structure
dev_exists = ch_exists and dev in structure[ch]
grp_exists = dev_exists and grp in structure[ch][dev]
group_exists      = grp_exists if grp else True
group_auto_create = dev_exists and not grp_exists and bool(grp)
```

| 畫面標記 | 條件 | 執行時行為 |
|---------|------|-----------|
| **✓** | channel + device + group 都存在 | 執行時再確認群組後建 tag |
| **+G** | channel+device 存在、group 不存在 | **執行時自動建立 group** |
| **▲** | channel 或 device 不存在 | **不會自動建立**，須先在 Kepware 手動建好，否則建 tag 失敗 |

### 3-2. 執行建點 `POST /api/kw/execute`（`main.py:1505`）· **背景任務**

**同步階段**（可立即回饋錯誤）：撈 `tb_status=pending` 全部（`page_size=None`，**無 9999 截斷**）→ 依 `ids` 篩選 → 安全鎖批次上限（超過 **422**）→ `derive_kw_fields` → 核對預覽 → 依 `gateway_id`／`kw_gw_url` 決定 Gateway（自動／指定／手動，自動模式逐列依 channel 路由，無法判斷的列**不送出**）→ 解析各台憑證 → 建立 Task → 同步加入各台 Gateway 的佇列（佇列已滿 **429**）→ 啟動背景執行。無資料 → **400**。同一台忙碌時**排隊而不是 409**。

**背景階段**（每台 Gateway 各一條執行緒，輪到自己那台時才開始；排隊的任務用**送出當下的推導快照**，不重新推導）：
0. **輪到時重新檢查** `tb_status`：已不是 `pending` 的列（被排在前面的任務處理過）略過、不呼叫 Kepware（計入 skip）
1. 登入 Gateway（失敗 → 這台待處理的列全數標記失敗並結束）
2. **確認每條群組路徑**。依 `(channel, device, group)` 去重，`ensure_tag_groups` 直接查詢 Gateway。以 `6F.HVAC` 為例，先確認根層的 `6F`，再用 `parent_group=6F` 查詢 `HVAC`。只建立缺少的群組，建立成功或遇 409 衝突都需回查。無法確認時，該路徑各列記為失敗並保留 `pending`，其餘路徑繼續。已確認的路徑補入該台已同步裝置的快取，沿用完整同步的時間。
3. 無群組或已確認完整路徑的點位，逐筆 `create_tag` → `POST /api/config/tags`。

| 結果 | 處理 |
|------|------|
| 成功 | 計入 success_ids |
| **新增 Tag 衝突** | 直接 409、Gateway 明確包裝的新增 Tag 409 或回傳 already_exists，均停止該台本批後續建點。衝突點計失敗並保留 pending，後續未送出筆數見 `summary.conflicts[].remaining`。其他台繼續。請工程師核對路徑與感測器地址。 |
| HTTP 429 | 依回應 `Retry-After` 退避重試，最多 3 次 |
| 其他 | 計入 fail，`errors` 記 `{name, reason}` |

4. `success_ids` → `tb_status=done`（失敗者維持 `pending`，可重跑；**取消或例外時也在 `finally` 寫回**，已成功的列不會丟失）
5. 寫 `activity_log`（action `execute_tb`，每台 Gateway 一筆）+ 操作歷史

可隨時 `POST /api/tasks/{task_id}/cancel`：排隊中立刻離開佇列，執行中做完目前這一筆就停（所有等待可被打斷）。

**送往 Kepware 的 payload**：
```json
{ "channel_name": "...", "device_name": "...",
  "tag": { "name": "<tag_name>", "data_type": 0,
           "address": "<僅在非空時才帶此 key>",
           "description": "..." },
  "tag_group": "<僅在非空時才帶>" }
```

> ⚠️ **`address` 為空時 `main.py` 的 `or None` 會讓這個 key 完全不出現在 payload**——Kepware 照樣建出 tag 並回 200，但該 tag **沒綁定任何 I/O 位址（空殼 tag）**，後續 Scale 也會「成功但看不到效果」。這是 2026-07 事故的直接成因。
> `data_type` 固定送 `0`（`create_tag` 預設值），未依實際點位型別調整。

---

## ④ TagSystem 與 Collector 點位同步 `POST /api/pg/execute/pg`

### 4-1. 推導 `PGClient.derive_pg_fields`

| 正式表欄位 | 來源 |
|-----------|------|
| `tagname` | `base.tag_name` |
| `description` | 暫存表 `description` |
| **`node_name`** | 暫存表 **`scada_node_name` 原值**（實際資料無底線，與推導值相同——見「已確認不成立」#4） |
| `driver_type` | `base.driver_type` |
| **`address`** | 暫存表 **`io_address` 原值**（**刻意**不帶 `ns=2;s=` 前綴，見下方「已確認為刻意設計」） |
| `tabname` → 寫入欄位 `tablename` | 使用 `tb_device_profile.description` 的表名原文，包含已指定的 Schema。查無對照即阻擋，僅啟用 TagSystem 時亦同 |
| `zone` / `bu` | `location_config` 比對結果 |
| `site` | 暫存表 `site` 原值 |
| `floor` / `system` | `base.floor` / `base.system` |
| `owner` | 暫存表 `data_owner` |
| `department` | 用 `data_owner` 查 `ownership_config` |
| `data_type` | **固定字串 `"float"`** |

**表名與 Job 核對**　`app/pg_sync.py` 在推導及執行時都呼叫 `app/table_mapping.py` 的 `plan`。將各列 `mapping_key` 連到 `mapping_groups`。以不區分大小寫的 Profile 表名分組，缺對照者按 Profile 列出。`unmapped_count` 只計算缺少表名對照的點位，仍須查看其餘組別的 `warning`。

1. 核對 TagSystem 管理資料。查無對照時先到設定補齊 Profile，請勿以 BU、Zone 或手動輸入的臨時表名替代。
2. 啟用 Collector 時以基礎表名批次查詢外部 `table_endpoint_map`。假設 Profile 為 `Zone6_K61_PMS`，外部對照為 `zone6_k61_pms` 與 `FACTORY.ZONE6_K61_PMS`，前者產生 PostgreSQL 候選 `Zone6_K61_PMS`，後者產生 Oracle 候選 `FACTORY.ZONE6_K61_PMS`。若 Profile 已指定 `FACTORY.Zone6_K61_PMS`，只能選該完整名，正式表仍使用 Profile 原文。
3. 兩種 Job 共用 Collector `tags`。`db_type=auto` 依表名格式判定目的地，明確指定 `postgresql` 或 `oracle` 時須匹配。未對應、對照含多餘空白、格式錯誤、同完整名對應多個 Endpoint、同批 Endpoint 混用兩種資料庫或無啟用中的 Primary，均會阻擋整批。不可剔除異常候選後自動改投其他 Job。
4. 唯一有效的候選自動帶入，多個候選時由工程師整組選一個。跨 Profile、跨 Schema 組若基礎表名相同，本批仍只能選同一個目的地。僅更新預覽的點位，沒有雙寫或全表搬移。移轉既有訂閱時確認 `previous_target` 的路由仍可解析。
5. 執行前核對兩個預覽憑證與完整 ID 集合。候選、對應 Job 版本、原訂閱或推導欄位變更時請重新推導。目標表不在候選、群組無效或 Job 地址缺失時，先修正再寫入。

### 4-2. 寫正式表 `PGClient.import_formal`

- `_ensure_formal_table`：`CREATE TABLE IF NOT EXISTS tags` + 同步 `tag_id` sequence（避免衝突）+ 補 `system` 欄位
- 逐筆 `INSERT ... ON CONFLICT (tagname) DO UPDATE`（**會更新**，與暫存表的 DO NOTHING 相反），更新除 `tagname`/`created_date` 外所有欄 + `updated_date=NOW()`
- `tagname` 空 → 跳過計入 skipped
- 先 SELECT 本批已存在的 tagname，記錄 `new_tagnames`，供辨識本次新增的列
- **正式表沒有 `project_name` 欄位**——該欄只存在暫存表

### 4-3. 寫 Collector（僅當 `COLLECTOR_DB_DATABASE` 有設）

Collector 是**同主機、不同 database**。排除正式表已出錯的 tagname 後，逐筆寫入 `PGClient.import_collector_tags`。

| Collector 欄位 | 來源 |
|---------------|------|
| `tagname` | 同正式表 |
| `tag_address` | `ns=2;s={channel}.{device}.{tag_groups}.{tag_name}`，套用已儲存的建點路徑覆寫，略過空群組 |
| `scan_group` | 手動選擇 → CSV → 既有 Job → 預設 `high_freq`。另可選 `low_freq` |
| `unit` | 手動填寫 → CSV → 既有 Job → `collector_unit_map` 的 Tag 關鍵字對照。未命中可留空 |
| `description` | 暫存表描述 |
| `enable` | 固定 `True`，但**依 `information_schema` 查到的實際欄位型別轉換**（`smallint` → `1`/`0`；`boolean` → 原樣） |
| `target_table` | 使用整組選定的 `options[].target_table`，PG 用裸名，Oracle 用含 Schema 完整表名 |

- `INSERT ... ON CONFLICT (tagname) DO UPDATE`
- **逐筆 SAVEPOINT**：單筆失敗只回滾該筆，不會造成 `current transaction is aborted` 連環失敗
- 表若由外部系統預先建立，`CREATE TABLE IF NOT EXISTS` **不生效**——這正是 `enable` 需依實際型別轉換的原因（正式環境為 `smallint`）

### 4-4. 部分失敗與續作

| 情況 | `formal_status` | `collector_status` | `pg_status` | 下一步 |
|---|---|---|---|---|
| 正式表單筆失敗 | failed | pending | pending | 修正並重新推導，這筆不送 Collector |
| 正式表成功，訂閱失敗 | done | failed | pending | 重新推導並核對正式表內容，無變更時只重試 Collector |
| 兩庫都成功 | done | done | done | 查看 Step 6 的重載待辦 |
| 只寫正式表且完成 | done | skip | done | 無本批重載待辦 |
| 升級前已完成的點 | done | unknown | done | 不推測舊訂閱狀態，也不補發待辦 |

- API 同步回傳。HTTP 200 仍要看 `errors` 與 `collector_errors`。`formal_reused` 顯示沿用筆數。續作會比對正式表的實際值，內容改變或已刪除時重新寫入。
- 正式表交易失敗時停止，不再寫入 Collector。Collector 整批未確認時可回 500，保留成功的 TagSystem 列。兩庫各自提交，若在提交與進度回寫之間中斷，人工核對兩庫及原、新 Job 的重載狀態後重新推導。
- 本次 Collector 完成的列按 Job、Endpoint 和目標表記錄待辦。若轉到另一支 Job，原訂閱所屬的 Job 也須重載。`collector_targets` 僅統計本次成功訂閱的表名，不等於全部待辦。
- 主庫啟動遷移 `003_collector_job_db_type.sql` 及 `004_pg_sync.sql` 提供 Job 類型、兩庫進度欄位和 `collector_reload_pending`。不修改外部的 `table_endpoint_map`。

---

## ⑤ Kepware Scale `POST /api/pg/execute/scale`（`main.py:1774`）· **背景任務**

### 5-1. 推導 `derive_scale_fields`（`pg_client.py:1213`）

網頁預覽和執行均帶 `enabled_only=true`，在推導與路由前排除未啟用的點。這些點在暫存表的狀態保持原樣。直接呼叫 API 時，省略該參數仍沿用既有 skip 流程。

| 欄位 | 規則 |
|------|------|
| `full_tag_name` | `{base.tag_groups}.{tag_name}`；`tag_groups` 空則只有 `tag_name` |
| `channel_name` / `device_name` | **`base` 推導值**（**已修正**：與 `derive_kw_fields` 一致讀取 `kw_channel`/`kw_device` 覆寫值） |
| `data_type` | **固定 `8`**（Kepware Double） |
| `scaling_type` | `scale_enabled` 為真 **且** `raw_low`/`raw_high`/`scaled_low`/`scaled_high` **四個都非 NULL** → `1`（Linear）；否則 `0`（無） |
| Linear 才附帶 | `scaling_raw_low/high`、`scaling_scaled_low/high`（轉 float）、`scaling_clamp_low/high` **固定 `False`**、`scaling_scaled_data_type` **固定 `8`** |

> **從不送 `scaling_units`**。

### 5-2. 執行

**同步階段**：撈 `scale_status=pending` → 篩 `ids` → 推導。無資料 / 推導後空清單 → **400**。
**背景階段**：登入 Gateway → 逐筆 `set_tag_scaling`（`kw_gw_client.py:233`，`PUT /api/config/tags`）→ 節流 + 429 退避 → `success_ids` 標 `scale_status=done` → 寫 `activity_log`（`execute_scale`）。

> Scale 是 **PUT（更新語意）**——tag 必須已存在於 Kepware（Step 3 完成）才有意義。

---

## ⑥ Collector Reload

- `GET /api/collector/test`：連 Collector DB 回 `version()`
- WebUI 主庫 `collector_job` 儲存各支 Job 設定，Token 使用 `KW_ENCRYPT_KEY` 加密。管理員維護，operator 也能查詢和重載。
- `target_table` → Collector DB 唯讀 `table_endpoint_map` → `endpoint_id` → 啟用中的 Primary Job。表名只在查詢時忽略大小寫，無法唯一對應時提示。Endpoint ID 取自各支 Job 的 .env，與 Gateway 主鍵分開。
- `POST /api/collector/routes` 傳入 `{"targets":[]}` 即可查主庫共用待辦，涵蓋其他操作人員及不同批次。`pending_targets` 依完整表名累計異動點次。路由已改指其他 Endpoint 或 Job 時保留待辦並列在 `pending_warnings`，先請管理員核對。重新整理網頁、清空暫存或刪除 Job 設定都不清除待辦。
- Step 6 核對各 Job 後逐支手動重載。以 `pending_versions` 中該 Job 的值作為 `pending_version`。清單已改變回 409，請刷新並重新確認。成功只結清送出前核對的事件，期間新增的仍待處理。失敗可單獨重試。省略待辦憑證仍可手動 Reload，但不結清待辦。
- 「設定 → Collector Job 管理」的「測試 Reload」會在確認後重載指定 Primary 的全部訂閱。測試與同步下架不結清 Step 6 待辦，管理頁測試也不推進下架。
- `COLLECTOR_USE_PROXY=false` 預設直連。需要代理時設為 true，搭配部署環境的 Proxy 與 NO_PROXY。管理員在「操作日誌 → 只看 Reload」核對來源與實際選用的 DIRECT 或 PROXY。
- `POST /api/collector/reload` 帶 job_id、revision，後端向選定的 Job POST，使用 X-Reload-Token，無 body，逾時 30 秒。結果寫入操作日誌。上游失敗回 502 並附原始 HTTP 狀態碼，完整規格見 [API_SCHEMA](../API_SCHEMA.md)。

---

## 批次下架

- 使用原始 Tag Name 和 Kepware 路徑，接受 `Channel.Device.Group` 或舊連字號格式。預演會核對 Collector 的完整 `tag_address`、`target_table`、Endpoint、Primary Job 與正式表的資料列版本。WebUI 會略過兩庫都無資料且沒有續作紀錄的點位。
- 預演會查同名正式列的 Site 與 Zone。Channel 重名時用 Site、其次 Zone 對應到候選台，無法確認時停止。操作人員確認後，所有相關 Gateway 要先讀回各點且名稱相符，整批通過後才刪除 Collector DB 的 `tags` 訂閱。交易提交後按 Job 合併 Reload，再刪除對應的 Kepware Tag，最後刪除 PG 正式表的原始資料列。保留暫存列及歷史採集值。
- **最後一筆訂閱保護**　預演與解除訂閱前按 Endpoint 核對，排除本批將移除的點後，每個受影響的 Endpoint 須至少保留一個啟用點位。正式刪除交易按固定順序取得 Endpoint 鎖並鎖住保留列。若清單會變空，Reload 可能保留舊 Session，整批停止，請管理員先確認停用及解除訂閱方式。
- 主庫 `tag_delete_pending` 記錄下一個步驟。取消無法撤銷已提交的資料庫變動，已移除的訂閱仍會觸發 Reload。失敗或中斷後重新上傳原檔、預演及確認。等待下架期間禁止用相同 Tag 重新建點或寫入正式表。
- Reload 失敗時該 Job 的 Kepware 點與正式列保留。若只剩正式表清除失敗，續作不呼叫 Reload 或 Kepware。已重新建立的訂閱、正式資料版本或 Endpoint 與紀錄不符時停止，需人工核對。詳見 [API 契約](../API_SCHEMA.md)。

---

## 限速與節流（Step 3 / 5 / 批次刪除共用）

Kepware API Gateway 端限速為**滑動視窗 60 次/分鐘**（per `IP + 帳號 + 路徑`）。建點、Scale、刪除**都打 `/api/config/tags`，共用同一個額度桶**——同時執行多個任務會互相吃額度。

| 參數 | 預設 | 說明 |
|------|------|------|
| `delay` | **1.1** 秒/筆 | ≈ 每分鐘 48 筆，低於 60 上限留餘裕（先前預設 0.2 秒 ≈ 260 筆/分，第 60 筆必撞） |
| `batch_size` | 50 | 每 N 筆額外暫停 |
| `batch_pause` | 5.0 秒 | 批次暫停；亦為 429 無 `Retry-After` 時的 fallback |
| 429 退避 | 最多 3 次 | 優先讀回應 `Retry-After` → 其次 body `retry_after` → 最後 `batch_pause`，上限 120 秒 |

每筆之後 `sleep(delay + rand(0.01, 0.05))`；每 `batch_size` 筆額外 `sleep(batch_pause)`。
**同一 Gateway 同一時間只跑一個任務**（`app/gateway_queue.py` 的每台 FIFO 佇列；舊版為「沒有跨任務鎖」，後來曾改為 409 拒絕，現為排隊）；不同 Gateway 互相並行。等待（逐筆 delay、批次暫停、429 退避）皆可被取消打斷。

---

## 待確認事項

### ✅ 已修正（commit `726fc48`，2026-07-26）

| # | 問題 | 修法 |
|---|------|------|
| **1** | `derive_scale_fields` 不吃 `kw_channel`/`kw_device`/`kw_tag_groups` 覆寫，導致 Step 3 建在 A 路徑、Step 5 卻對 B 路徑設定 | 比照 `derive_kw_fields` 讀取覆寫值，`full_tag_name` 亦改用覆寫後的 `tag_groups` |
| **2** | `scale_enabled=true` 但範圍值缺任一 → 靜默降級 `scaling_type=0` 且照樣計為成功 | 該筆帶 `scale_error` 說明缺哪些欄位；執行時直接記為失敗、不呼叫 Kepware、不進 `success_ids`（`scale_status` 維持 pending 可重跑）。前端 Step 5 預覽以三態 pill／淡紅底列／總計橫幅呈現。<br>**`scale_enabled` 為 falsy 走 `scaling_type=0` 是既有正確設計，維持不變** |
| **3** | `import_formal` 逐筆 try/except 沒有 SAVEPOINT | 逐筆加 SAVEPOINT（作法與 `import_collector_tags` 一致） |
| **11** | schema 遷移只在 `test_connection()` 內執行 | 新增冪等的 `PGClient.ensure_schema()`，並在 `on_startup` 中以 try/except 呼叫；`test_connection` 亦改為呼叫它 |

### ✅ 已確認不成立

| # | 項目 | 結論 |
|---|------|------|
| **4** | 正式表 `node_name` 用原值 vs 推導的去底線版 | **實際資料的 `scada_node_name` 不含底線**（2026-07-26 使用者以 SQL 確認查無結果），兩者永遠相同，無分歧。底線移除本身是為配合 Kepware channel 命名規則的刻意設計 |
| **9** | 暫存表 `ON CONFLICT DO NOTHING`（永不更新） | **維持現狀**（2026-07-26 使用者決定）。Step 3 網頁已可手動編輯 Channel/Device/Groups 覆寫後寫入，不必重新上傳 CSV；且已加警示 message 讓跳過行為可見 |

### ✅ 已修正（第二批，commit `262f648`，2026-07-26）

| # | 問題 | 修法 |
|---|------|------|
| **8** | 三個狀態欄無前後 gating，未建點就跑 Step 5 必然失敗卻無從得知 | `/api/pg/derive/scale` 回傳 `not_built_count`（`tb_status != done` 的筆數），前端 Step 5 顯示橘色提示橫幅。**刻意只提示不阻擋**——「Kepware 上已手動建好點位、只想補設定」是合法用法 |
| **10** | 無跨任務鎖，同一 Gateway 併發任務疊加消耗限速額度 | 以 `gateway_id`（無則 URL）為 key 的記憶體鎖，三個寫入端點搶不到即回 **409** 並附上佔用中的 `task_id` 供輪詢。三個背景函式整個主體包 `try/finally` 釋放，確保崩潰不會讓 Gateway 永久卡死；只有持有者能釋放。<br>**（2026-11 已被取代）** 改為每台 Gateway 一條 FIFO 佇列（`gateway_queue.py`）：同一台忙碌時**排隊**（回應 `queued: true`）而非 409，可取消，並加上批次點數／佇列深度安全鎖（422／429）；詳見 `API_SCHEMA.md` 與 `CLAUDE.md` |

### ✅ 已修正（第三批，commit `5392d00`，2026-07-26）

| # | 問題 | 修法 |
|---|------|------|
| **6** | Kepware `data_type` 兩階段不一致：建點時未傳 → 用預設 `0`；Scale 時寫死 `8`。導致「有跑 Step 5 的點為 `8`、沒跑的停在 `0`」 | 改為「**預設 Float(8) + 例外手動覆寫**」，複用既有覆寫機制：暫存表新增 `kw_data_type`（nullable，NULL=未覆寫）、`_resolve_kw_data_type()` 集中解析、`create_tag` 明確傳入、Step 3 UI 新增 Data Type 下拉。<br>**`data_type` 與 `scale_enabled` 無關**——不需要 Scale 的點一樣要有正確型別。<br>**`scaling_scaled_data_type` 維持固定 8**——那是縮放「輸出值」的型別，與 tag 本身型別是兩個概念。<br>使用者確認 enum：`1=Boolean, 2=Char, 3=Byte, 4=Short, 5=Word, 6=Long, 7=DWord, 8=Float, 9=Double, 10=String, 11=BCD, 12=LBCD, 13=Date, 14=LLong, 15=QWord` |
| — | （效能）`scale_enabled=false` 的點在 Step 5 仍會呼叫一次 Kepware Scale API（送 `scaling_type=0`），浪費限速額度 | Step 5 直接跳過不呼叫，`scale_status` 標記為 `skip`，並確實回報 skip 數（先前 `push_complete` 寫死 0） |

### ✅ 已確認無需求

| # | 項目 | 結論 |
|---|------|------|
| **7** | `scaling_clamp_low/high` 固定 `False`；從不送 `scaling_units` | **目前系統無此需求**（2026-07-26 使用者確認）。若日後需要再實作 |

> 編號 #5 已移至下方「已確認為刻意設計」，編號保留不重排以維持既有引用。

---

## 已確認為刻意設計（非問題，勿再標記）

| 項目 | 說明 |
|------|------|
| 三處地址 | 正式表存原始 I/O ADDRESS。OPC 建點只在 I/O ADDRESS 前補 `ns=2;s=`。Job 地址則使用 `ns=2;s=` 加上 Kepware 建點路徑與 Tag Name。見 [K61 範例](HANDOFF.md)。 |

---

## 相關環境變數

| 變數 | 預設 | 用途 |
|------|------|------|
| `PG_HOST` / `PG_PORT` / `PG_DATABASE` / `PG_USER` / `PG_PASSWORD` | localhost / 5432 / — | 主資料庫 |
| `PG_CONNECT_TIMEOUT` | 10 | 連線逾時（避免 PG 不可達時卡住 thread） |
| `COLLECTOR_DB_DATABASE` | 空則**跳過** Collector 寫入 | Collector DB 名稱（同主機） |
| `COLLECTOR_RELOAD_URL` / `COLLECTOR_RELOAD_TOKEN` | — | 僅供無 Job 設定時手動重載單機 |
| `KW_ENCRYPT_KEY` | 內建不安全預設值（僅警告） | Gateway 密碼 Fernet 金鑰，**正式環境務必設定**；變更後既有密碼需重新輸入 |
| `KW_GW_VERIFY_SSL` / `KW_GW_CA_BUNDLE` / `KW_GW_USE_PROXY` | true / — / false | Gateway SSL 與 Proxy 全域預設（個別 gateway 的 `verify_ssl` 可覆蓋） |
| `CSV_UPLOAD_MAX_BYTES` / `CSV_UPLOAD_MAX_ROWS` / `CSV_UPLOAD_CLEANUP_DAYS` | 10485760 / 50000 / 30 | CSV 上傳限制與暫存檔清理 |
| `JWT_SECRET_KEY` / `JWT_EXPIRE_HOURS` | 隨機產生（警告）/ 24 | 登入 Token，**正式環境務必設定固定值**否則重啟即全部登出 |
| `ADMIN_USERNAME` / `ADMIN_PASSWORD` | admin / admin | 初始管理員（僅在無任何使用者時建立一次） |
| `LOG_CLEANUP_DAYS` | 7 | 操作日誌保留天數 |

> 所有數值型環境變數在 `.env` 寫成 `KEY=`（空值）時，均已處理為「視為未設定、套用預設」。

---

*文件基準 commit `0c11094`（2026-07-20）。*
