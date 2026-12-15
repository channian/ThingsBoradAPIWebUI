-- 只記未完成的下架作業，跨庫提交或程序重啟後可用相同的點位與路徑接續。
CREATE TABLE IF NOT EXISTS tag_delete_pending (
    tagname TEXT PRIMARY KEY,
    snapshot JSONB NOT NULL,
    stage TEXT NOT NULL CHECK (stage IN ('collector', 'reload', 'kepware', 'formal')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
COMMENT ON TABLE tag_delete_pending IS '尚未完成的同步刪除，正式表處理完成後清除';
COMMENT ON COLUMN tag_delete_pending.snapshot IS '核對原始 Gateway、Tag 路徑、兩庫資料列版本和 Endpoint，不含憑證';
COMMENT ON COLUMN tag_delete_pending.stage IS '下次需執行的階段';
