"""音乐库目录扫描与文件整理"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from .config import CONFIG_DIR, MUSIC_ROOT
from .metadata import is_supported, read_tags

logger = logging.getLogger(__name__)

# 并行读取标签的线程数：标签读取是 I/O + 少量 CPU，适度并发收益明显
_SCAN_WORKERS = max(4, min(16, (os.cpu_count() or 4) * 2))

# 标签缓存：{(绝对路径): (mtime_ns, size, entry)}，避免重复进入目录时重新解析
_TAG_CACHE: dict[str, tuple[int, int, dict[str, Any]]] = {}
_TAG_CACHE_LOCK = threading.Lock()
_DISK_CACHE_LOCK = threading.Lock()
_TAG_CACHE_MAX = 50000
_CACHE_FILE = CONFIG_DIR / "tags-cache.json"


def _load_disk_cache() -> None:
    """启动时复用上次的标签缓存（mtime + size 校验），避免慢速磁盘重复全量扫描"""
    global _TAG_CACHE
    try:
        if not _CACHE_FILE.is_file():
            return
        data = json.loads(_CACHE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            _TAG_CACHE = {
                key: (int(val[0]), int(val[1]), val[2])
                for key, val in data.items()
                if isinstance(val, list) and len(val) == 3 and isinstance(val[2], dict)
            }
            logger.info("已加载标签缓存: %d 条", len(_TAG_CACHE))
    except Exception as exc:
        logger.warning("读取标签缓存失败: %s", exc)


def _save_disk_cache() -> None:
    """原子写入磁盘缓存，避免并发扫描写入同一个临时文件"""
    try:
        with _DISK_CACHE_LOCK:
            with _TAG_CACHE_LOCK:
                data = {key: [val[0], val[1], val[2]] for key, val in _TAG_CACHE.items()}
            _CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = _CACHE_FILE.with_name(_CACHE_FILE.name + ".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, _CACHE_FILE)
    except Exception as exc:
        logger.warning("保存标签缓存失败: %s", exc)


_load_disk_cache()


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
    _save_disk_cache()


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


def _entry_for(p: Path, st: os.stat_result | None = None) -> dict[str, Any]:
    """读取单个文件的列表摘要（不含封面二进制，命中缓存则直接复用）"""
    try:
        stat = st if st is not None else p.stat()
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
    # 每个文件只做一次 stat：scandir 的 DirEntry 自带缓存的 stat，
    # 比 rglob + is_file() + Path.stat() 的三次调用快得多（慢速磁盘上差异明显）
    paths: list[tuple[Path, os.stat_result]] = []
    if path.is_file():
        if is_supported(path):
            paths = [(path, path.stat())]
    elif recursive:
        for root, _dirs, names in os.walk(path):
            for name in names:
                if not is_supported(name):
                    continue
                full = Path(root) / name
                try:
                    paths.append((full, full.stat()))
                except OSError:
                    continue
    else:
        with os.scandir(path) as entries:
            for entry in entries:
                if not entry.is_file() or not is_supported(entry.name):
                    continue
                try:
                    paths.append((Path(entry.path), entry.stat()))
                except OSError:
                    continue

    paths.sort(key=lambda item: str(item[0]).lower())
    if not paths:
        return []

    def safe_entry(target: tuple[Path, os.stat_result]) -> dict[str, Any]:
        p, st = target
        try:
            return _entry_for(p, st)
        except Exception as exc:
            logger.warning("扫描文件失败 %s: %s", p, exc)
            return {
                "path": rel_path(p), "name": p.name, "title": p.stem,
                "artist": "", "album": "", "format": p.suffix.lower().lstrip("."),
                "error": str(exc),
            }

    # 文件较少时串行更快（避免线程池调度开销）
    if len(paths) <= 64:
        result = [safe_entry(p) for p in paths]
        _save_disk_cache()
        return result

    # 大目录按块并行：每个线程处理一整段，避免逐个任务调度的开销
    workers = min(_SCAN_WORKERS, max(2, len(paths) // 32))
    chunk_size = (len(paths) + workers - 1) // workers
    chunks = [paths[i:i + chunk_size] for i in range(0, len(paths), chunk_size)]

    with ThreadPoolExecutor(max_workers=len(chunks)) as pool:
        parts = list(pool.map(lambda chunk: [safe_entry(p) for p in chunk], chunks))

    result = [entry for part in parts for entry in part]
    _save_disk_cache()
    return result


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
