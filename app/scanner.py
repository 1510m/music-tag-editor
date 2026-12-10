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

# 目录快照：{目录相对路径: {"sig": 目录签名, "files": [列表摘要]}}
# 目录签名用 (mtime_ns, 子项数量) —— 目录内增删/改名会改变，仅改文件内容不变。
# 命中时直接返回上次的列表，跳过对每个文件逐一 stat（慢速磁盘上关键优化）。
_DIR_SNAPSHOTS: dict[str, dict[str, Any]] = {}
_DIR_SNAPSHOT_FILE = CONFIG_DIR / "dir-snapshots.json"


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


def _load_dir_snapshots() -> None:
    """启动时加载目录快照，使重启后首次进入大目录也能命中"""
    global _DIR_SNAPSHOTS
    try:
        if not _DIR_SNAPSHOT_FILE.is_file():
            return
        data = json.loads(_DIR_SNAPSHOT_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            _DIR_SNAPSHOTS = {
                k: v for k, v in data.items()
                if isinstance(v, dict) and isinstance(v.get("sig"), list) and isinstance(v.get("files"), list)
            }
            logger.info("已加载目录快照: %d 个", len(_DIR_SNAPSHOTS))
    except Exception as exc:
        logger.warning("读取目录快照失败: %s", exc)


def _save_dir_snapshots() -> None:
    """原子写入目录快照（与标签缓存共用写锁，避免临时文件竞争）"""
    try:
        with _DISK_CACHE_LOCK:
            with _TAG_CACHE_LOCK:
                data = dict(_DIR_SNAPSHOTS)
            _DIR_SNAPSHOT_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = _DIR_SNAPSHOT_FILE.with_name(_DIR_SNAPSHOT_FILE.name + ".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, _DIR_SNAPSHOT_FILE)
    except Exception as exc:
        logger.warning("保存目录快照失败: %s", exc)


_load_disk_cache()
_load_dir_snapshots()


def _dir_signature(path: Path) -> list[int]:
    """目录签名：mtime_ns + 直接子项数量。增删/改名文件会改变，仅改内容不变。"""
    try:
        with os.scandir(path) as entries:
            count = sum(1 for _ in entries)
        st = path.stat()
        return [st.st_mtime_ns, count]
    except OSError:
        return []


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
    global _DIR_SNAPSHOTS
    with _TAG_CACHE_LOCK:
        if path is None:
            _TAG_CACHE.clear()
            _DIR_SNAPSHOTS.clear()
        else:
            _TAG_CACHE.pop(str(path), None)
            # 文件所在目录的快照也失效，否则列表仍显示旧标签
            # path 可能是绝对路径（resolve_path 的结果），统一转成库内相对路径
            parent = rel_path(Path(path).parent)
            _DIR_SNAPSHOTS.pop(parent, None)
    _save_disk_cache()
    _save_dir_snapshots()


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


def browse(rel: str | None = None, dirs_only: bool = False) -> dict[str, Any]:
    """浏览目录，返回子目录与音频文件；dirs_only=True 时只列子目录（供目录树懒加载）"""
    path = resolve_path(rel)
    if not path.exists() or not path.is_dir():
        raise FileNotFoundError(f"目录不存在: {rel}")
    dirs, files = [], []
    try:
        entries = sorted(path.iterdir(), key=lambda p: p.name.lower())
    except PermissionError as exc:
        raise PermissionError(f"无权访问目录: {rel}") from exc
    for entry in entries:
        if entry.name.startswith("."):
            continue
        # 单个文件可能带 macOS 扩展属性，经 Docker 挂载后 stat 报 Operation not permitted；
        # 跳过该文件即可，不能让整个目录判定为无权访问
        try:
            is_dir = entry.is_dir()
        except OSError:
            continue
        if is_dir:
            dirs.append({"name": entry.name, "path": rel_path(entry)})
        elif not dirs_only and is_supported(entry):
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


def scan(rel: str | None = None, recursive: bool = True, refresh: bool = False) -> list[dict[str, Any]]:
    """扫描音乐文件并读取标签（并行读取，大目录显著加速）；refresh=True 跳过目录快照"""
    path = resolve_path(rel)
    if not path.exists():
        raise FileNotFoundError(f"路径不存在: {rel}")

    # 目录快照命中检查必须放在逐文件 stat 之前：
    #  SMB / 网络挂载下单个文件 stat 可能被拒（Operation not permitted），
    #  若先收集 stat 再判断快照，会在 paths 为空时提前返回，导致明明有快照却显示空列表。
    # 目录签名只用目录自身 stat + scandir 计数，不触碰任何文件，网络挂载下依然可靠。
    snap_key: str | None = None
    if not recursive and path.is_dir():
        snap_key = rel_path(path)
        if not refresh:
            sig = _dir_signature(path)
            snap = _DIR_SNAPSHOTS.get(snap_key)
            if sig and snap and snap.get("sig") == sig:
                logger.info("目录快照命中 %s: %d 个文件", snap_key, len(snap["files"]))
                return [dict(entry) for entry in snap["files"]]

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
                if not is_supported(entry.name) or not entry.is_file():
                    continue
                try:
                    paths.append((Path(entry.path), entry.stat()))
                except OSError:
                    continue

    paths.sort(key=lambda item: str(item[0]).lower())
    if not paths:
        # 目录里明明有支持的音频文件，但 stat 全被拒（网络挂载/权限问题）。
        # 此时回退到旧快照，避免刷新或权限波动时列表变空。
        if snap_key is not None:
            old = _DIR_SNAPSHOTS.get(snap_key)
            if old and old.get("files"):
                logger.warning("%s 下文件 stat 全失败，回退旧快照（%d 条）", snap_key, len(old["files"]))
                return [dict(entry) for entry in old["files"]]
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
    else:
        # 大目录按块并行：每个线程处理一整段，避免逐个任务调度的开销
        workers = min(_SCAN_WORKERS, max(2, len(paths) // 32))
        chunk_size = (len(paths) + workers - 1) // workers
        chunks = [paths[i:i + chunk_size] for i in range(0, len(paths), chunk_size)]
        with ThreadPoolExecutor(max_workers=len(chunks)) as pool:
            parts = list(pool.map(lambda chunk: [safe_entry(p) for p in chunk], chunks))
        result = [entry for part in parts for entry in part]

    # 写回目录快照（供下次/重启后直接命中）
    # 保护：若强制刷新时因挂载/权限问题一个文件都没读出来（result 为空），
    # 不要覆盖已有的好快照，否则会把本来能显示的目录变成空列表。
    if snap_key is not None:
        old = _DIR_SNAPSHOTS.get(snap_key)
        if result or not old:
            with _TAG_CACHE_LOCK:
                _DIR_SNAPSHOTS[snap_key] = {"sig": _dir_signature(path), "files": result}
            _save_dir_snapshots()
        else:
            logger.warning("刷新 %s 未读到任何文件，保留原快照（%d 条）", snap_key, len(old.get("files", [])))
            result = [dict(entry) for entry in old.get("files", [])]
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
