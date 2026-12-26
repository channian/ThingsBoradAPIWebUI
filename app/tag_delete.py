"""批次下架。先核對、保存續作資料，再讓 Job 解除訂閱，最後清除點位和正式表。"""
import hashlib
import json
import logging
from collections import defaultdict

from psycopg2.extras import Json

from app.collector_jobs import resolve_targets
from app.pg_client import _collector_address

log = logging.getLogger(__name__)


class DeleteError(ValueError):
    """可安全顯示給操作人員的錯誤。"""


NAME_KEYS = {"name", "tagname", "tag name", "tag_name"}
PROFILE_KEYS = {"type", "device profile", "device_profile", "deviceprofile"}


def columns(headers):
    def one(aliases, label):
        found = [k for k in headers if k.strip().lower() in aliases]
        if len(found) != 1:
            raise DeleteError(f"刪除 CSV 的 {label} 欄位缺少或重複，請只保留一欄")
        return found[0]
    return one(NAME_KEYS, "name（TAGNAME）"), one(PROFILE_KEYS, "type（DEVICE PROFILE）")


def derive_items(rows):
    if not rows:
        raise DeleteError("刪除 CSV 沒有資料列")
    name_key, profile_key = columns(rows[0])
    items, seen = [], set()
    for index, row in enumerate(rows, 1):
        name = (row.get(name_key) or "").strip()
        profile = (row.get(profile_key) or "").strip()
        where = f"第 {index} 筆"
        if not name or not profile or not name.isprintable() or not profile.isprintable():
            raise DeleteError(f"{where} 請填寫有效的 name 和 type")
        if name in seen:
            raise DeleteError(f"{where} Tag 名稱重複，請核對 {name}")
        seen.add(name)
        # 舊版 CH-DV-G1-G2、CH-DV-G1.G2，以及現場複製的 CH.DV.G1.G2。
        parts = profile.split("-" if "-" in profile else ".")
        if (len(parts) < 2 or any("." in p for p in parts[:2])
                or any(not p or p != p.strip() for part in parts for p in part.split("."))
                or profile.startswith("ns=") or "/" in profile or "\\" in profile):
            raise DeleteError(f"{where} {name} 的 type 不完整或分隔符號不明，請填 Channel.Device 或 Channel.Device.Group，勿含 Tag 名稱")
        ch, dev, *groups = parts
        items.append(dict(tag_name=name, channel_name=ch, device_name=dev,
                          tag_groups=".".join(groups), site="", zone=""))
    return items


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _rows(cur, query, names):
    cur.execute(query, (names,))
    result = {}
    for name, *values in cur.fetchall():
        if name in result:
            raise DeleteError(f"{name} 對應多筆資料，無法安全刪除")
        result[name] = values
    return result


def _formal_rows(cur, names):
    cur.execute("SELECT to_regclass('tags')")
    if not cur.fetchone()[0]:
        return {}
    return _rows(cur, """SELECT tagname, tag_id, xmin::text, site, zone
                         FROM tags WHERE tagname = ANY(%s)""", names)


def load_locations(pg, items):
    """只用同名正式列的棟別、園區，未建正式列時仍可依唯一 Channel 判斷。"""
    with pg._get_conn() as conn, conn.cursor() as cur:
        rows = _formal_rows(cur, [item["tag_name"] for item in items])
    for item in items:
        row = rows.get(item["tag_name"])
        if row:
            item.update(site=row[2] or "", zone=row[3] or "")


def pending_names(pg, names):
    with pg._get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT tagname FROM tag_delete_pending WHERE tagname=ANY(%s)", (names,))
        return [r[0] for r in cur.fetchall()]


def check_remaining(cur, endpoints, remove, *, lock=False):
    """Job 的訂閱清單若變空，Reload 可能保留舊 Session。逐個受影響的 Endpoint 核對。"""
    for endpoint in sorted(set(endpoints)):
        if lock:
            # 不同 Gateway 也可能共用 Job。按固定順序序列化同一 Endpoint 的下架，
            # 避免兩批互相把對方當作剩餘點位。交易結束自動釋放。
            cur.execute("SELECT pg_advisory_xact_lock(hashtext('kis.tag_delete'), hashtext(%s))",
                        (endpoint,))
        # 沿用 Job 的完整表名與 Endpoint 比對；外部對照表只讀。
        # 執行時鎖住一個確定保留的訂閱，避免提交前被改為停用。
        cur.execute("""
            SELECT 1 FROM tags t
            WHERE t.enable::text IN ('1', 'true', 't') AND NOT (t.tagname = ANY(%s))
              AND EXISTS (SELECT 1 FROM table_endpoint_map m
                          WHERE lower(m.target_table) = lower(t.target_table)
                            AND m.endpoint_id = %s)
            LIMIT 1
        """ + (" FOR SHARE OF t" if lock else ""), (remove, endpoint))
        if not cur.fetchone():
            raise DeleteError(f"Endpoint「{endpoint}」異動後將無啟用點位，Reload 可能保留舊 Session。"
                              "已停止整批異動，請由管理員確認 Job 停用與解除訂閱方式。")


def inspect_batch(pg, parts, sync_only=False):
    """只讀。以 Collector 完整 OPC UA 位址識別點位，正式表的 address 是感測器位址。"""
    names = [item["tag_name"] for part in parts for item in part.items]
    with pg._get_conn() as conn, conn.cursor() as cur:
        pending = _rows(cur, "SELECT tagname, snapshot, stage FROM tag_delete_pending WHERE tagname = ANY(%s)", names)
        formal = _formal_rows(cur, names)
    with pg._get_collector_conn() as conn, conn.cursor() as cur:
        collector = _rows(cur, """SELECT tagname, tag_id, tag_address, target_table FROM tags
                                  WHERE tagname = ANY(%s)""", names)
    targets = [r[2] for r in collector.values()] + [s["target"] for s, stage in pending.values()
                                                   if stage in ("collector", "reload")]
    jobs = pg.get_collector_jobs() if targets else []
    routes = resolve_targets(pg, targets, jobs)
    revisions = {job["id"]: job["revision"] for job in jobs}
    result = {}
    for part in parts:
        for item in part.items:
            name = item["tag_name"]
            address = _collector_address(item["channel_name"], item["device_name"], item["tag_groups"], name)
            location = formal.get(name)
            if location and (item["site"], item["zone"]) != (location[2] or "", location[3] or ""):
                raise DeleteError(f"{name} 的正式表棟別或園區已變更，請重新預演")
            # 續作 snapshot 維持原有的 [tag_id, xmin]，相容升級前的紀錄。
            identity = dict(gateway=part.gateway_id, server=digest(part.payload["url"]),
                            address=address, formal=location[:2] if location else None)
            record = collector.get(name)
            if name in pending:
                saved, stage = pending[name]
                if any(saved[k] != v for k, v in identity.items()):
                    raise DeleteError(f"{name} 與未完成的刪除紀錄不符，請核對 Gateway、路徑或正式表版本")
                if record and (stage != "collector" or record != saved["collector"]):
                    raise DeleteError(f"{name} 已有新的訂閱，停止舊的刪除作業")
                if stage == "collector" and not record:
                    stage = "reload"  # Collector 已提交、尚未更新主庫進度就中斷
            elif record:
                if record[1] != address:
                    raise DeleteError(f"{name} 與 Collector tag_address 不符，預期 {address}，現有 {record[1]}")
                if not (record[2] or "").strip():
                    raise DeleteError(f"{name} 缺少 target_table，無法找到 Reload Job")
                saved = dict(identity, collector=record, target=record[2])
                stage = "collector"
            elif name in formal:
                raise DeleteError(f"{name} 只有正式表資料，缺少 Collector 路徑，請先核對")
            else:
                # 仍在 Step 3、尚未寫入兩個資料庫的點位。
                # 混合批次的續作絕不能再送出已完成的 Tag。
                stage = "skip" if sync_only or pending or collector else "gateway_only"
                result[name] = dict(snapshot=identity, stage=stage, job=None)
                continue
            if part.gateway_id is None:
                raise DeleteError("同步刪除需使用已登錄的 Gateway，請勿指定手動 URL")
            job = None
            if stage in ("collector", "reload"):
                route = routes[saved["target"].strip().lower()]
                if route["warning"]:
                    raise DeleteError(f"{name}（{saved['target']}）{route['warning']}，無法執行 Reload")
                if saved.get("endpoint", route["endpoint_id"]) != route["endpoint_id"]:
                    raise DeleteError(f"{name} 的 Endpoint 對照已變更，請先核對")
                saved["endpoint"] = route["endpoint_id"]
                job = dict(route, revision=revisions[route["job_id"]])
            result[name] = dict(snapshot=saved, stage=stage, job=job, pending=name in pending)
    remove = [name for name, row in result.items() if row["stage"] == "collector"]
    if remove:
        with pg._get_collector_conn() as conn, conn.cursor() as cur:
            check_remaining(cur, (result[n]["job"]["endpoint_id"] for n in remove), remove)
    return result


def _advance(pg, batch, names, stage):
    with pg._get_conn() as conn, conn.cursor() as cur:
        previous = {"reload": ["collector", "reload"], "kepware": ["reload"], "formal": ["kepware"]}
        for name in names:
            cur.execute("""UPDATE tag_delete_pending SET stage=%s
                           WHERE tagname=%s AND snapshot=%s AND stage=ANY(%s)""",
                        (stage, name, Json(batch[name]["snapshot"]), previous[stage]))
            if cur.rowcount != 1:
                raise DeleteError("下架進度已變更，請重新預演")
    for name in names:
        batch[name]["stage"] = stage


def unsubscribe(pg, batch, reload_job, cancelled):
    """各 Gateway 都輪到且登入後才進入。提交 Collector 交易後，按 Job 合併 Reload。"""
    groups = defaultdict(list)
    remove = []
    for name, row in batch.items():
        if row["job"]:
            groups[row["job"]["job_id"]].append(name)
        if row["stage"] == "collector":
            remove.append(name)
    if not groups:
        return
    if remove:
        with pg._get_collector_conn() as conn, conn.cursor() as cur:
            check_remaining(cur, (batch[n]["job"]["endpoint_id"] for n in remove), remove, lock=True)
            # 通過最後一次核對才寫入續作紀錄。主庫仍須先於 Collector 提交。
            with pg._get_conn() as main_conn, main_conn.cursor() as progress:
                for name in remove:
                    if not batch[name]["pending"]:
                        progress.execute("""INSERT INTO tag_delete_pending(tagname,snapshot,stage)
                                            VALUES (%s,%s,'collector')""", (name, Json(batch[name]["snapshot"])))
            for name in remove:
                if cancelled():
                    raise DeleteError("已取消，Collector 交易已回滾")
                tag_id, address, target = batch[name]["snapshot"]["collector"]
                cur.execute("""DELETE FROM tags WHERE tagname=%s AND tag_id=%s
                               AND tag_address=%s AND target_table=%s""", (name, tag_id, address, target))
                if cur.rowcount != 1:
                    raise DeleteError(f"{name} 訂閱已變更，Collector 交易已回滾")
    # 已提交的訂閱即使此時收到取消也要通知 Job。尚未刪的點可在重新預演後續作。
    names = [n for group in groups.values() for n in group]
    _advance(pg, batch, names, "reload")
    for group in groups.values():
        job = batch[group[0]]["job"]
        try:
            response = reload_job(job)
            if not response["success"]:
                raise DeleteError(response["message"])
            _advance(pg, batch, group, "kepware")
        except Exception as exc:
            reason = str(exc) if isinstance(exc, DeleteError) else "無法確認重載或保存結果"
            log.warning("下架 Reload 失敗 job_id=%s 類型=%s", job["job_id"], type(exc).__name__)
            for name in group:
                batch[name]["error"] = f"Reload {job['job_name']} 失敗，{reason}。請重新預演續作"


def check_unsubscribed(pg, name):
    """批次可能執行數十分鐘，若其他系統重新建立訂閱，保留點位。"""
    with pg._get_collector_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT 1 FROM tags WHERE tagname=%s", (name,))
        if cur.fetchone():
            raise DeleteError("已出現新訂閱，停止下架，請核對")


def mark_gateway_done(pg, batch, name):
    _advance(pg, batch, [name], "formal")


def finish(pg, name, row):
    """僅刪除原本預演的那一版正式列。若失敗，續作時不再呼叫 Kepware。"""
    with pg._get_conn() as conn, conn.cursor() as cur:
        cur.execute("DELETE FROM tag_delete_pending WHERE tagname=%s AND stage='formal' AND snapshot=%s",
                    (name, Json(row["snapshot"])))
        if cur.rowcount != 1:
            raise DeleteError("下架紀錄已變更")
        if row["snapshot"]["formal"]:
            tag_id, version = row["snapshot"]["formal"]
            cur.execute("DELETE FROM tags WHERE tagname=%s AND tag_id=%s AND xmin::text=%s",
                        (name, tag_id, version))
            if cur.rowcount != 1:
                raise DeleteError("正式表資料已變更，已保留，請核對")
    row["stage"] = "done"
