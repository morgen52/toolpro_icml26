#!/usr/bin/env python3
"""
在 Directus 中初始化 exp2 的数据（集合/字段需已存在）：
- customers
- exchange_logs
- orders

说明：
- 不会创建集合或字段，只会将集合数据重置为预期初始状态
- exchange_logs 会被清空，并保持空数组状态

使用方式：
python exp2/init_directus_forms.py

可选环境变量：
- DIRECTUS_BASE_URL (默认: http://localhost:8055)
- DIRECTUS_ADMIN_EMAIL (默认: admin@example.com)
- DIRECTUS_ADMIN_PASSWORD (默认: admin123)
"""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx


BASE_DIR = Path(__file__).resolve().parent
CUSTOMERS_CSV = BASE_DIR / "customers 20260327-84642.csv"
EXCHANGE_LOGS_CSV = BASE_DIR / "exchange_logs 20260327-84647.csv"
ORDERS_CSV = BASE_DIR / "orders 20260327-84652.csv"
DEFAULT_DIRECTUS_ACCESS_TOKEN = "qsCquMhF22d3MRS7BT_3N0RNER65QK1_"


def normalize_raw_value(raw: Optional[str]) -> Optional[str]:
    """清洗 CSV 原始文本值，去掉空白、包裹引号和占位符。"""
    if raw is None:
        return None
    value = raw.strip()
    if value == "" or value == "-":
        return None

    # 兼容 """Mei""" 这类值，循环去掉首尾引号
    while len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        value = value[1:-1].strip()

    return value


class DirectusClient:
    def __init__(self, base_url: str, email: str, password: str, access_token: Optional[str] = None):
        self.base_url = base_url.rstrip("/")
        self.email = email
        self.password = password
        self.token: Optional[str] = access_token
        self.client = httpx.Client(timeout=30.0, trust_env=False)

    def close(self) -> None:
        self.client.close()

    def _headers(self) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        url = f"{self.base_url}{path}"
        h = self._headers()
        extra = kwargs.pop("headers", None)
        if extra:
            h = {**h, **extra}
        response = self.client.request(method, url, headers=h, **kwargs)
        return response

    def login(self) -> None:
        if self.token:
            print(f"[OK] 使用 DIRECTUS_ACCESS_TOKEN 连接: {self.base_url}")
            return

        payload = {"email": self.email, "password": self.password}
        resp = self.request("POST", "/auth/login", json=payload)
        if resp.status_code != 200:
            raise RuntimeError(f"Directus 登录失败: {resp.status_code} {resp.text}")

        data = resp.json().get("data", {})
        token = data.get("access_token")
        if not token:
            raise RuntimeError("Directus 登录成功但未返回 access_token")
        self.token = token
        print(f"[OK] 登录 Directus 成功: {self.base_url}")

    def collection_exists(self, name: str) -> bool:
        resp = self.request("GET", f"/collections/{name}")
        if resp.status_code == 200:
            return True
        if resp.status_code == 404:
            return False
        if resp.status_code == 403:
            raise PermissionError("当前账号无 collections 访问权限")
        raise RuntimeError(f"检查集合失败 {name}: {resp.status_code} {resp.text}")

    def list_item_ids(self, collection: str) -> List[int]:
        resp = self.request(
            "GET", f"/items/{collection}", params={"fields": "id", "limit": -1}
        )
        if resp.status_code == 403:
            raise PermissionError(
                f"当前账号无 {collection} 集合的数据读取权限（403）。"
            )
        if resp.status_code != 200:
            raise RuntimeError(f"查询 {collection} 记录失败: {resp.status_code} {resp.text}")
        rows = resp.json().get("data", [])
        ids: List[int] = []
        for row in rows:
            row_id = row.get("id")
            if isinstance(row_id, int):
                ids.append(row_id)
        return ids

    def clear_items(self, collection: str) -> None:
        ids = self.list_item_ids(collection)
        if not ids:
            print(f"[SKIP] {collection} 无需清空（当前无数据）")
            return
        resp = self.request("DELETE", f"/items/{collection}", json={"keys": ids})
        if resp.status_code not in (200, 204):
            raise RuntimeError(f"清空 {collection} 失败: {resp.status_code} {resp.text}")
        print(f"[OK] 清空 {collection} 旧数据: {len(ids)} 条")

    def create_items(self, collection: str, items: List[Dict[str, Any]]) -> None:
        if not items:
            print(f"[SKIP] {collection} 无初始数据需要写入")
            return
        # Directus REST 写入 items 时，请求体应为对象/数组本体，不是 {"data": ...}
        # 使用数组可一次性批量写入多条记录。
        resp = self.request("POST", f"/items/{collection}", json=items)
        if resp.status_code == 404:
            raise RuntimeError(
                f"写入失败：集合 {collection} 不存在。"
                "当前账号又无 schema 权限自动建表，请使用管理员账号或先在 Directus 后台手动创建。"
            )
        if resp.status_code == 403:
            raise PermissionError(
                f"当前账号无 {collection} 集合的数据写入权限（403）。"
            )
        if resp.status_code not in (200, 201):
            raise RuntimeError(f"写入 {collection} 失败: {resp.status_code} {resp.text}")
        created = resp.json().get("data", [])
        created_count = len(created) if isinstance(created, list) else 1
        print(f"[OK] 写入 {collection} 数据: {len(items)} 条（接口返回: {created_count} 条）")

    def get_items(
        self,
        collection: str,
        fields: str = "*",
        *,
        bypass_cache: bool = False,
    ) -> List[Dict[str, Any]]:
        req_kw: Dict[str, Any] = {}
        if bypass_cache:
            req_kw["headers"] = {
                "Cache-Control": "no-cache",
                "Pragma": "no-cache",
            }
        resp = self.request(
            "GET",
            f"/items/{collection}",
            params={"fields": fields, "limit": -1, "sort": "id"},
            **req_kw,
        )
        if resp.status_code == 403:
            raise PermissionError(
                f"当前账号无 {collection} 集合的数据读取权限（403）。"
            )
        if resp.status_code != 200:
            raise RuntimeError(f"读取 {collection} 数据失败: {resp.status_code} {resp.text}")
        data = resp.json().get("data", [])
        return data if isinstance(data, list) else []


def parse_customers_csv(customers_csv: Path) -> List[Dict[str, Any]]:
    """解析 customers 数据 CSV（首行为真实字段名，后续为数据行）。"""
    rows: List[Dict[str, Any]] = []

    with customers_csv.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            item: Dict[str, Any] = {}
            item["id"] = int(normalize_raw_value(row.get("id")) or "0")
            item["first_name"] = normalize_raw_value(row.get("first_name"))
            item["last_name"] = normalize_raw_value(row.get("last_name"))
            item["zip_code"] = normalize_raw_value(row.get("zip_code"))
            item["primary_address"] = normalize_raw_value(row.get("primary_address"))
            item["preferred_payment_method"] = normalize_raw_value(
                row.get("preferred_payment_method")
            )
            rows.append(item)

    return rows


def parse_orders_csv(orders_csv: Path) -> List[Dict[str, Any]]:
    """解析 orders 数据 CSV（首行为真实字段名，后续为数据行）。"""
    rows: List[Dict[str, Any]] = []

    with orders_csv.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            item: Dict[str, Any] = {}
            item["id"] = int(normalize_raw_value(row.get("id")) or "0")
            item["order_number"] = normalize_raw_value(row.get("order_number"))
            item["customer_id"] = int(normalize_raw_value(row.get("customer_id")) or "0")
            item["status"] = normalize_raw_value(row.get("status"))
            item["shipping_address"] = normalize_raw_value(row.get("shipping_address"))
            item["items"] = json.loads(normalize_raw_value(row.get("items")) or "[]")
            item["total"] = float(normalize_raw_value(row.get("total")) or "0")
            rows.append(item)

    return rows


def run() -> None:
    base_url = os.getenv("DIRECTUS_BASE_URL", "http://localhost:8055")
    email = os.getenv("DIRECTUS_ADMIN_EMAIL", "admin@example.com")
    password = os.getenv("DIRECTUS_ADMIN_PASSWORD", "admin123")
    access_token = os.getenv("DIRECTUS_ACCESS_TOKEN", DEFAULT_DIRECTUS_ACCESS_TOKEN)

    if not EXCHANGE_LOGS_CSV.exists():
        raise RuntimeError(f"缺少 exchange_logs CSV 文件: {EXCHANGE_LOGS_CSV}")

    collections: Dict[str, List[Dict[str, Any]]] = {
        "customers": parse_customers_csv(CUSTOMERS_CSV),
        # exchange_logs 的字段已存在，此处只保持空集合状态
        "exchange_logs": [],
        "orders": parse_orders_csv(ORDERS_CSV),
    }

    directus = DirectusClient(
        base_url=base_url,
        email=email,
        password=password,
        access_token=access_token,
    )
    try:
        directus.login()

        for collection, items in collections.items():
            print(f"\n=== 初始化集合: {collection} ===")
            if not directus.collection_exists(collection):
                raise RuntimeError(
                    f"集合 {collection} 不存在。当前脚本不会创建集合，请先在 Directus 中创建后重试。"
                )

            # 为了可重复运行，先清空再写入初始数据
            try:
                directus.clear_items(collection)
                directus.create_items(collection, items)
            except PermissionError as e:
                raise RuntimeError(
                    f"{e}\n"
                    "请改用管理员账号/令牌运行脚本，或在 Directus 后台给当前角色授予该集合的读写权限。"
                ) from e

        # 初始化后执行 GET 验证，确保当前表单状态符合预期
        print("\n=== 初始化结果验证（GET /items）===")
        customers_rows = directus.get_items("customers")
        exchange_logs_rows = directus.get_items("exchange_logs")
        orders_rows = directus.get_items("orders")

        print(f"[CHECK] customers 当前记录数: {len(customers_rows)}")
        print(f"[CHECK] exchange_logs 当前记录数: {len(exchange_logs_rows)}")
        print(f"[CHECK] orders 当前记录数: {len(orders_rows)}")

        if len(customers_rows) != 1:
            raise RuntimeError(
                f"验证失败: customers 预期 1 条，实际 {len(customers_rows)} 条。"
            )
        if len(exchange_logs_rows) != 0:
            raise RuntimeError(
                f"验证失败: exchange_logs 预期 0 条（data: []），实际 {len(exchange_logs_rows)} 条。"
            )
        if len(orders_rows) != 3:
            raise RuntimeError(
                f"验证失败: orders 预期 3 条，实际 {len(orders_rows)} 条。"
            )

        # 基础字段抽样校验，防止出现“有记录但字段为空”的情况
        customer = customers_rows[0]
        if not customer.get("first_name") or not customer.get("last_name"):
            raise RuntimeError(
                "验证失败: customers 记录存在但关键字段为空（first_name/last_name）。"
            )
        for idx, order in enumerate(orders_rows, start=1):
            if not order.get("order_number"):
                raise RuntimeError(
                    f"验证失败: orders 第 {idx} 条记录缺少 order_number。"
                )

        print("[OK] 初始化后 GET 验证通过。")
        print("\n[DONE] 三个集合初始化完成（仅数据重置，不含建表/建字段）。")
    finally:
        directus.close()


if __name__ == "__main__":
    run()
