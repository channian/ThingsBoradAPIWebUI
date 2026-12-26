"""Step 4 按 Profile 表名核對 TagSystem 與 Collector 的寫入目的地。"""
from collections import defaultdict
import logging
import re

import psycopg2

log = logging.getLogger(__name__)

# 只接受不需引號的普通識別字。PG 使用裸名，Oracle 須有一層 Schema。
_PG = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*")
_ORACLE = re.compile(r"[A-Za-z][A-Za-z0-9_$#]*\.[A-Za-z][A-Za-z0-9_$#]*")


def _db_type(name):
    if len(name) <= 255:
        if _PG.fullmatch(name):
            return "postgresql"
        if _ORACLE.fullmatch(name) and all(len(part) <= 128 for part in name.split(".")):
            return "oracle"
    return None


def _options(table, candidates, primaries, endpoint_types):
    """任何同名候選有問題都要先排除，不可剔除後把其他目的地當成唯一解。"""
    options = {}
    for target, endpoint in candidates:
        kind = _db_type(target)
        if not kind:
            return [], "table_endpoint_map 的完整表名格式錯誤，請檢查空白與 Schema"
        key = target.lower()
        if key in options:
            if options[key]["endpoint_id"] != endpoint:
                return [], f"{target} 對應多個 Endpoint，請核對 table_endpoint_map"
            continue
        if not endpoint or endpoint != endpoint.strip():
            return [], f"{target} 的 Endpoint 無效，請核對 table_endpoint_map"
        job = primaries.get(endpoint)
        if not job:
            return [], f"{target} 查無啟用中的 Primary Job，請核對 Endpoint"
        if len(endpoint_types[endpoint]) > 1:
            return [], f"Endpoint「{endpoint}」同時指向 PostgreSQL 與 Oracle，請核對對照表"
        if job.get("db_type", "auto") not in ("auto", kind):
            return [], f"{target} 與 Job「{job['job_name']}」的資料庫類型不符"
        options[key] = dict(target_table=table if kind == "postgresql" else target,
                            db_type=kind, endpoint_id=endpoint, job_id=job["id"],
                            job_name=job["job_name"], revision=job["revision"])
    if not options:
        return [], "table_endpoint_map 查無對應的完整表名"
    return list(options.values()), ""


def plan(pg, rows, jobs, enabled):
    """原地填入每列的分組鍵和唯一可用的完整表名，並回傳整組的核對結果。"""
    groups = defaultdict(list)
    tables = set()
    for row in rows:
        table = row["tabname"] if row["target_source"] == "mapping" else ""
        key = "table:" + table.lower() if table else "profile:" + row["profile_name"]
        row.update(mapping_key=key, tabname=table, target_table="")
        groups[key].append(row)
        if _db_type(table):
            tables.add(table.lower())

    primaries = {j["endpoint_id"]: j for j in jobs if j["enabled"] and j["role"] == "primary"}
    by_table, endpoint_types = defaultdict(list), defaultdict(set)
    error = ""
    if enabled and tables:
        bases = {table.split(".")[-1] for table in tables}
        try:
            for target, endpoint in pg.read_table_candidates(bases):
                # 僅用於辨識同名候選。核對與寫入都用原文，絕不修剪後放行。
                lookup = re.sub(r'[\s"]', '', target).rstrip(".").lower()
                # 有 Schema 的 Profile 只能對應完整名；裸名則可選相同基礎表的不同目的地。
                for key in {lookup, lookup.split(".")[-1]} & tables:
                    by_table[key].append((target, endpoint))
                    kind = _db_type(target)
                    if kind:
                        endpoint_types[endpoint].add(kind)
        except psycopg2.Error as exc:
            log.warning("讀取 table_endpoint_map 失敗 (%s)", type(exc).__name__)
            error = "無法讀取 table_endpoint_map，請確認表名與讀取權限"

    result = []
    for key, members in groups.items():
        table = members[0]["tabname"]
        options, warning = [], ""
        if not table:
            warning = "找不到 Profile 的目標表對照，請補齊後重新推導"
        elif not _db_type(table):
            warning = "Profile 表名格式錯誤，請檢查空白與 Schema"
        elif error:
            warning = error
        elif enabled:
            options, warning = _options(table, by_table[table.lower()], primaries, endpoint_types)

        selected = options[0]["target_table"] if len(options) == 1 else ""
        for row in members:
            row["target_table"] = selected
        profiles = sorted({r["profile_name"] for r in members})
        result.append(dict(key=key, tabname=table, count=len(members), profiles=profiles,
                           options=options, selected=selected, warning=warning))
    return result
