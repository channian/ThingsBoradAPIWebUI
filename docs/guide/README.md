# KIS 使用者手冊維護

下載 [使用者手冊](../USER_MANUAL.html) 後用 Chrome 或 Edge 開啟。無須啟動 WebUI。按 Ctrl K 搜尋，例如輸入 `unrouted` 可定位刪除預演問題。點架構圖的流程或元件後可下載目前的 SVG，[完整架構圖](../ARCHITECTURE.svg) 也可單獨使用。

## 版本與畫面來源

手冊對應以 `11f8dff` 為基礎的 `fix/kis-preview-consistency` 建點預覽與衝突處理版，Gateway API 對照 `8bb55b3`。按鈕、步驟與權限依 `static/index.html`、`static/js/app.js` 及 `app/main.py`。地址與對應表參照 `app/pg_client.py`、`app/collector_jobs.py`。刪除順序和續作依 `app/tag_delete.py`、`docs/HANDOFF.md` 及相關測試。

圖 04a 取自本版 WebUI 的 Chromium 模擬回應，示範 A 台停送與 B 台完成。原有 11 張圖沿用 Collector 連線診斷版，按鈕狀態及提示文字請以本版操作說明為準。這 11 張圖取自隔離測試環境的 WebUI，以測試 PostgreSQL、兩個模擬 Gateway 和模擬 Job 操作。重拍時先在沒有該 Channel 的快取和棟別對應時預演 K61 兩筆，記錄錯誤，再到第 3 步同步全部 Gateway 並回到刪除頁重新預演。拍到成功預演即可停止。匯入流程使用一筆 NO 和一筆 YES，確認 Scale 只列後者。第 6 步截圖使用模擬成功回應。管理頁依序測試取消、上游 403 和重載成功，確認取消時無請求，成功時單一 Job 回報 283 點後取圖。畫面說明測試環境的結果，現場 Channel 是否存在及同名情況仍需核對。

## 更新

1. 使用 [interactive-system-guide](../../.agents/skills/interactive-system-guide/SKILL.md) 更新 `content.json`、`images/` 及適用版本。請保留範例資料與實際環境的區隔。
2. 在專案根目錄執行下列命令。第一行只需 Python 3.9 以上，第二行需要 Python Playwright 和 Chromium。手冊讀者不需安裝上述工具。

```bash
python .agents/skills/interactive-system-guide/scripts/build.py docs/guide/content.json docs/USER_MANUAL.html
python .agents/skills/interactive-system-guide/scripts/check.py docs/USER_MANUAL.html --svg docs/ARCHITECTURE.svg
```

3. 檢查桌面與手機顯示、CSV 欄位、圖中箭頭、錯誤提示和續作順序。請將內容檔、圖片與新產物一起保存。
