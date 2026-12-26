"""同步下架的雙庫、模擬 Gateway 和模擬 Job 整合測試。"""
from unittest.mock import Mock

import pytest
import requests

from app import main as m, tag_delete
from tests.exec_helpers import URL_A, URL_B, auth, make_two_gateways, post_delete
from tests.fake_kepware import make_fake_kepware_client, poll_task, http_error
from tests.test_collector_jobs import create, make_map, reply

OP = auth("operator")
TAG = "K66_B1F_WWWT_COD_TK302"
PROFILE = "K66P1WWWT.WWWT.B1F.WWWT"
ADDRESS = f"ns=2;s={PROFILE}.{TAG}"
PG = m.pg_client


def upload(client, body):
    result = client.post("/api/csv/upload", headers=OP,
                         files={"file": ("delete.csv", body.encode("utf-8-sig"), "text/csv")})
    assert result.status_code == 200, result.text
    return result.json()["upload_id"]


def run(client, uid, preview=None, **kw):
    resp = post_delete(client, OP, uid, dry_run=preview is None, preview_task_id=preview, **kw)
    assert resp.status_code == 200, resp.text
    tid = resp.json()["task_id"]
    return tid, poll_task(client, OP, tid)["summary"]


def seed(rows):
    assert PG.import_formal(rows)["inserted"] == len(rows)
    assert PG.import_collector_tags(rows)["inserted"] == len(rows)


def sql(query, collector=False):
    with (PG._get_collector_conn() if collector else PG._get_conn()) as conn, conn.cursor() as cur:
        cur.execute(query)
        return cur.fetchall() if cur.description else None


def tables():
    return [sql("SELECT tagname FROM tags WHERE tagname NOT IN ('KEEP178','KEEP179') ORDER BY tagname", True),
            sql("SELECT tagname FROM tags ORDER BY tagname")]


@pytest.fixture
def setup(api_client, make_state, monkeypatch, tmp_path):
    monkeypatch.setattr(m, "CSV_STORE_DIR", str(tmp_path))
    a, b = make_two_gateways(structure_b={"K66P1WWWT": {"WWWT": ["B1F.WWWT"]}})
    first, second = make_state(), make_state()
    monkeypatch.setattr(m, "KepwareGatewayClient", make_fake_kepware_client({URL_A: first, URL_B: second}))
    second.set_remote_tag("K66P1WWWT", "WWWT", "B1F.WWWT", TAG)
    reload = Mock(return_value=reply(204, b""))
    monkeypatch.setattr(requests.Session, "post", reload)
    make_map()
    create(api_client)
    create(api_client, endpoint="kep178")
    # 各 Job 都有本次作業以外的啟用點。kep179 的保留點屬於不同表。
    sql("""INSERT INTO tags (tagname,tag_address,target_table,enable) VALUES
           ('KEEP179','ns=2;s=KEEP179','EXTRA',1),
           ('KEEP178','ns=2;s=KEEP178','Zone8_K88_PMS',1)""", True)
    seed([dict(tagname=TAG, tag_address=ADDRESS, target_table="Zone1_K3B_PMS", address="sensor")])
    uid = upload(api_client, f"name,type\n{TAG},{PROFILE}")
    return uid, first, second, reload


@pytest.mark.parametrize("change", [
    "DELETE FROM tags WHERE tagname='KEEP179'",
    "UPDATE tags SET enable=0 WHERE tagname='KEEP179'",
    "UPDATE tags SET target_table='SCHEMA.EXTRA' WHERE tagname='KEEP179'",
    "UPDATE table_endpoint_map SET endpoint_id='KEP179' WHERE target_table='extra'",
    "UPDATE table_endpoint_map SET endpoint_id='kep179 ' WHERE target_table='extra'",
], ids=["last", "disabled", "wrong-schema", "endpoint-case", "endpoint-space"])
def test_preview_refuses_to_empty_job(api_client, setup, change):
    uid, _, second, reload = setup
    sql(change, True)
    response = post_delete(api_client, OP, uid, dry_run=True)
    assert response.status_code == 400, response.text
    assert "kep179" in response.text and "舊 Session" in response.text
    assert tables() == [[(TAG,)], [(TAG,)]]
    assert not sql("SELECT * FROM tag_delete_pending")
    assert not second.login_calls and not reload.called


def test_last_enabled_tags_in_same_batch_block_other_endpoints_too(api_client, setup):
    _, first, second, reload = setup
    sql("DELETE FROM tags WHERE tagname='KEEP179'", True)
    seed([dict(tagname="T2", tag_address="ns=2;s=CHA.DEV1.T2", target_table="extra"),
          dict(tagname="T3", tag_address="ns=2;s=CHA.DEV1.T3", target_table="Zone8_K88_PMS")])
    uid = upload(api_client, f"name,type\n{TAG},{PROFILE}\nT2,CHA.DEV1\nT3,CHA.DEV1")
    before = tables()
    response = post_delete(api_client, OP, uid, dry_run=True)
    assert response.status_code == 400 and "kep179" in response.text
    assert tables() == before and not sql("SELECT * FROM tag_delete_pending")
    assert not first.login_calls and not second.login_calls and not reload.called


def test_boolean_survivor_counts_and_unaffected_empty_endpoint_does_not_block(api_client, setup):
    uid, _, second, reload = setup
    sql("""DELETE FROM tags WHERE tagname='KEEP178';
           ALTER TABLE tags ALTER COLUMN enable DROP DEFAULT;
           ALTER TABLE tags ALTER COLUMN enable TYPE boolean USING (enable=1)""", True)
    tid, _ = run(api_client, uid)
    _, result = run(api_client, uid, tid)
    assert result["success"] == 1, result
    assert sql("SELECT tagname, enable FROM tags", True) == [("KEEP179", True)]
    assert len(second.delete_tag_calls) == reload.call_count == 1


def test_survivor_disabled_after_precheck_blocks_before_any_progress(api_client, setup, monkeypatch):
    uid, _, second, reload = setup
    tid, _ = run(api_client, uid)
    original = tag_delete.unsubscribe

    def disable_then_unsubscribe(*args, **kwargs):
        # 模擬排隊後的核對已完成，另一個管理員在取消訂閱前停用剩餘點。
        sql("UPDATE tags SET enable=0 WHERE tagname='KEEP179'", True)
        return original(*args, **kwargs)

    monkeypatch.setattr(tag_delete, "unsubscribe", disable_then_unsubscribe)
    _, result = run(api_client, uid, tid)
    assert result["fail"] == 1 and "舊 Session" in str(result["errors"])
    assert tables() == [[(TAG,)], [(TAG,)]]
    assert not sql("SELECT * FROM tag_delete_pending")
    assert not second.delete_tag_calls and not reload.called


def test_reload_only_resume_does_not_recheck_already_removed_subscriptions(api_client, setup):
    uid, _, second, reload = setup
    tid, _ = run(api_client, uid)
    reload.return_value = reply(503, b"")
    _, failed = run(api_client, uid, tid)
    assert failed["fail"] == 1 and sql("SELECT stage FROM tag_delete_pending") == [("reload",)]
    sql("DELETE FROM tags WHERE tagname='KEEP179'", True)
    tid, preview = run(api_client, uid)
    assert preview["details"][0]["resume"]
    assert not second.delete_tag_calls and reload.call_count == 1


def test_k66_preview_delete_and_job_order(api_client, setup):
    uid, first, second, reload = setup
    sql("CREATE TABLE zone1_k3b_pms (v int); INSERT INTO zone1_k3b_pms VALUES (42)", True)
    assert post_delete(api_client, OP, uid).status_code == 409
    tid, preview = run(api_client, uid)
    item, = preview["details"]
    assert (item["gateway"], item["tag_name"], item["channel_name"], item["device_name"],
            item["tag_groups"], item["job_name"], item["formal"]) == (
        "GW-B", TAG, "K66P1WWWT", "WWWT", "B1F.WWWT", "Job-kep179", "待刪除")
    assert tables() == [[(TAG,)], [(TAG,)]]
    assert not first.login_calls and not second.login_calls and not reload.called
    assert not sql("SELECT * FROM tag_delete_pending")

    def check_order(url, **kw):
        assert url == "http://kep179.test:8777/reload"
        assert kw["headers"]["X-Reload-Token"] == "secret-kep179"
        assert tables() == [[], [(TAG,)]]
        assert not second.delete_tag_calls
        return reply(200, b'{"success":true}')

    reload.side_effect = check_order
    _, done = run(api_client, uid, tid)
    assert done["success"] == 1 and not done["fail"], done
    assert done["details"][0]["reload"] == "已完成"
    assert not first.delete_tag_calls
    assert second.delete_tag_calls == [dict(tag_name=TAG, channel_name="K66P1WWWT",
                                            device_name="WWWT", tag_group="B1F.WWWT")]
    assert tables() == [[], []]
    assert sql("SELECT * FROM zone1_k3b_pms", True) == [(42,)]
    assert not sql("SELECT * FROM tag_delete_pending")
    assert post_delete(api_client, OP, uid, preview_task_id=tid).status_code == 409


def test_two_gateways_share_reload_and_failed_job_resumes(api_client, setup):
    _, first, second, reload = setup
    first.set_remote_tag("CHA", "DEV1", "2F.CHS", "T2")
    first.set_remote_tag("CHA", "DEV1", "", "T3")
    seed([dict(tagname="T2", tag_address="ns=2;s=CHA.DEV1.2F.CHS.T2", target_table="extra"),
          dict(tagname="T3", tag_address="ns=2;s=CHA.DEV1.T3", target_table="Zone8_K88_PMS")])
    uid = upload(api_client, f"tAGNAME,DEVICE PROFILE\n{TAG},{PROFILE}\nT2,CHA-DEV1-2F.CHS\nT3,CHA-DEV1")
    tid, _ = run(api_client, uid)
    reload.side_effect = lambda url, **kw: reply(502, b"") if "178" in url else reply(204, b"")
    _, result = run(api_client, uid, tid)
    assert result["success"] == 2 and result["fail"] == 1, result
    assert reload.call_count == 2
    assert [x["tag_name"] for x in first.delete_tag_calls] == ["T2"]
    assert [x["tag_name"] for x in second.delete_tag_calls] == [TAG]
    assert tables() == [[], [("T3",)]]
    assert sql("SELECT tagname,stage FROM tag_delete_pending") == [("T3", "reload")]
    reload.side_effect = None
    tid, preview = run(api_client, uid)
    assert any(d["resume"] and d["tag_name"] == "T3" for d in preview["details"])
    _, result = run(api_client, uid, tid)
    assert not result["fail"] and reload.call_count == 3
    assert [x["tag_name"] for x in first.delete_tag_calls] == ["T2", "T3"]
    assert len(second.delete_tag_calls) == 1
    assert tables() == [[], []]


def test_gateway_failure_does_not_delete_formal_or_repeat_reload(api_client, setup):
    uid, first, second, reload = setup
    second.queue_delete_tag_error(TAG, http_error(500))
    tid, _ = run(api_client, uid)
    _, done = run(api_client, uid, tid)
    assert done["fail"] == 1 and tables() == [[], [(TAG,)]]
    assert sql("SELECT stage FROM tag_delete_pending") == [("kepware",)]
    second.queue_delete_tag_error(TAG, http_error(500, detail=f"Tag 不存在: {TAG}"))
    tid, preview = run(api_client, uid)
    assert preview["details"][0]["reload"] == "已完成"
    _, done = run(api_client, uid, tid)
    assert done["success"] == 1 and tables() == [[], []]
    assert reload.call_count == 1


def test_pg_failure_only_retries_formal(api_client, setup):
    uid, first, second, reload = setup
    sql("CREATE TABLE hold AS SELECT tag_id FROM tags; ALTER TABLE hold ADD FOREIGN KEY(tag_id) REFERENCES tags(tag_id)")
    tid, _ = run(api_client, uid)
    _, done = run(api_client, uid, tid)
    assert done["fail"] == 1 and tables() == [[], [(TAG,)]]
    assert sql("SELECT stage FROM tag_delete_pending") == [("formal",)]
    sql("DELETE FROM hold")
    tid, _ = run(api_client, uid)
    _, done = run(api_client, uid, tid)
    assert done["success"] == 1 and tables() == [[], []]
    assert reload.call_count == len(second.delete_tag_calls) == 1


@pytest.mark.parametrize("change", [
    "UPDATE tags SET tag_address='ns=2;s=other'",
    "UPDATE tags SET target_table='missing'",
    "UPDATE tags SET target_table='a'",
    "UPDATE tags SET target_table='unused'",
    "DELETE FROM tags",
])
def test_invalid_collector_blocks_all_changes(api_client, setup, change):
    uid, first, second, reload = setup
    sql(change, True)
    before = tables()
    for dry in (True, False):
        assert post_delete(api_client, OP, uid, dry_run=dry).status_code == 400
    assert tables() == before and not reload.called and not second.login_calls


def test_preview_changed_or_not_owned(api_client, setup):
    uid, first, second, reload = setup
    tid, _ = run(api_client, uid)
    assert post_delete(api_client, auth("admin"), uid, preview_task_id=tid).status_code == 409
    sql("UPDATE tags SET description='replacement'")
    assert post_delete(api_client, OP, uid, preview_task_id=tid).status_code == 409
    assert not reload.called and not second.login_calls


@pytest.mark.parametrize("body", [
    "name,type\nA,CH-DV\nB,",
    "name,type\nA,CH-DV\n,CH-DV",
    "name,type\nA,CH-DV\nA,CH.DV",
    "name,type\nA,CH..G",
    "name,type\nA,CH-DV-",
    "name,type\nA,MyDeviceProfile",
    "name,type\nA,CH.DV-G",
    "name,tag_name,type\nA,B,CH-DV",
    "tagname,I/O DEVICE\nA,CH-DV",
    "name,type\n",
])
def test_bad_csv_rejected_before_dispatch(api_client, setup, body):
    uid = upload(api_client, body)
    assert post_delete(api_client, OP, uid).status_code == 400
    assert not setup[-1].called and not setup[2].login_calls


def test_download_template(api_client):
    import csv
    data = api_client.get("/api/templates/delete", headers=OP).content.decode("utf-8-sig")
    items = tag_delete.derive_items(list(csv.DictReader(data.splitlines())))
    assert [it["tag_groups"] for it in items] == ["B1F.PMS", "3F.PMS"]


def test_only_managed_web_mode_skips_absent_points(api_client, setup):
    _, first, second, reload = setup
    uid = upload(api_client, "name,type\nDONE,CHA.DEV1")
    tid, result = run(api_client, uid, sync_only=True)
    assert result["skip"] == 1 and not result["success"]
    assert post_delete(api_client, OP, uid, preview_task_id=tid, sync_only=False).status_code == 409
    _, result = run(api_client, uid, tid, sync_only=True)
    assert result["skip"] == 1 and not first.login_calls and not reload.called


def test_gateway_login_error_keeps_both_tables(api_client, setup):
    uid, first, second, reload = setup
    tid, _ = run(api_client, uid)
    second.login_error = http_error(401)
    _, result = run(api_client, uid, tid)
    assert result["fail"] == 1
    assert not sql("SELECT * FROM tag_delete_pending")
    assert tables() == [[(TAG,)], [(TAG,)]] and not reload.called


def test_collector_failure_can_resume_without_losing_data(api_client, setup):
    uid, first, second, reload = setup
    sql("CREATE TABLE hold AS SELECT tag_id FROM tags; ALTER TABLE hold ADD FOREIGN KEY(tag_id) REFERENCES tags(tag_id)", True)
    tid, _ = run(api_client, uid)
    _, result = run(api_client, uid, tid)
    assert result["fail"] == 1
    assert tables() == [[(TAG,)], [(TAG,)]] and not reload.called
    assert not second.delete_tag_calls
    sql("DELETE FROM hold", True)
    tid, _ = run(api_client, uid)
    _, result = run(api_client, uid, tid)
    assert result["success"] == 1 and tables() == [[], []]


def test_recreated_subscription_blocks_gateway_and_resume(api_client, setup):
    uid, first, second, reload = setup

    def replace(*args, **kw):
        sql(f"INSERT INTO tags(tagname,tag_address,target_table) VALUES ('{TAG}','{ADDRESS}','extra')", True)
        return reply(204, b"")

    reload.side_effect = replace
    tid, _ = run(api_client, uid)
    _, result = run(api_client, uid, tid)
    assert result["fail"] == 1 and not second.delete_tag_calls
    assert tables() == [[(TAG,)], [(TAG,)]]
    assert post_delete(api_client, OP, uid, dry_run=True).status_code == 400


def test_changed_endpoint_blocks_retry(api_client, setup):
    uid, first, second, reload = setup
    reload.return_value = reply(500, b"")
    tid, _ = run(api_client, uid)
    _, result = run(api_client, uid, tid)
    assert result["fail"] == 1 and not second.delete_tag_calls
    sql("UPDATE table_endpoint_map SET endpoint_id='kep178' WHERE target_table='zone1_k3b_pms'", True)
    assert post_delete(api_client, OP, uid, dry_run=True).status_code == 400
    assert tables() == [[], [(TAG,)]]
    assert reload.call_count == 1


def test_pending_stops_recreation(api_client, setup):
    from tests.exec_helpers import seed_kw_row, post_kw, post_pg
    uid, first, second, reload = setup
    reload.return_value = reply(503, b"")
    tid, _ = run(api_client, uid)
    _, result = run(api_client, uid, tid)
    assert result["fail"] == 1
    seed_kw_row(TAG, device_profile="K66P1WWWT-WWWT-B1F-WWWT")
    resp = post_kw(api_client, OP)
    assert poll_task(api_client, OP, resp.json()["task_id"])["summary"]["fail"] == 1
    assert not second.create_tag_calls
    PG.upsert_tb_profile("K66P1WWWT-WWWT-B1F-WWWT", "extra")
    resp = post_pg(api_client, OP)
    assert resp.status_code == 409 and "下架" in resp.text
    assert tables() == [[], [(TAG,)]]


def test_changed_target_during_queue_blocks_writes(api_client, setup):
    uid, first, second, reload = setup
    tid, _ = run(api_client, uid)
    gate = second.add_gate("login")
    resp = post_delete(api_client, OP, uid, preview_task_id=tid)
    gate.wait_entered()
    sql("UPDATE tags SET target_table='extra'", True)
    gate.open()
    result = poll_task(api_client, OP, resp.json()["task_id"])["summary"]
    assert result["fail"] == 1 and tables() == [[(TAG,)], [(TAG,)]]
    assert not second.delete_tag_calls and not reload.called


def test_reload_cancel_resumes_without_second_reload(api_client, setup):
    import threading
    uid, first, second, reload = setup
    entered, released = threading.Event(), threading.Event()

    def hold(*args, **kwargs):
        entered.set()
        assert released.wait(timeout=5)
        return reply(204, b"")

    tid, _ = run(api_client, uid)
    reload.side_effect = hold
    task = post_delete(api_client, OP, uid, preview_task_id=tid).json()["task_id"]
    try:
        assert entered.wait(timeout=5)
        assert api_client.post(f"/api/tasks/{task}/cancel", headers=OP).status_code == 200
    finally:
        released.set()
    result = poll_task(api_client, OP, task)["summary"]
    assert result["cancelled"] and result["cancelled_remaining"] == 1
    assert not second.delete_tag_calls and tables() == [[], [(TAG,)]]
    tid, _ = run(api_client, uid)
    _, result = run(api_client, uid, tid)
    assert result["success"] == 1 and reload.call_count == 1
    assert len(second.delete_tag_calls) == 1 and tables() == [[], []]


@pytest.mark.parametrize("by", ["site", "zone"])
def test_shared_channel_uses_formal_location(api_client, setup, by):
    uid, first, second, reload = setup
    a, b = [sql(f"SELECT id FROM kepware_gateway WHERE name='GW-{letter}'")[0][0] for letter in "AB"]
    PG.sync_structure(a, {"K66P1WWWT": {"WWWT": ["B1F.WWWT"]}})
    sql("UPDATE tags SET site='K66P1', zone='Z6'")
    assert post_delete(api_client, OP, uid, dry_run=True).status_code == 400
    if by == "site":
        PG.upsert_gateway_route("zone", "Z6", a)
        PG.upsert_gateway_route("site", "K66P1", b)
    else:
        PG.upsert_gateway_route("zone", "Z6", b)
    tid, preview = run(api_client, uid, sync_only=True)
    item, = preview["details"]
    assert (item["site"], item["zone"], item["gateway"]) == ("K66P1", "Z6", "GW-B")
    assert not first.login_calls and not second.get_tag_calls
    _, result = run(api_client, uid, tid, sync_only=True)
    assert result["success"] == 1 and not first.login_calls
    assert second.get_tag_calls == second.delete_tag_calls
    assert len(second.delete_tag_calls) == reload.call_count == 1


@pytest.mark.parametrize("error", ["missing", "wrong", "invalid", "timeout"])
def test_precheck_blocks_all_gateways_before_unsubscribe(api_client, setup, error):
    _, first, second, reload = setup
    seed([dict(tagname="T2", tag_address="ns=2;s=CHA.DEV1.T2", target_table="extra")])
    uid = upload(api_client, f"name,type\n{TAG},{PROFILE}\nT2,CHA.DEV1")
    if error == "missing":
        first.queue_get_tag_error("T2", http_error(500, detail="Tag 不存在: T2"))
    elif error == "wrong":
        first.set_remote_tag("CHA", "DEV1", "", "T2", payload={"success": True, "data": {"common.ALLTYPES_NAME": "T22"}})
    elif error == "invalid":
        first.set_remote_tag("CHA", "DEV1", "", "T2", payload={"success": False, "data": {"name": "T2"}})
    else:
        first.queue_get_tag_error("T2", requests.Timeout("private"))
    before = tables()
    tid, _ = run(api_client, uid)
    _, result = run(api_client, uid, tid)
    assert result["fail"] == 2 and "T2" in str(result["errors"]) and "private" not in str(result)
    assert not reload.called and not first.delete_tag_calls and not second.delete_tag_calls
    assert tables() == before and not sql("SELECT * FROM tag_delete_pending")


def test_only_confirmed_absence_on_kepware_retry_allows_finish(api_client, setup):
    uid, _, second, reload = setup
    second.queue_delete_tag_error(TAG, http_error(404, detail="Not Found"))
    tid, _ = run(api_client, uid)
    _, result = run(api_client, uid, tid)
    assert result["fail"] == 1 and tables() == [[], [(TAG,)]]
    assert sql("SELECT stage FROM tag_delete_pending") == [("kepware",)]
    second.queue_get_tag_error(TAG, http_error(500, detail=f"Tag 不存在: {TAG}"))
    tid, _ = run(api_client, uid)
    _, result = run(api_client, uid, tid)
    assert result["success"] == 1 and tables() == [[], []]
    assert result["details"][0]["kepware"] == "已不存在"
    assert len(second.delete_tag_calls) == reload.call_count == 1


def test_cancel_during_precheck_keeps_all_rows(api_client, setup):
    uid, _, second, reload = setup
    gate = second.add_gate("get_tag", TAG)
    tid, _ = run(api_client, uid)
    task = post_delete(api_client, OP, uid, preview_task_id=tid).json()["task_id"]
    try:
        gate.wait_entered()
        assert api_client.post(f"/api/tasks/{task}/cancel", headers=OP).status_code == 200
    finally:
        gate.open()
    result = poll_task(api_client, OP, task)["summary"]
    assert result["cancelled"] and not second.delete_tag_calls and not reload.called
    assert tables() == [[(TAG,)], [(TAG,)]] and not sql("SELECT * FROM tag_delete_pending")


def test_reload_log_includes_delete_and_retry(api_client, setup, monkeypatch):
    uid, _, _, reload = setup
    monkeypatch.setenv("COLLECTOR_USE_PROXY", "false")
    reload.side_effect = [reply(403, b"private-error"), reply(200, b'{"status":"ok","total_tags":283}')]
    query = "SELECT username, detail FROM activity_log WHERE action='collector_reload' ORDER BY id"
    preview, _ = run(api_client, uid)
    assert sql(query) == []
    failed_id, failed = run(api_client, uid, preview)
    assert failed["fail"] == 1 and "HTTP 403" in failed["details"][0]["error"]
    assert sql("SELECT stage FROM tag_delete_pending") == [("reload",)]
    preview, _ = run(api_client, uid)
    done_id, done = run(api_client, uid, preview)
    assert done["success"] == 1
    logs = sql(query)
    assert len(logs) == 2
    for (user, detail), tid, status in zip(logs, (failed_id, done_id), (403, 200)):
        assert user == "t-operator"
        assert all(text in detail for text in ("同步刪除", tid, f"HTTP={status}", "Job-kep179", "DIRECT", "耗時="))
        assert "secret-" not in detail and "private-error" not in detail
    assert "點數=283" in logs[1][1]
