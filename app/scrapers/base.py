"""刮削器基类与统一数据模型"""

from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

import httpx

logger = logging.getLogger(__name__)


@dataclass
class TrackInfo:
    """统一的曲目元数据模型"""
    source: str
    id: str
    title: str = ""
    artist: str = ""
    album: str = ""
    album_artist: str = ""
    genre: str = ""
    year: str = ""
    track: str = ""
    track_total: str = ""
    disc: str = ""
    disc_total: str = ""
    lyrics: str = ""
    cover_url: str = ""
    duration: int = 0  # 秒
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def completeness(self) -> int:
        """完整度评分，用于多源结果优选"""
        fields = ("title", "artist", "album", "year", "lyrics", "cover_url", "genre")
        return sum(1 for f in fields if getattr(self, f))


class BaseScraper(ABC):
    """所有刮削器的基类"""

    name: str = "base"
    display_name: str = "Base"

    DEFAULT_HEADERS = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        ),
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }

    def __init__(self, client: Optional[httpx.AsyncClient] = None, timeout: float = 12.0):
        self.timeout = timeout
        self._client = client
        self._owns_client = client is None

    async def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self.timeout,
                follow_redirects=True,
                headers=self.DEFAULT_HEADERS,
            )
            self._owns_client = True
        return self._client

    async def close(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _get_json(self, url: str, **kwargs) -> Any:
        client = await self.client()
        resp = await client.get(url, **kwargs)
        resp.raise_for_status()
        return resp.json()

    async def _get_text(self, url: str, **kwargs) -> str:
        client = await self.client()
        resp = await client.get(url, **kwargs)
        resp.raise_for_status()
        return resp.text

    async def get_cover(self, url: str) -> Optional[tuple[bytes, str]]:
        """下载封面图片，返回 (bytes, mime)"""
        if not url:
            return None
        try:
            client = await self.client()
            resp = await client.get(url)
            resp.raise_for_status()
            ctype = resp.headers.get("content-type", "image/jpeg").split(";")[0]
            if not ctype.startswith("image/"):
                ctype = "image/jpeg"
            return resp.content, ctype
        except Exception as exc:
            logger.debug("[%s] 下载封面失败 %s: %s", self.name, url, exc)
            return None

    @abstractmethod
    async def search(self, keyword: str, limit: int = 20) -> list[TrackInfo]:
        """搜索曲目"""
        ...

    async def get_detail(self, track_id: str) -> Optional[TrackInfo]:
        """获取曲目详情，默认返回 None（子类可覆盖）"""
        return None

    async def get_lyrics(self, track_id: str) -> str:
        """获取歌词，默认返回空字符串（子类可覆盖）"""
        return ""

    def __repr__(self) -> str:
        return f"<{type(self).__name__} name={self.name}>"
