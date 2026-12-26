-- KIS 主庫。既有 Job 的目的地類型從對照表的完整表名判斷。
-- 已遷移時避開 ALTER TABLE 的排他鎖，讓重複測試連線不影響執行中的任務。
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_attribute
                   WHERE attrelid = 'collector_job'::regclass
                     AND attname = 'db_type' AND NOT attisdropped) THEN
        ALTER TABLE collector_job ADD COLUMN IF NOT EXISTS db_type VARCHAR(12)
            NOT NULL DEFAULT 'auto' CHECK (db_type IN ('auto', 'postgresql', 'oracle'));
    END IF;
END $$;
