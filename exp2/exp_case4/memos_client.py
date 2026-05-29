"""Memos HTTP client with fallback create logic."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import httpx

from .config import MemosConfig
from .storage_client import TrafficCounter


@dataclass
class MemosClient:
    config: MemosConfig
    traffic: TrafficCounter = field(default_factory=TrafficCounter)
    fallback_count: int = 0
    create_ops: int = 0

    def __post_init__(self) -> None:
        headers = {"Content-Type": "application/json"}
        if self.config.access_token:
            headers["Authorization"] = f"Bearer {self.config.access_token}"
        self.http = httpx.Client(
            timeout=httpx.Timeout(20.0, connect=5.0),
            headers=headers,
            trust_env=False,
        )
        self._base_api: Optional[str] = None
        self._base_candidates = self._build_base_candidates()

    def _build_base_candidates(self) -> List[str]:
        ver = self.config.api_version.strip() or "v1"
        candidates: List[str] = []

        def add(base_url: str) -> None:
            base_url = (base_url or "").strip().rstrip("/")
            if not base_url:
                return
            api = f"{base_url}/api/{ver}"
            if api not in candidates:
                candidates.append(api)

        # 固定本地 memos 地址（localhost / 127.0.0.1）。
        add("http://localhost:5230")
        add("http://127.0.0.1:5230")
        return candidates

    def _resolve_base_api(self) -> str:
        if self._base_api:
            return self._base_api
        probe_errors: List[str] = []
        for api in self._base_candidates:
            url = f"{api}/memos"
            try:
                resp = self.http.get(url, params={"pageSize": 1})
                # list 接口允许 200；鉴权失败(401/403)也说明端口与服务可达
                if resp.status_code in (200, 401, 403):
                    self._base_api = api
                    return api
                probe_errors.append(f"{url} -> HTTP {resp.status_code}")
            except Exception as e:
                probe_errors.append(f"{url} -> {e}")
        raise RuntimeError("Memos endpoint 不可达: " + " | ".join(probe_errors))

    @property
    def base_api(self) -> str:
        return self._resolve_base_api()

    def close(self) -> None:
        self.http.close()

    def _record(self, req_bytes: int, resp_bytes: int) -> None:
        self.traffic.requests += 1
        self.traffic.bytes_sent += req_bytes
        self.traffic.bytes_received += resp_bytes

    def list_memos(self, page_size: int = 200) -> List[Dict]:
        url = f"{self.base_api}/memos"
        resp = self.http.get(url, params={"pageSize": page_size})
        self._record(len(url.encode("utf-8")) + 24, len(resp.text.encode("utf-8")))
        resp.raise_for_status()
        data = resp.json()
        raw = list(data.get("memos") or data.get("data") or [])
        out: List[Dict] = []
        for x in raw:
            if isinstance(x, dict) and isinstance(x.get("memo"), dict):
                out.append(x["memo"])
            else:
                out.append(x)
        return out

    def get_memo_detail(self, memo_name_or_id: str) -> Dict[str, Any]:
        """GET 单条 memo；本地 Memos 路径为 /memos/{id}，id 为 name 去掉 memos/ 前缀。"""
        raw = (memo_name_or_id or "").strip()
        if not raw:
            return {}
        if raw.startswith("memos/"):
            raw = raw.split("/", 1)[1]
        url = f"{self.base_api}/memos/{raw}"
        resp = self.http.get(url)
        self._record(len(url.encode("utf-8")), len(resp.text.encode("utf-8")))
        resp.raise_for_status()
        data = resp.json()
        row = data.get("memo") if isinstance(data.get("memo"), dict) else data
        return row if isinstance(row, dict) else {}

    @staticmethod
    def _visible_title_from_row(row: Dict[str, Any]) -> str:
        t = str(row.get("title") or row.get("displayTitle") or "").strip()
        if t:
            return t
        prop = row.get("property")
        if isinstance(prop, dict):
            pt = str(prop.get("title") or "").strip()
            if pt:
                return pt
        content = str(row.get("content") or "")
        for line in content.splitlines()[:8]:
            s = line.strip()
            if s.startswith("["):
                return s
        sn = str(row.get("snippet") or "").strip()
        for line in sn.splitlines()[:5]:
            s = line.strip()
            if s.startswith("["):
                return s
        return ""

    def create_followup_memo(self, filename: str, content: str) -> Tuple[str, str]:
        """
        Returns (memo_name_or_id, final_title).
        """
        self.create_ops += 1
        title = f"[FOLLOWUP] {filename}"
        # 部分 Memos 版本列表/详情不返回 property.title；首行写入标题供校验与 list 过滤。
        body_content = (content or "").strip()
        if not body_content.startswith(title):
            body_content = f"{title}\n\n{body_content}".strip()
        url = f"{self.base_api}/memos"
        payload = {
            "title": title,
            "content": body_content,
            "visibility": "PRIVATE",
        }
        resp = self.http.post(url, json=payload)
        self._record(
            len(url.encode("utf-8")) + len(str(payload).encode("utf-8")),
            len(resp.text.encode("utf-8")),
        )

        if resp.status_code >= 400:
            # Fallback for memo backends that only accept `content`.
            self.fallback_count += 1
            payload2 = {
                "content": f"{title}\n\n{content}",
                "visibility": "PRIVATE",
            }
            resp = self.http.post(url, json=payload2)
            self._record(
                len(url.encode("utf-8")) + len(str(payload2).encode("utf-8")),
                len(resp.text.encode("utf-8")),
            )
            resp.raise_for_status()
        else:
            resp.raise_for_status()

        body = resp.json()
        memo = body.get("memo") or body.get("data") or body
        memo_name = str(
            memo.get("name")
            or memo.get("id")
            or memo.get("uid")
            or memo.get("memo", "")
        )
        if not memo_name:
            memo_name = title
        return memo_name, title

    def delete_memo(self, memo_name_or_id: str) -> None:
        raw = (memo_name_or_id or "").strip()
        if not raw:
            return
        if raw.startswith("memos/"):
            raw = raw.split("/", 1)[1]
        url = f"{self.base_api}/memos/{raw}"
        resp = self.http.delete(url)
        self._record(len(url.encode("utf-8")), len(resp.text.encode("utf-8")))
        if resp.status_code in (200, 204, 404):
            return
        resp.raise_for_status()

    def find_titles(self, prefix: str) -> List[str]:
        """
        收集标题以 prefix 开头的 memo 标题（用于 Case4 校验）。
        Memos 列表接口常不返回 title，仅含 name/content/snippet；必要时按 name GET 详情再读 title。
        """
        titles: List[str] = []
        seen: set[str] = set()
        for row in self.list_memos(page_size=500):
            if not isinstance(row, dict):
                continue
            display = self._visible_title_from_row(row)
            if display.startswith(prefix):
                if display not in seen:
                    seen.add(display)
                    titles.append(display)
                continue
            name = str(row.get("name") or "").strip()
            if not name:
                continue
            try:
                detail = self.get_memo_detail(name)
                display = self._visible_title_from_row(detail)
                if display.startswith(prefix) and display not in seen:
                    seen.add(display)
                    titles.append(display)
            except Exception:
                continue
        return titles

    def fallback_rate(self) -> Optional[float]:
        if self.create_ops <= 0:
            return None
        return self.fallback_count / self.create_ops

    @property
    def resolved_base_api(self) -> str:
        return self.base_api
