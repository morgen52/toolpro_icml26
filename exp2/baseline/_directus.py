"""从 exp2/init_directus_forms.py 加载 DirectusClient（exp2 非包，用文件路径加载）。"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
from types import ModuleType
from typing import Any, Optional

from .directus_tools import (
    DIRECTUS_ACCESS_TOKEN as _DEFAULT_TOKEN_LITERAL,
    DIRECTUS_ADMIN_EMAIL as _DEFAULT_EMAIL,
    DIRECTUS_ADMIN_PASSWORD as _DEFAULT_PASSWORD,
    DIRECTUS_BASE_URL as _DEFAULT_BASE_URL,
)

_EXP2_DIR = Path(__file__).resolve().parent.parent
_INIT_SCRIPT = _EXP2_DIR / "init_directus_forms.py"

_init_module: Optional[ModuleType] = None


def get_init_module() -> ModuleType:
    global _init_module
    if _init_module is None:
        spec = importlib.util.spec_from_file_location(
            "_exp2_init_directus_forms", _INIT_SCRIPT
        )
        if spec is None or spec.loader is None:
            raise RuntimeError(f"无法加载: {_INIT_SCRIPT}")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _init_module = mod
    return _init_module


def connect_directus_from_env() -> Any:
    """返回已 login 的 DirectusClient，调用方负责 close()。"""
    mod = get_init_module()
    DirectusClient = mod.DirectusClient
    default_token = getattr(mod, "DEFAULT_DIRECTUS_ACCESS_TOKEN", None)

    base_url = os.getenv("DIRECTUS_BASE_URL", _DEFAULT_BASE_URL)
    email = os.getenv("DIRECTUS_ADMIN_EMAIL", _DEFAULT_EMAIL)
    password = os.getenv("DIRECTUS_ADMIN_PASSWORD", _DEFAULT_PASSWORD)
    access_token = os.getenv("DIRECTUS_ACCESS_TOKEN")
    if access_token is None or str(access_token).strip() == "":
        access_token = default_token or _DEFAULT_TOKEN_LITERAL

    client = DirectusClient(
        base_url=base_url,
        email=email,
        password=password,
        access_token=access_token,
    )
    client.login()
    return client
