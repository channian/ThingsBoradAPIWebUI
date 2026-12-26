"""Step 4 目標表確認、群組和單位的 PostgreSQL 整合測試。"""
import pytest

from app import main
from tests.exec_helpers import seed_destination
from tests.exec_helpers import post_pg, seed_kw_row, status_of


def test_unmapped_zone_needs_profile_before_either_write(api_client, admin_headers):
    pg = main.pg_client
    with pg._get_conn() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO location_config (bu, site, zone) VALUES ('BU', 'K61P1', 'Zone6')")
    tag = "K61_3F_PMS_NC1_MP108_PM_KWH_LO"
    seed_kw_row(tag, site="K61P1", system_code="PMS", device_profile="K61P1PMS-PMS-3F-PMS")
    preview = api_client.post("/api/pg/derive/pg", json={}, headers=admin_headers).json()
    assert preview["collector_enabled"] and preview["unmapped_count"] == 1
    row, = preview["data"]
    assert row["target_source"] == "missing"
    assert row["target_table"] == ""
    assert row["tabname"] == ""
    assert row["tag_address"] == "ns=2;s=K61P1PMS.PMS.3F.PMS." + tag
    assert (row["scan_group"], row["unit"]) == ("high_freq", "KWH")

    def execute(payload):
        request = {"ids": [row["id"]], "preview_token": preview["preview_token"], **payload}
        request["routes_token"] = preview["routes_token"]
        return api_client.post("/api/pg/execute/pg", json=request, headers=admin_headers)

    assert execute({}).status_code == 422
    fields = {"unit": "kWh", "scan_group": "low_freq", "target_table": "  "}
    body = {"ids": [row["id"]], "collector": {str(row["id"]): fields}}
    assert execute(body).status_code == 422
    fields["target_table"] = "Zone6_custom"
    assert execute({**body, "ids": []}).status_code == 409
    fields["scan_group"] = "medium"
    assert execute(body).status_code == 422
    assert status_of(tag, "pg_status") == "pending"
    with pg._get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT to_regclass('tags')")
        assert cur.fetchone() == (None,)  # 正式表在首次寫入時才建立
    with pg._get_collector_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM tags")
        assert cur.fetchone() == (0,)

    fields["scan_group"] = "low_freq"
    assert execute(body).status_code == 422
    pg.upsert_tb_profile("K61P1PMS-PMS-3F-PMS", "Zone6_custom")
    seed_destination(api_client, "zone6_custom")
    assert execute(body).status_code == 409
    preview = api_client.post("/api/pg/derive/pg", json={}, headers=admin_headers).json()
    assert execute(body).json()["collector_inserted"] == 1
    assert status_of(tag, "pg_status") == "done"
    assert execute(body).status_code == 409
    with pg._get_collector_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT target_table, scan_group, unit FROM tags")
        assert cur.fetchone() == ("Zone6_custom", "low_freq", "kWh")
    with pg._get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT tablename FROM tags")
        assert cur.fetchone() == ("Zone6_custom",)


def test_no_zone_and_no_collector(api_client, admin_headers, monkeypatch):
    seed_kw_row("K61_3F_PMS_KWHX")
    row, = api_client.post("/api/pg/derive/pg", json={}, headers=admin_headers).json()["data"]
    assert (row["target_source"], row["target_table"], row["unit"]) == ("missing", "", "")
    monkeypatch.delenv("COLLECTOR_DB_DATABASE")
    assert post_pg(api_client, admin_headers).status_code == 422
    main.pg_client.upsert_tb_profile("CH1-DEV1-2F-CHS", "TagSystem_only")
    result = post_pg(api_client, admin_headers).json()
    assert result["inserted"] == 1 and "collector_inserted" not in result


@pytest.mark.parametrize("csv_group,csv_unit,expected", [
    ("", "", ("low_freq", "kWh")),
    ("HIGH_FREQ", "MWh", ("high_freq", "MWh")),
])
def test_csv_then_existing_job_before_defaults(api_client, admin_headers, csv_group, csv_unit, expected):
    pg = main.pg_client
    seed_destination(api_client, "Mapped_table")
    tag = "K61_3F_PMS_KWH_LO"
    pg.upsert_tb_profile("K61P1PMS-PMS-3F-PMS", "Mapped_table")
    pg.import_collector_tags([dict(tagname=tag, tag_address="old", scan_group="low_freq", unit="kWh")])
    result = pg.import_staging([{"Tag Name": tag, "SCADA Node Name": "K61P1PMS", "System": "PMS",
                                 "Scan Group": csv_group, "單位": csv_unit}])
    assert result["inserted"] == 1
    row, = api_client.post("/api/pg/derive/pg", json={}, headers=admin_headers).json()["data"]
    assert (row["target_source"], row["target_table"]) == ("mapping", "Mapped_table")
    assert (row["scan_group"], row["unit"]) == expected
    assert post_pg(api_client, admin_headers).json()["collector_inserted"] == 1
    with pg._get_collector_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT scan_group, unit FROM tags")
        assert cur.fetchone() == expected


def test_unit_mapping_updates_and_deletion_survive_restart(api_client, admin_headers):
    seed_kw_row("K61_3F_PM_KWH_LO")
    url = "/api/pg/ref/units"
    for unit in ("Wh", "MWh"):
        response = api_client.post(url, headers=admin_headers, json={"keyword": "_pm_kwh_", "unit": unit})
        assert response.status_code == 200
        mapping_id = response.json()["id"]
        row, = api_client.post("/api/pg/derive/pg", json={}, headers=admin_headers).json()["data"]
        assert row["unit"] == unit
    mappings = api_client.get(url, headers=admin_headers).json()
    assert [m["id"] for m in mappings if m["keyword"] == "PM_KWH"] == [mapping_id]
    for item in mappings:
        if item["keyword"] in ("PM_KWH", "KWH"):
            delete = {"table": "collector_unit_map", "id": item["id"]}
            assert api_client.post("/api/pg/ref/delete", json=delete, headers=admin_headers).status_code == 200
    main.pg_client.ensure_schema()
    row, = api_client.post("/api/pg/derive/pg", json={}, headers=admin_headers).json()["data"]
    assert row["unit"] == ""
