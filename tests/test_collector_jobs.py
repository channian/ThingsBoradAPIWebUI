"""WebUI Job 設定、外部唯讀對照、實際寫入統計及模擬 Collector HTTP。"""
from unittest.mock import Mock

import pytest
import requests

from app import main
from app.collector_jobs import send_reload
from tests.exec_helpers import auth, seed_kw_row

JOBS = "/api/collector/jobs"
ROUTES = "/api/collector/routes"
RELOAD = "/api/collector/reload"
ADMIN = auth("admin")
OP = auth("operator")


def settings(endpoint="kep179", **changes):
    return {**dict(job_name="Job-" + endpoint, endpoint_id=endpoint,
                   reload_url=f"http://{endpoint}.test:8777/reload", token="secret-" + endpoint),
            **changes}


def create(client, **kw):
    response = client.post(JOBS, headers=ADMIN, json=settings(**kw))
    assert response.status_code == 200, response.text
    return response.json()["id"]


def make_map():
    with main.pg_client._get_collector_conn() as conn, conn.cursor() as cur:
        cur.execute("""CREATE TABLE table_endpoint_map(target_table text, endpoint_id text);
                       INSERT INTO table_endpoint_map VALUES ('zone1_k3b_pms','kep179'),
                         ('zone8_k88_pms','kep178'), ('a','kep179'), ('A','kep178'),
                         ('extra','kep179'), ('unused','kep200')""")


def reply(code, body):
    resp = requests.Response()
    resp.status_code = code
    resp._content = body
    resp.headers["Content-Type"] = "application/json; charset=utf-8"
    return resp


def test_settings_access_encryption_and_unique_primary(api_client):
    client = api_client
    for headers in (OP, auth("user")):
        assert client.post(JOBS, headers=headers, json=settings()).status_code == 403
    job_id = create(client)
    item = f"{JOBS}/{job_id}"
    assert client.delete(item, headers=OP).status_code == 403
    assert client.put(item, headers=OP, json=settings()).status_code == 403
    stored = main.pg_client.get_collector_job(job_id)["token_enc"]
    assert main._decrypt_password(stored) == "secret-kep179"
    assert "secret-kep179" not in stored
    rows = client.get(JOBS, headers=OP)
    assert stored not in rows.text and "secret-kep179" not in rows.text and "token" not in rows.text
    duplicate = settings(job_name="other", reload_url="http://other/reload")
    assert client.post(JOBS, headers=ADMIN, json=duplicate).status_code == 409
    duplicate["role"] = "standby"
    assert client.post(JOBS, headers=ADMIN, json=duplicate).status_code == 200
    assert client.put(item, headers=ADMIN, json=settings(token="", description="main")).status_code == 200
    assert main.pg_client.get_collector_job(job_id)["token_enc"] == stored
    assert client.put(item, headers=ADMIN, json=settings(token="", reload_url="http://new/reload")).status_code == 400
    updated = settings(token="new-secret", reload_url="https://new/reload")
    assert client.put(item, headers=ADMIN, json=updated).status_code == 200
    assert main._decrypt_password(main.pg_client.get_collector_job(job_id)["token_enc"]) == "new-secret"
    assert client.delete(item, headers=ADMIN).status_code == 200
    assert main.pg_client.get_collector_job(job_id) is None


def test_preview_overrides_and_successful_targets(api_client):
    make_map()
    a = create(api_client)
    b = create(api_client, endpoint="kep178")
    main.pg_client.upsert_tb_profile("CH1-DEV1-2F-CHS", "Zone1_K3B_PMS")
    for i in range(3):
        seed_kw_row(f"T{i}")
    preview = api_client.post("/api/pg/derive/pg", json={}, headers=OP).json()
    assert preview["collector_routes"]["zone1_k3b_pms"]["job_id"] == a
    # 模擬 Collector 只拒絕最後一筆
    with main.pg_client._get_collector_conn() as conn, conn.cursor() as cur:
        cur.execute("ALTER TABLE tags ADD CHECK (tagname <> 'T2')")
    fields = {r["id"]: dict(scan_group="high_freq", unit="",
              target_table="Zone8_K88_PMS" if r["tagname"] != "T0" else r["target_table"])
              for r in preview["data"]}
    routes = api_client.post(ROUTES, headers=OP, json={"targets": [v["target_table"] for v in fields.values()]})
    result = api_client.post("/api/pg/execute/pg", headers=OP,
                             json={"ids": list(fields), "collector": fields,
                                   "preview_token": preview["preview_token"],
                                   "routes_token": routes.json()["routes_token"]}).json()
    assert result["collector_inserted"] == 2
    assert result["collector_targets"] == {"Zone1_K3B_PMS": 1, "Zone8_K88_PMS": 1}
    routes = api_client.post(ROUTES, headers=OP, json={"targets": [
        "ZONE1_K3B_PMS", "Zone8_K88_PMS", "extra", "a", "unused", "missing"]}).json()["routes"]
    assert routes["zone1_k3b_pms"]["job_id"] == routes["extra"]["job_id"] == a
    assert routes["zone8_k88_pms"]["job_id"] == b
    assert routes["unused"]["endpoint_id"] == "kep200"
    for key in ("a", "unused", "missing"):
        assert routes[key]["warning"] and routes[key]["job_id"] is None


def test_missing_map_is_read_only_and_no_implicit_fallback(api_client, monkeypatch):
    monkeypatch.setenv("COLLECTOR_RELOAD_URL", "http://localhost:8080/reload")
    monkeypatch.setenv("COLLECTOR_RELOAD_TOKEN", "dummy")
    post = Mock(return_value=reply(200, b'{"total_tags":0}'))
    monkeypatch.setattr(requests.Session, "post", post)
    assert api_client.post(RELOAD, headers=OP).json()["total_tags"] == 0
    post.reset_mock()
    for i, config in enumerate(({"enabled": False}, {"role": "standby"})):
        jid = create(api_client, endpoint=f"test{i}", **config)
        assert api_client.post(RELOAD, headers=OP, json={"job_id": jid}).status_code == 409
    assert api_client.post(RELOAD, headers=OP).status_code == 409
    data = api_client.post(ROUTES, headers=OP, json={"targets": ["abc"]}).json()
    assert not data["legacy_available"] and "table_endpoint_map" in data["routes"]["abc"]["warning"]
    with main.pg_client._get_collector_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT to_regclass('table_endpoint_map')")
        assert cur.fetchone() == (None,)
    post.assert_not_called()


def test_job_token_isolation_http_diagnostics_and_redaction(api_client, monkeypatch, caplog):
    a = create(api_client)
    b = create(api_client, endpoint="kep178")
    post = Mock(side_effect=[reply(401, b"secret-kep179"), reply(200, b'{"success":true,"total_tags":36}')])
    monkeypatch.setattr(requests.Session, "post", post)
    assert api_client.post(RELOAD, headers=auth("user"), json={"job_id": a}).status_code == 403
    assert api_client.post(RELOAD, headers=OP, json={"job_id": b, "revision": 2}).status_code == 409
    failed = api_client.post(RELOAD, headers=OP, json={"job_id": a})
    assert failed.status_code == 502 and failed.json()["http_status"] == 401
    assert "secret-kep179" not in failed.text + caplog.text
    ok = api_client.post(RELOAD, headers=OP, json={"job_id": b}).json()
    assert ok["success"] and ok["total_tags"] == 36 and ok["elapsed_ms"] >= 0
    assert post.call_count == 2
    for call, ep in zip(post.call_args_list, ("kep179", "kep178")):
        assert call.args[0] == settings(ep)["reload_url"]
        assert call.kwargs == dict(headers={"X-Reload-Token": settings(ep)["token"]},
                                   allow_redirects=False, timeout=30)
    with main.pg_client._get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT detail FROM activity_log WHERE action='collector_reload' ORDER BY id")
        logs = cur.fetchall()
        assert len(logs) == 2 and "401" in logs[0][0] and "kep178" in logs[1][0]
        assert "secret-" not in str(logs)


def test_key_change_and_timeout_do_not_leak_token(api_client, monkeypatch):
    jid = create(api_client)
    post = Mock(side_effect=requests.Timeout("secret-kep179"))
    monkeypatch.setattr(requests.Session, "post", post)
    with monkeypatch.context() as patch:
        patch.setenv("KW_ENCRYPT_KEY", "different")
        failed = api_client.post(RELOAD, headers=OP, json={"job_id": jid})
        assert failed.status_code == 400 and "解密" in failed.text
        post.assert_not_called()
    failed = api_client.post(RELOAD, headers=OP, json={"job_id": jid})
    assert failed.status_code == 502 and "逾時" in failed.text
    assert failed.json()["http_status"] is None and post.call_count == 1
    logs = api_client.post("/api/admin/logs/query", headers=ADMIN, json={"action": "collector_reload"})
    assert logs.json()["total"] == 2
    assert "secret-kep179" not in logs.text + failed.text


@pytest.mark.parametrize("status,body,expected", [
    (204, b"", True), (200, b"OK", True), (200, b'{"success":false,"total_tags":1}', False),
    (200, b"", False), (200, b"<html>login</html>", False), (404, b"no", False),
    (302, b"", False), (500, b'{"success":true}', False),
])
def test_reload_responses(monkeypatch, status, body, expected):
    monkeypatch.setattr(requests.Session, "post", Mock(return_value=reply(status, body)))
    result = send_reload("http://test.invalid/reload", "dummy")
    assert result["success"] is expected and result["http_status"] == status


@pytest.mark.parametrize("setting,proxy,excluded,expected", [
    (None, "ALL_PROXY", False, "DIRECT"),
    ("false", "HTTP_PROXY", False, "DIRECT"),
    ("true", "HTTP_PROXY", False, "PROXY"),
    ("true", "ALL_PROXY", True, "DIRECT"),
    ("on", "ALL_PROXY", False, "PROXY"),
    ("1", "HTTPS_PROXY", False, "PROXY"),
])
def test_reload_proxy_selection(monkeypatch, setting, proxy, excluded, expected):
    # 在 requests 選定傳輸方式後攔下，包含系統 ALL_PROXY 和 NO_PROXY 的影響。
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "COLLECTOR_USE_PROXY"):
        for key in (name, name.lower()):
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("KW_GW_USE_PROXY", "false" if setting else "true")
    if setting:
        monkeypatch.setenv("COLLECTOR_USE_PROXY", setting)
    monkeypatch.setenv(proxy, "http://proxy-secret@test.invalid:8123")
    if excluded:
        monkeypatch.setenv("NO_PROXY", "job.test")
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", "/trusted/test.pem")
    url = ("https" if proxy == "HTTPS_PROXY" else "http") + "://job.test/reload"
    def intercept(self, request, **kwargs):
        selected = requests.utils.select_proxy(request.url, kwargs["proxies"])
        assert bool(selected) == (expected == "PROXY")
        assert request.headers["X-Reload-Token"] == "dummy"
        assert kwargs["verify"] == "/trusted/test.pem"
        return reply(200, b'{"status":"ok","total_tags":283}')
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", intercept)
    result = send_reload(url, "dummy")
    assert result["connection"] == expected and result["total_tags"] == 283
    assert "proxy-secret" not in str(result)


def test_management_reload_diagnostics(api_client, monkeypatch, caplog):
    jid = create(api_client)
    monkeypatch.setenv("COLLECTOR_USE_PROXY", "true")
    monkeypatch.setattr(requests.utils, "get_environ_proxies",
                        lambda url: {"http": "http://proxy-secret@test.invalid"})
    post = Mock(side_effect=[reply(403, b"private-response"), requests.exceptions.ProxyError("raw-error")])
    monkeypatch.setattr(requests.Session, "post", post)
    body = dict(job_id=jid, revision=1, source="test")
    for invalid in (dict(source="delete"), dict(reload_url="http://bad"), dict(token="bad")):
        assert api_client.post(RELOAD, headers=OP, json={**body, **invalid}).status_code == 422
    assert api_client.post(RELOAD, headers=auth("user"), json=body).status_code == 403
    assert api_client.post(RELOAD, headers=OP, json=dict(body, revision=2)).status_code == 409
    post.assert_not_called()
    failed = api_client.post(RELOAD, headers=OP, json=body)
    assert failed.status_code == 502 and failed.json()["connection"] == "PROXY"
    assert "NO_PROXY" in failed.text
    error = api_client.post(RELOAD, headers=ADMIN, json=body)
    assert error.status_code == 502 and "無法連線 Proxy" in error.text
    assert post.call_count == 2
    logs = api_client.post("/api/admin/logs/query", headers=ADMIN, json={"action": "collector_reload"})
    assert logs.json()["total"] == 2
    for field in ("管理頁測試", "Job-kep179", "PROXY", "HTTP=403", "耗時=", "t-operator"):
        assert field in logs.text
    for secret in ("private-response", "proxy-secret", "secret-kep179", "raw-error"):
        assert secret not in failed.text + error.text + logs.text + caplog.text


def test_manual_reload_survives_log_error(api_client, monkeypatch, caplog):
    jid = create(api_client)
    monkeypatch.setattr(requests.Session, "post", Mock(return_value=reply(200, b'{"total_tags":0}')))
    monkeypatch.setattr(main.pg_client, "add_activity_log", Mock(side_effect=RuntimeError("raw-error")))
    response = api_client.post(RELOAD, headers=OP, json={"job_id": jid})
    assert response.status_code == 200 and response.json()["total_tags"] == 0
    assert "操作日誌寫入失敗" in caplog.text and "raw-error" not in caplog.text
