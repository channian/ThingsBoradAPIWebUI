"""確認 Scale 作業區的預覽和執行使用相同的啟用條件。"""
from app import main
from tests.exec_helpers import URL_A, URL_B, make_two_gateways, post_scale, seed_scale_row
from tests.fake_kepware import make_fake_kepware_client, poll_task


def test_scale_workspace_excludes_disabled_before_routing(api_client, admin_headers, make_state, monkeypatch):
    make_two_gateways()
    a, b = make_state(), make_state()
    monkeypatch.setattr(main, "KepwareGatewayClient", make_fake_kepware_client({URL_A: a, URL_B: b}))
    seed_scale_row("NO", "UNKNOWN", scale_enabled=False, tb_status="pending")
    seed_scale_row("YES", "CHB")
    seed_scale_row("MISSING", "CHB", raw_high=None)
    preview = api_client.post("/api/pg/derive/scale", json={"enabled_only": True}, headers=admin_headers)
    assert preview.status_code == 200
    body = preview.json()
    assert body["total"] == 2 and body["not_built_count"] == 0
    assert [r["tag_name"] for r in body["data"]] == ["YES", "MISSING"]
    assert "raw_high" in body["data"][1]["scale_error"]
    job = post_scale(api_client, admin_headers, enabled_only=True)
    result = poll_task(api_client, admin_headers, job.json()["task_id"])["summary"]
    assert (result["total"], result["success"], result["fail"], result["skip"]) == (2, 1, 1, 0)
    assert not a.set_tag_scaling_calls
    assert [call["tag_name"] for call in b.set_tag_scaling_calls] == ["2F.CHS.YES"]


def test_scale_workspace_all_disabled(api_client, admin_headers):
    seed_scale_row("NO", scale_enabled=False)
    response = post_scale(api_client, admin_headers, enabled_only=True)
    assert response.status_code == 400
    assert "無待設定" in response.json()["detail"]
