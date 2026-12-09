"""酷狗音乐元数据刮削器"""

from __future__ import annotations

import base64
import logging
from urllib.parse import quote

from .base import BaseScraper, TrackInfo

logger = logging.getLogger(__name__)


class KugouScraper(BaseScraper):
    name = "kugou"
    display_name = "酷狗音乐"

    SEARCH_URL = "https://songsearch.kugou.com/song_search_v2"
    LYRIC_SEARCH_URL = "https://krcs.kugou.com/search"
    LYRIC_DOWNLOAD_URL = "https://krcs.kugou.com/download"

    async def search(self, keyword: str, limit: int = 20) -> list[TrackInfo]:
        url = (f"{self.SEARCH_URL}?keyword={quote(keyword)}&page=1&pagesize={limit}"
               f"&platform=WebFilter")
        try:
            data = await self._get_json(url)
        except Exception as exc:
            logger.warning("[酷狗音乐] 搜索失败: %s", exc)
            return []
        songs = (data.get("data") or {}).get("lists") or []
        results = []
        for song in songs:
            try:
                image = song.get("Image") or ""
                # 模板 http://imge.kugou.com/stdmusic/{size}/... -> 500
                cover = image.replace("{size}", "500").replace("http://", "https://")
                results.append(TrackInfo(
                    source=self.name,
                    id=str(song.get("FileHash") or ""),
                    title=song.get("SongName") or "",
                    artist=song.get("SingerName") or "",
                    album=song.get("AlbumName") or "",
                    cover_url=cover,
                    duration=int(song.get("Duration") or 0),
                    raw=song,
                ))
            except Exception as exc:
                logger.debug("[酷狗音乐] 解析结果失败: %s", exc)
        return results

    async def get_detail(self, track_id: str) -> TrackInfo | None:
        return None

    async def get_lyrics(self, track_id: str) -> str:
        """酷狗歌词需要先用 hash 搜索候选，再下载 lrc"""
        try:
            search_url = (f"{self.LYRIC_SEARCH_URL}?ver=1&man=yes&client=mobi"
                          f"&keyword=&duration=0&hash={track_id}")
            data = await self._get_json(search_url)
            candidates = data.get("candidates") or []
            if not candidates:
                return ""
            cand = candidates[0]
            lrc_id = cand.get("id", "")
            accesskey = cand.get("accesskey", "")
            if not lrc_id or not accesskey:
                return ""
            dl_url = (f"{self.LYRIC_DOWNLOAD_URL}?ver=3&client=mobi&id={lrc_id}"
                      f"&accesskey={accesskey}&fmt=lrc&charset=utf8")
            dl = await self._get_json(dl_url)
            content = dl.get("content") or ""
            if dl.get("charset") == "utf8" and content:
                try:
                    decoded = base64.b64decode(content).decode("utf-8-sig", "replace")
                    return decoded.replace("\r\n", "\n")
                except Exception:
                    return content
            return content
        except Exception as exc:
            logger.warning("[酷狗音乐] 获取歌词失败 %s: %s", track_id, exc)
            return ""
