CREATE TABLE IF NOT EXISTS collector_job (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    job_name VARCHAR(120) NOT NULL UNIQUE,
    endpoint_id VARCHAR(120) NOT NULL CHECK (btrim(endpoint_id) <> ''),
    reload_url TEXT NOT NULL UNIQUE,
    token_enc TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('primary', 'standby')),
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    description TEXT NOT NULL DEFAULT '',
    revision BIGINT NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX IF NOT EXISTS collector_job_active_primary
    ON collector_job (endpoint_id) WHERE enabled AND role = 'primary';

COMMENT ON TABLE collector_job IS 'WebUI 管理的 Collector 重載服務，對應 Collector DB 的 table_endpoint_map';
COMMENT ON COLUMN collector_job.id IS 'Job 設定識別碼';
COMMENT ON COLUMN collector_job.job_name IS '顯示名稱';
COMMENT ON COLUMN collector_job.endpoint_id IS '對應 Collector Job 環境設定的 endpoint_id';
COMMENT ON COLUMN collector_job.reload_url IS '包含重載路徑的完整 HTTP 或 HTTPS 網址';
COMMENT ON COLUMN collector_job.token_enc IS '以 Fernet 加密的重載驗證權杖';
COMMENT ON COLUMN collector_job.role IS 'primary 為主機，standby 為備援主機';
COMMENT ON COLUMN collector_job.enabled IS '僅啟用中的主機可接收重載請求';
COMMENT ON COLUMN collector_job.description IS '管理員備註';
COMMENT ON COLUMN collector_job.revision IS '設定修改版本，防止依過期畫面發送重載';
