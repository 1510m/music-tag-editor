"""音乐库目录扫描与文件整理"""

from __future__ import annotations

import logging
import os
import re
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .config import MUSIC_ROOT
from .metadata import is_supported, read_tags

logger = logging.getLogger(__name__)

# 并行读取标签的线程数：标签读取是 I/O + 少量 CPU，适度并发收益明显
_SCAN_WORKERS = max(4, min(16, (os.cpu_count() or 4) * 2))

# 标签缓存：{(绝对路径): (mtime_ns, size, entry)}，避免重复进入目录时重新解析
_TAG_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}
_TAG_CACHE_LOCK = threading.Lock()
_TAG_CACHE_MAX = 50000


def _cache_get(path: Path, mtime_ns: int, size: int) -> dict[str, Any] | None:
    with _TAG_CACHE_LOCK:
        hit = _TAG_CACHE.get(str(path))
    if hit and hit[0] == mtime_ns and hit[1] == size:
        return dict(hit[2])
    return None


def _cache_put(path: Path, mtime_ns: int, size: int, entry: dict[str, Any]) -> None:
    with _TAG_CACHE_LOCK:
        if len(_TAG_CACHE) >= _TAG_CACHE_MAX:
            # 简单清理：超限时整体清空，避免无限增长
            _TAG_CACHE.clear()
        _TAG_CACHE[str(path)] = (mtime_ns, size, dict(entry))


def invalidate_cache(path: str | Path | None = None) -> None:
    """标签写入后使缓存失效；无参数则清空全部"""
    with _TAG_CACHE_LOCK:
        if path is None:
            _TAG_CACHE.clear()
        else:
            _TAG_CACHE.pop(str(path), None)


def resolve_path(rel: str | None) -> Path:
    """将相对路径解析为音乐库内的绝对路径，防止目录穿越"""
    root = MUSIC_ROOT.resolve()
    if not rel or rel in (".", "/"):
        return root
    candidate = (root / rel.lstrip("/\\")).resolve()
    if candidate != root and root not in candidate.parents:
        raise ValueError("路径超出音乐库根目录")
    return candidate


def rel_path(path: Path) -> str:
    """绝对路径转音乐库内相对路径"""
    try:
        return str(Path(path).resolve().relative_to(MUSIC_ROOT.resolve()))
    except ValueError:
        return str(path)


def _safe_name(name: str) -> str:
    """清理文件名中的非法字符"""
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "").strip()
    return name or "Unknown"


def browse(rel: str | None = None) -> dict[str, Any]:
    """浏览目录，返回子目录与音频文件"""
    path = resolve_path(rel)
    if not path.exists() or not path.is_dir():
        raise FileNotFoundError(f"目录不存在: {rel}")
    dirs, files = [], []
    try:
        for entry in sorted(path.iterdir(), key=lambda p: p.name.lower()):
            if entry.name.startswith("."):
                continue
            if entry.is_dir():
                dirs.append({"name": entry.name, "path": rel_path(entry)})
            elif entry.is_file() and is_supported(entry):
                try:
                    stat = entry.stat()
                    files.append({
                        "name": entry.name,
                        "path": rel_path(entry),
                        "size": stat.st_size,
                        "format": entry.suffix.lower().lstrip("."),
                        "mtime": int(stat.st_mtime),
                    })
                except OSError:
                    continue
    except PermissionError as exc:
        raise PermissionError(f"无权访问目录: {rel}") from exc
    current = rel_path(path)
    parent = str(Path(current).parent) if current != "." else None
    return {
        "current": current,
        "parent": parent if parent and parent != "." else None,
        "dirs": dirs,
        "files": files,
    }


def _entry_for(p: Path) -> dict[str, Any]:
    """读取单个文件的列表摘要（不含封面二进制，命中缓存则直接复用）"""
    try:
        stat = p.stat()
    except OSError as exc:
        raise FileNotFoundError(str(exc)) from exc
    cached = _cache_get(p, stat.st_mtime_ns, stat.st_size)
    if cached is not None:
        return cached
    tags = read_tags(p, include_cover=False)
    entry = {
        "path": rel_path(p),
        "name": p.name,
        "title": tags.get("title") or p.stem,
        "artist": tags.get("artist") or "",
        "album": tags.get("album") or "",
        "albumartist": tags.get("albumartist") or "",
        "genre": tags.get("genre") or "",
        "date": tags.get("date") or "",
        "tracknumber": tags.get("tracknumber") or "",
        "duration": tags.get("duration") or 0,
        "format": tags.get("format") or p.suffix.lower().lstrip("."),
        "size": tags.get("size") or stat.st_size,
        "has_cover": bool(tags.get("cover")),
        "has_lyrics": bool(tags.get("lyrics")),
        "_mtime_ns": stat.st_mtime_ns,
    }
    cacheable = {k: v for k, v in entry.items() if k != "_mtime_ns"}
    _cache_put(p, stat.st_mtime_ns, stat.st_size, cacheable)
    return cacheable


def scan(rel: str | None = None, recursive: bool = True) -> list[dict[str, Any]]:
    """扫描音乐文件并读取标签（并行读取，大目录显著加速）"""
    path = resolve_path(rel)
    if not path.exists():
        raise FileNotFoundError(f"路径不存在: {rel}")
    paths: list[Path] = []
    if path.is_file():
        if is_supported(path):
            paths = [path]
    elif recursive:
        paths = [p for p in path.rglob("*") if p.is_file() and is_supported(p)]
    else:
        paths = [p for p in path.iterdir() if p.is_file() and is_supported(p)]

    paths.sort(key=lambda x: str(x).lower())
    if not paths:
        return []

    def safe_entry(target: Path) -> dict[str, Any]:
        try:
            return _entry_for(target)
        except Exception as exc:
            logger.warning("扫描文件失败 %s: %s", target, exc)
            return {
                "path": rel_path(target), "name": target.name, "title": target.stem,
                "artist": "", "album": "", "format": target.suffix.lower().lstrip("."),
                "error": str(exc),
            }

    # 文件较少时串行更快（避免线程池调度开销）
    if len(paths) <= 64:
        return [safe_entry(p) for p in paths]

    # 大目录按块并行：每个线程处理一整段，避免逐个任务调度的开销
    workers = min(_SCAN_WORKERS, max(2, len(paths) // 32))
    chunk_size = (len(paths) + workers - 1) // workers
    chunks = [paths[i:i + chunk_size] for i in range(0, len(paths), chunk_size)]

    with ThreadPoolExecutor(max_workers=len(chunks)) as pool:
        parts = list(pool.map(lambda chunk: [safe_entry(p) for p in chunk], chunks))

    return [entry for part in parts for entry in part]


def organize_file(rel: str, pattern: str = "{artist}/{album}/{track:02d} - {title}",
                  dry_run: bool = False) -> dict[str, Any]:
    """按标签将单个文件整理到规范目录结构"""
    src = resolve_path(rel)
    if not src.is_file():
        raise FileNotFoundError(f"文件不存在: {rel}")
    tags = read_tags(src)
    values = {
        "artist": _safe_name(tags.get("artist") or "Unknown Artist"),
        "albumartist": _safe_name(tags.get("albumartist") or tags.get("artist") or "Unknown Artist"),
        "album": _safe_name(tags.get("album") or "Unknown Album"),
        "title": _safe_name(tags.get("title") or src.stem),
        "track": int(tags.get("tracknumber") or 0) if str(tags.get("tracknumber") or "").isdigit() else 0,
        "year": tags.get("date") or "",
        "genre": _safe_name(tags.get("genre") or ""),
    }
    try:
        filename = pattern.format(**values)
    except (KeyError, ValueError):
        filename = "{artist}/{album}/{track:02d} - {title}".format(**values)
    filename = "/".join(_safe_name(part) for part in filename.split("/"))
    # 标题本身可能含点号（如 "01.歌曲名"），不能只凭 "." 判断是否已有扩展名
    if not Path(filename).name.lower().endswith(src.suffix.lower()):
        filename += src.suffix
    dest = (MUSIC_ROOT.resolve() / filename).resolve()
    if MUSIC_ROOT.resolve() not in dest.parents:
        raise ValueError("目标路径超出音乐库根目录")
    result = {"source": rel_path(src), "target": rel_path(dest), "dry_run": dry_run}
    if not dry_run and src != dest:
        if dest.exists():
            raise FileExistsError(f"目标文件已存在: {rel_path(dest)}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
    return result
