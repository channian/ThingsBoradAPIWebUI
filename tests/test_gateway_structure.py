"""走實際 Gateway HTTP 用戶端，以現場的回應格式檢查階層、例外與快取。"""
import json

import pytest
import requests

from app import main
from app.kw_gw_client import KepwareGatewayClient, StructureError, is_missing_tag
from tests.exec_helpers import make_gateway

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

    def send(self, method, url, **kwargs):
        sent.append((method, url, kwargs.get("params") or kwargs.get("json")))
        return reply({"success": True, "data": {"common.ALLTYPES_NAME": TAG}})

    monkeypatch.setattr(requests.sessions.Session, "request", send)
    gw = KepwareGatewayClient("https://test.invalid")
    gw.token = "test"
    gw.ensure_tag_groups(CH, DEV, "B1F.WWWT.SUB")
    assert sent[-1][2]["parent_group"] == "B1F/WWWT"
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
