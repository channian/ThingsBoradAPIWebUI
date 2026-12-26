# KIS 使用者手冊維護

下載 [使用者手冊](../USER_MANUAL.html) 後用 Chrome 或 Edge 開啟。無須啟動 WebUI。按 Ctrl K 搜尋，例如輸入 `unrouted` 可定位刪除預演問題。點架構圖的流程或元件後可下載目前的 SVG，[完整架構圖](../ARCHITECTURE.svg) 也可單獨使用。

## 版本與畫面來源

手冊對應以 `432a8af` 為基礎的 `feat/kis-table-mapping` 表名核對與同步續作版，Gateway API 對照 `8bb55b3`。按鈕、步驟與權限依 `static/index.html`、`static/js/app.js` 及 `app/main.py`。地址與對應表參照 `app/pg_client.py`、`app/collector_jobs.py`。刪除順序和續作依 `app/tag_delete.py`、`docs/HANDOFF.md` 及相關測試。

本版圖 05、07、11 使用新版 WebUI、Chromium 及模擬 API。圖 05 為兩個 Profile 共用一個基礎表名，選定 Oracle 並顯示一筆續作。圖 07 顯示共用待辦及異常警告，圖 11 是 Job 類型設定。圖 04a 沿用預覽版的衝突模擬，其餘圖取自原有隔離測試環境。所有範例均未連接現場。重拍時請使用測試資料，遮蔽網址、帳密及 Token。Job 讀取與 Reload 行為依據 channian/20190418 的 156b617，尚需核對現場部署版本。

## 更新

1. 使用 [interactive-system-guide](../../.agents/skills/interactive-system-guide/SKILL.md) 更新 `content.json`、`images/` 及適用版本。請保留範例資料與實際環境的區隔。
2. 在專案根目錄執行下列命令。第一行只需 Python 3.9 以上，第二行需要 Python Playwright 和 Chromium。手冊讀者不需安裝上述工具。

```bash
python .agents/skills/interactive-system-guide/scripts/build.py docs/guide/content.json docs/USER_MANUAL.html
python .agents/skills/interactive-system-guide/scripts/check.py docs/USER_MANUAL.html --svg docs/ARCHITECTURE.svg
```

3. 檢查桌面與手機顯示、CSV 欄位、圖中箭頭、錯誤提示和續作順序。請將內容檔、圖片與新產物一起保存。
