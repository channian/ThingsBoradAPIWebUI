---
name: interactive-system-guide
description: 根據現有系統的原始碼、實際操作畫面和交接資料，建立或更新繁體中文的互動式 HTML 使用者手冊、可搜尋的疑難排解與可匯出 SVG 的系統架構圖。適用於離線文件、操作訓練、版本交接和發版前核對。
---

# 互動式系統手冊

交付可直接用瀏覽器閱讀的單一 HTML，以及可繼續維護的內容檔。讀者不需 Python、網路或應用程式帳號即可看文件。需要獨立架構圖時同步輸出 SVG。

## 先確認系統現況

1. 讀取專案指引、交接文件、版本和本次變更。若已有 `docs/guide/content.json`，沿用章節代號與舊資料，逐項更新。首次建立可參照 [通用範例](assets/example.json)。
2. 從使用者入口追到實際處理函式、權限、儲存位置和外部服務。對照介面按鈕文字、預設值、測試與錯誤回應。來源不一致時列出待驗證事項。不要宣稱未執行過的現場測試成功。
3. 按讀者的任務整理章節。各流程寫出進入位置、必要角色、操作順序、範圍、完成判據與出錯後的安全處置。清楚標示預演與正式執行的差異、無法復原的動作和中途停止後的狀態。
4. 針對實際症狀或錯誤代碼編寫疑難排解。先說明已知影響，再由唯讀檢查開始，說明何時可以重試、何時應停止及向管理員提供哪些去識別資訊。每一題連回相關章節。
5. 架構圖依實際責任劃分節點。每條箭頭標明方向與動作，區分控制請求、資料讀寫和不同角色的服務。依使用情境建立流程篩選，並用文字說明順序。針對使用者最容易混淆的兩條路徑各準備實例。
6. 圖片使用有權使用的測試畫面，優先在隔離環境以模擬服務和示範資料擷取。勿為了補寫文件對正式環境執行寫入、刪除或重載。不可夾帶憑證、真實連線設定或個資。沒有安全畫面時可使用表格或步驟，說明限制。CSV 使用無副作用的示範值，排除試算表公式。

## 編寫資料

內容採 UTF-8 JSON。從範例複製資料結構到目標專案，保留通用範例。圖片放在內容檔同層的 `images/` 目錄。把版本依據和取圖方式寫入內容目錄的 README。

- `product`、`name`、`version`、`lead` 分別是產品、文件名、版本及圖例說明。`shortcuts` 放三個 `[頁面代號, 名稱, 補充文字, 圖示]`。
- `pages` 每頁包含唯一的 `id`、目錄群組 `section`、短標題 `nav`、圖示 `icon`、大標題 `title`、導讀 `lead`、相關頁代號陣列 `links` 和 `blocks`。流程頁可加字串 `num` 如 `"01"`。頁面與節點代號使用小寫英文字母開頭，之後可加數字與連字號。`map` 與 `help` 為內建頁。目錄圖示可選 book、file、sync、list、search、delete、upload、download、settings、clock 或 help。
- 每個區塊為 `[類型, 標題, 內容]`。steps 與 check 使用字串陣列。table 使用等寬二維陣列，第一列作表頭。text、note、warn、code 使用字串。image 的標題為圖說，內容為相對路徑，支援 PNG、JPEG 和 WebP。csv 用英數、底線或連字號組成的 .csv 檔名當標題，內容用換行字元分列。一般段落可用雙星號標粗體、反引號標示欄位名。不要嵌入 HTML。
- `issues` 每題填分類 `group`、症狀 `symptom`、判斷 `cause`、行動陣列 `steps` 與關聯頁 `page`。
- `nodes` 以代號為鍵。節點填 `x,y` 中心、`title,sub,body,page`、六位十六進位色碼 `color` 與 `icon`。圖示可用 screen、server、box、db、job、chart。畫布為 1000 × 390，節點約 160 × 130，建議最多兩列各四個。文字避免重疊。
- `edges` 每筆包含 `from,to`、SVG 的 `path`、標籤 `label` 及其座標 `x,y`。`data` 為 true 時畫綠色虛線，false 時畫藍色實線。移動節點後要更新線段端點。
- `flows` 每筆含 `title,caption,body,page` 及 `edges`，其中列出連線的零起始索引。第一筆為完整架構，納入所有連線。後續每筆對應一個操作情境。

## 建置及檢查

以下從專案根目錄執行。技能安裝在其他位置時替換路徑。建置只需 Python 3.9 以上的標準函式庫。自動測試另需 Python Playwright 和 Chromium，在既有工具環境或隔離的開發環境執行。

```bash
python .agents/skills/interactive-system-guide/scripts/build.py docs/guide/content.json docs/USER_MANUAL.html
python .agents/skills/interactive-system-guide/scripts/check.py docs/USER_MANUAL.html --svg docs/ARCHITECTURE.svg
```

1. 確認產生器通過欄位、連結、圖片路徑和線段檢查。更新來源後重新建置，不要手改輸出的 HTML 或 SVG。
2. 在可信任的本機產物上執行檢查。測試會在離線 Chromium 中載入 HTML 內容，逐頁驗證導覽、節點、流程、搜尋、分類、清單、圖像、下載、列印及窄螢幕。若缺少瀏覽器，仍可先建置，再記錄未驗證的項目。
3. 目視檢查完整架構圖、長文字表格及至少一個錯誤回復流程。核對畫面、術語與版本，檢查範例能否由實際匯入器辨識。保留文件原始資料、圖檔和輸出，提供檔案連結與驗證範圍。部署及發布依使用者另外的指示進行。
