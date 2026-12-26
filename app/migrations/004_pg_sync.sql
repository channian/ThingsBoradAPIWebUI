-- 僅套用在 KIS 主庫。舊批次不推測當時是否啟用 Collector，也不補發 Reload。
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_attribute
                   WHERE attrelid = 'scada_tag_config'::regclass
                   AND attname = 'formal_status' AND NOT attisdropped) THEN
        ALTER TABLE scada_tag_config
            ADD COLUMN IF NOT EXISTS formal_status text NOT NULL DEFAULT 'pending',
            ADD COLUMN IF NOT EXISTS collector_status text NOT NULL DEFAULT 'pending',
            ADD COLUMN IF NOT EXISTS collector_origins jsonb NOT NULL DEFAULT '[]';
        UPDATE scada_tag_config SET formal_status = 'done', collector_status = 'unknown'
            WHERE pg_status = 'done';
    END IF;
END $$;

-- 不隨清空暫存表或刪除 Job 連帶消失。只清除成功 Reload 前預覽過的那批。
CREATE TABLE IF NOT EXISTS collector_reload_pending (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_id INTEGER NOT NULL,
    endpoint_id TEXT NOT NULL,
    target_table TEXT NOT NULL,
    points INTEGER NOT NULL CHECK (points > 0),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
