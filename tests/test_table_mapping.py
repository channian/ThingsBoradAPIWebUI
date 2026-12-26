"""Step 4 由 Profile 選出合法的 Collector 目的地，驗證兩個測試庫實際寫入值。"""
import pytest

from app import main
from tests.exec_helpers import auth, seed_kw_row, status_of
from tests.test_collector_jobs import create

pytestmark = pytest.mark.needs_db

PROFILE = "CH1-DEV1-2F-CHS"
TABLE = "Zone6_K61_PMS"
ORACLE = "FACTORY.ZONE6_K61_PMS"
OP = auth("operator")


def _map(*entries):
    with main.pg_client._get_collector_conn() as conn, conn.cursor() as cur:
        cur.execute("CREATE TABLE table_endpoint_map(target_table text, endpoint_id text)")
        cur.executemany("INSERT INTO table_endpoint_map VALUES (%s, %s)", entries)


def _preview(client):
    response = client.post("/api/pg/derive/pg", headers=OP, json={})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["preview_token"] and result["routes_token"]
    return result


def _submit(client, preview, choices=None):
    # 僅使用推導當下取得的兩個憑證，避免送出前自動刷新而掩蓋過期問題。
    body = dict(ids=[r["id"] for r in preview["data"]],
                preview_token=preview["preview_token"], routes_token=preview["routes_token"])
    if choices is not None:
        body["collector"] = {
            r["id"]: dict(target_table=choices[r["tagname"]], scan_group="low_freq", unit="kWh")
            for r in preview["data"]
        }
    return client.post("/api/pg/execute/pg", headers=OP, json=body)


def _assert_blocked(response, status=422):
    assert response.status_code == status, response.text
    with main.pg_client._get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT DISTINCT pg_status FROM scada_tag_config")
        assert cur.fetchall() == [("pending",)]
        cur.execute("SELECT to_regclass('tags')")
        if cur.fetchone()[0]:
            cur.execute("SELECT count(*) FROM tags")
            assert cur.fetchone() == (0,)
    with main.pg_client._get_collector_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM tags")
        assert cur.fetchone() == (0,)


@pytest.mark.parametrize("profile_table,mapped,expected,kind", [
    (TABLE, TABLE.lower(), TABLE, "postgresql"),
    (TABLE, ORACLE, ORACLE, "oracle"),
    ("Factory." + TABLE, ORACLE, ORACLE, "oracle"),
])
def test_auto_job_preserves_tagsystem_name_and_resolves_collector(
        api_client, profile_table, mapped, expected, kind):
    """既有 Job 未指定類型時依外部完整表名判斷；兩庫的地址也必須各自保留。"""
    _map((mapped, "kep179"))
    job_id = create(api_client)
    main.pg_client.upsert_tb_profile(PROFILE, profile_table)
    seed_kw_row("KWH")
    preview = _preview(api_client)
    group, = preview["mapping_groups"]
    option, = group["options"]
    row, = preview["data"]
    assert row["mapping_key"] == group["key"]
    assert row["tabname"] == group["tabname"] == profile_table
    assert not group["warning"] and group["selected"] == expected
    assert option["target_table"] == expected and option["db_type"] == kind
    assert (option["endpoint_id"], option["job_id"], option["job_name"], option["revision"]) == (
        "kep179", job_id, "Job-kep179", 1)
    response = _submit(api_client, preview, {"KWH": expected})
    assert response.status_code == 200, response.text
    assert response.json()["collector_targets"] == {expected: 1}
    with main.pg_client._get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT tablename, address FROM tags")
        assert cur.fetchall() == [(profile_table, "PLC.KWH")]
    with main.pg_client._get_collector_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT target_table, tag_address, scan_group, unit FROM tags")
        assert cur.fetchall() == [(expected, "ns=2;s=CH1.DEV1.2F.CHS.KWH", "low_freq", "kWh")]
    assert status_of("KWH", "pg_status") == "done"


@pytest.fixture
def candidates(api_client):
    _map((TABLE.lower(), "pg1"), (ORACLE, "ora1"), ("OTHER_TABLE", "pg1"))
    create(api_client, endpoint="pg1", db_type="postgresql")
    create(api_client, endpoint="ora1", db_type="oracle")
    for channel, tag in (("CH1", "A"), ("CH2", "B")):
        main.pg_client.upsert_tb_profile(f"{channel}-DEV1-2F-CHS", TABLE)
        seed_kw_row(tag, channel)
    return _preview(api_client)


@pytest.mark.parametrize("choice", [TABLE, ORACLE])
def test_same_table_across_profiles_requires_one_explicit_choice(api_client, candidates, choice):
    group, = candidates["mapping_groups"]
    assert group["count"] == 2 and set(group["profiles"]) == {PROFILE, "CH2-DEV1-2F-CHS"}
    assert {r["mapping_key"] for r in candidates["data"]} == {group["key"]}
    assert group["selected"] == "" and not group["warning"]
    assert {(o["target_table"], o["db_type"], o["endpoint_id"]) for o in group["options"]} == {
        (TABLE, "postgresql", "pg1"), (ORACLE, "oracle", "ora1")}
    # 省略選擇、空白、跨組挪用合法表名、同組拆分都不得落庫。
    for choices in (None, {"A": "", "B": ""}, {"A": "OTHER_TABLE", "B": "OTHER_TABLE"},
                    {"A": TABLE, "B": ORACLE}):
        _assert_blocked(_submit(api_client, candidates, choices))
    response = _submit(api_client, candidates, {"A": choice, "B": choice})
    assert response.status_code == 200, response.text
    assert response.json()["collector_targets"] == {choice: 2}
    with main.pg_client._get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT tablename FROM tags")
        assert cur.fetchall() == [(TABLE,), (TABLE,)]
    with main.pg_client._get_collector_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT target_table FROM tags")
        assert cur.fetchall() == [(choice,), (choice,)]


def test_qualified_profile_never_falls_back_to_another_schema_or_pg(api_client):
    _map((TABLE, "pg1"), ("WRONG." + TABLE, "ora1"))
    create(api_client, endpoint="pg1", db_type="postgresql")
    create(api_client, endpoint="ora1", db_type="oracle")
    main.pg_client.upsert_tb_profile(PROFILE, ORACLE)
    seed_kw_row("A")
    preview = _preview(api_client)
    group, = preview["mapping_groups"]
    assert group["warning"] and not group["selected"]
    for target in (TABLE, "WRONG." + TABLE, ORACLE):
        _assert_blocked(_submit(api_client, preview, {"A": target}))


def test_oracle_schemas_are_distinct_choices_and_other_groups_keep_their_own_table(api_client):
    archive = "ARCHIVE.ZONE6_K61_PMS"
    _map((ORACLE, "ora1"), (archive, "ora1"), ("ZONE8_K88_PMS", "pg1"))
    create(api_client, endpoint="ora1", db_type="oracle")
    create(api_client, endpoint="pg1", db_type="postgresql")
    main.pg_client.upsert_tb_profile(PROFILE, TABLE)
    main.pg_client.upsert_tb_profile("CH2-DEV1-2F-CHS", "Zone8_K88_PMS")
    seed_kw_row("A")
    seed_kw_row("B", "CH2")
    preview = _preview(api_client)
    groups = {g["tabname"]: g for g in preview["mapping_groups"]}
    assert groups[TABLE]["selected"] == ""
    assert {o["target_table"] for o in groups[TABLE]["options"]} == {ORACLE, archive}
    assert groups["Zone8_K88_PMS"]["selected"] == "Zone8_K88_PMS"
    # 即使兩個選項都出現在同一批合法候選中，也不得交換所屬組別。
    _assert_blocked(_submit(api_client, preview, {"A": "Zone8_K88_PMS", "B": archive}))
    response = _submit(api_client, preview, {"A": archive, "B": "Zone8_K88_PMS"})
    assert response.status_code == 200, response.text
    assert response.json()["collector_targets"] == {archive: 1, "Zone8_K88_PMS": 1}
    with main.pg_client._get_collector_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT tagname,target_table FROM tags ORDER BY tagname")
        assert cur.fetchall() == [("A", archive), ("B", "Zone8_K88_PMS")]


@pytest.mark.parametrize("entries,settings", [
    ([], {}),
    ([(TABLE, "unknown")], {}),
    ([(TABLE, "KEP179")], {}),
    ([(TABLE, "kep179 ")], {}),
    ([(TABLE, "kep179"), (" " + ORACLE, "kep178")], {}),
    ([(TABLE, "kep179"), (ORACLE, "kep179")], {}),
    ([(TABLE, "kep179")], {"role": "standby"}),
    ([(TABLE, "kep179")], {"enabled": False}),
    ([(TABLE, "kep179"), (TABLE.lower(), "kep178")], {}),
    ([(TABLE, "kep179")], {"db_type": "oracle"}),
    ([(ORACLE, "kep179")], {"db_type": "postgresql"}),
    ([(TABLE, "kep179"), (ORACLE, "missing")], {}),
], ids=["empty", "no-job", "endpoint-case", "endpoint-space", "target-space", "mixed-endpoint",
        "standby", "disabled", "ambiguous-endpoint",
        "oracle-no-schema", "pg-with-schema", "valid-and-broken"])
def test_bad_route_blocks_even_with_explicit_target(api_client, entries, settings):
    _map(*entries)
    create(api_client, **settings)
    create(api_client, endpoint="kep178")
    main.pg_client.upsert_tb_profile(PROFILE, TABLE)
    seed_kw_row("A")
    preview = _preview(api_client)
    group, = preview["mapping_groups"]
    assert group["warning"] and not group["selected"]
    _assert_blocked(_submit(api_client, preview, {"A": entries[0][0] if entries else TABLE}))


def test_zone_suggestion_cannot_replace_profile_mapping_for_part_of_batch(api_client):
    """同批包含合法的對照，也不能把 Zone 建議值當作已核准的 Profile。"""
    _map((TABLE, "kep179"))
    create(api_client)
    main.pg_client.upsert_tb_profile(PROFILE, TABLE)
    seed_kw_row("A")
    with main.pg_client._get_conn() as conn, conn.cursor() as cur:
        cur.execute("INSERT INTO location_config (bu, site, zone) VALUES ('BU','K61P1','Zone6')")
    other = "K61_3F_PMS_KWH"
    seed_kw_row(other, site="K61P1", system_code="PMS", device_profile="K61P1PMS-PMS-3F-PMS")
    preview = _preview(api_client)
    assert any(g["warning"] for g in preview["mapping_groups"])
    _assert_blocked(_submit(api_client, preview, {"A": TABLE, other: TABLE}))


@pytest.mark.parametrize("change", ["add", "remove", "revision"])
def test_snapshot_includes_unselected_candidates(api_client, candidates, change):
    """就算選中的 PG 完全沒改，畫面可選的 Oracle 去向變動也要重看。"""
    pg = main.pg_client
    if change == "revision":
        with pg._get_conn() as conn, conn.cursor() as cur:
            cur.execute("UPDATE collector_job SET revision=revision+1 WHERE endpoint_id='ora1'")
    else:
        with pg._get_collector_conn() as conn, conn.cursor() as cur:
            if change == "add":
                cur.execute("INSERT INTO table_endpoint_map VALUES (%s, 'ora1')", ("ARCHIVE." + TABLE,))
            else:
                cur.execute("DELETE FROM table_endpoint_map WHERE target_table=%s", (ORACLE,))
    _assert_blocked(_submit(api_client, candidates, {"A": TABLE, "B": TABLE}), status=409)
