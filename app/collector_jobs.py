"""Collector 依目標表找 Job。與 Kepware 建點路由、Gateway 憑證分開。"""
import logging
import os
import time
from collections import defaultdict
from typing import Literal, Optional
from urllib.parse import urlsplit

import psycopg2
import requests
from pydantic import BaseModel, Field, SecretStr, field_validator

log = logging.getLogger(__name__)


class JobSettings(BaseModel):
    job_name: str = Field(min_length=1, max_length=120)
    endpoint_id: str = Field(min_length=1, max_length=120)
    db_type: Literal["auto", "postgresql", "oracle"] = "auto"
    reload_url: str = Field(max_length=2048)
    token: Optional[SecretStr] = None
    role: Literal["primary", "standby"] = "primary"
    enabled: bool = True
    description: str = Field(default="", max_length=1000)

    @field_validator("job_name", "endpoint_id", "reload_url")
    @classmethod
    def check_text(cls, value, info):
        value = value.strip()
        if not value or not value.isprintable():
            raise ValueError("請填寫有效的 Job 名稱、Endpoint 和網址")
        if info.field_name == "reload_url":
            url = urlsplit(value)
            if (url.scheme not in ("http", "https") or not url.hostname or url.port == 0
                    or url.username is not None or url.query or url.fragment
                    or "\\" in value or any(c.isspace() for c in value)):
                raise ValueError("請填寫完整的 HTTP(S) Reload 網址，不含帳密、參數或片段")
        return value


class RouteRequest(BaseModel):
    targets: list[str]


class ReloadRequest(BaseModel, extra="forbid"):
    job_id: int = Field(gt=0)
    revision: Optional[int] = None
    source: Literal["manual", "test"] = "manual"
    pending_version: Optional[str] = None


def resolve_targets(pg, targets, jobs):
    """批次比對表名。即使大小寫吻合也不從多個不同的 endpoint 猜一台。"""
    keys = {name.strip().lower() for name in targets if name and name.strip()}
    if not keys:
        return {}
    primaries = {j["endpoint_id"]: j for j in jobs if j["enabled"] and j["role"] == "primary"}
    endpoints = defaultdict(set)
    error = ""
    if not os.getenv("COLLECTOR_DB_DATABASE", "").strip():
        error = "未設定 Collector DB"
    else:
        try:
            for table, endpoint in pg.read_collector_endpoints(keys):
                endpoints[table].add(endpoint or "")
        except psycopg2.Error as exc:
            log.warning("讀取 table_endpoint_map 失敗 (%s)", type(exc).__name__)
            error = "無法讀取 table_endpoint_map，請確認表名與讀取權限"
    routes = {}
    for key in keys:
        matches = endpoints[key]
        endpoint = next(iter(matches)) if len(matches) == 1 else ""
        job = primaries.get(endpoint)
        warning = error
        if len(matches) > 1:
            warning = "目標表對應多個 Endpoint"
        elif not warning and not endpoint:
            warning = "查無 Endpoint 對照"
        elif not warning and not job:
            warning = "查無啟用中的 Primary Job"
        routes[key] = dict(endpoint_id=endpoint, job_id=job["id"] if job else None,
                           job_name=job["job_name"] if job else "", warning=warning)
    return routes


def _interpret(response, connection):
    """只回傳已知欄位，避免代理錯誤頁、原始例外或權杖進入回應和日誌。"""
    status = response.status_code
    if not 200 <= status < 300:
        reason = {
            401: "驗證失敗，請核對 Token",
            403: ("拒絕存取，請核對 Proxy、NO_PROXY 與 Job 權限及 Token"
                  if connection == "PROXY" else "拒絕存取，請核對 Job 權限與 Token"),
            404: "找不到 Reload 路徑",
        }.get(status, "請確認 Job API 狀態")
        return False, f"上游 HTTP {status}，{reason}", None
    if status == 204 or (status == 200 and response.content.strip().lower() == b"ok"):
        return True, "Reload 成功", None
    if status != 200 or not response.content.strip():
        return False, "尚無法確認 Reload 結果，請查閱 Job 日誌", None
    try:
        data = response.json()
    except ValueError:
        data = None
    if isinstance(data, dict):
        count = data.get("total_tags")
        if type(count) is not int or count < 0:
            count = None
        if ("success" in data and data["success"] is not True) or data.get("error") or (
                str(data.get("status", "")).lower() in ("error", "failed", "failure")):
            return False, "Job 回報重載失敗，請查閱 Job 日誌", None
        if data.get("success") is True or count is not None or str(data.get("status", "")).lower() in ("ok", "success"):
            return True, "Reload 成功", count
    return False, "回應格式不符，請核對 Reload 網址與 Job 日誌", None


def send_reload(url, token):
    start = time.monotonic()
    status, count, media = None, None, ""
    success = False
    connection = "DIRECT"
    try:
        with requests.Session() as session:
            # 每次獨立選路，不改程序環境。避免 ALL_PROXY 或系統設定再次覆寫直連。
            session.trust_env = False
            session.verify = os.getenv("REQUESTS_CA_BUNDLE") or os.getenv("CURL_CA_BUNDLE") or True
            if os.getenv("COLLECTOR_USE_PROXY", "").strip().lower() in ("true", "1", "yes", "on"):
                session.proxies = requests.utils.get_environ_proxies(url)
                if requests.utils.select_proxy(url, session.proxies):
                    connection = "PROXY"
            response = session.post(url, headers={"X-Reload-Token": token},
                                    timeout=30, allow_redirects=False)
        status = response.status_code
        kind = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
        media = kind if kind in ("text/plain", "application/json", "text/html") else "other"
        success, message, count = _interpret(response, connection)
    except requests.exceptions.ProxyError:
        message = "無法連線 Proxy，請核對代理設定及 NO_PROXY"
    except requests.exceptions.SSLError:
        message = "TLS 連線失敗，請核對 Job 憑證及信任鏈"
    except requests.Timeout:
        message = "等待 Job 逾時，請先核對是否已重載"
    except (requests.RequestException, OSError, ValueError):
        message = "無法連線 Job，請確認網址與網路設定"
    return dict(success=success, message=message, connection=connection, http_status=status, content_type=media,
                total_tags=count, elapsed_ms=round((time.monotonic() - start) * 1000))
