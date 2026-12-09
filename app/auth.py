"""本地用户认证与用户管理（PBKDF2 密码哈希 + 内存会话）。"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from .config import CONFIG_DIR

USERS_FILE = CONFIG_DIR / "users.json"
SESSION_COOKIE = "mte_session"
_PBKDF2_ITER = 200_000
_lock = threading.RLock()
_sessions: dict[str, str] = {}  # token -> username


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITER)
    return salt.hex(), digest.hex()


def _verify_password(password: str, salt_hex: str, hash_hex: str) -> bool:
    try:
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except (ValueError, TypeError):
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITER)
    return hmac.compare_digest(actual, expected)


def _load() -> dict[str, Any]:
    with _lock:
        if USERS_FILE.is_file():
            try:
                data = json.loads(USERS_FILE.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("users"), list):
                    return data
            except Exception:
                pass
        return {"users": []}


def _save(data: dict[str, Any]) -> None:
    with _lock:
        USERS_FILE.parent.mkdir(parents=True, exist_ok=True)
        USERS_FILE.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )


def init_users() -> None:
    """首次启动时创建管理员账号；已存在 users.json 时不覆盖用户修改。"""
    data = _load()
    if data["users"]:
        return
    username = (os.getenv("ADMIN_USER") or "admin").strip() or "admin"
    password = os.getenv("ADMIN_PASSWORD") or "change-me-123456"
    salt, digest = _hash_password(password)
    data["users"].append({
        "username": username,
        "salt": salt,
        "password_hash": digest,
        "role": "admin",
        "created_at": _now(),
    })
    _save(data)


def _find(username: str) -> Optional[dict[str, Any]]:
    return next((u for u in _load()["users"] if u.get("username") == username), None)


def sanitize(user: dict[str, Any]) -> dict[str, Any]:
    return {
        "username": user.get("username", ""),
        "role": user.get("role", "user"),
        "created_at": user.get("created_at", ""),
    }


def authenticate(username: str, password: str) -> Optional[dict[str, Any]]:
    user = _find(username)
    if not user:
        return None
    if not _verify_password(password, user.get("salt", ""), user.get("password_hash", "")):
        return None
    return sanitize(user)


def validate_username(username: str) -> str:
    username = (username or "").strip()
    if not (1 <= len(username) <= 32) or "/" in username or "\\" in username:
        raise ValueError("用户名需为 1-32 个字符，且不能包含斜杠")
    return username


def validate_password(password: str) -> str:
    if len(password or "") < 6:
        raise ValueError("密码至少需要 6 位")
    return password


def create_user(username: str, password: str, role: str = "user") -> dict[str, Any]:
    username = validate_username(username)
    password = validate_password(password)
    role = role if role in ("admin", "user") else "user"
    data = _load()
    if any(u.get("username") == username for u in data["users"]):
        raise ValueError("用户名已存在")
    salt, digest = _hash_password(password)
    user = {
        "username": username,
        "salt": salt,
        "password_hash": digest,
        "role": role,
        "created_at": _now(),
    }
    data["users"].append(user)
    _save(data)
    return sanitize(user)


def change_password(username: str, password: str) -> None:
    password = validate_password(password)
    data = _load()
    user = next((u for u in data["users"] if u.get("username") == username), None)
    if not user:
        raise ValueError("用户不存在")
    salt, digest = _hash_password(password)
    user["salt"] = salt
    user["password_hash"] = digest
    _save(data)


def delete_user(username: str) -> None:
    data = _load()
    if len(data["users"]) <= 1:
        raise ValueError("不能删除最后一个用户")
    user = next((u for u in data["users"] if u.get("username") == username), None)
    if not user:
        raise ValueError("用户不存在")
    if user.get("role") == "admin":
        admins = [u for u in data["users"] if u.get("role") == "admin"]
        if len(admins) <= 1:
            raise ValueError("不能删除最后一个管理员")
    data["users"] = [u for u in data["users"] if u.get("username") != username]
    _save(data)
    # 同时使该用户的会话失效
    with _lock:
        for token, name in list(_sessions.items()):
            if name == username:
                _sessions.pop(token, None)


def list_users() -> list[dict[str, Any]]:
    return [sanitize(u) for u in _load()["users"]]


def create_session(username: str) -> str:
    token = secrets.token_urlsafe(32)
    with _lock:
        _sessions[token] = username
    return token


def delete_session(token: Optional[str]) -> None:
    if token:
        with _lock:
            _sessions.pop(token, None)


def user_from_token(token: Optional[str]) -> Optional[dict[str, Any]]:
    if not token:
        return None
    with _lock:
        username = _sessions.get(token)
    if not username:
        return None
    user = _find(username)
    return sanitize(user) if user else None
