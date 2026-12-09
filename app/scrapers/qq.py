"""QQ 音乐元数据刮削器"""

from __future__ import annotations

import base64
import html
import logging
from urllib.parse import quote

from .base import BaseScraper, TrackInfo

logger = logging.getLogger(__name__)


class QQMusicScraper(BaseScraper):
    name = "qq"
    display_name = "QQ音乐"

    SEARCH_URL = "https://c.y.qq.com/soso/fcgi-bin/client_search_cp"
    LYRIC_URL = "https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg"
    COVER_TPL = "https://y.qq.com/music/photo_new/T002R500x500M000{albummid}.jpg"

    async def search(self, keyword: str, limit: int = 20) -> list[TrackInfo]:
        url = (f"{self.SEARCH_URL}?w={quote(keyword)}&format=json&p=1&n={limit}"
               f"&ag=1&inCharset=utf-8&outCharset=utf-8")
        try:
            data = await self._get_json(url)
        except Exception as exc:
            logger.warning("[QQ音乐] 搜索失败: %s", exc)
            return []
        songs = ((data.get("data") or {}).get("song") or {}).get("list") or []
        results = []
        for song in songs:
            try:
                albummid = song.get("albummid") or ""
                singers = song.get("singer") or []
                artist = " / ".join(s.get("name", "") for s in singers if s.get("name"))
                cover = self.COVER_TPL.format(albummid=albummid) if albummid else ""
                results.append(TrackInfo(
                    source=self.name,
                    id=str(song.get("songmid") or song.get("songid") or ""),
                    title=html.unescape(song.get("songname") or ""),
                    artist=artist,
                    album=html.unescape(song.get("albumname") or ""),
                    cover_url=cover,
                    duration=int(song.get("interval") or 0),
                    raw=song,
                ))
            except Exception as exc:
                logger.debug("[QQ音乐] 解析结果失败: %s", exc)
        return results

    async def get_detail(self, track_id: str) -> TrackInfo | None:
        # QQ 音乐搜索结果已包含完整信息，直接返回轻量详情
        return None

    async def get_lyrics(self, track_id: str) -> str:
        url = (
            f"{self.LYRIC_URL}?songmid={track_id}&format=json&nobase64=1"
            f"&g_tk=5381&loginUin=0&hostUin=0&inCharset=utf8&outCharset=utf-8"
            f"&platform=yqq.json&needNewCode=0"
        )
        try:
            data = await self._get_json(url, headers={
                "Referer": "https://y.qq.com/portal/player.html",
                **self.DEFAULT_HEADERS,
            })
            if data.get("retcode") != 0:
                return ""
            lrc = data.get("lyric") or ""
            if not lrc and data.get("lyric_base64"):
                lrc = base64.b64decode(data["lyric_base64"]).decode("utf-8", "replace")
            return html.unescape(lrc)
        except Exception as exc:
            logger.warning("[QQ音乐] 获取歌词失败 %s: %s", track_id, exc)
            return ""

    async def get_cover(self, url: str) -> tuple[bytes, str] | None:
        return await super().get_cover(url)
