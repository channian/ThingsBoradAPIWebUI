"""使用隔離 PG 驗證背景作業的持久日誌、搜尋權限與寫入失敗隔離。"""
from unittest.mock import Mock

from app import main
from tests.exec_helpers import auth, make_gateway, post_kw, seed_kw_row, status_of
from tests.fake_kepware import FakeKepwareState, http_error, make_fake_kepware_client, poll_task

LOGS = "/api/admin/logs/query"


def test_logged_create_search_and_permissions(api_client, admin_headers, monkeypatch):
    state = FakeKepwareState()
    monkeypatch.setattr(main, "KepwareGatewayClient", make_fake_kepware_client(state))
    gw = make_gateway()
    seed_kw_row("K88_TAG", io_address="secret.address")
    seed_kw_row("K88XTag")
    state.queue_create_tag_error("K88_TAG", http_error(403, detail="sensitive-upstream-body"))
    state.set_create_response("K88XTag", {"data": {"not_applied": {"servermain.X": "private"}}})
    response = post_kw(api_client, auth("operator"), gateway_id=gw["id"])
    tid = response.json()["task_id"]
    summary = poll_task(api_client, admin_headers, tid)["summary"]
    assert summary["fail"] == summary["success"] == 1
    assert "_created_ids" not in summary and "_new_groups" not in summary

    def logs(**filters):
        response = api_client.post(LOGS, headers=admin_headers, json=filters)
        assert response.status_code == 200
        return response.json()

    rows = logs(keyword=tid)["rows"]
    assert {r["action"] for r in rows} == {"execute_tb", "kw_tags", "gateway_warning", "gateway_error"}
    assert all("GW-A" in r["detail"] and r["username"] == "t-operator" for r in rows)
    assert rows[0]["action"] == "execute_tb" and "耗時=" in rows[0]["detail"]
    assert not any(value in str(rows) for value in ("sensitive-upstream-body", "secret.address", "private", "fake-pass"))
    found = logs(keyword="k88_tag")
    assert found["total"] == 1
    detail = found["rows"][0]["detail"]
    assert "HTTP 403" in detail and "CH1.DEV1.2F.CHS" in detail
    assert logs(action="kw_tags", keyword=tid, username="t-operator")["total"] == 1
    assert logs(action="kw_tags", keyword=tid, username="other")["total"] == 0
    assert logs(keyword=tid, page=2, page_size=1)["rows"] == rows[1:2]
    for role in ("user", "operator"):
        assert api_client.post(LOGS, headers=auth(role), json={"keyword": tid}).status_code == 403


def test_login_failure_hides_manual_credentials(api_client, admin_headers, monkeypatch):
    state = FakeKepwareState()
    state.login_error = RuntimeError("private-exception")
    monkeypatch.setattr(main, "KepwareGatewayClient", make_fake_kepware_client(state))
    seed_kw_row("K88_LOGIN")
    resp = post_kw(api_client, admin_headers, kw_gw_url="http://private-host:9000",
                   kw_gw_username="private-account", kw_gw_password="private-password")
    tid = resp.json()["task_id"]
    assert poll_task(api_client, admin_headers, tid)["summary"]["fail"] == 1
    rows = main.pg_client.get_activity_logs(keyword=tid)["rows"]
    assert len(rows) == 2 and "登入失敗" in str(rows)
    assert "private" not in str(rows)


def test_audit_outage_cannot_repeat_create(api_client, admin_headers, monkeypatch, caplog):
    state = FakeKepwareState()
    monkeypatch.setattr(main, "KepwareGatewayClient", make_fake_kepware_client(state))
    monkeypatch.setattr(main.pg_client, "add_activity_logs", Mock(side_effect=RuntimeError("db-secret")))
    seed_kw_row("T1")
    tid = post_kw(api_client, admin_headers, gateway_id=make_gateway()["id"]).json()["task_id"]
    assert poll_task(api_client, admin_headers, tid)["summary"]["success"] == 1
    assert len(state.create_tag_calls) == 1 and status_of("T1") == "done"
    assert "作業日誌寫入失敗" in caplog.text and "db-secret" not in caplog.text
