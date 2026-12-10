"""Music Tag Editor - FastAPI 后端服务"""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import auth, scanner
from .config import (
    VERSION, MUSIC_ROOT, SCRAPER_SOURCES, SUPPORTED_FORMATS,
    active_sources, load_settings, save_settings,
)
from .metadata import AudioMetadata, is_supported, read_tags, write_tags
from .scrapers import ScraperManager, TrackInfo
from .scrapers.manager import clean_query

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

_manager: Optional[ScraperManager] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _manager
    auth.init_users()
    if not os.getenv("ADMIN_PASSWORD"):
        logger.warning("正在使用默认管理员密码，请登录后尽快在「用户管理」中修改")
    _manager = ScraperManager(sources=SCRAPER_SOURCES)
    logger.info("Music Tag Editor v%s 启动，音乐库: %s，启用刮削源: %s",
                VERSION, MUSIC_ROOT, active_sources())
    yield
    if _manager:
        await _manager.close()
        _manager = None


app = FastAPI(
    title="Music Tag Editor API",
    description="自托管音乐标签编辑器 - 全格式元数据编辑与多源刮削",
    version=VERSION,
    lifespan=lifespan,
)

# 登录页及其静态资源、健康检查无需认证
PUBLIC_PATHS = {
    "/api/health", "/api/auth/login", "/api/auth/logout",
    "/login", "/login.html", "/login.js", "/style.css", "/favicon.ico",
}


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    if path in PUBLIC_PATHS:
        return await call_next(request)
    user = auth.user_from_token(request.cookies.get(auth.SESSION_COOKIE))
    if user:
        request.state.user = user
        return await call_next(request)
    if path.startswith("/api/"):
        return JSONResponse(status_code=401, content={"detail": "请先登录"})
    return RedirectResponse(url="/login", status_code=302)


def current_user(request: Request) -> dict[str, Any]:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(status_code=401, detail="请先登录")
    return user


def admin_user(request: Request) -> dict[str, Any]:
    user = current_user(request)
    if user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return user


def get_manager() -> ScraperManager:
    if _manager is None:
        raise HTTPException(status_code=503, detail="刮削服务尚未就绪")
    return _manager


# ---------- 请求模型 ----------
class TagWriteRequest(BaseModel):
    path: str
    tags: dict[str, Any] = Field(default_factory=dict)
    cover_data: Optional[str] = None  # base64 编码的图片
    cover_url: Optional[str] = None
    remove_cover: bool = False


class BatchTagRequest(BaseModel):
    files: list[str]
    tags: dict[str, Any] = Field(default_factory=dict)
    cover_url: Optional[str] = None
    remove_cover: bool = False
    merge: bool = True  # True=仅填充空字段，False=覆盖


class ScrapeSearchRequest(BaseModel):
    keyword: str
    sources: Optional[list[str]] = None
    limit: int = 20


class ScrapeMatchRequest(BaseModel):
    path: str
    keyword: Optional[str] = None
    sources: Optional[list[str]] = None
    limit: int = 10


class ScrapeApplyRequest(BaseModel):
    path: str
    track: dict[str, Any]
    fetch_lyrics: bool = True
    fetch_cover: bool = True
    fields: Optional[list[str]] = None
    write: bool = True


class RepairRequest(BaseModel):
    files: list[str]
    sources: Optional[list[str]] = None
    fields: list[str] = Field(default_factory=lambda: ["title", "artist", "album", "year", "cover", "lyrics"])
    write: bool = True
    # 歌词/封面覆盖模式：仅对 lyrics、cover 生效，文字字段仍只补全空缺
    overwrite_media: bool = False


class OrganizeRequest(BaseModel):
    files: list[str]
    pattern: str = "{artist}/{album}/{track:02d} - {title}"
    dry_run: bool = False


# ---------- 认证与用户管理 ----------
class LoginRequest(BaseModel):
    username: str
    password: str


class UserCreateRequest(BaseModel):
    username: str
    password: str
    role: str = "user"


class PasswordChangeRequest(BaseModel):
    password: str


@app.post("/api/auth/login")
async def login(req: LoginRequest, response: Response):
    user = auth.authenticate(req.username, req.password)
    if not user:
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    token = auth.create_session(user["username"])
    response.set_cookie(
        auth.SESSION_COOKIE, token, httponly=True, samesite="lax",
        max_age=7 * 24 * 3600, path="/",
    )
    return user


@app.post("/api/auth/logout")
async def logout(request: Request, response: Response):
    auth.delete_session(request.cookies.get(auth.SESSION_COOKIE))
    response.delete_cookie(auth.SESSION_COOKIE, path="/")
    return {"ok": True}


@app.get("/api/auth/me")
async def me(request: Request):
    return current_user(request)


@app.get("/api/auth/users")
async def list_users(request: Request):
    admin_user(request)
    return {"users": auth.list_users()}


@app.post("/api/auth/users")
async def create_user(req: UserCreateRequest, request: Request):
    admin_user(request)
    try:
        return auth.create_user(req.username, req.password, req.role)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/auth/users/{username}/password")
async def update_password(username: str, req: PasswordChangeRequest, request: Request):
    me_user = current_user(request)
    if me_user.get("role") != "admin" and me_user.get("username") != username:
        raise HTTPException(status_code=403, detail="只能修改自己的密码")
    try:
        auth.change_password(username, req.password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True}


@app.delete("/api/auth/users/{username}")
async def remove_user(username: str, request: Request):
    me_user = admin_user(request)
    if me_user.get("username") == username:
        raise HTTPException(status_code=400, detail="不能删除当前登录账号")
    try:
        auth.delete_user(username)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {"ok": True}


# ---------- 基础接口 ----------
@app.get("/api/health")
async def health():
    return {"status": "ok", "service": "music-tag-editor"}


@app.get("/api/config")
async def config():
    return {
        "music_root": str(MUSIC_ROOT),
        "sources": active_sources(),
        "available_sources": list(SCRAPER_SOURCES),
        "supported_formats": SUPPORTED_FORMATS,
        "version": VERSION,
    }


@app.get("/api/settings")
async def get_settings():
    """读取用户设置（当前启用的刮削源等）"""
    return {"sources": active_sources(), **load_settings()}


class SettingsRequest(BaseModel):
    sources: Optional[list[str]] = None


@app.post("/api/settings")
async def update_settings(req: SettingsRequest, request: Request):
    """保存用户设置；刮削源仅管理员可改，用环境变量白名单校验，至少保留一个"""
    admin_user(request)
    data: dict[str, Any] = {}
    if req.sources is not None:
        valid = [s for s in req.sources if s in SCRAPER_SOURCES]
        if not valid:
            raise HTTPException(status_code=400, detail="请至少选择一个有效的刮削源")
        data["sources"] = valid
    saved = save_settings(data)
    return {"sources": active_sources(), **saved}


@app.get("/api/browse")
async def browse(path: Optional[str] = Query(None), dirs_only: bool = Query(False)):
    try:
        return scanner.browse(path, dirs_only=dirs_only)
    except (FileNotFoundError, PermissionError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/files")
async def files(path: Optional[str] = Query(None), recursive: bool = True, refresh: bool = False):
    try:
        return {"files": scanner.scan(path, recursive, refresh=refresh)}
    except (FileNotFoundError, PermissionError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ---------- 标签读写 ----------
@app.get("/api/tags")
async def get_tags(path: str = Query(...)):
    try:
        target = scanner.resolve_path(path)
        if not target.is_file() or not is_supported(target):
            raise HTTPException(status_code=400, detail="不是支持的音频文件")
        tags = read_tags(target)
        tags["cover"] = bool(tags.get("cover"))  # 仅返回是否有封面
        return tags
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/tags")
async def update_tags(req: TagWriteRequest):
    try:
        target = scanner.resolve_path(req.path)
        if not target.is_file() or not is_supported(target):
            raise HTTPException(status_code=400, detail="不是支持的音频文件")

        cover = None
        if req.cover_data:
            raw = req.cover_data
            if "," in raw and raw.strip().startswith("data:"):
                raw = raw.split(",", 1)[1]
            data = base64.b64decode(raw)
            mime = AudioMetadata.guess_mime(data)
            cover = (data, mime)
        elif req.cover_url:
            manager = get_manager()
            scraper = manager.sources[0] if manager.sources else None
            cover = await scraper.get_cover(req.cover_url) if scraper else None

        updated = write_tags(
            target, req.tags, cover=cover, remove_cover=req.remove_cover
        )
        scanner.invalidate_cache(target)
        result = dict(updated)
        result["cover"] = bool(result.get("cover"))
        return result
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("写入标签失败")
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/tags/batch")
async def batch_update_tags(req: BatchTagRequest):
    updated, failed = [], []
    cover = None
    if req.cover_url:
        manager = get_manager()
        scraper = manager.sources[0] if manager.sources else None
        cover = await scraper.get_cover(req.cover_url) if scraper else None

    for rel in req.files:
        try:
            target = scanner.resolve_path(rel)
            if not target.is_file() or not is_supported(target):
                raise ValueError("不是支持的音频文件")
            if req.merge:
                current = read_tags(target)
                merged = {k: v for k, v in current.items() if k in req.tags and v}
                merged.update({k: v for k, v in req.tags.items() if not current.get(k)})
                payload = merged
            else:
                payload = req.tags
            tags = write_tags(target, payload, cover=cover, remove_cover=req.remove_cover)
            scanner.invalidate_cache(target)
            updated.append({"path": rel, "title": tags.get("title"), "artist": tags.get("artist")})
        except Exception as exc:
            failed.append({"path": rel, "error": str(exc)})
    return {"updated": len(updated), "failed": failed, "files": updated}


# 封面缓存：大目录列表会触发成百上千次请求，缓存可避免反复解析文件
_COVER_CACHE: dict[str, tuple[float, bytes | None, str]] = {}
_COVER_CACHE_LOCK = threading.Lock()
_COVER_CACHE_MAX = 3000


@app.get("/api/cover")
async def get_cover(path: str = Query(...)):
    try:
        target = scanner.resolve_path(path)
        if not target.is_file() or not is_supported(target):
            raise HTTPException(status_code=400, detail="不是支持的音频文件")
        try:
            mtime = target.stat().st_mtime
        except OSError:
            mtime = 0.0
        key = str(target)
        with _COVER_CACHE_LOCK:
            hit = _COVER_CACHE.get(key)
        if hit is not None and hit[0] == mtime:
            if hit[1] is None:
                return Response(status_code=404)
            return Response(content=hit[1], media_type=hit[2],
                            headers={"Cache-Control": "public, max-age=86400"})

        meta = AudioMetadata(target)
        cover = meta.get_cover()
        if not cover:
            with _COVER_CACHE_LOCK:
                if len(_COVER_CACHE) >= _COVER_CACHE_MAX:
                    _COVER_CACHE.clear()
                _COVER_CACHE[key] = (mtime, None, "")
            return Response(status_code=404)
        data, mime = cover
        with _COVER_CACHE_LOCK:
            if len(_COVER_CACHE) >= _COVER_CACHE_MAX:
                _COVER_CACHE.clear()
            _COVER_CACHE[key] = (mtime, data, mime)
        return Response(content=data, media_type=mime,
                        headers={"Cache-Control": "public, max-age=86400"})
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/proxy-image")
async def proxy_image(url: str = Query(...)):
    """代理远程封面，避免浏览器跨域问题"""
    manager = get_manager()
    scraper = manager.sources[0] if manager.sources else None
    if not scraper:
        raise HTTPException(status_code=503, detail="无可用下载器")
    result = await scraper.get_cover(url)
    if not result:
        raise HTTPException(status_code=502, detail="封面下载失败")
    data, mime = result
    return Response(content=data, media_type=mime, headers={"Cache-Control": "public, max-age=86400"})


# ---------- 刮削 ----------
@app.post("/api/scrape/search")
async def scrape_search(req: ScrapeSearchRequest):
    manager = get_manager()
    sources = req.sources or active_sources()
    by_source = await manager.search_by_source(req.keyword, req.limit, sources=sources)
    result = {
        name: [t.to_dict() for t in tracks]
        for name, tracks in by_source.items()
    }
    merged = await manager.search(req.keyword, req.limit, sources=sources)
    return {"sources": result, "merged": [t.to_dict() for t in merged[:req.limit]]}


@app.post("/api/scrape/match")
async def scrape_match(req: ScrapeMatchRequest):
    target = Path(req.path)
    tags: dict[str, Any] = {}
    try:
        target = scanner.resolve_path(req.path)
        if target.is_file():
            tags = read_tags(target)
    except Exception as exc:
        logger.debug("读取待匹配文件标签失败: %s", exc)
    keyword = req.keyword or ""
    if not keyword:
        keyword = " ".join(p for p in (tags.get("artist"), tags.get("title") or target.stem) if p)
    manager = get_manager()
    if req.sources:
        results = []
        for src in req.sources:
            scraper = next((s for s in manager.sources if s.name == src), None)
            if scraper:
                try:
                    results.extend(await scraper.search(keyword, req.limit))
                except Exception:
                    pass
    else:
        results = await manager.auto_match(
            target.name, tags.get("artist", ""), tags.get("title", ""), req.limit,
            sources=active_sources(),
        )
    return {"keyword": keyword, "results": [t.to_dict() for t in results]}


@app.post("/api/scrape/apply")
async def scrape_apply(req: ScrapeApplyRequest):
    try:
        target = scanner.resolve_path(req.path)
        if not target.is_file() or not is_supported(target):
            raise HTTPException(status_code=400, detail="不是支持的音频文件")

        data = dict(req.track)
        track = TrackInfo(
            source=data.get("source", ""), id=str(data.get("id", "")),
            title=data.get("title", ""), artist=data.get("artist", ""),
            album=data.get("album", ""), album_artist=data.get("album_artist", ""),
            genre=data.get("genre", ""), year=str(data.get("year", "")),
            track=str(data.get("track", "")), track_total=str(data.get("track_total", "")),
            disc=str(data.get("disc", "")), disc_total=str(data.get("disc_total", "")),
            lyrics=data.get("lyrics", ""), cover_url=data.get("cover_url", ""),
        )
        manager = get_manager()
        if req.fetch_lyrics and not track.lyrics:
            await manager.fetch_lyrics(track)
        cover = None
        if req.fetch_cover:
            cover = await manager.fetch_cover(track)

        field_map = {
            "title": "title", "artist": "artist", "album": "album",
            "albumartist": "album_artist", "genre": "genre", "date": "year",
            "tracknumber": "track", "discnumber": "disc", "lyrics": "lyrics",
        }
        selected = req.fields or list(field_map.keys())
        payload: dict[str, Any] = {}
        for dest, attr in field_map.items():
            if dest in selected:
                value = getattr(track, attr, "")
                if value:
                    payload[dest] = value

        if req.write:
            result = write_tags(target, payload, cover=cover)
            scanner.invalidate_cache(target)
            output = dict(result)
            output["cover"] = bool(result.get("cover"))
        else:
            output = read_tags(target)
            output["cover"] = bool(output.get("cover"))
            output["_preview"] = payload
        return output
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("应用刮削结果失败")
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/repair")
async def repair(req: RepairRequest):
    """批量修复：为缺失字段的文件自动刮削并回填"""
    manager = get_manager()
    sources = req.sources or active_sources()
    results = []
    for rel in req.files:
        item: dict[str, Any] = {"path": rel}
        try:
            target = scanner.resolve_path(rel)
            tags = read_tags(target)
            # 歌词/封面可在覆盖模式下强制重刮；文字字段始终只补全空缺
            media_fields = ("lyrics", "cover")
            def needs_work(f: str) -> bool:
                if not tags.get(f):
                    return True
                return req.overwrite_media and f in media_fields
            missing = [f for f in req.fields if needs_work(f)]
            item["missing"] = missing
            if not missing:
                item["status"] = "complete"
                results.append(item)
                continue
            matches = await manager.auto_match(
                target.name, tags.get("artist", ""), tags.get("title", ""), sources=sources,
            )
            if not matches:
                item["status"] = "no_match"
                results.append(item)
                continue
            # 只接受标题确实匹配的候选：auto_match 已按匹配度重排，
            # 但若搜索结果里根本没有这首曲子，best 仍可能是别的歌，拒绝写入以免污染标签
            want_title = clean_query(tags.get("title", "") or target.name).lower()
            def title_ok(c: TrackInfo) -> bool:
                ct = clean_query(c.title).lower()
                if not want_title or not ct:
                    return False
                # 只接受标题相等，或候选标题包含完整目标（如“花妖 (Live)”）；
                # 不接受目标包含候选的反向关系，避免“xyz”误匹配“不存在的歌曲xyz987”
                return ct == want_title or (len(want_title) >= 2 and want_title in ct)
            best = next((c for c in matches if title_ok(c)), None)
            if best is None:
                item["status"] = "no_match"
                item["reason"] = "no_title_match"
                results.append(item)
                continue
            await manager.enrich(best, sources=sources)
            field_map = {
                "title": "title", "artist": "artist", "album": "album",
                "date": "year", "genre": "genre",
                "tracknumber": "track", "discnumber": "disc", "lyrics": "lyrics",
            }
            payload = {}
            for f in missing:
                if f in field_map and getattr(best, field_map[f], ""):
                    payload[f] = getattr(best, field_map[f])
            cover = None
            if "cover" in missing:
                cover = await manager.fetch_cover(best)
            if req.write and (payload or cover):
                write_tags(target, payload, cover=cover)
                scanner.invalidate_cache(target)
                item["status"] = "repaired"
                item["filled"] = list(payload.keys()) + (["cover"] if cover else [])
            else:
                item["status"] = "preview"
                item["filled"] = list(payload.keys()) + (["cover"] if cover else [])
        except Exception as exc:
            item["status"] = "error"
            item["error"] = str(exc)
        results.append(item)
    return {"results": results}


@app.post("/api/organize")
async def organize(req: OrganizeRequest, request: Request):
    """整理归档会移动/重命名文件，仅管理员可用"""
    admin_user(request)
    results = []
    for rel in req.files:
        try:
            results.append(scanner.organize_file(rel, req.pattern, req.dry_run))
        except Exception as exc:
            results.append({"source": rel, "error": str(exc)})
    return {"results": results}


# ---------- 静态前端（放在最后） ----------
_STATIC_DIR = Path(__file__).resolve().parent / "static"
_STATIC_DIR.mkdir(parents=True, exist_ok=True)
_LOGIN_HTML = _STATIC_DIR / "login.html"


@app.get("/login", include_in_schema=False)
@app.get("/login.html", include_in_schema=False)
async def login_page():
    return FileResponse(_LOGIN_HTML)


app.mount("/", StaticFiles(directory=str(_STATIC_DIR), html=True), name="static")
