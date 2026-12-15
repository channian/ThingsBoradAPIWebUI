"""Kepware API Gateway Client

提供登入認證、Tag Group/Tag CRUD 與 Tag Scaling 設定操作。
透過 Kepware API Gateway（KepwareAPIWeb）REST 介面操作。
"""
import os
import logging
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

    def list_channels(self) -> list:
        """取得所有 Channel 清單"""
        resp = self._request("GET", "/api/config/channels")
        resp.raise_for_status()
        return resp.json()

    def list_devices(self, channel_name: str) -> list:
        """取得指定 Channel 下的 Device 清單"""
        resp = self._request("GET", f"/api/config/channels/{channel_name}/devices")
        resp.raise_for_status()
        return resp.json()

    def list_tag_groups(self, channel_name: str, device_name: str) -> list:
        """取得指定 Channel/Device 下的 Tag Group 清單（含巢狀）"""
        resp = self._request("GET",
                             f"/api/config/channels/{channel_name}/devices/{device_name}/tag_groups")
        resp.raise_for_status()
        return resp.json()

    def fetch_structure(self) -> dict:
        """拉取完整結構樹：{ channel: { device: [group_paths] } }"""
        structure = {}
        channels = self.list_channels()
        for ch in channels:
            ch_name = ch if isinstance(ch, str) else ch.get("name", "")
            if not ch_name:
                continue
            structure[ch_name] = {}
            try:
                devices = self.list_devices(ch_name)
            except Exception:
                continue
            for dev in devices:
                dev_name = dev if isinstance(dev, str) else dev.get("name", "")
                if not dev_name:
                    continue
                try:
                    groups = self.list_tag_groups(ch_name, dev_name)
                    group_paths = []
                    for g in groups:
                        path = g if isinstance(g, str) else g.get("path", g.get("name", ""))
                        if path:
                            group_paths.append(path)
                    structure[ch_name][dev_name] = group_paths
                except Exception:
                    structure[ch_name][dev_name] = []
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
            payload["parent_group"] = parent_group
        resp = requests.post(
            f"{self.base_url}/api/config/tag_groups",
            headers=self._headers, json=payload,
            timeout=15, verify=self.verify, proxies=self.proxies,
        )
        resp.raise_for_status()
        return resp.json()

    def ensure_tag_groups(self, channel_name: str, device_name: str,
                          group_path: str) -> None:
        """確保多層 tag group 路徑存在，不存在則逐層建立

        group_path 格式: "2F.CHS" → 先建 2F，再建 CHS (parent=2F)
        """
        if not group_path:
            return
        parts = group_path.split(".")
        for i, part in enumerate(parts):
            parent = ".".join(parts[:i]) if i > 0 else None
            try:
                self.create_tag_group(channel_name, device_name, part,
                                      parent_group=parent)
                log.info(f"[KepwareGW] 建立 tag group: {channel_name}/{device_name}/{'.'.join(parts[:i+1])}")
            except requests.HTTPError as e:
                if e.response is not None and e.response.status_code == 409:
                    pass  # 已存在，略過
                else:
                    raise

    # ── Tag CRUD ──

    def get_tag(self, channel_name: str, device_name: str,
                tag_name: str, tag_group: str = None) -> dict:
        """讀取單一 Tag 定義（唯讀）。

        GET /api/config/channels/{channel}/devices/{device}/tags/{tag}?tag_group=...
        tag_group 為點分隔的群組路徑（如 "2F.CHS"），沒有群組就不帶。
        回應內容格式（欄位名稱）以 Gateway 實際回傳為準，這裡原樣回傳 JSON。
        路徑各段先做 URL 編碼，避免名稱含空白或特殊字元。"""
        from urllib.parse import quote
        path = (f"/api/config/channels/{quote(channel_name, safe='')}"
                f"/devices/{quote(device_name, safe='')}"
                f"/tags/{quote(tag_name, safe='')}")
        resp = self._request("GET", path, params={"tag_group": tag_group} if tag_group else None)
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
            payload["tag_group"] = tag_group
        resp = requests.post(
            f"{self.base_url}/api/config/tags",
            headers=self._headers, json=payload,
            timeout=15, verify=self.verify, proxies=self.proxies,
        )
        resp.raise_for_status()
        return resp.json()

    def delete_tag(self, channel_name: str, device_name: str,
                   tag_name: str, tag_group: str = None) -> dict:
        """刪除 Tag"""
        payload = {
            "channel_name": channel_name,
            "device_name": device_name,
            "tag_name": tag_name,
        }
        if tag_group:
            payload["tag_group"] = tag_group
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
            payload["tag_group"] = tag_group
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
        resp = requests.put(
            f"{self.base_url}/api/config/tags",
            headers=self._headers,
            json=config,
            timeout=15,
            verify=self.verify,
            proxies=self.proxies,
        )
        resp.raise_for_status()
        return resp.json()
