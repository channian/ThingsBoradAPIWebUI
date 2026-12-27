"""總覽只能讀取兩庫，不能靠 Channel 名稱推測 Collector 或連線狀態。"""
from unittest.mock import Mock

import psycopg2
import pytest
import requests

from app import dashboard, main
from tests.exec_helpers import auth


URL = "/api/dashboard"


def gateway(pg, name, structure=None):
    gw = pg.create_gateway(name, "https://gw-secret.invalid", "secret-user", "secret-pass", zone="Zone6")
    if structure:
        pg.sync_structure(gw["id"], structure)
    return gw["id"]


def setup_jobs(pg):
    with pg._get_conn() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO collector_job (job_name,endpoint_id,reload_url,token_enc,role,enabled,db_type)
            VALUES ('P','ep1','http://job-secret.invalid','secret-token','primary',true,'auto'),
                   ('O','ep2','http://job2.invalid','secret-token','primary',true,'oracle'),
                   ('B','ep3','http://job3.invalid','secret-token','standby',true,'auto'),
                   ('D','ep4','http://job4.invalid','secret-token','primary',false,'auto')
        """)
    with pg._get_collector_conn() as conn, conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE table_endpoint_map(target_table text, endpoint_id text);
            INSERT INTO table_endpoint_map VALUES ('Zone6_K61_PMS','ep1'),
                   ('FAC.Zone6_K61_PMS','ep2'), ('Backup','ep3'), ('Off','ep4'),
                   ('Conflict','ep1'), ('CONFLICT','ep5')
        """)


def put(pg, tag, table="zone6_k61_pms", address=None, site="A", enabled=1):
    with pg._get_conn() as conn, conn.cursor() as cur:
        pg._ensure_formal_table(conn)
        cur.execute("INSERT INTO tags (tagname,site,zone) VALUES (%s,%s,'Zone6')", (tag, site))
    with pg._get_collector_conn() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO tags (tagname,tag_address,target_table,enable) VALUES (%s,%s,%s,%s)",
                    (tag, address or "ns=2;s=CH.DEV.3F.PMS." + tag, table, enabled))


def test_summary_permissions_and_pending_counts(api_client, monkeypatch):
    pg = main.pg_client
    setup_jobs(pg)
    count = 32
    gateway(pg, "A", {f"CH{i}": {"DV": ["3F", "3F.PMS"]} for i in range(count)})
    gateway(pg, "B", {f"CH{i}": {} for i in range(count, 50)})
    gateway(pg, "C")
    with pg._get_conn() as conn, conn.cursor() as cur:
        cur.execute("""
            INSERT INTO scada_tag_config(tag_name,scale_enabled,tb_status,pg_status,scale_status)
            VALUES ('A',true,'pending','pending','pending'),
                   ('B',false,'pending','done','pending'),
                   ('C',true,'done','done','done');
            INSERT INTO collector_reload_pending(job_id,endpoint_id,target_table,points)
            VALUES (1,'ep1','T',6),(1,'ep1','T',7),(2,'ep2','T1',9)
        """)
    no_network = Mock(side_effect=AssertionError("總覽不得呼叫任何上游服務"))
    monkeypatch.setattr(requests.Session, "request", no_network)
    assert api_client.get(URL).status_code == 401
    for role in ["admin", "operator"]:
        r = api_client.get(URL, headers=auth(role))
        assert r.status_code == 200 and "secret" not in r.text and "http" not in r.text
        data = r.json()
        assert data["pending"] == {"kw": 2, "pg": 1, "scale": 1, "reload": 2}
        assert data["tag_count"] == 0 and data["collector_status"] == "ok"
        assert [j["job_name"] for j in data["jobs"]] == ["P", "O"]
        assert [len(g["channels"]) for g in data["gateways"]] == [32, 18, 0]
        first, second, third = data["gateways"]
        assert first["synced_at"] and not third["synced_at"]
        assert second["channels"][0]["devices"] == []
        assert first["channels"][0]["devices"] == [{"name": "DV", "groups": ["3F", "3F.PMS"]}]
    monkeypatch.setattr(pg, "_get_collector_conn", no_network)
    for role in ["viewer", "user"]:
        r = api_client.get(URL, headers=auth(role))
        assert r.status_code == 200 and "ep1" not in r.text and "secret" not in r.text
        assert r.json()["collector_status"] == "restricted"
        assert r.json()["jobs"] == [] and r.json()["pending"]["reload"] is None
        assert r.json()["gateways"][0]["channels"][0]["targets"] == []
    no_network.assert_not_called()
    with pg._get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT to_regclass('tags'), COUNT(*) FROM collector_reload_pending")
        assert cur.fetchone() == (None, 3)


def test_same_channel_keeps_only_proven_routes_and_full_table_names(pg_client_migrated, monkeypatch):
    pg = pg_client_migrated
    setup_jobs(pg)
    cache = {"CH": {"DEV": ["3F.PMS"]}}
    a, b = gateway(pg, "A", cache), gateway(pg, "B", cache)
    pg.upsert_gateway_route("zone", "Zone6", a)
    pg.upsert_gateway_route("site", "B", b)
    put(pg, "T.1")
    put(pg, "T.2", "FAC.Zone6_K61_PMS")
    put(pg, "T.3", "FAC.Zone6_K61_PMS", site="B")
    put(pg, "T.4", "Zone6_K61_PMS", site="B", enabled=0)
    put(pg, "T.5")
    monkeypatch.setattr(dashboard, "_BATCH", 2)
    data = dashboard.overview(pg)
    assert data["tag_count"] == 5
    first, second = (g["channels"][0] for g in data["gateways"])
    assert first["shared"] and second["shared"]
    assert first["sites"] == ["A"] and second["sites"] == ["B"]
    assert [t["target_table"] for t in first["targets"]] == ["FAC.Zone6_K61_PMS", "Zone6_K61_PMS"]
    assert [t["db_type"] for t in first["targets"]] == ["oracle", "postgresql"]
    assert [t["endpoint_id"] for t in second["targets"]] == ["ep2"]
    assert not data["warnings"] and not first["warnings"] and not second["warnings"]


def test_ambiguous_channel_not_assigned_to_either_gateway(pg_client_migrated):
    pg = pg_client_migrated
    setup_jobs(pg)
    for name in ("A", "B"):
        gateway(pg, name, {"CH": {"DEV": ["3F.PMS"]}})
    put(pg, "T1")
    data = dashboard.overview(pg)
    for g in data["gateways"]:
        item = g["channels"][0]
        assert item["shared"] and item["warnings"] and not item["targets"]


@pytest.mark.parametrize("table,address", [
    ("Backup", None), ("Off", None), ("Conflict", None), ("Unknown", None),
    ("Zone6_K61_PMS ", None),
    ("Zone6_K61_PMS", "ns=2;s=CH.DEV.3F.OTHER.T"),
    ("Zone6_K61_PMS", "ns=2;s=CH.DEV.3F.PMS.WRONG"),
    ("Zone6_K61_PMS", "ns=2;s=CH.WRONG.3F.PMS.T"),
])
def test_inconsistent_mapping_never_claims_job(pg_client_migrated, table, address):
    pg = pg_client_migrated
    setup_jobs(pg)
    gateway(pg, "A", {"CH": {"DEV": ["3F.PMS"]}})
    put(pg, "T", table, address)
    channel = dashboard.overview(pg)["gateways"][0]["channels"][0]
    assert channel["warnings"] and channel["targets"] == []


def test_missing_map_and_disabled_collector_preserve_cache(api_client, monkeypatch):
    pg = main.pg_client
    gateway(pg, "GW", {"CH": {"DEV": []}})
    result = api_client.get(URL, headers=auth("operator")).json()
    assert result["collector_status"] == "unavailable"
    assert result["warnings"] and result["gateways"][0]["channels"][0]["name"] == "CH"
    monkeypatch.delenv("COLLECTOR_DB_DATABASE")
    result = dashboard.overview(pg)
    assert result["collector_status"] == "disabled"
    assert result["gateways"][0]["channels"][0]["devices"] == [{"name": "DEV", "groups": []}]


def test_connection_errors_do_not_expose_dsn(api_client, monkeypatch, caplog):
    failure = Mock(side_effect=psycopg2.OperationalError("sensitive.invalid"))
    monkeypatch.setattr(main.pg_client, "_get_collector_conn", failure)
    headers = auth("operator")
    r = api_client.get(URL, headers=headers)
    assert r.status_code == 200 and r.json()["collector_status"] == "unavailable"
    assert "sensitive.invalid" not in r.text
    monkeypatch.setattr(main.pg_client, "_get_conn", failure)
    r = api_client.get(URL, headers=headers)
    assert r.status_code == 503 and "sensitive.invalid" not in r.text and "sensitive.invalid" not in caplog.text


def test_invalid_collector_addresses_do_not_mask_other_channels(pg_client_migrated):
    pg = pg_client_migrated
    setup_jobs(pg)
    gateway(pg, "GW", {"CH": {"DEV": ["3F.PMS"]}, " PAD ": {"DEV": []}})
    put(pg, "GOOD")
    put(pg, "BAD", address="CH.DEV.3F.PMS.BAD")
    put(pg, "UNKNOWN", address="ns=2;s=MISSING.DEV.UNKNOWN")
    put(pg, "PAD", address="ns=2;s=PAD.DEV.PAD")
    data = dashboard.overview(pg)
    assert data["collector_status"] == "ok"
    assert data["warnings"] == ["3 筆啟用中的 Collector 位址無法對應快取 Channel"]
    channels = {c["name"]: c for c in data["gateways"][0]["channels"]}
    assert [t["job_name"] for t in channels["CH"]["targets"]] == ["P"]
    assert not channels[" PAD "]["targets"]
