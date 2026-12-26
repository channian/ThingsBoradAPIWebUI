"""兩個操作階段共用暫存表：送出時重驗，成功後仍走原本的 Gateway 佇列。"""
import pytest

from app import main
from tests.exec_helpers import (
    URL_A, URL_B, auth, make_two_gateways, post_kw, post_scale, seed_kw_row,
    seed_scale_row, status_of,
)
from tests.fake_kepware import make_fake_kepware_client, poll_task
from tests.test_collector_jobs import make_map, create

pytestmark = pytest.mark.needs_db


@pytest.fixture(params=["kw", "scale"])
def operation(request, api_client, make_state, admin_headers, monkeypatch):
    structure = {"CH1": {"DEV1": ["2F.CHS"]}}
    a, b = make_two_gateways(structure, structure)
    sa, sb = make_state(), make_state()
    monkeypatch.setattr(main, "KepwareGatewayClient", make_fake_kepware_client({URL_A: sa, URL_B: sb}))
    main.pg_client.upsert_gateway_route("site", "K18", a["id"])
    scale = request.param == "scale"
    seed = seed_scale_row if scale else seed_kw_row
    seed("PREVIEW")
    url = "/api/pg/derive/scale" if scale else "/api/kw/derive"
    body = {"enabled_only": True} if scale else {}
    preview = api_client.post(url, json=body, headers=admin_headers).json()
    body.update(ids=[r["id"] for r in preview["data"]], preview_token=preview["preview_token"])
    assert len(body["ids"]) == 1

    def run(headers=admin_headers, **params):
        return (post_scale if scale else post_kw)(api_client, headers, **{**body, **params})

    def calls(state):
        return [c["tag_name"].split(".")[-1] for c in
                (state.set_tag_scaling_calls if scale else state.create_tag_calls)]

    return a, b, seed, run, lambda: (calls(sa), calls(sb)), body


def test_preview_excludes_later_pending(operation, api_client, admin_headers):
    _, _, seed, run, calls, _ = operation
    seed("LATER")
    task = run()
    assert task.status_code == 200, task.text
    summary = poll_task(api_client, admin_headers, task.json()["task_id"])["summary"]
    assert summary["total"] == summary["success"] == 1
    assert calls() == (["PREVIEW"], [])


def test_preview_rejects_reroute_to_same_channel(operation):
    _, b, _, run, calls, _ = operation
    main.pg_client.upsert_gateway_route("site", "K18", b["id"])
    assert run().status_code == 409
    assert calls() == ([], [])


def test_preview_rejects_changed_gateway_or_request(operation):
    a, _, _, run, calls, body = operation
    for mod in (dict(ids=None), dict(ids=body["ids"] * 2), dict(preview_token="錯誤"),
                dict(gateway_id=a["id"]), dict(kw_gw_url=URL_B), dict(headers=auth("operator"))):
        assert run(**mod).status_code == 409, mod
    with main.pg_client._get_conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE kepware_gateway SET url='http://other.test' WHERE id=%s", (a["id"],))
    assert run().status_code == 409
    assert calls() == ([], [])


def test_preview_rejects_changed_or_removed_row(operation):
    _, _, _, run, calls, body = operation
    main.pg_client.patch_kw_overrides(body["ids"][0], {"tag_groups": "3F.CHS"})
    assert run().status_code == 409
    main.pg_client.delete_staging(body["ids"])
    assert run().status_code == 409
    assert calls() == ([], [])


def test_limits_and_empty_ids_rejected_before_dispatch(operation):
    _, _, _, run, calls, _ = operation
    for value in (0, -1, 1.5, True):
        assert run(batch_size=value).status_code == 422
    assert run(ids=[]).status_code in (409, 422)
    assert calls() == ([], [])


@pytest.fixture
def pg_preview(api_client, admin_headers):
    make_map()
    create(api_client)
    main.pg_client.upsert_tb_profile("CH1-DEV1-2F-CHS", "Zone1_K3B_PMS")
    seed_kw_row("PREVIEW")
    preview = api_client.post("/api/pg/derive/pg", json={}, headers=admin_headers).json()
    row, = preview["data"]
    fields = {key: row[key] for key in ("scan_group", "unit", "target_table")}
    payload = dict(ids=[row["id"]], collector={row["id"]: fields},
                   preview_token=preview["preview_token"], routes_token=preview["routes_token"])

    def submit():
        return api_client.post("/api/pg/execute/pg", json=payload, headers=admin_headers)
    return payload, fields, submit


@pytest.mark.parametrize("change", ["path", "endpoint", "revision", "profile", "mode"])
def test_pg_preview_checks_both_databases_before_writing(pg_preview, change, monkeypatch):
    payload, fields, submit = pg_preview
    pg = main.pg_client
    if change == "path":
        pg.patch_kw_overrides(payload["ids"][0], {"channel": "CH2"})
    elif change == "endpoint":
        with pg._get_collector_conn() as conn, conn.cursor() as cur:
            cur.execute("UPDATE table_endpoint_map SET endpoint_id='new'")
    elif change == "revision":
        with pg._get_conn() as conn, conn.cursor() as cur:
            cur.execute("UPDATE collector_job SET revision=revision+1")
    elif change == "profile":
        pg.upsert_tb_profile("CH1-DEV1-2F-CHS", "OTHER")
    else:
        monkeypatch.delenv("COLLECTOR_DB_DATABASE")
    assert submit().status_code == 409
    assert status_of("PREVIEW", "pg_status") == "pending"
    with pg._get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT to_regclass('tags')")
        assert cur.fetchone() == (None,)
    if change != "mode":
        with pg._get_collector_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM tags")
            assert cur.fetchone() == (0,)


def test_pg_manual_edit_cannot_bypass_profile(pg_preview, api_client, admin_headers):
    payload, fields, submit = pg_preview
    seed_kw_row("LATER")
    fields.update(scan_group="low_freq", unit="kWh", target_table="extra")
    assert submit().status_code == 422
    original = payload["routes_token"]
    refreshed = api_client.post("/api/collector/routes", headers=admin_headers,
                                json={"targets": ["extra"]}).json()
    payload["routes_token"] = refreshed["routes_token"]
    assert submit().status_code == 409
    payload["routes_token"] = original
    fields["target_table"] = "Zone1_K3B_PMS"
    result = submit()
    assert result.status_code == 200, result.text
    assert result.json()["collector_targets"] == {"Zone1_K3B_PMS": 1}
    assert status_of("LATER", "pg_status") == "pending"
    with main.pg_client._get_collector_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT target_table, scan_group, unit FROM tags")
        assert cur.fetchall() == [("Zone1_K3B_PMS", "low_freq", "kWh")]


@pytest.mark.parametrize("path", ["/api/kw/execute", "/api/pg/execute/scale", "/api/pg/execute/pg"])
def test_no_legacy_execution_without_preview(path, api_client, admin_headers):
    seed_kw_row("TEST", scale_enabled=True)
    for payload in ({}, {"ids": []}, {"ids": [1]}, {"ids": [1], "preview_token": ""}):
        response = api_client.post(path, json=payload, headers=admin_headers)
        assert response.status_code == 409, response.text
    assert status_of("TEST") == status_of("TEST", "pg_status") == "pending"


def test_scale_preview_range_change_is_detected(api_client, admin_headers, make_state, monkeypatch):
    make_two_gateways()
    seed_scale_row("CAL", "CHA")
    state = make_state()
    monkeypatch.setattr(main, "KepwareGatewayClient", make_fake_kepware_client(state))
    preview = api_client.post("/api/pg/derive/scale", json={"enabled_only": True}, headers=admin_headers).json()
    with main.pg_client._get_conn() as conn, conn.cursor() as cur:
        cur.execute("UPDATE scada_tag_config SET raw_high=5000")
    response = post_scale(api_client, admin_headers, ids=[preview["data"][0]["id"]],
                          enabled_only=True, preview_token=preview["preview_token"])
    assert response.status_code == 409
    assert not state.login_calls


@pytest.mark.parametrize("conflict", ["409", "wrapped", "already_exists"])
def test_only_conflicting_gateway_stops(conflict, api_client, admin_headers, make_state, monkeypatch):
    from tests.fake_kepware import http_error
    make_two_gateways()
    a, b = make_state(), make_state()
    monkeypatch.setattr(main, "KepwareGatewayClient", make_fake_kepware_client({URL_A: a, URL_B: b}))
    for tag in ("A1", "A2", "A3", "B1", "B2"):
        seed_kw_row(tag, "CH" + tag[0])
    if conflict == "already_exists":
        a.set_create_response("A2", {"already_exists": True})
    else:
        error = http_error(409) if conflict == "409" else http_error(
            500, detail="新增 Tag 失敗: HTTP 409 - sensitive")
        a.queue_create_tag_error("A2", error)

    task = post_kw(api_client, admin_headers).json()["task_id"]
    summary = poll_task(api_client, admin_headers, task)["summary"]
    assert [c["tag_name"] for c in a.create_tag_calls] == ["A1", "A2"]
    assert [c["tag_name"] for c in b.create_tag_calls] == ["B1", "B2"]
    assert not a.get_tag_calls and not b.get_tag_calls
    assert [status_of(t) for t in ("A1", "A2", "A3", "B1", "B2")] == [
        "done", "pending", "pending", "done", "done"]
    assert not summary["cancelled"]
    assert (summary["total"], summary["success"], summary["fail"], summary["skip"]) == (5, 3, 1, 0)
    assert {g["name"]: g["state"] for g in summary["gateways"]} == {"GW-A": "conflict", "GW-B": "done"}
    issue, = summary["conflicts"]
    assert issue["path"] == "CHA.DEV1.2F.CHS.A2" and issue["remaining"] == 1
    logs = main.pg_client.get_activity_logs(keyword=task)["rows"]
    assert any("Tag 衝突" in r["detail"] and "A2" in r["detail"] for r in logs)
    assert "sensitive" not in str(summary) + str(logs)
