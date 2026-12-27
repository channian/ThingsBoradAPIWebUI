"""系統總覽。只讀 KIS 與 Collector 的設定快照，不會同步結構、測試連線或重載 Job。"""
import logging
import os
from collections import defaultdict

import psycopg2

from app import gateway_router, table_mapping

log = logging.getLogger(__name__)
_BATCH = 4096


def _structure(cur):
    """保留尚未同步的 Gateway、空 Channel 及沒有群組的 Device。"""
    cur.execute("""
        SELECT g.id, g.name, g.zone, s.channel, s.device, MAX(s.synced_at),
               array_agg(DISTINCT s.tag_group ORDER BY s.tag_group)
                   FILTER (WHERE s.tag_group IS NOT NULL AND s.tag_group <> '')
          FROM kepware_gateway g LEFT JOIN kepware_structure s ON s.gateway_id = g.id
         GROUP BY g.id, s.channel, s.device
         ORDER BY g.id, s.channel, s.device
    """)
    gateways, channels = {}, {}
    for gid, name, zone, channel, device, stamp, groups in cur:
        gw = gateways.setdefault(gid, dict(id=gid, name=name, zone=zone or "",
                                           synced_at=None, channels=[]))
        if stamp and (not gw["synced_at"] or stamp > gw["synced_at"]):
            gw["synced_at"] = stamp
        if not channel or not channel.strip():
            continue
        key = (gid, channel)
        if key not in channels:
            channels[key] = dict(name=channel, devices=[], sites=[], targets=[], warnings=[])
            gw["channels"].append(channels[key])
        if device:
            channels[key]["devices"].append(dict(name=device, groups=groups or []))
    index = gateway_router.build_channel_index((ch, gid) for gid, ch in channels)
    for (_, ch), item in channels.items():
        item["shared"] = len(index[ch.strip()]) > 1
    for gw in gateways.values():
        if gw["synced_at"]:
            gw["synced_at"] = gw["synced_at"].isoformat()
    return list(gateways.values()), channels, index


def _targets(conn, jobs):
    """同 Step 4 以完整表名、Endpoint 和 Primary 核對，不能用裸表名猜 Schema。"""
    by_table, types = defaultdict(list), defaultdict(set)
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT target_table, endpoint_id FROM table_endpoint_map")
        for table, endpoint in cur:
            if not table:
                continue
            by_table[table.strip().lower()].append((table, endpoint))
            kind = table_mapping._db_type(table)
            if kind:
                types[endpoint].add(kind)
    primaries = {j["endpoint_id"]: j for j in jobs}
    targets = {}
    for key, pairs in by_table.items():
        options, warning = table_mapping._options(pairs[0][0], pairs, primaries, types)
        if not warning and len(options) == 1:
            target = options[0]
            target.pop("revision")
            targets[key] = target
    return targets


def _active_tags(conn, cur, have_formal):
    """跨庫只帶回必要欄位，分批核對同名 Tag 的正式棟別與園區，不逐點查詢。"""
    with conn.cursor(name="dashboard_tags") as reader:
        reader.execute("""
            SELECT tagname, tag_address, target_table FROM tags
             WHERE enable::text IN ('1', 'true', 't')
        """)
        while batch := reader.fetchmany(_BATCH):
            locations = {}
            if have_formal:
                cur.execute("SELECT tagname, site, zone FROM tags WHERE tagname = ANY(%s)",
                            ([row[0] for row in batch],))
                locations = {tag: (site, zone) for tag, site, zone in cur}
            for name, address, table in batch:
                yield name, address or "", table or "", *locations.get(name, ("", ""))


def _links(conn, cur, have_formal, channels, index, jobs):
    targets = _targets(conn, jobs)
    maps = {"site": {}, "zone": {}}
    cur.execute("SELECT match_type, match_value, gateway_id FROM gateway_route_map")
    for kind, value, gateway_id in cur:
        maps[kind][value] = gateway_id

    paths = {key: {(device["name"], group) for device in row["devices"]
                   for group in ["", *device["groups"]]} for key, row in channels.items()}
    sites, tables, issues = defaultdict(set), defaultdict(set), defaultdict(set)
    unmatched = 0
    for name, address, table, site, zone in _active_tags(conn, cur, have_formal):
        # 先移除完整 Tag 名稱，保留名稱中的點及所有巢狀群組。
        channel, _, tail = address.removeprefix("ns=2;s=").partition(".")
        if not address.startswith("ns=2;s=") or channel not in index:
            unmatched += 1
            continue
        route = gateway_router.resolve_gateway(channel, site, zone, index, maps["site"], maps["zone"])
        if route.gateway_id is None:
            for gid in index[channel]:
                issues[gid, channel].add("無法依棟別或園區確認 Gateway")
            continue
        key = (route.gateway_id, channel)
        if key not in paths or not name:
            unmatched += 1
            continue
        suffix = "." + name
        device, _, group = tail.removesuffix(suffix).partition(".")
        if (not tail.endswith(suffix) or (device, group) not in paths[key]
                or tail != ".".join(filter(None, (device, group, name)))):
            issues[key].add("Collector 位址與快取路徑不符")
            continue
        if site and site.strip():
            sites[key].add(site.strip())
        if table.lower() not in targets:
            issues[key].add("請核對完整表名、Endpoint、Primary Job 與資料庫類型")
            continue
        tables[key].add(table.lower())

    for key, channel in channels.items():
        channel.update(sites=sorted(sites[key]), warnings=sorted(issues[key]),
                       targets=[targets[t] for t in sorted(tables[key])])
    return [f"{unmatched} 筆啟用中的 Collector 位址無法對應快取 Channel"] if unmatched else []


def overview(pg, *, include_collector=True):
    with pg._get_conn() as main, main.cursor() as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        cur.execute("SELECT to_regclass('tags') IS NOT NULL")
        have_formal = cur.fetchone()[0]
        tag_count = 0
        if have_formal:
            cur.execute("SELECT COUNT(*) FROM tags")
            tag_count = cur.fetchone()[0]
        cur.execute("""
            SELECT COUNT(*) FILTER (WHERE tb_status='pending'),
                   COUNT(*) FILTER (WHERE pg_status='pending'),
                   COUNT(*) FILTER (WHERE scale_status='pending' AND scale_enabled)
              FROM scada_tag_config
        """)
        pending = dict(zip(("kw", "pg", "scale"), cur.fetchone()))
        gateways, channels, index = _structure(cur)
        if not include_collector:
            return dict(tag_count=tag_count, pending={**pending, "reload": None}, jobs=[],
                        collector_status="restricted", warnings=[], gateways=gateways)
        cur.execute("SELECT COUNT(DISTINCT job_id) FROM collector_reload_pending")
        pending["reload"] = cur.fetchone()[0]
        cur.execute("""
            SELECT id, job_name, endpoint_id, db_type, revision
              FROM collector_job WHERE enabled AND role='primary' ORDER BY id
        """)
        jobs = [dict(zip(("id", "job_name", "endpoint_id", "db_type", "revision"), r)) for r in cur]
        status, warnings = "disabled", []
        if os.getenv("COLLECTOR_DB_DATABASE", "").strip():
            try:
                with pg._get_collector_conn() as conn:
                    with conn.cursor() as reader:
                        reader.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                    warnings = _links(conn, cur, have_formal, channels, index, jobs)
                status = "ok"
            except (psycopg2.Error, OSError, RuntimeError) as exc:
                log.warning("無法核對 Collector 設定（%s）", type(exc).__name__)
                status, warnings = "unavailable", ["無法核對 Collector 設定庫，請檢查連線及資料表權限"]
                for channel in channels.values():
                    channel.update(sites=[], targets=[], warnings=[])
        for job in jobs:
            job.pop("revision")
        return dict(tag_count=tag_count, pending=pending, jobs=jobs,
                    collector_status=status, warnings=warnings, gateways=gateways)
