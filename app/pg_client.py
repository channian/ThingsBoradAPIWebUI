# -*- coding: utf-8 -*-
"""
PostgreSQL 資料庫客戶端
管理所有 PG 表的 CRUD 操作與 Tag 推導邏輯
"""

import os
import logging
from contextlib import contextmanager, nullcontext
from pathlib import Path
from typing import Optional

import psycopg2
import psycopg2.errors
import psycopg2.extras

from app.gateway_router import build_channel_index

log = logging.getLogger("pg_client")


class PGClient:
    """PostgreSQL 連線與操作封裝"""

    def __init__(self):
        self.conn_params = {
            "host": os.getenv("PG_HOST", "localhost"),
            # .env 中若寫成 PG_PORT=（空值）會讓 os.getenv 回傳空字串而非套用預設值，
            # int("") 將直接 crash，故以 or 補一層空字串防呆
            "port": int((os.getenv("PG_PORT") or "").strip() or "5432"),
            "database": os.getenv("PG_DATABASE", ""),
            "user": os.getenv("PG_USER", ""),
            "password": os.getenv("PG_PASSWORD", ""),
            # 避免 PG 不可達時請求 thread 卡到 OS TCP timeout（預設約數分鐘）
            "connect_timeout": int((os.getenv("PG_CONNECT_TIMEOUT") or "").strip() or "10"),
        }

    @contextmanager
    def _get_conn(self):
        conn = psycopg2.connect(**self.conn_params)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _ensure_ref_tables(self, conn):
        """確保參照表存在"""
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS location_config (
                    id SERIAL PRIMARY KEY,
                    bu VARCHAR(100),
                    site VARCHAR(100),
                    zone VARCHAR(100),
                    UNIQUE(bu, site, zone)
                );
                CREATE TABLE IF NOT EXISTS ownership_config (
                    id SERIAL PRIMARY KEY,
                    department VARCHAR(255),
                    owner VARCHAR(255),
                    UNIQUE(department, owner)
                );
                CREATE TABLE IF NOT EXISTS device_config (
                    id SERIAL PRIMARY KEY,
                    device_name VARCHAR(255) NOT NULL UNIQUE,
                    driver_type VARCHAR(100),
                    site VARCHAR(100),
                    system_code VARCHAR(100),
                    ip_address VARCHAR(100),
                    description TEXT
                );
                CREATE TABLE IF NOT EXISTS system_config (
                    id SERIAL PRIMARY KEY,
                    system_code VARCHAR(100) NOT NULL UNIQUE,
                    system_name VARCHAR(255),
                    description TEXT
                );
                CREATE TABLE IF NOT EXISTS tb_device_profile (
                    id SERIAL PRIMARY KEY,
                    name VARCHAR(255) NOT NULL UNIQUE,
                    description TEXT
                );
                DO $$
                BEGIN
                    IF to_regclass('collector_unit_map') IS NULL THEN
                        CREATE TABLE collector_unit_map (
                            id SERIAL PRIMARY KEY,
                            keyword VARCHAR(100) NOT NULL UNIQUE,
                            unit VARCHAR(100) NOT NULL
                        );
                        INSERT INTO collector_unit_map (keyword, unit) VALUES
                            ('KWH', 'KWH'), ('KW', 'kW'), ('TEMP', '°C'), ('RH', '%');
                    END IF;
                END $$;
                CREATE TABLE IF NOT EXISTS kepitsimple_user (
                    id SERIAL PRIMARY KEY,
                    username VARCHAR(100) NOT NULL UNIQUE,
                    password_hash VARCHAR(255) NOT NULL,
                    display_name VARCHAR(255),
                    role VARCHAR(20) NOT NULL DEFAULT 'operator',
                    perm_group VARCHAR(50) NOT NULL DEFAULT 'viewer',
                    is_active BOOLEAN DEFAULT true,
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW()
                );
                CREATE TABLE IF NOT EXISTS activity_log (
                    id SERIAL PRIMARY KEY,
                    username VARCHAR(100) NOT NULL,
                    action VARCHAR(100) NOT NULL,
                    detail TEXT,
                    ip_addr VARCHAR(45),
                    created_at TIMESTAMP DEFAULT NOW()
                );
                CREATE INDEX IF NOT EXISTS idx_activity_log_created
                    ON activity_log (created_at);
                CREATE INDEX IF NOT EXISTS idx_activity_log_user
                    ON activity_log (username);
                CREATE TABLE IF NOT EXISTS kepware_gateway (
                    id SERIAL PRIMARY KEY,
                    name VARCHAR(255) NOT NULL UNIQUE,
                    url VARCHAR(500) NOT NULL,
                    username VARCHAR(255) NOT NULL,
                    password_enc VARCHAR(500) NOT NULL,
                    verify_ssl BOOLEAN DEFAULT TRUE,
                    zone VARCHAR(100),
                    is_default BOOLEAN DEFAULT FALSE,
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW()
                );
                CREATE TABLE IF NOT EXISTS kepware_structure (
                    id SERIAL PRIMARY KEY,
                    gateway_id INTEGER REFERENCES kepware_gateway(id) ON DELETE CASCADE,
                    channel VARCHAR(255) NOT NULL,
                    device VARCHAR(255),
                    tag_group VARCHAR(500),
                    synced_at TIMESTAMP DEFAULT NOW(),
                    UNIQUE(gateway_id, channel, device, tag_group)
                );
                CREATE TABLE IF NOT EXISTS gateway_route_map (
                    id SERIAL PRIMARY KEY,
                    match_type VARCHAR(10) NOT NULL
                        CHECK (match_type IN ('site', 'zone')),
                    match_value VARCHAR(255) NOT NULL,
                    gateway_id INTEGER NOT NULL
                        REFERENCES kepware_gateway(id) ON DELETE CASCADE,
                    created_at TIMESTAMP DEFAULT NOW(),
                    UNIQUE(match_type, match_value)
                );
            """)

    def _ensure_extra_columns(self, conn):
        """確保各表有必要的額外欄位"""
        with conn.cursor() as cur:
            cur.execute("""
                DO $$
                BEGIN
                    IF NOT EXISTS (SELECT 1 FROM information_schema.columns
                                   WHERE table_name = 'scada_tag_config' AND column_name = 'unit') THEN
                        ALTER TABLE scada_tag_config ADD COLUMN unit VARCHAR(100) DEFAULT '';
                    END IF;
                    IF NOT EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_name = 'scada_tag_config'
                        AND column_name = 'scale_status'
                    ) THEN
                        ALTER TABLE scada_tag_config
                        ADD COLUMN scale_status VARCHAR(20) DEFAULT 'pending';
                    END IF;
                    IF NOT EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_name = 'scada_tag_config'
                        AND column_name = 'scan_group'
                    ) THEN
                        ALTER TABLE scada_tag_config
                        ADD COLUMN scan_group VARCHAR(255) DEFAULT '';
                    END IF;
                    IF NOT EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_name = 'kepitsimple_user'
                        AND column_name = 'perm_group'
                    ) THEN
                        ALTER TABLE kepitsimple_user
                        ADD COLUMN perm_group VARCHAR(50) NOT NULL DEFAULT 'viewer';
                    END IF;
                    IF NOT EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_name = 'scada_tag_config'
                        AND column_name = 'kw_channel'
                    ) THEN
                        ALTER TABLE scada_tag_config
                        ADD COLUMN kw_channel VARCHAR(255),
                        ADD COLUMN kw_device VARCHAR(255),
                        ADD COLUMN kw_tag_groups VARCHAR(500);
                    END IF;
                    IF NOT EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_name = 'scada_tag_config'
                        AND column_name = 'kw_data_type'
                    ) THEN
                        ALTER TABLE scada_tag_config
                        ADD COLUMN kw_data_type INTEGER;
                    END IF;
                END $$;
            """)

    def ensure_schema(self):
        """確保參照表與額外欄位存在（冪等）。啟動時與 test_connection 都會呼叫，
        避免只靠 test_connection（僅被 GET /api/pg/test 觸發）才建表，
        導致純 API 呼叫端從未跑過該端點時，欄位/表永遠不會被建立。"""
        with self._get_conn() as conn:
            self._ensure_ref_tables(conn)
            self._ensure_extra_columns(conn)
            with conn.cursor() as cur:
                migrations = Path(__file__).parent / "migrations"
                for table, filename in (("collector_job", "001_collector_job.sql"),
                                        ("tag_delete_pending", "002_tag_delete_pending.sql")):
                    cur.execute("SELECT to_regclass(%s)", (table,))
                    if cur.fetchone()[0] is None:
                        cur.execute((migrations / filename).read_text(encoding="utf-8"))
                cur.execute((migrations / "003_collector_job_db_type.sql").read_text(encoding="utf-8"))
                cur.execute((migrations / "004_pg_sync.sql").read_text(encoding="utf-8"))

    def test_connection(self) -> dict:
        """測試 PG 連線並確保參照表存在"""
        self.ensure_schema()
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT version()")
                version = cur.fetchone()[0]
                return {"success": True, "version": version}

    # ── scada_tag_config (暫存表) ─────────────────────

    def import_staging(self, rows: list) -> dict:
        """將 CSV 資料匯入暫存表，利用 ON CONFLICT 提升效能與穩定性"""
        if not rows:
            return {"inserted": 0, "skipped": 0, "errors": [], "total": 0}

        inserted = 0
        skipped = 0
        errors = []
        
        # 準備資料與清洗
        clean_data = []
        for row in rows:
            tag_name = (_row_get_ci(row, "tag_name", "Tag Name") or "").strip()
            if not tag_name:
                skipped += 1
                continue

            try:
                # 預處理資料格式（表頭比對不分大小寫，避免變體如 'I/O Address' 被靜默對成空字串）
                data_tuple = (
                    (_row_get_ci(row, "site", "Site") or ""),
                    (_row_get_ci(row, "system_code", "System") or ""),
                    (_row_get_ci(row, "scada_node_name", "SCADA Node Name") or ""),
                    tag_name,
                    (_row_get_ci(row, "io_device", "I/O DEVICE") or ""),
                    (_row_get_ci(row, "io_address", "I/O ADDRESS") or ""),
                    _parse_bool(_row_get_ci(row, "scale_enabled", "SCALE Enabled") or ""),
                    _parse_num(_row_get_ci(row, "raw_low", "Raw Low")),
                    _parse_num(_row_get_ci(row, "raw_high", "Raw High")),
                    _parse_num(_row_get_ci(row, "scaled_low", "Scaled Low")),
                    _parse_num(_row_get_ci(row, "scaled_high", "Scaled High")),
                    (_row_get_ci(row, "description", "Description") or ""),
                    (_row_get_ci(row, "project_name", "專案名稱") or ""),
                    (_row_get_ci(row, "data_owner", "DataOwner") or ""),
                    (_row_get_ci(row, "device_profile", "device_profile") or ""),
                    (_row_get_ci(row, "scan_group", "Scan Group") or ""),
                    (_row_get_ci(row, "unit", "單位") or ""),
                )
                clean_data.append(data_tuple)
            except Exception as e:
                errors.append({"tag_name": tag_name, "reason": f"資料預處理失敗: {e}"})

        # 批次寫入資料庫
        if clean_data:
            with self._get_conn() as conn:
                with conn.cursor() as cur:
                    # 使用 PostgreSQL 的 ON CONFLICT DO NOTHING (前提是 tag_name 有 Unique Constraint)
                    # 如果 tag_name 重複，資料庫會自動跳過該筆而不報錯
                    query = """
                        INSERT INTO scada_tag_config
                        (site, system_code, scada_node_name, tag_name,
                         io_device, io_address, scale_enabled,
                         raw_low, raw_high, scaled_low, scaled_high,
                         description, project_name, data_owner, device_profile,
                         scan_group, unit)
                        VALUES %s
                        ON CONFLICT (tag_name) DO NOTHING
                        RETURNING id;
                    """
                    try:
                        # 使用 psycopg2 的 fast execution 擴展
                        from psycopg2.extras import execute_values
                        # rowcount 只有最後一頁，須合計各頁 RETURNING 的新增列。
                        inserted = len(execute_values(cur, query, clean_data, fetch=True))
                        skipped += (len(clean_data) - inserted)
                        
                    except Exception as e:
                        # 這裡的錯誤通常是表格結構問題（欄位長度、型態不合）
                        errors.append({"tag_name": "BULK_INSERT", "reason": str(e)})
                        # 由於使用了 contextmanager，這裡 raise 會自動 rollback
                        raise 

        if skipped > 0:
            message = (
                f"新增 {inserted} 筆；{skipped} 筆因 tag_name 已存在（或 tag_name 空白）而跳過"
                "——既有資料內容不會被更新，如需修正請先刪除該批暫存資料後重新匯入"
            )
        else:
            message = f"新增 {inserted} 筆"

        return {
            "inserted": inserted,
            "skipped": skipped,
            "errors": errors,
            "total": len(rows),
            "message": message,
        }

    def get_staging_list(
        self,
        page: int = 0,
        page_size: Optional[int] = 50,
        tb_status: str = None,
        pg_status: str = None,
        scale_status: str = None,
    ) -> dict:
        """分頁查詢暫存表。page_size=None 代表不分頁、取回全部符合條件的資料
        （供 execute 類端點抓「所有 pending 資料」使用，避免用 page_size=9999
        這種魔術數字在超過筆數時靜默截斷）。"""
        conditions = []
        params = []

        if tb_status:
            conditions.append("tb_status = %s")
            params.append(tb_status)
        if pg_status:
            conditions.append("pg_status = %s")
            params.append(pg_status)
        if scale_status:
            conditions.append("scale_status = %s")
            params.append(scale_status)

        where = ("WHERE " + " AND ".join(conditions)) if conditions else ""

        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    f"SELECT COUNT(*) as cnt FROM scada_tag_config {where}", params
                )
                total = cur.fetchone()["cnt"]

                if page_size is None:
                    cur.execute(
                        f"SELECT * FROM scada_tag_config {where} ORDER BY id ASC",
                        params,
                    )
                else:
                    offset = page * page_size
                    cur.execute(
                        f"""SELECT * FROM scada_tag_config {where}
                        ORDER BY id ASC LIMIT %s OFFSET %s""",
                        params + [page_size, offset],
                    )
                rows = cur.fetchall()

        return {
            "data": [dict(r) for r in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": 1 if page_size is None else (
                (total + page_size - 1) // page_size if total > 0 else 0
            ),
        }

    def update_staging_status(self, ids: list, field: str, status: str):
        """批次更新暫存表狀態"""
        if field not in ("tb_status", "pg_status", "scale_status"):
            raise ValueError("field must be tb_status/pg_status/scale_status")
        if status not in ("pending", "done", "skip"):
            raise ValueError("status must be pending/done/skip")

        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"""UPDATE scada_tag_config
                    SET {field} = %s, processed_at = NOW()
                    WHERE id = ANY(%s)""",
                    (status, ids),
                )
                return cur.rowcount

    def get_staging_statuses(self, ids: list, field: str) -> dict:
        """單一 SQL 查出多筆暫存列某個狀態欄位的目前值，回傳 {id: status}。

        供排隊中的背景任務「輪到時」重新檢查：狀態已不是 pending 的列代表被先前的任務處理過，
        不可重複送出。field 只允許 tb_status / pg_status / scale_status（否則 ValueError，
        欄位名會直接組進 SQL，必須白名單）；ids 為空回 {}；查無的 id 不會出現在結果中
        （例如暫存列在排隊期間被刪除）。"""
        if field not in ("tb_status", "pg_status", "scale_status"):
            raise ValueError("field must be tb_status/pg_status/scale_status")
        ids = list(ids or [])
        if not ids:
            return {}
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"SELECT id, {field} FROM scada_tag_config WHERE id = ANY(%s)",
                    (ids,),
                )
                return {row[0]: row[1] for row in cur.fetchall()}

    def delete_staging(self, ids: list) -> int:
        """刪除暫存表資料"""
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM scada_tag_config WHERE id = ANY(%s)", (ids,)
                )
                return cur.rowcount

    def clear_staging(self) -> int:
        """清空暫存表"""
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM scada_tag_config")
                return cur.rowcount

    # ── 參照表查詢 ────────────────────────────────────

    def get_locations(self) -> list:
        """取得所有 location_config"""
        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT * FROM location_config ORDER BY id")
                return [dict(r) for r in cur.fetchall()]

    def get_ownerships(self) -> list:
        """取得所有 ownership_config"""
        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT * FROM ownership_config ORDER BY id")
                return [dict(r) for r in cur.fetchall()]

    def get_devices(self) -> list:
        """取得所有 device_config"""
        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT * FROM device_config ORDER BY id")
                return [dict(r) for r in cur.fetchall()]

    def get_systems(self) -> list:
        """取得所有 system_config"""
        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT * FROM system_config ORDER BY id")
                return [dict(r) for r in cur.fetchall()]

    def get_tb_profiles(self) -> list:
        """取得所有 Tb_Device_Profile"""
        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT * FROM tb_device_profile ORDER BY id")
                return [dict(r) for r in cur.fetchall()]

    # ── 參照表寫入 ────────────────────────────────────

    def upsert_location(self, bu: str, site: str, zone: str) -> int:
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO location_config (bu, site, zone)
                    VALUES (%s, %s, %s)
                    ON CONFLICT ON CONSTRAINT uq_location DO NOTHING
                    RETURNING id""",
                    (bu, site, zone),
                )
                row = cur.fetchone()
                return row[0] if row else 0

    def upsert_ownership(self, department: str, data_owner: str) -> int:
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO ownership_config (department, data_owner)
                    VALUES (%s, %s)
                    ON CONFLICT ON CONSTRAINT uq_department_owner DO NOTHING
                    RETURNING id""",
                    (department, data_owner),
                )
                row = cur.fetchone()
                return row[0] if row else 0

    def upsert_device(
        self, device_name: str, driver_type: str,
        site: str = None, system_code: str = None,
        ip_address: str = None, description: str = None,
    ) -> int:
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO device_config
                    (device_name, driver_type, site, system_code,
                     ip_address, description)
                    VALUES (%s, %s, %s, %s, %s, %s)
                    ON CONFLICT (device_name) DO UPDATE SET
                        driver_type = EXCLUDED.driver_type,
                        site = EXCLUDED.site,
                        system_code = EXCLUDED.system_code,
                        ip_address = EXCLUDED.ip_address,
                        description = EXCLUDED.description
                    RETURNING id""",
                    (device_name, driver_type, site, system_code,
                     ip_address, description),
                )
                return cur.fetchone()[0]

    def upsert_system(self, system_code: str, system_name: str = None,
                      description: str = None) -> int:
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO system_config (system_code, system_name, description)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (system_code) DO UPDATE SET
                        system_name = EXCLUDED.system_name,
                        description = EXCLUDED.description
                    RETURNING id""",
                    (system_code, system_name, description),
                )
                return cur.fetchone()[0]

    def upsert_tb_profile(self, name: str, description: str = None) -> int:
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """INSERT INTO tb_device_profile (name, description)
                    VALUES (%s, %s)
                    ON CONFLICT (name) DO UPDATE SET
                        description = EXCLUDED.description
                    RETURNING id""",
                    (name, description),
                )
                return cur.fetchone()[0]

    def get_unit_mappings(self) -> list:
        """較長的組合關鍵字優先，等長時依建立順序。"""
        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT id, keyword, unit FROM collector_unit_map ORDER BY length(keyword) DESC, id")
                return [dict(r) for r in cur.fetchall()]

    def upsert_unit_mapping(self, keyword: str, unit: str) -> int:
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO collector_unit_map (keyword, unit) VALUES (%s, %s)
                    ON CONFLICT (keyword) DO UPDATE SET unit = EXCLUDED.unit RETURNING id
                """, (keyword, unit))
                return cur.fetchone()[0]

    def delete_ref_row(self, table: str, row_id: int) -> bool:
        """刪除參照表的一筆資料"""
        allowed = {
            "location_config", "ownership_config",
            "device_config", "system_config", "tb_device_profile", "collector_unit_map",
        }
        if table not in allowed:
            raise ValueError(f"不允許操作的表: {table}")
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(f"DELETE FROM {table} WHERE id = %s", (row_id,))
                return cur.rowcount > 0

    # ── 使用者管理 (kepitsimple_user) ──────────────────

    def get_user_by_username(self, username: str) -> dict:
        """依帳號查詢使用者"""
        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    "SELECT * FROM kepitsimple_user WHERE username = %s",
                    (username,),
                )
                row = cur.fetchone()
                return dict(row) if row else None

    def get_all_users(self) -> list:
        """取得所有使用者（不含密碼）"""
        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("""
                    SELECT id, username, display_name, role,
                           is_active, created_at, updated_at
                    FROM kepitsimple_user ORDER BY id
                """)
                return [dict(r) for r in cur.fetchall()]

    def create_user(self, username: str, password_hash: str,
                    display_name: str = "", role: str = "operator") -> dict:
        """建立使用者"""
        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("""
                    INSERT INTO kepitsimple_user
                        (username, password_hash, display_name, role)
                    VALUES (%s, %s, %s, %s)
                    RETURNING id, username, display_name, role,
                              is_active, created_at
                """, (username, password_hash, display_name, role))
                return dict(cur.fetchone())

    def update_user(self, user_id: int, **fields) -> bool:
        """更新使用者欄位"""
        allowed = {"display_name", "role", "is_active"}
        updates = {k: v for k, v in fields.items() if k in allowed}
        if not updates:
            return False
        updates["updated_at"] = "NOW()"
        set_parts = []
        params = []
        for k, v in updates.items():
            if v == "NOW()":
                set_parts.append(f"{k} = NOW()")
            else:
                set_parts.append(f"{k} = %s")
                params.append(v)
        params.append(user_id)
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"UPDATE kepitsimple_user SET {', '.join(set_parts)} WHERE id = %s",
                    params,
                )
                return cur.rowcount > 0

    def update_user_password(self, user_id: int, password_hash: str) -> bool:
        """更新使用者密碼"""
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE kepitsimple_user SET password_hash = %s, updated_at = NOW() WHERE id = %s",
                    (password_hash, user_id),
                )
                return cur.rowcount > 0

    def delete_user(self, user_id: int) -> bool:
        """刪除使用者"""
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM kepitsimple_user WHERE id = %s", (user_id,))
                return cur.rowcount > 0

    def count_users(self) -> int:
        """計算使用者數量"""
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM kepitsimple_user")
                return cur.fetchone()[0]

    # ── Kepware Gateway 管理 ────────────────────────────

    def get_gateways(self) -> list:
        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("""
                    SELECT id, name, url, username, verify_ssl,
                           zone, is_default, created_at, updated_at
                    FROM kepware_gateway ORDER BY id
                """)
                return [dict(r) for r in cur.fetchall()]

    def get_gateway(self, gw_id: int) -> dict:
        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("SELECT * FROM kepware_gateway WHERE id = %s", (gw_id,))
                row = cur.fetchone()
                return dict(row) if row else None

    def create_gateway(self, name: str, url: str, username: str,
                       password_enc: str, verify_ssl: bool = True,
                       zone: str = None, is_default: bool = False) -> dict:
        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                if is_default:
                    cur.execute("UPDATE kepware_gateway SET is_default = FALSE WHERE is_default = TRUE")
                cur.execute("""
                    INSERT INTO kepware_gateway
                        (name, url, username, password_enc, verify_ssl, zone, is_default)
                    VALUES (%s, %s, %s, %s, %s, %s, %s)
                    RETURNING id, name, url, username, verify_ssl,
                              zone, is_default, created_at, updated_at
                """, (name, url, username, password_enc, verify_ssl, zone, is_default))
                return dict(cur.fetchone())

    def update_gateway(self, gw_id: int, **fields) -> bool:
        allowed = {"name", "url", "username", "password_enc",
                   "verify_ssl", "zone", "is_default"}
        updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
        if not updates:
            return False
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                if updates.get("is_default"):
                    cur.execute("UPDATE kepware_gateway SET is_default = FALSE WHERE is_default = TRUE")
                set_parts = []
                params = []
                for k, v in updates.items():
                    set_parts.append(f"{k} = %s")
                    params.append(v)
                set_parts.append("updated_at = NOW()")
                params.append(gw_id)
                cur.execute(
                    f"UPDATE kepware_gateway SET {', '.join(set_parts)} WHERE id = %s",
                    params,
                )
                return cur.rowcount > 0

    def delete_gateway(self, gw_id: int) -> bool:
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM kepware_gateway WHERE id = %s", (gw_id,))
                return cur.rowcount > 0

    # ── Kepware 結構快取 ────────────────────────────────

    def sync_structure(self, gateway_id: int, structure: dict) -> dict:
        """將 Gateway 結構寫入 DB（先清舊資料再寫入）
        structure: { channel: { device: [group_paths] } }
        """
        rows = []
        for ch, devices in structure.items():
            rows.append((gateway_id, ch, None, None))
            for dev, groups in devices.items():
                rows.append((gateway_id, ch, dev, None))
                for grp in groups:
                    rows.append((gateway_id, ch, dev, grp))

        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM kepware_structure WHERE gateway_id = %s",
                            (gateway_id,))
                if rows:
                    from psycopg2.extras import execute_values
                    execute_values(cur, """
                        INSERT INTO kepware_structure (gateway_id, channel, device, tag_group)
                        VALUES %s
                    """, rows)
        channels = len(structure)
        devices = sum(len(devs) for devs in structure.values())
        groups = sum(len(g) for devs in structure.values() for g in devs.values())
        return {"channels": channels, "devices": devices, "groups": groups}

    def cache_confirmed_groups(self, gateway_id: int, groups: list) -> None:
        """只補已同步裝置下的群組，保留完整同步時間與自動路由的 Channel 清單。"""
        rows = set()
        for channel, device, group in groups:
            parts = group.split(".")
            for depth in range(1, len(parts) + 1):
                rows.add((gateway_id, channel, device, ".".join(parts[:depth])))
        if not rows:
            return
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                psycopg2.extras.execute_values(cur, """
                    INSERT INTO kepware_structure (gateway_id, channel, device, tag_group, synced_at)
                    SELECT g.gateway_id, g.channel, g.device, g.tag_group, d.synced_at
                    FROM (VALUES %s) AS g(gateway_id, channel, device, tag_group)
                    JOIN kepware_structure d USING (gateway_id, channel, device)
                    WHERE d.tag_group IS NULL
                    ON CONFLICT (gateway_id, channel, device, tag_group) DO NOTHING
                """, sorted(rows))

    def get_structure(self, gateway_id: int) -> dict:
        """取得指定 Gateway 的結構快取，回傳 { channel: { device: [group_paths] } }"""
        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("""
                    SELECT channel, device, tag_group
                    FROM kepware_structure
                    WHERE gateway_id = %s
                    ORDER BY channel, device, tag_group
                """, (gateway_id,))
                rows = cur.fetchall()

        result = {}
        for r in rows:
            ch = r["channel"]
            dev = r["device"]
            grp = r["tag_group"]
            if ch not in result:
                result[ch] = {}
            if dev and dev not in result[ch]:
                result[ch][dev] = []
            if dev and grp:
                result[ch][dev].append(grp)
        return result

    def get_structure_synced_at(self, gateway_id: int):
        """取得結構快取的最後同步時間"""
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT MAX(synced_at) FROM kepware_structure
                    WHERE gateway_id = %s
                """, (gateway_id,))
                row = cur.fetchone()
                return row[0] if row and row[0] else None

    # ── Gateway 自動路由：對應表 + 輔助查詢 ───────────────

    _ROUTE_MATCH_TYPES = ("site", "zone")

    def list_gateway_routes(self) -> list:
        """列出「棟別/園區 → Gateway」對應表（含 gateway_name）"""
        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute("""
                    SELECT r.id, r.match_type, r.match_value, r.gateway_id,
                           g.name AS gateway_name
                    FROM gateway_route_map r
                    JOIN kepware_gateway g ON g.id = r.gateway_id
                    ORDER BY r.match_type, r.match_value, r.id
                """)
                return [dict(r) for r in cur.fetchall()]

    def upsert_gateway_route(self, match_type: str, match_value: str,
                             gateway_id: int) -> dict:
        """新增或更新一筆對應；同 (match_type, match_value) 已存在則改指向新的 gateway_id。
        match_type 非 site/zone 或 match_value 為空 → ValueError；
        gateway_id 不存在 → ValueError。回傳含 gateway_name 的該筆資料。"""
        if match_type not in self._ROUTE_MATCH_TYPES:
            raise ValueError("match_type 必須是 site 或 zone")
        match_value = (match_value or "").strip()
        if not match_value:
            raise ValueError("match_value 不可為空")
        try:
            with self._get_conn() as conn:
                with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                    cur.execute("""
                        WITH up AS (
                            INSERT INTO gateway_route_map (match_type, match_value, gateway_id)
                            VALUES (%s, %s, %s)
                            ON CONFLICT (match_type, match_value)
                            DO UPDATE SET gateway_id = EXCLUDED.gateway_id
                            RETURNING id, match_type, match_value, gateway_id
                        )
                        SELECT up.id, up.match_type, up.match_value, up.gateway_id,
                               g.name AS gateway_name
                        FROM up JOIN kepware_gateway g ON g.id = up.gateway_id
                    """, (match_type, match_value, gateway_id))
                    return dict(cur.fetchone())
        except psycopg2.errors.ForeignKeyViolation:
            raise ValueError(f"Gateway ID={gateway_id} 不存在")

    def delete_gateway_route(self, route_id: int) -> bool:
        """刪除一筆對應；不存在回 False"""
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM gateway_route_map WHERE id = %s", (route_id,))
                return cur.rowcount > 0

    def get_route_maps(self) -> tuple:
        """回傳 (site_map, zone_map)，各為 {match_value: gateway_id}"""
        site_map: dict = {}
        zone_map: dict = {}
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT match_type, match_value, gateway_id FROM gateway_route_map")
                for match_type, match_value, gateway_id in cur.fetchall():
                    (site_map if match_type == "site" else zone_map)[match_value] = gateway_id
        return site_map, zone_map

    def get_channel_index(self) -> dict:
        """所有 Gateway 的 channel 索引 {channel: [gateway_id, ...]}。
        單一 SQL 一次取回（不可每台 Gateway 各查一次）。"""
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT DISTINCT channel, gateway_id
                    FROM kepware_structure
                    ORDER BY channel, gateway_id
                """)
                return build_channel_index(cur.fetchall())

    def count_gateways(self) -> int:
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM kepware_gateway")
                return cur.fetchone()[0]

    def get_only_gateway_id(self):
        """系統恰好只有 1 台 Gateway 時回傳該台 id，否則（0 台或多台）回 None"""
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*), MIN(id) FROM kepware_gateway")
                count, min_id = cur.fetchone()
                return min_id if count == 1 else None

    # ── 操作日誌 (activity_log) ──────────────────────────

    def add_activity_log(self, username: str, action: str,
                         detail: str = "", ip_addr: str = ""):
        """新增操作日誌"""
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    INSERT INTO activity_log (username, action, detail, ip_addr)
                    VALUES (%s, %s, %s, %s)
                """, (username, action, detail, ip_addr))

    def add_activity_logs(self, username: str, entries: list, ip_addr: str = ""):
        """同台任務一次提交摘要與診斷，不記錄請求參數。"""
        with self._get_conn() as conn, conn.cursor() as cur:
            psycopg2.extras.execute_values(cur, """
                INSERT INTO activity_log (username, action, detail, ip_addr) VALUES %s
            """, [(username, action, detail, ip_addr) for action, detail in entries])

    def get_activity_logs(self, page: int = 1, page_size: int = 50,
                          username: str = None, action: str = None, keyword: str = None) -> dict:
        """查詢操作日誌（分頁）"""
        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                where_parts = []
                params = []
                if username:
                    where_parts.append("username = %s")
                    params.append(username)
                if action:
                    where_parts.append("action = %s")
                    params.append(action)
                if keyword and keyword.strip():
                    # 以字面搜尋，點位常有底線，不把它當作 LIKE 萬用字元。
                    where_parts.append("strpos(lower(detail), lower(%s)) > 0")
                    params.append(keyword.strip())
                where_sql = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""

                cur.execute(f"SELECT COUNT(*) FROM activity_log {where_sql}", params)
                total = cur.fetchone()["count"]

                offset = (page - 1) * page_size
                cur.execute(f"""
                    SELECT id, username, action, detail, ip_addr, created_at
                    FROM activity_log {where_sql}
                    ORDER BY created_at DESC, id DESC
                    LIMIT %s OFFSET %s
                """, params + [page_size, offset])
                rows = [dict(r) for r in cur.fetchall()]
                return {"total": total, "page": page,
                        "page_size": page_size, "rows": rows}

    def cleanup_activity_logs(self, days: int = 7) -> int:
        """清理超過指定天數的操作日誌"""
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    DELETE FROM activity_log
                    WHERE created_at < NOW() - INTERVAL '%s days'
                """, (days,))
                count = cur.rowcount
                log.info(f"已清理 {count} 筆超過 {days} 天的操作日誌")
                return count

    # ── PG 正式表寫入 ─────────────────────────────────

    def _ensure_formal_table(self, conn):
        """確保 tags 正式表存在，並同步 sequence"""
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS tags (
                    tag_id SERIAL PRIMARY KEY,
                    tagname VARCHAR(255) NOT NULL UNIQUE,
                    description TEXT,
                    node_name VARCHAR(255),
                    driver_type VARCHAR(100),
                    address VARCHAR(500),
                    tablename VARCHAR(255),
                    zone VARCHAR(100),
                    bu VARCHAR(100),
                    site VARCHAR(100),
                    floor VARCHAR(50),
                    system VARCHAR(100),
                    owner VARCHAR(255),
                    department VARCHAR(255),
                    data_type VARCHAR(50) DEFAULT 'float',
                    created_date TIMESTAMP DEFAULT NOW(),
                    updated_date TIMESTAMP DEFAULT NOW()
                )
            """)
            # 同步 sequence，避免 tag_id 衝突
            cur.execute("""
                SELECT setval(
                    pg_get_serial_sequence('tags', 'tag_id'),
                    COALESCE((SELECT MAX(tag_id) FROM tags), 0) + 1,
                    false
                )
            """)
            log.info("[_ensure_formal_table] sequence 已同步")
            # 確保 system 欄位存在（舊表可能沒有）
            cur.execute("""
                DO $$
                BEGIN
                    IF NOT EXISTS (
                        SELECT 1 FROM information_schema.columns
                        WHERE table_name = 'tags'
                        AND column_name = 'system'
                    ) THEN
                        ALTER TABLE tags
                        ADD COLUMN system VARCHAR(100);
                    END IF;
                END $$;
            """)

    def import_formal(self, derived_rows: list, *, transaction=None) -> dict:
        """將推導後的資料寫入 tags 正式表"""
        log.info(f"[import_formal] 開始寫入，共 {len(derived_rows)} 筆")
        if not derived_rows:
            log.warning("[import_formal] derived_rows 為空，跳過")
            return {"inserted": 0, "skipped": 0, "errors": [], "total": 0}

        inserted = 0
        skipped = 0
        errors = []
        new_tagnames = []   # 本次「新插入」（非更新）的 tagname，供回滾時只刪這些

        try:
            with (self._get_conn() if transaction is None else nullcontext(transaction)) as conn:
                self._ensure_formal_table(conn)
                log.info("[import_formal] 正式表 tags 已確認存在")
                with conn.cursor() as cur:
                    # 先查出本批中「已存在」的 tagname，區分新插入 vs 更新（回滾只刪新插入的）
                    batch_tagnames = [r.get("tagname", "") for r in derived_rows if r.get("tagname")]
                    existing_tagnames = set()
                    if batch_tagnames:
                        cur.execute("SELECT tagname FROM tags WHERE tagname = ANY(%s)", (batch_tagnames,))
                        existing_tagnames = {r[0] for r in cur.fetchall()}
                    for i, row in enumerate(derived_rows):
                        tagname = row.get("tagname", "")
                        if not tagname:
                            log.warning(f"[import_formal] 第 {i} 筆 tagname 為空，跳過")
                            skipped += 1
                            continue
                        # 逐筆包 SAVEPOINT：PostgreSQL 同一 transaction 內一筆爆錯後，
                        # 若不回滾到 SAVEPOINT，後續所有指令都會收到
                        # "current transaction is aborted" 連環失敗，因此每筆獨立 SAVEPOINT，
                        # 失敗只回滾該筆，不影響後續資料寫入（作法與 import_collector_tags 一致）
                        try:
                            cur.execute("SAVEPOINT row_sp")
                            cur.execute("""
                                INSERT INTO tags
                                (tagname, description, node_name, driver_type,
                                 address, tablename, zone, bu, site, floor,
                                 system, owner, department, data_type,
                                 created_date)
                                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW())
                                ON CONFLICT (tagname) DO UPDATE SET
                                    description = EXCLUDED.description,
                                    node_name = EXCLUDED.node_name,
                                    driver_type = EXCLUDED.driver_type,
                                    address = EXCLUDED.address,
                                    tablename = EXCLUDED.tablename,
                                    zone = EXCLUDED.zone,
                                    bu = EXCLUDED.bu,
                                    site = EXCLUDED.site,
                                    floor = EXCLUDED.floor,
                                    system = EXCLUDED.system,
                                    owner = EXCLUDED.owner,
                                    department = EXCLUDED.department,
                                    data_type = EXCLUDED.data_type,
                                    updated_date = NOW()
                            """, (
                                tagname,
                                row.get("description", ""),
                                row.get("node_name", ""),
                                row.get("driver_type", ""),
                                row.get("address", ""),
                                row.get("tabname", ""),
                                row.get("zone", ""),
                                row.get("bu", ""),
                                row.get("site", ""),
                                row.get("floor", ""),
                                row.get("system", ""),
                                row.get("owner", ""),
                                row.get("department", ""),
                                row.get("data_type", "float"),
                            ))
                            cur.execute("RELEASE SAVEPOINT row_sp")
                            inserted += 1
                            if tagname not in existing_tagnames:
                                new_tagnames.append(tagname)
                            log.info(f"[import_formal] 寫入成功: {tagname}")
                        except Exception as e:
                            cur.execute("ROLLBACK TO SAVEPOINT row_sp")
                            log.error(f"[import_formal] 寫入失敗 tagname={tagname}: {e}")
                            errors.append({"tagname": tagname, "reason": str(e)})
        except Exception as e:
            log.error(f"[import_formal] 連線或建表失敗: {e}", exc_info=True)
            return {
                "inserted": inserted,
                "skipped": skipped,
                "errors": [{"tagname": "_connection", "reason": str(e)}],
                "total": len(derived_rows),
                "new_tagnames": new_tagnames,
            }

        log.info(f"[import_formal] 完成: inserted={inserted}, skipped={skipped}, errors={len(errors)}, new={len(new_tagnames)}")
        return {
            "inserted": inserted,
            "skipped": skipped,
            "errors": errors,
            "total": len(derived_rows),
            "new_tagnames": new_tagnames,
        }

    def delete_formal_by_tagnames(self, tagnames: list) -> int:
        """從正式表刪除指定 tagname 的資料（用於回滾）"""
        if not tagnames:
            return 0
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM tags WHERE tagname = ANY(%s)",
                    (tagnames,)
                )
                return cur.rowcount

    _ALLOWED_SEARCH_FIELDS = frozenset({
        'tagname', 'system', 'site', 'bu', 'floor', 'zone',
        'owner', 'department', 'driver_type', 'node_name', 'tablename',
        'description', 'address', 'data_type',
    })

    def search_formal_tags(self, conditions: list, logic: str,
                           page: int, page_size: int) -> dict:
        """多條件查詢正式 tags 表，回傳分頁結果與 SQL 預覽"""
        allowed_logic = 'AND' if logic.upper() != 'OR' else 'OR'
        where_parts, params, preview_parts = [], [], []

        for cond in conditions:
            field = (cond.get('field') or '').lower().strip()
            op = cond.get('op', 'contains')
            value = cond.get('value', '') or ''

            if field not in self._ALLOWED_SEARCH_FIELDS:
                continue

            if op == 'contains':
                where_parts.append(f'"{field}" ILIKE %s')
                params.append(f'%{value}%')
                preview_parts.append(f"{field} ILIKE '%{value}%'")
            elif op == 'equals':
                where_parts.append(f'"{field}" = %s')
                params.append(value)
                preview_parts.append(f"{field} = '{value}'")
            elif op == 'starts_with':
                where_parts.append(f'"{field}" ILIKE %s')
                params.append(f'{value}%')
                preview_parts.append(f"{field} ILIKE '{value}%'")
            elif op == 'ends_with':
                where_parts.append(f'"{field}" ILIKE %s')
                params.append(f'%{value}')
                preview_parts.append(f"{field} ILIKE '%{value}'")
            elif op == 'is_empty':
                where_parts.append(f'("{field}" IS NULL OR "{field}" = \'\')')
                preview_parts.append(f"({field} IS NULL OR {field} = '')")
            elif op == 'not_empty':
                where_parts.append(f'("{field}" IS NOT NULL AND "{field}" != \'\')')
                preview_parts.append(f"({field} IS NOT NULL AND {field} != '')")

        join_op = f' {allowed_logic} '
        where_sql = join_op.join(where_parts) if where_parts else '1=1'
        preview_where = join_op.join(preview_parts) if preview_parts else '1=1'
        sql_preview = f'SELECT * FROM tags WHERE {preview_where} ORDER BY tag_id DESC'

        offset = page * page_size
        with self._get_conn() as conn:
            with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                cur.execute(f'SELECT COUNT(*) FROM tags WHERE {where_sql}', params)
                total = cur.fetchone()['count']

                cur.execute(
                    f'SELECT tag_id,tagname,description,node_name,driver_type,address,'
                    f'tablename,zone,bu,site,floor,system,owner,department,data_type,'
                    f'created_date,updated_date FROM tags WHERE {where_sql} '
                    f'ORDER BY tag_id DESC LIMIT %s OFFSET %s',
                    params + [page_size, offset],
                )
                rows = [dict(r) for r in cur.fetchall()]

        total_pages = max(1, (total + page_size - 1) // page_size) if total > 0 else 0
        return {
            'data': rows,
            'total': total,
            'total_pages': total_pages,
            'sql_preview': sql_preview,
        }

    # Job 設定在 WebUI DB。token_enc 僅限發出 Reload 時讀取。
    def get_collector_jobs(self):
        with self._get_conn() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("""SELECT id, job_name, endpoint_id, db_type, reload_url, role, enabled,
                                  description, revision FROM collector_job ORDER BY endpoint_id, id""")
            return [dict(row) for row in cur.fetchall()]

    def get_collector_job(self, job_id):
        with self._get_conn() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute("SELECT * FROM collector_job WHERE id = %s", (job_id,))
            return cur.fetchone()

    def save_collector_job(self, job_id, fields, token_enc):
        # 舊版呼叫端沒有 db_type，更新時保留原設定。
        values = {"db_type": None, **fields, "id": job_id, "token_enc": token_enc}
        with self._get_conn() as conn, conn.cursor() as cur:
            if job_id is None:
                cur.execute("""
                    INSERT INTO collector_job
                        (job_name, endpoint_id, reload_url, token_enc, role, enabled, description, db_type)
                    VALUES (%(job_name)s, %(endpoint_id)s, %(reload_url)s, %(token_enc)s,
                            %(role)s, %(enabled)s, %(description)s, COALESCE(%(db_type)s, 'auto')) RETURNING id
                """, values)
            else:
                cur.execute("""
                    UPDATE collector_job SET job_name=%(job_name)s, endpoint_id=%(endpoint_id)s,
                        reload_url=%(reload_url)s, token_enc=COALESCE(%(token_enc)s, token_enc),
                        role=%(role)s, enabled=%(enabled)s, description=%(description)s,
                        db_type=COALESCE(%(db_type)s, db_type), revision=revision+1
                    WHERE id=%(id)s AND (reload_url=%(reload_url)s OR %(token_enc)s IS NOT NULL)
                    RETURNING id
                """, values)
            row = cur.fetchone()
            return row[0] if row else None

    def delete_collector_job(self, job_id):
        with self._get_conn() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM collector_job WHERE id=%s", (job_id,))
            return cur.rowcount > 0

    def read_collector_endpoints(self, targets):
        """以完整名查詢。外部對照有前後空白視為無效，即使另有正常列也不得略過。"""
        with self._get_collector_conn() as conn, conn.cursor() as cur:
            cur.execute("""
                SELECT DISTINCT target_table, endpoint_id
                FROM table_endpoint_map
                WHERE lower(regexp_replace(target_table, '^[[:space:]]+|[[:space:]]+$', '', 'g')) = ANY(%s)
            """, (list(targets),))
            matches = []
            for table, endpoint in cur.fetchall():
                if table != table.strip() or (endpoint and endpoint != endpoint.strip()):
                    endpoint = None
                matches.append((table.strip().lower(), endpoint))
            return matches

    def read_table_candidates(self, base_names):
        """Step 4 一次找出同名表，連格式有誤的候選也交給預覽核對，保留原文。"""
        with self._get_collector_conn() as conn, conn.cursor() as cur:
            cur.execute("""
                SELECT DISTINCT target_table, endpoint_id
                FROM table_endpoint_map
                WHERE lower(regexp_replace(
                    rtrim(regexp_replace(target_table, '[[:space:]"]', '', 'g'), '.'),
                    '^.*[.]', '')) = ANY(%s)
                ORDER BY target_table, endpoint_id
            """, (list(base_names),))
            return cur.fetchall()

    # ── Collector DB 寫入 ──────────────────────────────

    def _get_collector_conn_params(self):
        """取得 Collector DB 連線參數（同主機，僅 database 不同）"""
        collector_db = os.getenv("COLLECTOR_DB_DATABASE", "").strip()
        if not collector_db:
            raise RuntimeError("未設定 COLLECTOR_DB_DATABASE 環境變數")
        params = dict(self.conn_params)
        params["database"] = collector_db
        return params

    @contextmanager
    def _get_collector_conn(self):
        params = self._get_collector_conn_params()
        conn = psycopg2.connect(**params)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def test_collector_connection(self) -> dict:
        """測試 Collector DB 連線"""
        with self._get_collector_conn() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT version()")
                version = cur.fetchone()[0]
                return {"success": True, "version": version}

    def _ensure_collector_tags_table(self, conn):
        """確保 Collector DB 的 tags 表存在"""
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS tags (
                    tag_id SERIAL PRIMARY KEY,
                    tagname VARCHAR(255) NOT NULL UNIQUE,
                    tag_address VARCHAR(500),
                    scan_group VARCHAR(255) DEFAULT '',
                    unit VARCHAR(100) DEFAULT '',
                    description TEXT,
                    enable BOOLEAN DEFAULT TRUE,
                    target_table VARCHAR(255),
                    created_at TIMESTAMP DEFAULT NOW(),
                    updated_at TIMESTAMP DEFAULT NOW()
                );
                DO $$
                BEGIN
                    IF NOT EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid = 'tags'::regclass
                                   AND attname = 'unit' AND NOT attisdropped) THEN
                        ALTER TABLE tags ADD COLUMN unit VARCHAR(100) DEFAULT '';
                    END IF;
                END $$;
            """)

    def import_collector_tags(self, rows: list, *, transaction=None) -> dict:
        """將推導後的資料寫入 Collector DB 的 tags 表"""
        log.info(f"[import_collector] 開始寫入 Collector tags，共 {len(rows)} 筆")
        if not rows:
            return {"inserted": 0, "errors": [], "total": 0}

        inserted = 0
        errors = []

        with (self._get_collector_conn() if transaction is None else nullcontext(transaction)) as conn:
            self._ensure_collector_tags_table(conn)

            # Collector 的 tags 表可能由外部系統預先建立（例如 enable 為 smallint 而非 boolean），
            # CREATE TABLE IF NOT EXISTS 對既有表不生效，故依實際欄位型別決定 enable 值的格式
            with conn.cursor() as cur:
                cur.execute("""
                    SELECT data_type FROM information_schema.columns
                    WHERE table_name = 'tags' AND column_name = 'enable'
                """)
                r = cur.fetchone()
            enable_type = (r[0] if r else "boolean").lower()

            def _conv_enable(v):
                b = bool(v)
                return b if enable_type == "boolean" else int(b)

            with conn.cursor() as cur:
                for row in rows:
                    tagname = row.get("tagname", "")
                    if not tagname:
                        continue
                    if not row.get("tag_address"):
                        errors.append({"tagname": tagname, "reason": "缺少 Channel 或 Device，無法組成 Collector 讀取位址"})
                        continue
                    # 逐筆包 SAVEPOINT：PostgreSQL 同一 transaction 內一筆爆錯後，
                    # 若不回滾到 SAVEPOINT，後續所有指令都會收到
                    # "current transaction is aborted" 連環失敗，因此每筆獨立 SAVEPOINT，
                    # 失敗只回滾該筆，不影響後續資料寫入
                    try:
                        cur.execute("SAVEPOINT row_sp")
                        cur.execute("""
                            INSERT INTO tags
                            (tagname, tag_address, scan_group, unit, description,
                             enable, target_table)
                            VALUES (%s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (tagname) DO UPDATE SET
                                tag_address = EXCLUDED.tag_address,
                                scan_group = EXCLUDED.scan_group,
                                unit = COALESCE(NULLIF(EXCLUDED.unit, ''), tags.unit),
                                description = EXCLUDED.description,
                                enable = EXCLUDED.enable,
                                target_table = EXCLUDED.target_table,
                                updated_at = NOW()
                        """, (
                            tagname,
                            row.get("tag_address", ""),
                            row.get("scan_group") or "high_freq",
                            row.get("unit") or "",
                            row.get("description", ""),
                            _conv_enable(row.get("enable", True)),
                            row.get("target_table", ""),
                        ))
                        cur.execute("RELEASE SAVEPOINT row_sp")
                        inserted += 1
                    except Exception as e:
                        cur.execute("ROLLBACK TO SAVEPOINT row_sp")
                        log.error(f"[import_collector] 寫入失敗 tagname={tagname}: {e}")
                        errors.append({"tagname": tagname, "reason": str(e)})

        log.info(f"[import_collector] 完成: inserted={inserted}, errors={len(errors)}")
        return {"inserted": inserted, "errors": errors, "total": len(rows)}

    # ── Tag 推導邏輯 ──────────────────────────────────

    def _load_derive_caches(self):
        """載入推導用的參照表快取"""
        devices = {d["device_name"]: d for d in self.get_devices()}
        profiles = {p["name"]: p for p in self.get_tb_profiles()}
        locations = self.get_locations()
        return devices, profiles, locations

    def derive_kw_fields(self, staging_rows: list) -> list:
        """推導 Kepware 建點欄位（channel / device / tag_groups / address）
        若暫存列有 kw_channel/kw_device/kw_tag_groups 覆寫值，優先使用。"""
        devices, profiles, locations = self._load_derive_caches()
        results = []
        for row in staging_rows:
            base = _derive_base_fields(row, devices, profiles, locations)
            if not base:
                continue
            # 覆寫優先：使用者在 UI 手動設定的值優先於推導值
            channel_name, device_name, tag_groups = _kw_path(row, base)
            address = _sensor_address(base["io_address"], base["driver_type"])
            overridden = bool(
                (row.get("kw_channel") and row["kw_channel"] != base["channel_name"])
                or (row.get("kw_device") and row["kw_device"] != base["device_name"])
                or tag_groups != base["tag_groups"]
                or (row.get("kw_data_type") is not None)
            )
            results.append({
                "id": row.get("id"),
                "tag_name": base["tag_name"],
                "tb_type": base["tb_type"],
                "channel_name": channel_name,
                "device_name": device_name,
                "tag_groups": tag_groups,
                "address": address,
                "description": row.get("description", ""),
                "driver_type": base["driver_type"],
                "profile_exists": base["profile_exists"],
                "data_type": _resolve_kw_data_type(row),
                "overridden": overridden,
                # Gateway 自動路由的依據（棟別/園區）；缺值為空字串
                "site": base["site"],
                "zone": base["zone"],
            })
        return results

    def update_kw_overrides(self, staging_id: int,
                             channel: str, device: str, tag_groups: str,
                             data_type=None) -> bool:
        """儲存使用者手動覆寫的 channel/device/tag_groups/data_type 到暫存表。
        data_type 為空字串或 None 都存成 NULL，代表清除覆寫、回到預設 Float(8)。"""
        dt = None
        if data_type not in (None, ""):
            try:
                dt = int(data_type)
            except (TypeError, ValueError):
                dt = None
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """UPDATE scada_tag_config
                       SET kw_channel = %s, kw_device = %s, kw_tag_groups = %s,
                           kw_data_type = %s
                       WHERE id = %s""",
                    (channel or None, device or None,
                     tag_groups if tag_groups is not None else None,
                     dt,
                     staging_id),
                )
                return cur.rowcount > 0

    # kw-override 部分更新：欄位名稱 → 暫存表欄位
    _KW_OVERRIDE_COLUMNS = {
        "channel": "kw_channel",
        "device": "kw_device",
        "tag_groups": "kw_tag_groups",
        "data_type": "kw_data_type",
    }

    def patch_kw_overrides(self, staging_id: int, fields: dict) -> bool:
        """部分更新 Step 3 手動覆寫：只對 fields 內有的鍵產生 SET 子句，沒給的欄位維持原值。
        有給的欄位語意與 update_kw_overrides 相同：
          channel / device：空字串或 None → NULL（清除覆寫、回到推導值）
          tag_groups：空字串存空字串（= device 根層級覆寫，不是 NULL）；只有 None 才存 NULL
          data_type：None 或空字串 → NULL（清除覆寫、回到預設 Float(8)），其餘轉整數
        fields 為空或含未知鍵 → ValueError。暫存列不存在回 False。"""
        if not fields:
            raise ValueError("至少需提供一個要更新的欄位")
        unknown = set(fields) - set(self._KW_OVERRIDE_COLUMNS)
        if unknown:
            raise ValueError(f"不支援的欄位: {', '.join(sorted(unknown))}")

        set_parts = []
        params = []
        for key, column in self._KW_OVERRIDE_COLUMNS.items():
            if key not in fields:
                continue
            value = fields[key]
            if key in ("channel", "device"):
                value = value or None
            elif key == "data_type":
                dt = None
                if value not in (None, ""):
                    try:
                        dt = int(value)
                    except (TypeError, ValueError):
                        dt = None
                value = dt
            # tag_groups 原樣存入：空字串 = device 根層級覆寫（不是 NULL），None 才存 NULL
            set_parts.append(f"{column} = %s")
            params.append(value)
        params.append(staging_id)
        with self._get_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    f"UPDATE scada_tag_config SET {', '.join(set_parts)} WHERE id = %s",
                    params,
                )
                return cur.rowcount > 0

    def _existing_collector_settings(self, names: list) -> dict:
        """一次讀取既有 Job 的群組和單位，預覽不修改 Collector schema。"""
        if not names or not os.getenv("COLLECTOR_DB_DATABASE", "").strip():
            return {}
        with self._get_collector_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT to_regclass('tags')")
            if cur.fetchone()[0] is None:
                return {}
            # 舊表可能尚未有 unit，第一次執行寫入時才會補欄位。
            cur.execute("""
                SELECT tagname, scan_group, to_jsonb(t)->>'unit', target_table
                FROM tags t WHERE tagname = ANY(%s)
            """, (names,))
            return {name: (group, unit, target) for name, group, unit, target in cur.fetchall()}

    def derive_pg_fields(self, staging_rows: list) -> list:
        """推導 PG 正式表欄位"""
        devices, profiles, locations = self._load_derive_caches()
        ownerships = self.get_ownerships()
        owner_dept = {o.get("data_owner") or o.get("owner"): o["department"] for o in ownerships}
        units = self.get_unit_mappings()
        previous = self._existing_collector_settings([r.get("tag_name") for r in staging_rows])

        results = []
        for row in staging_rows:
            base = _derive_base_fields(row, devices, profiles, locations)
            if not base:
                continue

            site = row.get("site", "")
            data_owner = row.get("data_owner", "")
            department = owner_dept.get(data_owner, "")
            channel, device, group = _kw_path(row, base)
            # Job 讀的是 Kepware 上的 Tag，與現場驅動程式的來源地址分開。
            job_address = _collector_address(channel, device, group, base["tag_name"])

            matched_loc = base["matched_loc"]
            bu = matched_loc["bu"] if matched_loc else ""
            zone = matched_loc["zone"] if matched_loc else ""

            # 正式表只採 Profile 對照。Collector 完整表名由 Step 4 另行核對。
            mapped = base["tabname"] or ""
            tag_key = "_" + base["tag_name"].upper() + "_"
            prev_group, prev_unit, prev_table = previous.get(base["tag_name"], ("", "", ""))
            scan_group = (row.get("scan_group") or "").strip() or (prev_group or "").strip()
            unit = (row.get("unit") or "").strip() or (prev_unit or "").strip()
            if not unit:
                unit = next((m["unit"] for m in units if f"_{m['keyword']}_" in tag_key), "")

            results.append({
                "id": row.get("id"),
                "tagname": base["tag_name"],
                "description": row.get("description", ""),
                "node_name": row.get("scada_node_name", ""),
                "driver_type": base["driver_type"],
                "address": row.get("io_address", ""),
                "tabname": mapped,
                "zone": zone,
                "bu": bu,
                "site": site,
                "floor": base["floor"],
                "system": base["system"],
                "owner": data_owner,
                "department": department,
                "data_type": "float",
                "scan_group": scan_group.lower() or "high_freq",
                "unit": unit,
                "profile_name": base["tb_type"],
                "previous_target": prev_table or "",
                "target_table": "",
                "target_source": "mapping" if mapped.strip() else "missing",
                "tag_address": job_address,
            })
        return results

    def derive_scale_fields(self, staging_rows: list) -> list:
        """推導 Kepware Tag Scaling 與 Data Type 設定"""
        devices, profiles, locations = self._load_derive_caches()
        results = []
        for row in staging_rows:
            base = _derive_base_fields(row, devices, profiles, locations)
            if not base:
                continue

            # 覆寫優先：與 derive_kw_fields 一致，確保 Step 3 建點路徑與 Step 5 Scale 路徑相同
            channel_name, device_name, tag_groups = _kw_path(row, base)

            full_tag_name = (f"{tag_groups}.{base['tag_name']}"
                             if tag_groups else base["tag_name"])

            scale_enabled = row.get("scale_enabled")
            scale_error = None
            if scale_enabled:
                raw_low = row.get("raw_low")
                raw_high = row.get("raw_high")
                scaled_low = row.get("scaled_low")
                scaled_high = row.get("scaled_high")
                # 找出缺哪些範圍值，缺就標記錯誤而非靜默降級為「不設 Scale」，
                # 避免使用者明明填了 scale_enabled=true 卻收不到任何錯誤或警告
                missing = [n for n, v in (("raw_low", raw_low), ("raw_high", raw_high),
                                          ("scaled_low", scaled_low), ("scaled_high", scaled_high))
                           if v is None]
                if missing:
                    scaling_type = 0
                    scale_error = f"scale_enabled 為 true 但缺少 {', '.join(missing)}"
                else:
                    scaling_type = 1
            else:
                # scale_enabled 為 falsy（沒填/false）→ 不設 Scale 為正常既有設計，不視為錯誤
                scaling_type = 0
                raw_low = raw_high = scaled_low = scaled_high = None

            entry = {
                "id": row.get("id"),
                "tag_name": base["tag_name"],
                "tb_type": base["tb_type"],
                "channel_name": channel_name,
                "device_name": device_name,
                "full_tag_name": full_tag_name,
                "scale_enabled": bool(scale_enabled),
                "scaling_type": scaling_type,
                "data_type": _resolve_kw_data_type(row),
                "scale_error": scale_error,
                # Gateway 自動路由的依據（棟別/園區）；缺值為空字串
                "site": base["site"],
                "zone": base["zone"],
            }
            if scaling_type == 1:
                entry.update({
                    "scaling_raw_low": float(raw_low),
                    "scaling_raw_high": float(raw_high),
                    "scaling_scaled_low": float(scaled_low),
                    "scaling_scaled_high": float(scaled_high),
                    "scaling_clamp_low": False,
                    "scaling_clamp_high": False,
                    "scaling_scaled_data_type": 8,
                })
            results.append(entry)
        return results


# ── 工具函式 ──────────────────────────────────────────

def _kw_path(row: dict, base: dict) -> tuple:
    """建點、Collector 和 Scale 共用覆寫規則。空字串表示 Device 根目錄。"""
    group = row.get("kw_tag_groups")
    return (row.get("kw_channel") or base["channel_name"],
            row.get("kw_device") or base["device_name"],
            group if group is not None else base["tag_groups"])


def _sensor_address(io_address: str, driver_type: str) -> str:
    """CSV 已提供現場位址。OPC 類驅動僅補協定前綴，與建點路徑無關。"""
    if not io_address or driver_type.upper() not in ("OPC", "OPC_UA"):
        return io_address
    prefix = "ns=2;s="
    if io_address == prefix:
        return ""
    return io_address if io_address.startswith(prefix) else prefix + io_address


def _collector_address(channel, device, group, tag_name):
    """Job 依 Kepware 的建點路徑及 Tag Name 讀取。"""
    if not channel or not device or not tag_name:
        return ""
    path = f"{channel}.{device}."
    if group:
        path += f"{group}."
    return f"ns=2;s={path}{tag_name}"


def _derive_base_fields(row: dict, devices_cache: dict,
                        profiles_cache: dict, locations: list) -> dict:
    """共用推導邏輯，回傳 site_prefix/floor/system/driver_type/nodename/
    tb_type/channel_name/device_name/tag_groups/io_address/profile_exists/tabname/matched_loc，
    以及供 Gateway 路由用的 site（strip 後的暫存列 site）/ zone（location_config 比對結果，缺值為空字串）。
    若 tag_name 為空回傳 None。
    """
    tag_name = row.get("tag_name", "")
    if not tag_name:
        return None
    parts = tag_name.split("_")

    site_prefix = parts[0] if len(parts) > 0 else ""
    floor = parts[1] if len(parts) > 1 else ""
    if floor.upper() == "BF":
        floor = "B1F"
    system = (row.get("system_code") or "").strip() or (parts[2] if len(parts) > 2 else "")

    io_device = row.get("io_device", "")
    driver_type = _resolve_driver_type(io_device, devices_cache)

    scada_node_name = (row.get("scada_node_name") or "").strip()
    site_val = (row.get("site") or "").strip()
    system_code_val = (row.get("system_code") or "").strip()
    if scada_node_name:
        nodename = scada_node_name.replace("_", "")
    elif site_val or system_code_val:
        nodename = site_val + system_code_val
    else:
        nodename = site_prefix + system

    matched_loc = next((l for l in locations if l["site"] == site_val), None)
    # 供 Gateway 自動路由使用的 site / zone（缺值給空字串；IFIX 分支內另有自己的 zone 處理，維持不變）
    out_zone = (matched_loc["zone"] if matched_loc else "") or ""

    csv_profile = (row.get("device_profile") or "").strip()
    if csv_profile:
        tb_type = csv_profile
    elif driver_type.upper() == "IFIX":
        zone = matched_loc["zone"] if matched_loc else ""
        tb_type = f"{nodename}-{zone}-{site_prefix}-{system}"
    else:
        tb_type = f"{nodename}-{system}-{floor}-{system}"

    tp = tb_type.split("-")
    channel_name = tp[0] if len(tp) > 0 else ""
    device_name = tp[1] if len(tp) > 1 else ""
    tag_groups = ".".join(tp[2:]) if len(tp) > 2 else ""

    profile_exists = tb_type in profiles_cache
    tabname = profiles_cache.get(tb_type, {}).get("description", "")

    return {
        "tag_name": tag_name,
        "site_prefix": site_prefix,
        "floor": floor,
        "system": system,
        "driver_type": driver_type,
        "nodename": nodename,
        "tb_type": tb_type,
        "channel_name": channel_name,
        "device_name": device_name,
        "tag_groups": tag_groups,
        "io_address": row.get("io_address") or "",
        "profile_exists": profile_exists,
        "tabname": tabname,
        "matched_loc": matched_loc,
        "site": site_val,
        "zone": out_zone,
    }


def _resolve_driver_type(io_device: str, devices_cache: dict) -> str:
    """解析 driver_type：先查 device_config 表，查不到就用 io_device 值本身判斷"""
    device_info = devices_cache.get(io_device, {})
    driver_type = device_info.get("driver_type", "")
    val = (driver_type or io_device or "").strip().upper().replace("-", "_")
    if val in ("IFIX_OPC", "IFIX"):
        return "IFIX"
    if val in ("OPC_UA", "OPCUA"):
        return "OPC_UA"
    if val in ("OPC", "IGS"):
        return "OPC"
    if driver_type:
        return driver_type
    # 未設定對照時，仍支援帶有設備編號的名稱。
    if "OPC_UA" in val or "OPCUA" in val:
        return "OPC_UA"
    if "OPC" in val or "IGS" in val:
        return "OPC"
    if "IFIX" in val:
        return "IFIX"
    return io_device


def _get(row: dict, *keys) -> str:
    """嘗試多個 key 取值"""
    for k in keys:
        val = row.get(k)
        if val is not None:
            return str(val).strip()
    return ""


def _row_get_ci(row: dict, *keys):
    """不分大小寫比對多個欄位別名取值（表頭先 strip 再 lower 後比對）。
    找到回傳 strip 後的字串，找不到回傳 None。
    解決 CSV 表頭大小寫變體（如 'I/O Address' vs 'I/O ADDRESS'）被靜默對成空值的問題。"""
    wanted = {k.strip().lower() for k in keys}
    for rk, rv in row.items():
        if rk and rk.strip().lower() in wanted:
            return str(rv).strip() if rv is not None else ""
    return None


# Kepware tag 資料型別 enum（依 Kepware API Gateway 文件）
KW_DATA_TYPE_DEFAULT = 8      # Float：實務上 9 成點位皆為此型別，故作為預設值


def _resolve_kw_data_type(row: dict) -> int:
    """決定 Kepware tag 的 data_type：暫存表 kw_data_type 有值就用（使用者手動覆寫），
    否則回傳預設的 Float(8)。與 scale_enabled 無關——不論是否需要 Scale，
    tag 都需要正確的資料型別。"""
    v = row.get("kw_data_type")
    if v is None:
        return KW_DATA_TYPE_DEFAULT
    try:
        return int(v)
    except (TypeError, ValueError):
        return KW_DATA_TYPE_DEFAULT


def _parse_bool(val) -> bool:
    if isinstance(val, bool):
        return val
    s = str(val).strip().lower()
    return s in ("true", "1", "yes", "on", "enabled")


def _parse_num(val):
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None
