"""走實際 Gateway HTTP 用戶端，以現場的回應格式檢查階層、例外與快取。"""
import json

import pytest
import requests

from app import main
from app.kw_gw_client import KepwareGatewayClient, StructureError, is_missing_tag
from tests.exec_helpers import make_gateway, post_kw, seed_kw_row, status_of
from tests.fake_kepware import poll_task

CH = "K61P1WWWT"
DEV = "WWWT"
TAG = "K61_B1F_WWWT_COD_TK302"
ROOT = "/api/config/channels"
DEVICES = f"{ROOT}/{CH}/devices"
GROUPS = f"{DEVICES}/{DEV}/tag_groups"


def reply(body, status=200):
    resp = requests.Response()
    resp.status_code = status
    resp._content = json.dumps(body).encode()
    return resp


def listing(*names):
    return reply({"success": True, "message": "取得成功",
                  "data": [{"common.ALLTYPES_NAME": name} for name in names]})


@pytest.fixture
def gateway(monkeypatch):
    gw = KepwareGatewayClient("https://test.invalid")
    gw.token = "test"
    data = {(ROOT, None): listing(CH), (DEVICES, None): listing(DEV),
            (GROUPS, None): listing("B1F"), (GROUPS, "B1F"): listing(DEV),
            (GROUPS, "B1F/WWWT"): listing()}

    def get(self, method, path, params=None):
        assert method == "GET"
        return data[path, (params or {}).get("parent_group")]

    monkeypatch.setattr(KepwareGatewayClient, "_request", get)
    monkeypatch.setattr(KepwareGatewayClient, "login", lambda *args: "test")
    return gw, data


def test_recursive_and_flat_formats(gateway):
    gw, data = gateway
    assert gw.fetch_structure() == {CH: {DEV: ["B1F", "B1F.WWWT"]}}
    data.update({(ROOT, None): reply([CH]), (DEVICES, None): reply([{"name": DEV}]),
                 (GROUPS, None): reply(["3F", {"path": "3F.CHS"}, {"name": "3F.PMS"}])})
    assert gw.fetch_structure() == {CH: {DEV: ["3F", "3F.CHS", "3F.PMS"]}}


@pytest.mark.parametrize("response", [
    reply({"success": False, "data": []}), reply({"success": True, "data": {}}),
    reply({"success": True, "data": [{"description": "沒有名稱"}]}),
    reply({"message": "ok"}), listing(), reply({}, 403),
])
def test_reject_invalid_or_empty_channel_list(gateway, response):
    gw, data = gateway
    data[ROOT, None] = response
    with pytest.raises(StructureError):
        gw.fetch_structure()


def test_sync_failure_preserves_entire_cache(api_client, admin_headers, gateway):
    _, data = gateway
    old = {"OLD": {"Device": ["G"]}}
    gid = make_gateway(structure=old)["id"]
    url = f"/api/kw/gateways/{gid}/sync"
    for key in ((DEVICES, None), (GROUPS, "B1F/WWWT")):
        saved = data[key]
        data[key] = reply({"detail": "private"}, 500)
        resp = api_client.post(url, headers=admin_headers)
        assert resp.status_code == 502 and "未覆寫" in resp.text and "private" not in resp.text
        assert main.pg_client.get_structure(gid) == old
        data[key] = saved
    resp = api_client.post(url, headers=admin_headers)
    assert resp.json() == dict(success=True, channels=1, devices=1, groups=2, channel_names=[CH])
    assert main.pg_client.get_structure(gid) == {CH: {DEV: ["B1F", "B1F.WWWT"]}}


def test_wire_format_is_slash_only_for_group_fields(monkeypatch):
    sent = []
    children = {None: ["B1F"], "B1F": [DEV], "B1F/WWWT": []}

    def send(self, method, url, **kwargs):
        sent.append((method.upper(), url, kwargs.get("params") or kwargs.get("json")))
        if url.endswith("/tag_groups"):
            if method == "GET":
                return listing(*children[(kwargs["params"] or {}).get("parent_group")])
            payload = kwargs["json"]
            children[payload["parent_group"]].append(payload["name"])
        return reply({"success": True, "data": {"common.ALLTYPES_NAME": TAG}})

    monkeypatch.setattr(requests.sessions.Session, "request", send)
    gw = KepwareGatewayClient("https://test.invalid")
    gw.token = "test"
    gw.ensure_tag_groups(CH, DEV, "B1F.WWWT.SUB")
    assert [(m, body.get("parent_group") if body else None) for m, _, body in sent] == [
        ("GET", None), ("GET", "B1F"), ("GET", "B1F/WWWT"),
        ("POST", "B1F/WWWT"), ("GET", "B1F/WWWT"),
    ]
    group = "B1F.WWWT"
    gw.create_tag(CH, DEV, TAG, address="ns=2;s=A.B", tag_group=group)
    assert sent[-1][2]["tag"]["address"] == "ns=2;s=A.B"
    gw.get_tag(CH, DEV, TAG, group)
    gw.set_tag_data_type(CH, DEV, TAG, 8, group)
    gw.delete_tag(CH, DEV, TAG, group)
    assert [r[2]["tag_group"] for r in sent[-4:]] == ["B1F/WWWT"] * 4
    gw.set_tag_scaling({"tag_name": f"{group}.{TAG}", "scaling_type": 1})
    assert sent[-1][2]["tag_name"] == f"{group}.{TAG}"


@pytest.mark.parametrize("status,detail,missing", [
    (404, "Not Found", False), (500, "Tag 不存在: OTHER", False),
    (403, f"Tag 不存在: {TAG}", False), (500, f"Tag 不存在: {TAG}", True),
])
def test_missing_tag_requires_explicit_evidence(status, detail, missing):
    err = requests.HTTPError(response=reply({"detail": detail}, status))
    assert is_missing_tag(err, TAG) is missing


def test_wrapped_conflict_requires_readback(gateway, monkeypatch):
    gw, data = gateway
    def post(url, **kwargs):
        if url.endswith("/tag_groups"):
            return reply({"detail": "新增 Tag 群組失敗: HTTP 409 - conflict"}, 500)
        return reply({"detail": "新增 Tag 失敗: HTTP 409 - conflict"}, 500)

    monkeypatch.setattr(requests, "post", post)
    gw.ensure_tag_groups(CH, DEV, "B1F.WWWT")
    with pytest.raises(requests.HTTPError):
        gw.ensure_tag_groups(CH, DEV, "B1F.UNLISTED")
    key = (f"{DEVICES}/{DEV}/tags/{TAG}", None)
    data[key] = reply({"success": True, "data": {"common.ALLTYPES_NAME": TAG}})
    assert gw.create_tag(CH, DEV, TAG, tag_group="B1F.WWWT")["already_exists"]
    data[key] = reply({"success": True, "data": {"name": "wrong"}})
    with pytest.raises(requests.HTTPError):
        gw.create_tag(CH, DEV, TAG, tag_group="B1F.WWWT")


def test_sync_rate_limit(monkeypatch, gateway):
    gw, _ = gateway
    waits = []
    responses = iter([reply({}, 429), listing(CH)])
    monkeypatch.setattr(gw, "_request", lambda *args, **kw: next(responses))
    monkeypatch.setattr("app.kw_gw_client.time.sleep", waits.append)
    assert gw.list_channels() == [{"common.ALLTYPES_NAME": CH}]
    assert waits == [5]


def test_unrelated_500_does_not_trigger_conflict_recovery(monkeypatch, gateway):
    gw, _ = gateway
    monkeypatch.setattr(requests, "post", lambda *a, **kw: reply({"detail": "upstream HTTP 409"}, 500))
    with pytest.raises(requests.HTTPError):
        gw.create_tag(CH, DEV, TAG, tag_group="B1F.WWWT")


def test_failed_write_envelope_blocks_success(monkeypatch, gateway):
    gw, _ = gateway
    for method in ("post", "put"):
        monkeypatch.setattr(requests, method, lambda *a, **kw: reply({"success": False, "message": "失敗"}))
    with pytest.raises(RuntimeError):
        gw.create_tag(CH, DEV, TAG, tag_group="B1F.WWWT")
    with pytest.raises(RuntimeError):
        gw.set_tag_scaling({"tag_name": TAG, "scaling_type": 1})


def test_create_two_missing_groups_and_recheck_each_parent(gateway, monkeypatch):
    gw, data = gateway
    data[GROUPS, None] = listing()
    data[GROUPS, "6F"] = listing()
    posts = []

    def post(url, json, **kwargs):
        parent = json.get("parent_group")
        posts.append((parent, json["name"]))
        data[GROUPS, parent] = listing(json["name"])
        return reply({"success": True})

    monkeypatch.setattr(requests, "post", post)
    gw.ensure_tag_groups(CH, DEV, "6F.HVAC")
    assert posts == [(None, "6F"), ("6F", "HVAC")]
    gw.ensure_tag_groups(CH, DEV, "6F.HVAC")
    assert len(posts) == 2


@pytest.mark.parametrize("status", [200, 409, 500])
@pytest.mark.parametrize("visible", [True, False])
def test_fourth_level_requires_readback(gateway, monkeypatch, status, visible):
    gw, data = gateway
    data[GROUPS, None] = listing("6F", "HVAC")  # 根層同名不能取代 6F 下的 HVAC
    data[GROUPS, "6F"] = listing()
    posts = []

    def post(url, json, **kwargs):
        posts.append(json)
        if visible:
            data[GROUPS, "6F"] = listing("HVAC")
        return reply({"success": True} if status == 200 else
                     {"detail": "新增 Tag 群組失敗: HTTP 409 - private"}, status)

    monkeypatch.setattr(requests, "post", post)
    if visible:
        gw.ensure_tag_groups(CH, DEV, "6F.HVAC")
    else:
        with pytest.raises((StructureError, requests.HTTPError), match="第 4 層群組 6F/HVAC") as err:
            gw.ensure_tag_groups(CH, DEV, "6F.HVAC")
        assert "private" not in str(err.value)
    assert posts == [dict(channel_name=CH, device_name=DEV, name="HVAC", parent_group="6F")]


def test_existing_flat_group_list_needs_no_post(gateway, monkeypatch):
    gw, data = gateway
    data[GROUPS, None] = reply([{"path": "6F.HVAC"}])
    monkeypatch.setattr(requests, "post", lambda *a, **kw: pytest.fail("不應重建群組"))
    gw.ensure_tag_groups(CH, DEV, "6F.HVAC")


@pytest.mark.parametrize("path", ["6F..HVAC", ".HVAC", "6F.", "6F/HVAC"])
def test_invalid_group_rejected_before_writing(gateway, monkeypatch, path):
    gw, _ = gateway
    monkeypatch.setattr(requests, "post", lambda *a, **kw: pytest.fail("不應寫入"))
    with pytest.raises(StructureError):
        gw.ensure_tag_groups(CH, DEV, path)


def test_step3_k88_group_failure_isolated_and_retryable(api_client, admin_headers, monkeypatch):
    """真實 worker 與 HTTP 用戶端，僅替換 Gateway 傳輸。重試應只送先前失敗的路徑。"""
    gid = make_gateway(structure={"K88HVAC": {"HVAC": ["6F", "7F"]}, "OTHER": {}})["id"]
    synced = main.pg_client.get_structure_synced_at(gid)
    for tag, floor in [("T1", "6F"), ("T2", "6F"), ("T3", "7F")]:
        seed_kw_row(tag, site="K88", system_code="HVAC", scada_node_name="K88HVAC",
                    device_profile=f"K88HVAC-HVAC-{floor}-HVAC")

    groups = {None: ["6F", "7F"], "6F": [], "7F": []}
    created = []
    posts = []
    fail = True

    def send(self, method, url, **kwargs):
        if url.endswith("/auth/login"):
            return reply({"access_token": "test"})
        if method == "GET":
            assert url.endswith("/channels/K88HVAC/devices/HVAC/tag_groups")
            return listing(*groups[(kwargs["params"] or {}).get("parent_group")])
        body = kwargs["json"]
        assert method.upper() == "POST"
        if url.endswith("/tag_groups"):
            parent = body["parent_group"]
            posts.append((parent, body["name"]))
            if fail and parent == "6F":
                return reply({"detail": "private error"}, 400)
            groups[parent].append(body["name"])
        else:
            assert url.endswith("/tags")
            created.append((body["tag"]["name"], body["tag_group"]))
        return reply({"success": True})

    monkeypatch.setattr(requests.Session, "request", send)

    def run():
        resp = post_kw(api_client, admin_headers, gateway_id=gid)
        assert resp.status_code == 200, resp.text
        return poll_task(api_client, admin_headers, resp.json()["task_id"])["summary"]

    first = run()
    assert (first["success"], first["fail"]) == (1, 2)
    assert {err["name"] for err in first["errors"]} == {"T1", "T2"}
    assert all("第 4 層" in err["reason"] and "HTTP 400" in err["reason"] for err in first["errors"])
    assert "private error" not in str(first)
    errors = main.pg_client.get_activity_logs(action="gateway_error")["rows"]
    assert len(errors) == 2
    assert all("K88HVAC.HVAC.6F.HVAC" in e["detail"] and "第 4 層" in e["detail"]
               and "HTTP 400" in e["detail"] and "private" not in e["detail"] for e in errors)
    changes = main.pg_client.get_activity_logs(action="kw_group")["rows"]
    assert len(changes) == 1 and "7F.HVAC" in changes[0]["detail"]
    assert sorted(posts) == [("6F", "HVAC"), ("7F", "HVAC")]
    assert created == [("T3", "7F/HVAC")]
    assert [status_of(tag) for tag in ("T1", "T2", "T3")] == ["pending", "pending", "done"]
    assert main.pg_client.get_structure(gid)["K88HVAC"]["HVAC"] == ["6F", "7F", "7F.HVAC"]

    fail = False
    retry = run()
    assert (retry["total"], retry["success"], retry["fail"]) == (2, 2, 0)
    assert sorted(created[1:]) == [("T1", "6F/HVAC"), ("T2", "6F/HVAC")]
    assert main.pg_client.get_structure(gid) == {"K88HVAC": {"HVAC": ["6F", "6F.HVAC", "7F", "7F.HVAC"]}, "OTHER": {}}
    assert main.pg_client.get_structure_synced_at(gid) == synced
    changes = main.pg_client.get_activity_logs(action="kw_group")["rows"]
    assert len(changes) == 2 and "K88HVAC.HVAC.6F.HVAC" in changes[0]["detail"]


def test_failed_parent_lookup_does_not_create_any_group(gateway, monkeypatch):
    gw, data = gateway
    data[GROUPS, None] = reply({"detail": "private error"}, 403)
    monkeypatch.setattr(requests, "post", lambda *a, **kw: pytest.fail("查詢失敗時不應寫入"))
    with pytest.raises(StructureError, match="第 3 層.*HTTP 403") as err:
        gw.ensure_tag_groups(CH, DEV, "6F.HVAC")
    assert "private" not in str(err.value)


def test_group_cache_preserves_routing_and_other_gateways(api_client):
    old = {CH: {DEV: ["B1F"]}}
    a = make_gateway(structure=old)["id"]
    b = make_gateway("GW-B", "http://gw-b.test:1", structure=old)["id"]
    confirmed = [(CH, DEV, "6F.HVAC"), ("NEW", DEV, "6F"), (CH, "OTHER", "6F")]
    main.pg_client.cache_confirmed_groups(a, confirmed)
    main.pg_client.cache_confirmed_groups(a, confirmed)
    assert main.pg_client.get_structure(a) == {CH: {DEV: ["6F", "6F.HVAC", "B1F"]}}
    assert main.pg_client.get_structure(b) == old
