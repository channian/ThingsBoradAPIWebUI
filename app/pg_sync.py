"""Step 4 共用推導、整批核對及兩庫續作。"""
from collections import Counter

from fastapi import HTTPException
from psycopg2.extras import Json, execute_values

from app import import_preview, reload_queue, table_mapping, tag_delete
from app.collector_jobs import resolve_targets


def _progress(pg, staging, rows, enabled):
    states = {r["id"]: r for r in staging}
    resume = [r["tagname"] for r in rows if states[r["id"]]["formal_status"] == "done"]
    existing = {}
    if resume:
        # 不能只靠 done 跳過寫入。前次失敗後，Profile 或正式表本身可能有異動。
        with pg._get_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT to_regclass('tags')")
            if cur.fetchone()[0]:
                cur.execute("""
                    SELECT tagname, description, node_name, driver_type, address, tablename AS tabname,
                           zone, bu, site, floor, system, owner, department, data_type
                    FROM tags WHERE tagname = ANY(%s)
                """, (resume,))
                keys = [c.name for c in cur.description]
                existing = {r[0]: dict(zip(keys, r)) for r in cur.fetchall()}
    for row in rows:
        stage = states[row["id"]]
        row["formal_status"] = stage["formal_status"]
        row["collector_origins"] = stage["collector_origins"]
        row["requires_collector"] = (stage["formal_status"] == "done"
                                     and stage["collector_status"] in ("pending", "failed"))
        row["collector_status"] = stage["collector_status"] if enabled else "skip"
        if row["formal_status"] == "done":
            actual = existing.get(row["tagname"])
            if not actual or any(row[k] != v for k, v in actual.items()):
                row["formal_status"] = "pending"


def preview(pg, user, staging, enabled):
    rows = pg.derive_pg_fields(staging)
    jobs = pg.get_collector_jobs() if enabled and rows else []
    groups = table_mapping.plan(pg, rows, jobs, enabled)
    _progress(pg, staging, rows, enabled)
    # 原表的 Job 也須重載，否則換表後仍可能訂閱舊點。
    old = {row["previous_target"] for row in rows if row["previous_target"]}
    previous = resolve_targets(pg, old, jobs) if enabled and old else {}
    revisions = {j["id"]: j["revision"] for j in jobs}
    for route in previous.values():
        route["revision"] = revisions.get(route["job_id"])
    if not enabled:
        unfinished = {r["mapping_key"] for r in rows if r["requires_collector"]}
        for group in groups:
            if group["key"] in unfinished:
                group["warning"] = "這一批仍有未完成的 Collector 寫入，請先恢復 Collector 連線設定"
    routes = {opt["target_table"].lower(): dict(opt, warning="")
              for group in groups for opt in group["options"]}
    return dict(data=rows, total=len(rows), mapping_groups=groups, collector_enabled=enabled,
                collector_routes=routes, previous_routes=previous,
                unmapped_count=sum(r["target_source"] != "mapping" for r in rows),
                preview_token=import_preview.sign(user, "pg", enabled, rows),
                routes_token=import_preview.sign(user, "pg_routes", groups, previous))


def validate(pg, req, plan):
    rows, enabled = plan["data"], plan["collector_enabled"]
    import_preview.check_ids(req.ids, rows)
    import_preview.check(req.preview_token, plan["preview_token"])
    import_preview.require_current(enabled or req.collector is None)
    if enabled:
        import_preview.check(req.routes_token, plan["routes_token"])
    pending = tag_delete.pending_names(pg, [r["tagname"] for r in rows])
    if pending:
        raise HTTPException(409, f"{pending[0]} 等 {len(pending)} 筆下架未完成，請先完成刪除")
    groups = {g["key"]: g for g in plan["mapping_groups"]}
    allowed = {k: {item["target_table"] for item in g["options"]} for k, g in groups.items()}
    chosen, moving = {}, {}
    for row in rows:
        group = groups[row["mapping_key"]]
        if group["warning"]:
            raise HTTPException(422, f"{row['tagname']}：{group['warning']}")
        if not enabled:
            continue
        if req.collector is not None:
            fields = req.collector[row["id"]]
            row.update(scan_group=fields.scan_group, unit=fields.unit.strip(), target_table=fields.target_table)
        target = row["target_table"]
        if target not in allowed[group["key"]]:
            raise HTTPException(422, f"{row['tagname']} 請選擇對照清單中的 Collector 完整表名")
        key = row["tabname"].split(".")[-1].lower()
        if chosen.setdefault(key, target.lower()) != target.lower():
            raise HTTPException(422, f"{row['tabname']} 同一張表只能選擇一個轉拋目的地")
        if row["scan_group"] not in ("low_freq", "high_freq") or not row["tag_address"]:
            raise HTTPException(422, f"{row['tagname']} 需有有效訂閱群組及完整的 Job 讀取地址")
        previous = row["previous_target"].strip().lower()
        if previous and previous != target.lower():
            old = plan["previous_routes"][previous]
            if old["warning"]:
                raise HTTPException(422, f"{row['tagname']} 原目標表無法確認重載 Job，請先核對再移轉")
            if old["job_id"] != plan["collector_routes"][target.lower()]["job_id"]:
                moving[row["tagname"]] = old["endpoint_id"]
                origin = [old["job_id"], old["endpoint_id"], row["previous_target"].strip()]
                if origin not in row["collector_origins"]:
                    row["collector_origins"].append(origin)
    plan["moving"] = moving
    if moving:
        # 轉出某 Job 的最後一點和刪除最後一點一樣，會留下舊 Session。
        try:
            with pg._get_collector_conn() as conn, conn.cursor() as cur:
                tag_delete.check_remaining(cur, moving.values(), list(moving))
        except tag_delete.DeleteError as exc:
            raise HTTPException(422, str(exc)) from exc


def write(pg, plan):
    rows, enabled = plan["data"], plan["collector_enabled"]
    fresh = [r for r in rows if r["formal_status"] != "done"]
    # 本地正式表、兩邊的進度及移轉前的目的地，在同一筆主庫交易內保存。
    with pg._get_conn() as conn, conn.cursor() as cur:
        cur.execute("""SELECT id FROM scada_tag_config WHERE id=ANY(%s)
                       AND pg_status='pending' ORDER BY id FOR UPDATE""", ([r["id"] for r in rows],))
        import_preview.require_current(cur.rowcount == len(rows))
        result = pg.import_formal(fresh, transaction=conn) if fresh else {
            "inserted": 0, "skipped": 0, "errors": [], "new_tagnames": []}
        if any(e["tagname"] == "_connection" for e in result["errors"]):
            raise HTTPException(500, "TagSystem 寫入未完成，未寫入 Collector，請檢查連線及日誌")
        failed = {e["tagname"] for e in result["errors"]}
        ready = [r for r in rows if r["tagname"] not in failed]
        ok_ids = [r["id"] for r in ready]
        if failed:
            cur.execute("""UPDATE scada_tag_config SET formal_status='failed', collector_status='pending'
                           WHERE id = ANY(%s)""", ([r["id"] for r in rows if r["tagname"] in failed],))
        if ok_ids:
            cur.execute("""UPDATE scada_tag_config SET formal_status='done', collector_status=%s,
                           pg_status=%s, processed_at=now() WHERE id = ANY(%s)""",
                        ("pending" if enabled else "skip", "pending" if enabled else "done", ok_ids))
            origins = [(r["id"], Json(r["collector_origins"])) for r in ready if r["collector_origins"]]
            if origins:
                execute_values(cur, """UPDATE scada_tag_config s SET collector_origins = t.origins::jsonb
                                    FROM (VALUES %s) AS t(id,origins) WHERE s.id=t.id""", origins)
    reused = len(rows) - len(fresh)
    result.update(formal_reused=reused, total=len(rows),
                  message=f"TagSystem 寫入 {result['inserted']} 筆，沿用已完成 {reused} 筆")
    if not enabled or not ready:
        return result
    try:
        transfers = {r["tagname"]: plan["moving"][r["tagname"]] for r in ready
                     if r["tagname"] in plan["moving"]}
        if transfers:
            # 正式庫已提交。同一 Endpoint 的下架可能發生在此期間，須在 Collector 交易內重查。
            with pg._get_collector_conn() as conn, conn.cursor() as cur:
                tag_delete.check_remaining(cur, transfers.values(), list(transfers), lock=True)
                collected = pg.import_collector_tags(ready, transaction=conn)
        else:
            collected = pg.import_collector_tags(ready)
    except Exception as exc:
        with pg._get_conn() as conn, conn.cursor() as cur:
            cur.execute("UPDATE scada_tag_config SET collector_status='failed' WHERE id=ANY(%s)", (ok_ids,))
        if isinstance(exc, tag_delete.DeleteError):
            raise HTTPException(422, f"TagSystem 已保留，Collector 未移轉。{exc}") from exc
        raise HTTPException(500, "TagSystem 已保留成功資料，Collector 寫入未確認，請重新推導後續作。") from exc
    errors = {err["tagname"] for err in collected["errors"]}
    applied = [r for r in ready if r["tagname"] not in errors]
    events = Counter()
    for row in applied:
        name = row["target_table"]
        route = plan["collector_routes"][name.lower()]
        events[route["job_id"], route["endpoint_id"], name] += 1
        for old_job, endpoint, table in row["collector_origins"]:
            if old_job != route["job_id"]:
                events[old_job, endpoint, table] += 1
    with pg._get_conn() as conn, conn.cursor() as cur:
        reload_queue.record(cur, events)
        if applied:
            cur.execute("""UPDATE scada_tag_config SET collector_status='done',pg_status='done',collector_origins='[]',
                           processed_at=now() WHERE id=ANY(%s)""", ([r["id"] for r in applied],))
        if errors:
            cur.execute("UPDATE scada_tag_config SET collector_status='failed' WHERE id=ANY(%s)",
                        ([r["id"] for r in ready if r["tagname"] in errors],))
    result.update(collector_targets=dict(Counter(r["target_table"] for r in applied)),
                  collector_inserted=collected["inserted"], collector_errors=collected["errors"])
    result["message"] += f"，Collector 寫入 {len(applied)} 筆"
    if errors:
        result["message"] += f"，{len(errors)} 筆失敗，請重新推導後續作"
    return result
