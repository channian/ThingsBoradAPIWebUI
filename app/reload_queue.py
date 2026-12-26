"""KIS 主庫的手動重載待辦。只記表與 Job，不儲存 Token 或點位內容。"""
from collections import Counter, defaultdict

from fastapi import HTTPException
from psycopg2.extras import execute_values

from app import import_preview
from app.collector_jobs import resolve_targets


def record(cur, events):
    if events:
        execute_values(cur, """
            INSERT INTO collector_reload_pending(job_id,endpoint_id,target_table,points)
            VALUES %s
        """, [(*key, count) for key, count in events.items()])


def plan(pg, user, jobs, targets=()):
    with pg._get_conn() as conn, conn.cursor() as cur:
        cur.execute("""SELECT id, job_id, endpoint_id, target_table, points
                       FROM collector_reload_pending ORDER BY id""")
        pending = cur.fetchall()
    routes = resolve_targets(pg, [*targets, *(item[3] for item in pending)], jobs)
    revisions = {j["id"]: j["revision"] for j in jobs}
    events = defaultdict(list)
    counts = Counter()
    warnings = set()
    for event_id, job_id, endpoint, name, points in pending:
        route = routes[name.strip().lower()]
        if (route["job_id"], route["endpoint_id"]) != (job_id, endpoint):
            warnings.add(f"{name} 原對應 Job #{job_id}（{endpoint}）已改變或停用，保留待辦，請管理員核對。")
            continue
        counts[name] += points
        events[job_id].append(event_id)
    versions = {job: import_preview.sign(user, "reload", job, revisions[job], ids)
                for job, ids in events.items()}
    return dict(routes=routes, pending_targets=counts, pending_versions=versions,
                pending_warnings=sorted(warnings)), events


def confirm(pg, user, req):
    if not req or req.source != "manual" or not req.pending_version:
        return []
    current, events = plan(pg, user, pg.get_collector_jobs())
    if current["pending_versions"].get(req.job_id) != req.pending_version:
        raise HTTPException(409, "待重載清單已變更，請更新清單後再確認。")
    return events[req.job_id]


def complete(pg, ids):
    # 只結清此 HTTP 呼叫前核對的事件。期間有其他批次寫入時須留待下一輪。
    if ids:
        with pg._get_conn() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM collector_reload_pending WHERE id = ANY(%s)", (ids,))
