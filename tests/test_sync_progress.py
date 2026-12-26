"""Step 4 跨庫部分失敗、重啟續作、Step 6 待辦與過期確認。"""
from unittest.mock import Mock

import pytest
import requests

from app import main, reload_queue
from tests.exec_helpers import post_pg, seed_destination, seed_kw_row
from tests.test_collector_jobs import OP, ADMIN, JOBS, ROUTES, RELOAD, reply, settings, create

PG = main.pg_client


def sql(query, collector=False):
    with (PG._get_collector_conn() if collector else PG._get_conn()) as conn, conn.cursor() as cur:
        cur.execute(query)
        return cur.fetchall() if cur.description else None


def pending(client):
    res = client.post(ROUTES, headers=OP, json={"targets": []})
    assert res.status_code == 200, res.text
    return res.json()


@pytest.fixture
def destination(api_client):
    job = seed_destination(api_client, "DEST")
    PG.upsert_tb_profile("CH1-DEV1-2F-CHS", "DEST")
    seed_kw_row("T1")
    return job


def test_partial_save_reuses_verified_formal_and_accumulates_jobs(api_client, destination):
    sql("ALTER TABLE tags ADD CONSTRAINT reject CHECK (tagname <> 'T1')", True)
    seed_kw_row("T2")
    result = post_pg(api_client, OP).json()
    assert result["inserted"] == 2 and result["collector_inserted"] == 1
    assert pending(api_client)["pending_targets"] == {"DEST": 1}
    assert sql("SELECT formal_status,collector_status,pg_status FROM scada_tag_config ORDER BY id") == [
        ("done", "failed", "pending"), ("done", "done", "done")]
    before = sql("SELECT tagname,xmin FROM tags ORDER BY tagname")
    PG.ensure_schema()
    sql("ALTER TABLE tags DROP CONSTRAINT reject", True)
    result = post_pg(api_client, OP).json()
    assert result["inserted"] == 0 and result["formal_reused"] == result["collector_inserted"] == 1
    assert sql("SELECT tagname,xmin FROM tags ORDER BY tagname") == before
    PG.clear_staging()
    assert pending(api_client)["pending_targets"] == {"DEST": 2}


def test_collector_failure_preserves_tags_and_requires_new_preview(api_client, destination, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(PG, "import_collector_tags", Mock(side_effect=RuntimeError("broken")))
        result = post_pg(api_client, OP)
        assert result.status_code == 500 and "已保留" in result.text
    assert sql("SELECT tagname FROM tags") == [("T1",)]
    assert not pending(api_client)["pending_targets"]
    with monkeypatch.context() as patch:
        patch.delenv("COLLECTOR_DB_DATABASE")
        assert post_pg(api_client, OP).status_code == 422
    sql("UPDATE tags SET address='manual'")
    preview = api_client.post("/api/pg/derive/pg", headers=OP, json={}).json()
    assert preview["data"][0]["formal_status"] == "pending"
    assert post_pg(api_client, OP).json()["inserted"] == 1
    assert sql("SELECT address FROM tags") == [("PLC.T1",)]


def test_formal_failure_does_not_write_collector(api_client, destination):
    with PG._get_conn() as conn:
        PG._ensure_formal_table(conn)
    sql("ALTER TABLE tags ADD CHECK(tagname <> 'T1')")
    assert post_pg(api_client, OP).json()["errors"][0]["tagname"] == "T1"
    assert not sql("SELECT tagname FROM tags", True)
    assert sql("SELECT formal_status,collector_status,pg_status FROM scada_tag_config") == [
        ("failed", "pending", "pending")]
    assert not pending(api_client)["pending_targets"]


def test_pending_reload_needs_current_manual_confirmation(api_client, destination, monkeypatch):
    post = Mock(return_value=reply(204, b""))
    monkeypatch.setattr(requests.Session, "post", post)
    assert post_pg(api_client, OP).status_code == 200
    version = pending(api_client)["pending_versions"][str(destination)]
    body = {"job_id": destination, "revision": 1, "pending_version": version}
    assert api_client.post(RELOAD, headers=ADMIN, json={**body, "source": "test"}).status_code == 200
    assert pending(api_client)["pending_targets"] == {"DEST": 1}
    seed_kw_row("T2")
    assert post_pg(api_client, OP).status_code == 200
    assert api_client.post(RELOAD, headers=OP, json=body).status_code == 409
    assert post.call_count == 1
    body["pending_version"] = pending(api_client)["pending_versions"][str(destination)]
    post.return_value = reply(500, b"")
    assert api_client.post(RELOAD, headers=OP, json=body).status_code == 502
    assert pending(api_client)["pending_targets"] == {"DEST": 2}

    def concurrent(*args, **kwargs):
        with PG._get_conn() as conn, conn.cursor() as cur:
            reload_queue.record(cur, {(destination, "testpg", "DEST"): 4})
        return reply(204, b"")
    post.side_effect = concurrent
    assert api_client.post(RELOAD, headers=OP, json=body).status_code == 200
    assert pending(api_client)["pending_targets"] == {"DEST": 4}
    sql("UPDATE table_endpoint_map SET endpoint_id='other'", True)
    state = pending(api_client)
    assert state["pending_warnings"] and not state["pending_versions"]
    assert sql("SELECT count(*) FROM collector_reload_pending") == [(1,)]


def test_moving_last_tag_and_resume_after_collector_commit(api_client, destination, monkeypatch):
    original = create(api_client, endpoint="old")
    sql("INSERT INTO table_endpoint_map VALUES ('OLD','old')", True)
    sql("INSERT INTO tags(tagname,target_table,enable) VALUES('T1','OLD',1)", True)
    assert post_pg(api_client, OP).status_code == 422
    assert sql("SELECT target_table FROM tags", True) == [("OLD",)]
    sql("INSERT INTO tags(tagname,target_table,enable) VALUES('KEEP','OLD',1)", True)
    with monkeypatch.context() as patch:
        patch.setattr(reload_queue, "record", Mock(side_effect=RuntimeError("commit interrupted")))
        assert post_pg(api_client, OP).status_code == 500
    assert sql("SELECT target_table FROM tags WHERE tagname='T1'", True) == [("DEST",)]
    assert post_pg(api_client, OP).json()["formal_reused"] == 1
    state = pending(api_client)
    assert state["pending_targets"] == {"DEST": 1, "OLD": 1}
    assert set(state["pending_versions"]) == {str(original), str(destination)}


def test_job_type_preserved_for_old_settings_request(api_client):
    job = create(api_client, db_type="oracle")
    result = api_client.put(f"{JOBS}/{job}", headers=ADMIN, json=settings(token=""))
    assert result.status_code == 200
    assert PG.get_collector_job(job)["db_type"] == "oracle"
    assert api_client.put(f"{JOBS}/{job}", headers=ADMIN, json=settings(db_type="bad")).status_code == 422


def test_upgrade_legacy_progress_and_job_is_idempotent(pg_client):
    from pathlib import Path
    # 直接建立升級前的主庫，再由啟動程式執行遷移。
    with pg_client._get_conn() as conn, conn.cursor() as cur:
        cur.execute((Path(main.BASE_DIR) / "app/migrations/001_collector_job.sql").read_text())
        cur.execute("""INSERT INTO collector_job(job_name,endpoint_id,reload_url,role,token_enc)
                       VALUES ('existing','kep1','http://example.invalid/reload','primary','encrypted')""")
        cur.execute("INSERT INTO scada_tag_config(tag_name,pg_status) VALUES ('OLD','done'),('NEXT','pending')")
    for _ in range(2):
        pg_client.ensure_schema()
    with pg_client._get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT db_type, revision, token_enc FROM collector_job")
        assert cur.fetchall() == [("auto", 1, "encrypted")]
        cur.execute("SELECT formal_status,collector_status,collector_origins FROM scada_tag_config ORDER BY id")
        assert cur.fetchall() == [("done", "unknown", []), ("pending", "pending", [])]
        cur.execute("SELECT count(*) FROM collector_reload_pending")
        assert cur.fetchone()[0] == 0


def test_move_rechecks_endpoint_before_collector_write(api_client, destination, monkeypatch):
    create(api_client, endpoint="old")
    sql("INSERT INTO table_endpoint_map VALUES ('OLD','old')", True)
    sql("INSERT INTO tags(tagname,target_table,enable) VALUES('T1','OLD',1),('KEEP','OLD',1)", True)
    formal = PG.import_formal

    def concurrent(*args, **kwargs):
        result = formal(*args, **kwargs)
        sql("UPDATE tags SET enable=0 WHERE tagname='KEEP'", True)
        return result

    monkeypatch.setattr(PG, "import_formal", concurrent)
    response = post_pg(api_client, OP)
    assert response.status_code == 422 and "Collector 未移轉" in response.text
    assert sql("SELECT target_table FROM tags WHERE tagname='T1'", True) == [("OLD",)]
    assert sql("SELECT formal_status,collector_status FROM scada_tag_config") == [("done", "failed")]
    assert not pending(api_client)["pending_targets"]
