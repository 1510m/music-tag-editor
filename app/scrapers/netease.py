"""网易云音乐元数据刮削器"""

from __future__ import annotations

import logging
from datetime import datetime
from urllib.parse import quote

from .base import BaseScraper, TrackInfo

logger = logging.getLogger(__name__)


class NeteaseScraper(BaseScraper):
    name = "netease"
    display_name = "网易云音乐"

    SEARCH_URL = "https://music.163.com/api/search/get/web"
    DETAIL_URL = "https://music.163.com/api/song/detail/"
    LYRIC_URL = "https://music.163.com/api/song/lyric"

    async def search(self, keyword: str, limit: int = 20) -> list[TrackInfo]:
        url = f"{self.SEARCH_URL}?s={quote(keyword)}&type=1&offset=0&limit={limit}"
        try:
            data = await self._get_json(url)
        except Exception as exc:
            logger.warning("[网易云] 搜索失败: %s", exc)
            return []
        songs = (data.get("result") or {}).get("songs") or []
        results = []
        for song in songs:
            try:
                album = song.get("album") or {}
                artists = song.get("artists") or song.get("ar") or []
                artist = " / ".join(a.get("name", "") for a in artists if a.get("name"))
                cover = album.get("picUrl") or ""
                if cover.startswith("http://"):
                    cover = "https://" + cover[7:]
                publish = album.get("publishTime")
                year = ""
                if publish:
                    try:
                        year = str(datetime.fromtimestamp(publish / 1000).year)
                    except Exception:
                        pass
                results.append(TrackInfo(
                    source=self.name,
                    id=str(song.get("id", "")),
                    title=song.get("name", ""),
                    artist=artist,
                    album=album.get("name", ""),
                    cover_url=cover,
                    year=year,
                    duration=int((song.get("duration") or 0) / 1000),
                    raw=song,
                ))
            except Exception as exc:
                logger.debug("[网易云] 解析结果失败: %s", exc)
        return results

    async def get_detail(self, track_id: str) -> TrackInfo | None:
        url = f"{self.DETAIL_URL}?ids=%5B{track_id}%5D"
        try:
            data = await self._get_json(url)
            songs = data.get("songs") or []
            if not songs:
                return None
            song = songs[0]
            album = song.get("album") or {}
            artists = song.get("artists") or []
            cover = album.get("picUrl") or ""
            if cover.startswith("http://"):
                cover = "https://" + cover[7:]
            publish = album.get("publishTime")
            year = ""
            if publish:
                try:
                    year = str(datetime.fromtimestamp(publish / 1000).year)
                except Exception:
                    pass
            return TrackInfo(
                source=self.name,
                id=str(song.get("id", "")),
                title=song.get("name", ""),
                artist=" / ".join(a.get("name", "") for a in artists if a.get("name")),
                album=album.get("name", ""),
                cover_url=cover,
                year=year,
                track=str(song.get("position") or song.get("no") or ""),
                duration=int((song.get("duration") or 0) / 1000),
                raw=song,
            )
        except Exception as exc:
            logger.warning("[网易云] 获取详情失败 %s: %s", track_id, exc)
            return None

    async def get_lyrics(self, track_id: str) -> str:
        url = f"{self.LYRIC_URL}?id={track_id}&lv=1&kv=1&tv=-1"
        try:
            data = await self._get_json(url)
            lrc = (data.get("lrc") or {}).get("lyric") or ""
            trans = (data.get("tlyric") or {}).get("lyric") or ""
            if trans and lrc:
                # 将翻译合并到主歌词（简单拼接，保留原歌词）
                lrc = lrc.rstrip() + "\n[offset:0]\n" + trans
            return lrc
        except Exception as exc:
            logger.warning("[网易云] 获取歌词失败 %s: %s", track_id, exc)
            return ""
