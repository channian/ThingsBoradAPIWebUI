"""Gateway 作業紀錄。僅保存必要識別欄位與診斷分類，不保存憑證、回應內容或完整例外。"""
import logging
import re
import time

log = logging.getLogger(__name__)

_OPERATIONS = {
    "kw_execute": ("execute_tb", "建點"),
    "pg_execute_scale": ("execute_scale", "Scale"),
    "kw_delete": ("delete_result", "下架"),
    "kw_datatype_check": ("datatype_result", "型態檢查"),
    "kw_datatype_fix": ("datatype_result", "型態校正"),
}


def _field(value):
    return " ".join(str(value or "").replace("\x00", "").split())[:500]


def _diagnosis(error, operation):
    """只從既有錯誤中提取狀態碼、層級與固定分類。"""
    text = str(error.get("reason") or "")
    tag = error.get("name") or error.get("tag_name")
    if error.get("kind") == "tag_conflict":
        return f"Tag 衝突，已停止此台建點，待工程師核對，後續 {error['remaining']} 筆未送出"
    if tag == "*":
        cause = "Gateway 登入失敗"
    elif text.startswith("群組未確認 "):
        level = re.search(r"第 (\d{1,2}) 層群組", text)
        cause = (f"第 {level[1]} 層" if level else "") + "群組未確認，未送出建點"
        if "回查未找到" in text:
            cause += "（建立後回查未找到）"
        elif "查詢失敗" in text:
            cause += "（清單查詢失敗）"
    elif "Reload" in text:
        cause = "Reload 失敗，請核對 Job 日誌"
    elif "timeout" in text.lower() or "timed out" in text.lower():
        cause = "連線逾時"
    elif "scaled_low" in text or "raw_low" in text or "scaled_high" in text or "raw_high" in text:
        cause = "Scale 範圍資料異常"
    else:
        cause = operation + "失敗"
    status = re.search(r"\bHTTP[ =]+([1-5]\d\d)\b", text)
    return cause + (f" HTTP {status[1]}" if status else "")


def _entries(task_type, view, part, result, elapsed_ms):
    action, operation = _OPERATIONS[task_type]
    if task_type == "kw_delete" and view.params.get("dry_run"):
        operation = "下架預演"
    gateway = f"{_field(part.name)} (ID={part.gateway_id})" if part.gateway_id else "手動指定"
    prefix = f"task={view.id} Gateway={gateway} {operation}"
    if result is None:
        yield "gateway_error", f"{prefix} 作業中止，請核對任務結果與 Gateway 稽核紀錄，耗時={elapsed_ms}ms"
        return

    # 成功清單按路徑合併，避免大量建點時逐筆開啟資料庫連線。
    paths = {}
    successes = set(result.get("_created_ids", ()))
    by_path = {}
    for item in part.items:
        tag = item.get("tag_name")
        path = ".".join(_field(item.get(k)) for k in ("channel_name", "device_name", "tag_groups")
                        if item.get(k))
        paths[tag] = path
        if item.get("id") in successes:
            by_path.setdefault(path, []).append(_field(tag))
    for path, names in by_path.items():
        for start in range(0, len(names), 25):
            yield "kw_tags", f"{prefix} 成功 {path}　" + "、".join(names[start:start + 25])
    for group in result.get("_new_groups", ()):
        yield "kw_group", f"{prefix} 新增並確認群組 {_field(group)}"
    for item in result.get("details", ()):
        if item.get("kind") == "not_applied":
            yield "gateway_warning", f"{prefix} Tag={_field(item.get('tag_name'))} 有屬性未套用，請核對點位"
    for error in result.get("errors", ()):
        tag = error.get("name") or error.get("tag_name")
        path = paths.get(tag)
        where = f" 路徑={path}" if path else ""
        yield "gateway_error", f"{prefix}{where} Tag={_field(tag)} {_diagnosis(error, operation)}"
    remaining = result.get("cancelled_remaining", 0) + sum(
        error["remaining"] for error in result.get("errors", ()) if error.get("kind") == "tag_conflict")
    yield action, (f"{prefix} 共 {result['total']} 筆，成功 {result['success']}，失敗 {result['fail']}，"
                   f"略過 {result['skip']}，未執行 {remaining}，耗時={elapsed_ms}ms")


def record_blocked(db, task, blocked):
    """已受理的混合批次中，沒有分配到任一台 Gateway 的列也要能查到。"""
    try:
        rows = [("gateway_error", f"task={task.id} 路由失敗 Tag={_field(row['name'])} "
                 f"未送出，{_field(row['reason'])}") for row in blocked]
        db.add_activity_logs(task.params["username"], rows, task.params["ip"])
    except Exception as exc:
        log.warning("路由日誌寫入失敗 task=%s (%s)", task.id, type(exc).__name__)


def run_logged(db, task_type, worker, view, part):
    """每台 Gateway 單獨計時，日誌問題不改動執行結果或觸發重送。"""
    started = time.monotonic()
    result = None
    try:
        result = worker(view, part)
        return result
    finally:
        try:
            elapsed = round((time.monotonic() - started) * 1000)
            rows = list(_entries(task_type, view, part, result, elapsed))
            db.add_activity_logs(view.params["username"], rows, view.params["ip"])
        except Exception as exc:
            log.warning("作業日誌寫入失敗 task=%s (%s)", view.id, type(exc).__name__)
