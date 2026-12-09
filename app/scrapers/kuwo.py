"""酷我音乐元数据刮削器

酷我新版 Web API 需要签名 Cookie，这里使用仍可公开访问的旧版搜索接口，
并辅以移动端接口尝试获取歌词；失败时由多源兜底机制从其他平台补齐。
"""

from __future__ import annotations

import ast
import html
import logging
from urllib.parse import quote

from .base import BaseScraper, TrackInfo

logger = logging.getLogger(__name__)


class KuwoScraper(BaseScraper):
    name = "kuwo"
    display_name = "酷我音乐"

    SEARCH_URL = "http://search.kuwo.cn/r.s"
    LYRIC_URL = "https://m.kuwo.cn/newh5/singles/songinfoandlrc"

    @staticmethod
    def _parse_literal(text: str) -> dict:
        """酷我旧接口返回 Python 字面量格式的字典，需安全解析"""
        text = text.strip()
        try:
            return ast.literal_eval(text)
        except Exception:
            # 尝试转为标准 JSON
            import json
            try:
                return json.loads(text.replace("'", '"'))
            except Exception:
                return {}

    async def search(self, keyword: str, limit: int = 20) -> list[TrackInfo]:
        url = (
            f"{self.SEARCH_URL}?all={quote(keyword)}&ft=music&itemset=web_2013"
            f"&client=kt&pn=0&rn={limit}&rformat=json&encoding=utf8"
        )
        try:
            text = await self._get_text(url)
            data = self._parse_literal(text)
        except Exception as exc:
            logger.warning("[酷我音乐] 搜索失败: %s", exc)
            return []
        items = data.get("abslist") or []
        if isinstance(items, dict):
            items = [items]
        results = []
        for item in items:
            try:
                musicrid = item.get("MUSICRID") or ""
                numeric_id = musicrid.split("_")[-1] if "_" in musicrid else musicrid
                songname = html.unescape(item.get("SONGNAME") or item.get("NAME") or "")
                artist = html.unescape(item.get("ARTIST") or "")
                pic = item.get("PICPATH") or ""
                if pic and pic.startswith("http://"):
                    pic = "https://" + pic[7:]
                results.append(TrackInfo(
                    source=self.name,
                    id=numeric_id,
                    title=songname,
                    artist=artist,
                    cover_url=pic,
                    duration=int(item.get("DURATION") or 0),
                    raw=item,
                ))
            except Exception as exc:
                logger.debug("[酷我音乐] 解析结果失败: %s", exc)
        return results

    async def get_detail(self, track_id: str) -> TrackInfo | None:
        return None

    async def get_lyrics(self, track_id: str) -> str:
        """移动端接口尝试获取歌词（可能被限制，交由多源兜底）"""
        try:
            data = await self._get_json(f"{self.LYRIC_URL}?musicId={track_id}")
            payload = data.get("data") or {}
            if isinstance(payload, dict):
                lines = payload.get("lrclist") or []
                if lines:
                    return "\n".join(
                        f"[{int(l.get('time', 0)) // 60:02d}:{int(l.get('time', 0)) % 60:02d}.00]"
                        f"{l.get('lineLyric', '')}"
                        for l in lines
                    )
            return ""
        except Exception as exc:
            logger.debug("[酷我音乐] 获取歌词失败 %s: %s", track_id, exc)
            return ""
