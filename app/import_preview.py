"""Step 3～5 的預覽核對。只保留本程序的簽章金鑰，不快取整批資料或帳密。"""
import hmac
import json
import secrets

from fastapi import HTTPException

_KEY = secrets.token_bytes(32)


def sign(user, step, *values):
    """簽署伺服器推導的結果。重啟後舊預覽失效，與記憶體內的任務佇列一致。"""
    payload = json.dumps([user["sub"], step, *values], ensure_ascii=False,
                         sort_keys=True, separators=(",", ":")).encode()
    return hmac.digest(_KEY, payload, "sha256").hex()


def require_current(valid):
    if not valid:
        raise HTTPException(409, "預覽已失效或資料、路由已變更，未送出任何資料。請重新推導並確認。")


def check(token, expected):
    require_current(token and token.isascii() and hmac.compare_digest(token, expected))


def select_rows(rows, ids):
    """推導時未指定 ID 才取全批，明確空清單絕不擴大為全批。"""
    if ids is None:
        return rows
    selected = set(ids)
    return [row for row in rows if row["id"] in selected]


def check_ids(ids, derived):
    require_current(ids and len(ids) == len(derived) and set(ids) == {r["id"] for r in derived})


def execution_rows(req, rows):
    """先排除預覽後新增的列，再檢查預覽列是否仍在作業區。"""
    require_current(req.preview_token and req.ids is not None)
    if not rows and not req.ids:
        return []  # 保留空作業區原有的「無待處理資料」提示。
    selected = select_rows(rows, req.ids)
    check_ids(req.ids, selected)
    return selected


def routes_token(user, routes, jobs):
    # 舊 /routes 查詢的相容欄位。Step 4 使用 pg_sync.preview 簽署的完整候選清單。
    versions = {job["id"]: job["revision"] for job in jobs}
    return sign(user, "collector", routes,
                {key: versions.get(route["job_id"]) for key, route in routes.items()})
