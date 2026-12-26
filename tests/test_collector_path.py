"""同一點位的感測器地址、正式表地址與 Job 讀取路徑。"""
from app import main
from tests.exec_helpers import seed_destination
from tests.exec_helpers import post_pg, make_two_gateways, post_kw, seed_kw_row, URL_A, URL_B
from tests.fake_kepware import make_fake_kepware_client, poll_task


def test_job_reads_the_tag_created_on_each_gateway(api_client, admin_headers, make_state, monkeypatch):
    make_two_gateways()
    seed_destination(api_client, "table_a", "table_b")
    main.pg_client.upsert_tb_profile("CHA-DEV1-2F-CHS", "table_a")
    main.pg_client.upsert_tb_profile("CHB-DEV1-2F-CHS", "table_b")
    a, b = make_state(), make_state()
    monkeypatch.setattr(main, "KepwareGatewayClient", make_fake_kepware_client({URL_A: a, URL_B: b}))
    seed_kw_row("T1", "CHA", io_address="PLC.A")
    seed_kw_row("T2", "CHA", io_address="D100", io_device="MODBUS",
                kw_channel="CHB", kw_device="DV", kw_tag_groups="2F.PUMP")
    seed_kw_row("T3", "CHB", io_address="PLC.C", kw_tag_groups="")
    job = post_kw(api_client, admin_headers)
    result = poll_task(api_client, admin_headers, job.json()["task_id"])
    assert result["summary"]["success"] == 3
    assert [c["tag_name"] for c in a.create_tag_calls] == ["T1"]
    assert [c["tag_name"] for c in b.create_tag_calls] == ["T2", "T3"]
    calls = a.create_tag_calls + b.create_tag_calls
    assert [c["address"] for c in calls] == ["ns=2;s=PLC.A", "D100", "ns=2;s=PLC.C"]
    expected = {"T1": "ns=2;s=CHA.DEV1.2F.CHS.T1", "T2": "ns=2;s=CHB.DV.2F.PUMP.T2",
                "T3": "ns=2;s=CHB.DEV1.T3"}
    preview = api_client.post("/api/pg/derive/pg", json={}, headers=admin_headers)
    assert {r["tagname"]: r["tag_address"] for r in preview.json()["data"]} == expected
    response = post_pg(api_client, admin_headers)
    assert response.json()["collector_inserted"] == 3
    with main.pg_client._get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT tagname, address FROM tags")
        assert dict(cur.fetchall()) == {"T1": "PLC.A", "T2": "D100", "T3": "PLC.C"}
    with main.pg_client._get_collector_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT tagname, tag_address FROM tags")
        assert dict(cur.fetchall()) == expected


def test_missing_device_keeps_existing_collector_address(api_client, admin_headers):
    pg = main.pg_client
    seed_destination(api_client, "test_table")
    pg.upsert_tb_profile("ONLY_CHANNEL", "test_table")
    seed_kw_row("T4", device_profile="ONLY_CHANNEL")
    pg.import_collector_tags([{"tagname": "T4", "tag_address": "existing"}])
    response = post_pg(api_client, admin_headers)
    assert response.status_code == 422 and "T4" in response.text
    with pg._get_collector_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT tag_address FROM tags WHERE tagname = 'T4'")
        assert cur.fetchone() == ("existing",)
