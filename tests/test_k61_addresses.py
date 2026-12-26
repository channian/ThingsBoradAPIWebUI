from app import main
from tests.exec_helpers import seed_destination
from tests.exec_helpers import post_pg, make_gateway, post_kw
from tests.fake_kepware import make_fake_kepware_client, poll_task


def test_kepware_path_changes_only_the_job_read_address(api_client):
    """在不同 Channel、Device、Group 建立同一來源的點位，不應改寫感測器地址。"""
    pg = main.pg_client
    row = dict(tag_name="K61_3F_PMS_A", io_device="OPC", io_address="PLC.A",
               device_profile="NODE-PMS-3F-PMS")
    rows = [row, dict(row, kw_channel="ALT", kw_device="DV", kw_tag_groups="B1F.CHS"),
            dict(row, kw_tag_groups="")]
    tags = pg.derive_kw_fields(rows)
    assert [t["address"] for t in tags] == ["ns=2;s=PLC.A"] * 3
    assert [(t["channel_name"], t["device_name"], t["tag_groups"]) for t in tags] == [
        ("NODE", "PMS", "3F.PMS"), ("ALT", "DV", "B1F.CHS"), ("NODE", "PMS", "")]
    assert [r["tag_address"] for r in pg.derive_pg_fields(rows)] == [
        "ns=2;s=NODE.PMS.3F.PMS.K61_3F_PMS_A",
        "ns=2;s=ALT.DV.B1F.CHS.K61_3F_PMS_A",
        "ns=2;s=NODE.PMS.K61_3F_PMS_A",
    ]


def test_sensor_driver_variants_and_prefixes(api_client):
    pg = main.pg_client
    pg.upsert_device("DEVICE1", "OPC-UA")
    sensor = "PLC.A"
    full = "ns=2;s=NODE.PMS.3F.PMS.PLC.A"
    common = dict(tag_name="K61_3F_PMS_A", system_code="PMS", scada_node_name="NODE", site="K61P1")
    drivers = ("OPC", "OPC-UA", "OPC_UA", "IGS", "DEVICE1")
    rows = [dict(common, io_device=driver, io_address=value)
            for driver in drivers
            for value in (sensor, "ns=2;s=" + sensor, full, "")]
    assert [r["address"] for r in pg.derive_kw_fields(rows)] == [
        "ns=2;s=PLC.A", "ns=2;s=PLC.A", full, ""
    ] * len(drivers)
    ifix = dict(common, io_device="IFIX-OPC", io_address=sensor, device_profile="NODE-Zone6-K61-PMS")
    row, = pg.derive_kw_fields([ifix])
    assert (row["driver_type"], row["address"]) == ("IFIX", sensor)
    job, = pg.derive_pg_fields([ifix])
    assert job["tag_address"] == "ns=2;s=NODE.Zone6.K61.PMS.K61_3F_PMS_A"


def test_k61_addresses_from_csv(api_client, admin_headers, make_state, monkeypatch, tmp_path):
    """從 CSV 到建點請求、正式表及 Collector 寫入，區分來源位址與讀取路徑。"""
    monkeypatch.setattr(main, "CSV_STORE_DIR", str(tmp_path))
    make_gateway()
    main.pg_client.upsert_tb_profile("K61P1PMS-PMS-3F-PMS", "Zone6_K61_PMS")
    state = make_state()
    monkeypatch.setattr(main, "KepwareGatewayClient", make_fake_kepware_client(state))
    tag = "K61_3F_PMSH_NC1_HV_203_PM_KWH_LO"
    sensor = "K61_3F_CUB_PM.NC1_HV_203.KWH_LO"
    csv = ("Site,System,SCADA Node Name,Tag Name,I/O DEVICE,I/O ADDRESS,SCALE Enabled\n"
           f"K61P1,PMS,K61P1PMS,{tag},OPC,{sensor},NO\n")
    upload = api_client.post("/api/csv/upload", headers=admin_headers,
                             files={"file": ("example.csv", csv.encode("utf-8-sig"), "text/csv")})
    assert upload.status_code == 200, upload.text
    result = api_client.post("/api/pg/staging/import", headers=admin_headers,
                             json={"upload_id": upload.json()["upload_id"]})
    assert result.json()["inserted"] == 1, result.text
    preview = api_client.post("/api/kw/derive", json={}, headers=admin_headers)
    preview_row, = preview.json()["data"]
    job = post_kw(api_client, admin_headers)
    assert poll_task(api_client, admin_headers, job.json()["task_id"])["summary"]["success"] == 1
    call, = state.create_tag_calls
    assert (call["channel_name"], call["device_name"], call["tag_group"], call["tag_name"]) == (
        "K61P1PMS", "PMS", "3F.PMS", tag)
    seed_destination(api_client, "Zone6_K61_PMS")
    resp = post_pg(api_client, admin_headers)
    assert resp.json()["collector_inserted"] == 1, resp.text
    with main.pg_client._get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT address FROM tags WHERE tagname = %s", (tag,))
        assert cur.fetchone() == (sensor,)
    with main.pg_client._get_collector_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT tag_address, scan_group, unit, target_table FROM tags WHERE tagname = %s", (tag,))
        job_address, group, unit, target = cur.fetchone()
        assert (group, unit, target) == ("high_freq", "KWH", "Zone6_K61_PMS")
    assert preview_row["address"] == call["address"]
    assert (call["address"], job_address) == (
        "ns=2;s=K61_3F_CUB_PM.NC1_HV_203.KWH_LO",
        "ns=2;s=K61P1PMS.PMS.3F.PMS.K61_3F_PMSH_NC1_HV_203_PM_KWH_LO",
    )
