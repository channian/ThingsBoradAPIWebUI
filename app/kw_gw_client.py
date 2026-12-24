"""Kepware API Gateway Client

提供登入認證、Tag Group/Tag CRUD 與 Tag Scaling 設定操作。
透過 Kepware API Gateway（KepwareAPIWeb）REST 介面操作。
"""
import os
import logging
import time
from urllib.parse import quote

import requests

from app.tag_datatype import is_writable_data_type

log = logging.getLogger("kw_gw_client")


def _resolve_verify():
    """從環境變數決定 SSL 驗證方式

    優先順序:
      1. KW_GW_CA_BUNDLE=/path/to/ca.pem  → 使用自訂 CA 憑證
      2. KW_GW_VERIFY_SSL=false/0/no       → 停用驗證（自簽憑證用）
      3. 預設                               → 驗證（True）
    """
    ca_bundle = os.getenv("KW_GW_CA_BUNDLE", "").strip()
    if ca_bundle:
        return ca_bundle
    verify_env = os.getenv("KW_GW_VERIFY_SSL", "true").strip().lower()
    if verify_env in ("false", "0", "no", "off"):
        try:
            import urllib3
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        except Exception:
            pass
        return False
    return True


def _resolve_proxies():
    """從環境變數決定是否透過 HTTP Proxy 呼叫 Kepware GW

    KW_GW_USE_PROXY=true/1/yes  → 回傳 None（讀取環境變數 HTTP_PROXY 等）
    其他（含預設）              → 回傳 {"http": None, "https": None}（繞過 proxy）
    """
    use_proxy = os.getenv("KW_GW_USE_PROXY", "false").strip().lower()
    if use_proxy in ("true", "1", "yes", "on"):
        return None
    return {"http": None, "https": None}


class StructureError(RuntimeError):
    """清單不完整，不能取代現有結構快取。"""


def _structure_name(entry, label, group=False):
    value = entry
    if isinstance(entry, dict):
        value = entry.get("common.ALLTYPES_NAME", entry.get("name"))
        if group and "path" in entry:
            value = entry["path"]
    if not isinstance(value, str) or not value.strip():
        raise StructureError(f"{label} 缺少有效名稱（common.ALLTYPES_NAME）")
    return value.strip()


def _gateway_group(group):
    """只有 Gateway 的獨立群組欄位用斜線。CSV、快取及 Collector 保留句點。"""
    return group.replace(".", "/")


def _error_detail(exc):
    try:
        body = exc.response.json()
    except (AttributeError, ValueError):
        return None
    return body.get("detail") if isinstance(body, dict) else None


def is_missing_tag(exc, tag):
    # 一般 404 也可能是代理或路由錯誤，需精確比對 Gateway 指明的物件。
    return (exc.response is not None and exc.response.status_code in (404, 500)
            and _error_detail(exc) == f"Tag 不存在: {tag}")


def _wrapped_conflict(exc, action):
    detail = _error_detail(exc)
    return (exc.response is not None and exc.response.status_code == 500
            and isinstance(detail, str) and detail.startswith(f"{action}: HTTP 409 - "))


def tag_matches(payload, tag):
    if not isinstance(payload, dict):
        return False
    if "success" in payload:
        if payload["success"] is not True:
            return False
        payload = payload.get("data")
    return isinstance(payload, dict) and payload.get("common.ALLTYPES_NAME", payload.get("name")) == tag


def _write_result(resp):
    resp.raise_for_status()
    data = resp.json()
    if isinstance(data, dict) and data.get("success") is False:
        raise RuntimeError(f"Gateway 回報寫入失敗：{str(data.get('message') or '未提供原因')[:200]}")
    if not isinstance(data, dict) or data.get("success", True) is not True:
        raise RuntimeError("Gateway 未確認寫入成功")
    return data


class TagNotAppliedError(RuntimeError):
    """Gateway 回 HTTP 200 / success=true，但回應的 data.not_applied 列出「沒有被套用」的屬性。

    真實回應範例（Kepware 不是整筆失敗，而是逐屬性套用，套不上的列在 not_applied）::

        {"success": true, "message": "Tag 更新成功",
         "data": {"not_applied": {"servermain.TAG_SCALING_RAW_HIGH": 1000, ...}, "code": 200,
                  "message": "Not all properties were applied. This could be due to active client
                              reference or property is disallowed/disabled/read-only."}}

    所以「success=true」不代表「我要改的屬性真的改到了」。呼叫端要把它當成寫入失敗。
    屬性：keys＝沒被套用的屬性名稱（已排序）。"""

    def __init__(self, message: str, keys: list) -> None:
        super().__init__(message)
        self.keys = keys


def not_applied_keys(result) -> list:
    """從 PUT／POST 回應取出 data.not_applied 的屬性名稱（已排序）；沒有或格式不符回 []。

    只認「非空 dict」：空 dict、None、list、data 不是 dict、回應本身不是 dict 一律視為沒有
    （不誤殺）。公開輔助函式：set_tag_data_type 用它把未套用當失敗，Step 3 / Step 5 的 worker
    只用它「記錄警告」（不改變成功／失敗判定）。"""
    data = result.get("data") if isinstance(result, dict) else None
    not_applied = data.get("not_applied") if isinstance(data, dict) else None
    if isinstance(not_applied, dict) and not_applied:
        return sorted(str(k) for k in not_applied)
    return []


# 舊名（既有程式與測試仍在用），行為完全相同
_not_applied_keys = not_applied_keys


def not_applied_message(result) -> str:
    """取回應的 data.message（Kepware 對「為什麼有屬性沒套用」的說明）；沒有回 ""，最多 200 字。

    與 not_applied_keys 各自獨立：只負責取說明文字，不判斷 not_applied 是否非空。"""
    data = result.get("data") if isinstance(result, dict) else None
    message = data.get("message") if isinstance(data, dict) else None
    if not message:
        return ""
    return str(message)[:200]


class KepwareGatewayClient:
    """Kepware API Gateway 連線封裝"""

    def __init__(self, base_url: str, verify=None, proxies=None):
        self.base_url = base_url.rstrip("/")
        self.token = None
        self.created_groups = []  # 每台任務獨立，用於追蹤已回查成功的各層，即使後續子層失敗
        self.verify = _resolve_verify() if verify is None else verify
        self.proxies = _resolve_proxies() if proxies is None else proxies

    def login(self, username: str, password: str) -> str:
        """登入取得 Bearer Token"""
        resp = requests.post(
            f"{self.base_url}/api/auth/login",
            json={"username": username, "password": password},
            timeout=15,
            verify=self.verify,
            proxies=self.proxies,
        )
        resp.raise_for_status()
        data = resp.json()
        self.token = data.get("access_token") or data.get("token")
        if not self.token:
            raise ValueError("登入回應中無 access_token")
        log.info(f"[KepwareGW] 登入成功: {self.base_url}")
        return self.token

    @property
    def _headers(self):
        if not self.token:
            raise RuntimeError("尚未登入，請先呼叫 login()")
        return {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
        }

    def _request(self, method: str, path: str, **kwargs) -> requests.Response:
        """共用 HTTP 請求，自動帶 headers / verify / proxies"""
        resp = requests.request(
            method, f"{self.base_url}{path}",
            headers=self._headers, timeout=15,
            verify=self.verify, proxies=self.proxies,
            **kwargs,
        )
        return resp

    # ── Structure Listing ──

    def _listing(self, path, label, params=None):
        """清單失敗時中止整次同步，絕不把回應外層或錯誤頁當成結構。"""
        try:
            for attempt in range(4):
                resp = self._request("GET", path, params=params)
                if resp.status_code != 429 or attempt == 3:
                    break
                wait = float(resp.headers.get("Retry-After", "5"))
                time.sleep(min(120, max(1, wait)))
            resp.raise_for_status()
            payload = resp.json()
        except requests.HTTPError as exc:
            raise StructureError(f"{label} 查詢失敗（HTTP {exc.response.status_code}）") from exc
        except (requests.RequestException, ValueError) as exc:
            raise StructureError(f"{label} 連線或回應格式異常") from exc
        if isinstance(payload, dict):
            if payload.get("success") is not True:
                raise StructureError(f"{label} 未回報成功")
            payload = payload.get("data")
        if not isinstance(payload, list):
            raise StructureError(f"{label} 缺少 data 清單")
        return payload

    def list_channels(self) -> list:
        return self._listing("/api/config/channels", "Channel")

    def list_devices(self, channel_name: str) -> list:
        return self._listing(f"/api/config/channels/{quote(channel_name, safe='')}/devices",
                             f"Device（{channel_name}）")

    def list_tag_groups(self, channel_name: str, device_name: str, parent_group=None) -> list:
        path = (f"/api/config/channels/{quote(channel_name, safe='')}"
                f"/devices/{quote(device_name, safe='')}/tag_groups")
        return self._listing(path, f"群組（{channel_name}/{device_name}/{parent_group or ''}）",
                             {"parent_group": parent_group} if parent_group else None)

    def _group_entries(self, channel, device, parent):
        # Configuration API 每次只列直屬子群組。舊版字串、name 或 path 可能已是完整路徑。
        groups = self.list_tag_groups(channel, device, "/".join(parent))
        for group in groups:
            name = _structure_name(group, f"群組（{channel}/{device}）", group=True)
            if isinstance(group, str) or "path" in group or "common.ALLTYPES_NAME" not in group:
                # 舊版清單不需要逐一查子層，避免伺服器忽略 parent_group 而無限遞迴。
                group_path = name.replace("/", ".")
                if any(not part.strip() for part in group_path.split(".")):
                    raise StructureError(f"{channel}/{device} 群組路徑不完整")
                yield (*parent, *group_path.split(".")), False
                continue
            if len(parent) >= 16 or "." in name or "/" in name:
                raise StructureError(f"{channel}/{device} 群組過深或名稱含路徑分隔符號，請核對 {name}")
            yield (*parent, name), True

    def _group_paths(self, channel, device, parent=()):
        for path, recursive in self._group_entries(channel, device, parent):
            yield ".".join(path)
            if recursive:
                yield from self._group_paths(channel, device, path)

    def fetch_structure(self) -> dict:
        """完整讀取全部層級後才交給呼叫端替換快取。"""
        structure = {}
        for entry in self.list_channels():
            ch = _structure_name(entry, "Channel")
            if ch in structure:
                raise StructureError(f"Channel 名稱重複（{ch}）")
            devices = structure[ch] = {}
            for device in self.list_devices(ch):
                dev = _structure_name(device, f"Device（{ch}）")
                if dev in devices:
                    raise StructureError(f"Device 名稱重複（{ch}/{dev}）")
                devices[dev] = list(self._group_paths(ch, dev))
        if not structure:
            raise StructureError("Gateway 回傳 0 個 Channel，請確認連線目標與權限")
        return structure

    # ── Tag Group CRUD ──

    def create_tag_group(self, channel_name: str, device_name: str,
                         name: str, description: str = None,
                         parent_group: str = None) -> dict:
        """建立 Tag 群組（支援巢狀：指定 parent_group）"""
        payload = {
            "channel_name": channel_name,
            "device_name": device_name,
            "name": name,
        }
        if description:
            payload["description"] = description
        if parent_group:
            payload["parent_group"] = _gateway_group(parent_group)
        resp = requests.post(
            f"{self.base_url}/api/config/tag_groups",
            headers=self._headers, json=payload,
            timeout=15, verify=self.verify, proxies=self.proxies,
        )
        return _write_result(resp)

    def ensure_tag_groups(self, channel_name: str, device_name: str,
                          group_path: str) -> None:
        """逐層檢查，只新增並記錄回查確認的群組。"""
        if not group_path:
            return
        parts = tuple(group_path.split("."))
        if (len(parts) > 16 or "/" in group_path
                or any(not name or name.strip() != name for name in parts)):
            raise StructureError("群組路徑無效，請以句點分隔各層名稱")

        # 同次檢查沿用舊版扁平清單已明示的路徑，不能把其他父層的同名群組當成目標。
        known = set()

        def read_children(parent):
            for path, _ in self._group_entries(channel_name, device_name, parent):
                for depth in range(len(parent) + 1, len(path) + 1):
                    known.add(path[:depth])

        for i, name in enumerate(parts):
            parent, path = parts[:i], parts[:i+1]
            label = f"第 {i+3} 層群組 {'/'.join(path)}"
            try:
                if path not in known:
                    read_children(parent)
                if path in known:
                    continue
                try:
                    self.create_tag_group(channel_name, device_name, name,
                                          parent_group=".".join(parent) or None)
                except requests.HTTPError as exc:
                    # 查詢後可能有其他人同時建立，只有回查存在才可繼續。
                    if not ((exc.response is not None and exc.response.status_code == 409)
                            or _wrapped_conflict(exc, "新增 Tag 群組失敗")):
                        raise
                    read_children(parent)
                    if path not in known:
                        raise
                else:
                    read_children(parent)
                    if path not in known:
                        raise StructureError("建立後回查未找到指定群組")
                    self.created_groups.append(".".join((channel_name, device_name, *path)))
            except StructureError as exc:
                raise StructureError(f"{label}：{exc}") from exc
            except requests.HTTPError as exc:
                # 保留 HTTP 回應供既有的 429 重試判斷，任務紀錄不帶出回應內容。
                status = exc.response.status_code if exc.response is not None else "?"
                raise requests.HTTPError(f"{label} 建立失敗（HTTP {status}）",
                                         response=exc.response) from exc
            except (requests.RequestException, ValueError, RuntimeError) as exc:
                raise StructureError(f"{label} 建立失敗，請檢查連線及 Gateway 稽核紀錄") from exc

    # ── Tag CRUD ──

    def get_tag(self, channel_name: str, device_name: str,
                tag_name: str, tag_group: str = None) -> dict:
        """讀取單一 Tag 定義（唯讀）。

        GET /api/config/channels/{channel}/devices/{device}/tags/{tag}?tag_group=...
        呼叫端傳 "2F.CHS"，送往 Gateway 時轉為 "2F/CHS"，沒有群組就不帶。
        回應內容格式（欄位名稱）以 Gateway 實際回傳為準，這裡原樣回傳 JSON。
        路徑各段先做 URL 編碼，避免名稱含空白或特殊字元。"""
        path = (f"/api/config/channels/{quote(channel_name, safe='')}"
                f"/devices/{quote(device_name, safe='')}"
                f"/tags/{quote(tag_name, safe='')}")
        resp = self._request("GET", path, params={"tag_group": _gateway_group(tag_group)} if tag_group else None)
        resp.raise_for_status()
        return resp.json()

    def create_tag(self, channel_name: str, device_name: str,
                   tag_name: str, address: str = None,
                   data_type: int = 0, description: str = None,
                   tag_group: str = None) -> dict:
        """建立 Tag"""
        tag_obj = {"name": tag_name, "data_type": data_type}
        if address is not None:
            tag_obj["address"] = address
        if description is not None:
            tag_obj["description"] = description
        payload = {
            "channel_name": channel_name,
            "device_name": device_name,
            "tag": tag_obj,
        }
        if tag_group:
            payload["tag_group"] = _gateway_group(tag_group)
        resp = requests.post(
            f"{self.base_url}/api/config/tags",
            headers=self._headers, json=payload,
            timeout=15, verify=self.verify, proxies=self.proxies,
        )
        try:
            return _write_result(resp)
        except requests.HTTPError as exc:
            if not _wrapped_conflict(exc, "新增 Tag 失敗"):
                raise
            # 此版 Gateway 將上游 409 包成 500，先讀回同路徑確認，不能吞掉其他 500。
            if not tag_matches(self.get_tag(channel_name, device_name, tag_name, tag_group), tag_name):
                raise
            return {"success": True, "already_exists": True}

    def delete_tag(self, channel_name: str, device_name: str,
                   tag_name: str, tag_group: str = None) -> dict:
        """刪除 Tag"""
        payload = {
            "channel_name": channel_name,
            "device_name": device_name,
            "tag_name": tag_name,
        }
        if tag_group:
            payload["tag_group"] = _gateway_group(tag_group)
        resp = requests.delete(
            f"{self.base_url}/api/config/tags",
            headers=self._headers, json=payload,
            timeout=15, verify=self.verify, proxies=self.proxies,
        )
        resp.raise_for_status()
        if resp.status_code == 204:
            return {"success": True}
        return resp.json()

    def set_tag_data_type(self, channel_name: str, device_name: str,
                          tag_name: str, data_type: int, tag_group: str = None) -> dict:
        """只修改既有 Tag 的資料型態（data_type 校正用）。

        PUT /api/config/tags，body **只含** channel_name / device_name / tag_name / data_type，
        有 tag_group 才帶 tag_group；不會夾帶任何 scaling 或其他欄位。
        data_type 必須是 1–15 的整數（0＝未指定是要被校正掉的狀態，不是校正目標；其餘值一律拒絕，
        在送出前就丟 ValueError，不呼叫 Gateway）。

        ★ 「只傳 data_type 是部分更新」已用真實 Gateway 確認（2026-11-22：描述、掃描週期、位址、讀寫權限、
        Scale 都不受影響；PROJECT_ID 是專案層欄位，每次修改都會換，不算被動到）。呼叫端（_datatype_worker）
        仍對最初幾筆寫入讀回驗證作為保險，發現其他欄位被動到就中止。"""
        if not is_writable_data_type(data_type):
            raise ValueError(f"data_type 必須是 1–15 的整數，收到 {data_type!r}")
        payload = {
            "channel_name": channel_name,
            "device_name": device_name,
            "tag_name": tag_name,
            "data_type": data_type,
        }
        if tag_group:
            payload["tag_group"] = _gateway_group(tag_group)
        resp = requests.put(
            f"{self.base_url}/api/config/tags",
            headers=self._headers,
            json=payload,
            timeout=15,
            verify=self.verify,
            proxies=self.proxies,
        )
        resp.raise_for_status()
        result = resp.json()
        # Gateway 的回應有 {"success": bool, "message": ...} 外殼（真實回應已確認）。
        # HTTP 200 但 success=false 代表沒有寫成功，不能當成功：呼叫端只對最初幾筆寫入做讀回驗證，
        # 之後的寫入就靠這裡把關，否則會靜默漏掉失敗。
        if isinstance(result, dict) and result.get("success") is False:
            raise RuntimeError(f"Gateway 回報寫入失敗：{result.get('message') or result}")
        # 逐屬性套用：success=true 也可能有屬性沒被套用（常見原因：有用戶端正在使用此點位、屬性唯讀）。
        # 本函式只送 data_type，所以 not_applied 非空就代表資料型態沒改成，必須當成失敗。
        keys = _not_applied_keys(result)
        if keys:
            detail = ""
            data = result.get("data")
            if isinstance(data, dict) and data.get("message"):
                detail = f"；Kepware 說明：{str(data['message'])[:200]}"
            raise TagNotAppliedError(
                f"Kepware 未套用資料型態修改（未套用的屬性：{', '.join(keys)}）。"
                f"可能有用戶端（例如 Collector）正在使用此點位，或屬性為唯讀{detail}", keys)
        return result

    # ── Tag Scaling ──

    def set_tag_scaling(self, config: dict) -> dict:
        """設定 Kepware Tag 的內建 Scaling

        config 範例:
        {
            "channel_name": "Channel1",
            "device_name": "Device1",
            "tag_name": "Temperature",
            "scaling_type": 1,              # 0=None, 1=Linear, 2=Square Root
            "scaling_raw_low": 0,
            "scaling_raw_high": 65535,
            "scaling_scaled_low": 0.0,
            "scaling_scaled_high": 100.0,
            "scaling_clamp_low": True,
            "scaling_clamp_high": True,
            "scaling_units": "℃",
        }
        """
        if config.get("tag_group"):
            config = dict(config, tag_group=_gateway_group(config["tag_group"]))
        resp = requests.put(
            f"{self.base_url}/api/config/tags",
            headers=self._headers,
            json=config,
            timeout=15,
            verify=self.verify,
            proxies=self.proxies,
        )
        return _write_result(resp)
