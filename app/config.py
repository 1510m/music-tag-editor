"""应用配置"""

from __future__ import annotations

import json
import os
from pathlib import Path

# 应用版本号：仅在发布（推送镜像）前递增；本地测试阶段的改动不升版本
# 此处为唯一来源，其它模块与部署文件（Dockerfile label）需同步
VERSION = "1.2.6"

# 容器内默认挂载点；本地开发时若不存在则回退到项目下的 music 目录
_default_root = Path(os.getenv("MUSIC_ROOT", "/music"))
if not _default_root.exists():
    _fallback = Path(__file__).resolve().parent.parent / "music"
    _fallback.mkdir(parents=True, exist_ok=True)
    MUSIC_ROOT = _fallback
else:
    MUSIC_ROOT = _default_root

CONFIG_DIR = Path(os.getenv("CONFIG_DIR", "/config"))
if not CONFIG_DIR.exists() and str(CONFIG_DIR) == "/config":
    CONFIG_DIR = Path(__file__).resolve().parent.parent / "config"
CONFIG_DIR.mkdir(parents=True, exist_ok=True)

_sources = os.getenv("SCRAPER_SOURCES", "netease,qq,kugou,kuwo")
SCRAPER_SOURCES = [s.strip() for s in _sources.split(",") if s.strip()]

# ---------- 用户设置持久化（存到 CONFIG_DIR/settings.json） ----------
SETTINGS_FILE = CONFIG_DIR / "settings.json"


def load_settings() -> dict:
    """读取持久化设置，文件不存在或损坏时返回空字典"""
    try:
        if SETTINGS_FILE.is_file():
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def save_settings(data: dict) -> dict:
    """合并并持久化设置，返回最终设置字典"""
    current = load_settings()
    current.update(data)
    SETTINGS_FILE.write_text(
        json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return current


def active_sources() -> list[str]:
    """当前启用的刮削源（用户设置优先，且用环境变量白名单过滤）"""
    saved = load_settings().get("sources")
    if isinstance(saved, list) and saved:
        valid = [s for s in saved if s in SCRAPER_SOURCES]
        if valid:
            return valid
    return list(SCRAPER_SOURCES)


from .metadata import SUPPORTED_EXTENSIONS  # noqa: E402

SUPPORTED_FORMATS = sorted(SUPPORTED_EXTENSIONS)
