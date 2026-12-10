"""刮削调度器：多源并发搜索、结果聚合与兜底补全"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Iterable, Optional

import httpx

from .base import BaseScraper, TrackInfo
from .kugou import KugouScraper
from .kuwo import KuwoScraper
from .netease import NeteaseScraper
from .qq import QQMusicScraper

logger = logging.getLogger(__name__)

SCRAPER_CLASSES: dict[str, type[BaseScraper]] = {
    "netease": NeteaseScraper,
    "qq": QQMusicScraper,
    "kugou": KugouScraper,
    "kuwo": KuwoScraper,
}

# 文件名中常见的噪音后缀
_NOISE_PATTERNS = [
    r"\[.*?\]", r"【.*?】", r"\(.*?\)", r"（.*?）",
    r"\b(?:flac|wav|ape|mp3|m4a|ogg|opus|dsf|dff|wv|tta|mpc)\b",
    r"\b(?:320k|128k|192k|hires|hi-res|lossless|无损|高解析|整轨|分轨)\b",
    r"\b\d{3,4}\s*[-–_.]?\s*",  # 前置曲目号
]


def clean_query(text: str) -> str:
    """从文件名提取干净的搜索关键词"""
    s = re.sub(r"\.[^.]+$", "", text or "")  # 去扩展名
    for pattern in _NOISE_PATTERNS:
        s = re.sub(pattern, " ", s, flags=re.IGNORECASE)
    s = re.sub(r"\s+", " ", s).strip(" -_–.")
    return s


class ScraperManager:
    """统一管理所有刮削源，提供并发搜索与多渠道兜底"""

    def __init__(self, sources: Optional[Iterable[str]] = None, timeout: float = 12.0):
        names = list(sources) if sources else list(SCRAPER_CLASSES.keys())
        self.sources: list[BaseScraper] = []
        self._client = httpx.AsyncClient(
            timeout=timeout,
            follow_redirects=True,
            headers=BaseScraper.DEFAULT_HEADERS,
        )
        for name in names:
            cls = SCRAPER_CLASSES.get(name)
            if cls:
                self.sources.append(cls(client=self._client, timeout=timeout))

    async def close(self) -> None:
        await self._client.aclose()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.close()

    def source_names(self) -> list[str]:
        return [s.name for s in self.sources]

    async def search(self, keyword: str, limit: int = 20,
                     sources: Optional[list[str]] = None) -> list[TrackInfo]:
        """并发搜索所有（或指定）来源，返回按完整度排序的合并结果"""
        selected = [s for s in self.sources if not sources or s.name in sources]
        tasks = [self._safe_search(s, keyword, limit) for s in selected]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        merged: list[TrackInfo] = []
        for batch in results:
            if isinstance(batch, list):
                merged.extend(batch)
        # 去重：同标题+艺术家只保留完整度最高的
        seen: dict[tuple[str, str], TrackInfo] = {}
        for item in merged:
            key = (item.title.strip().lower(), item.artist.strip().lower())
            existing = seen.get(key)
            if existing is None or item.completeness() > existing.completeness():
                seen[key] = item
        ordered = sorted(seen.values(), key=lambda t: (-t.completeness(), t.title))
        return ordered[:limit * 2]

    async def search_by_source(self, keyword: str, limit: int = 20,
                               sources: Optional[list[str]] = None) -> dict[str, list[TrackInfo]]:
        """按来源分组搜索，便于前端分栏展示"""
        selected = [s for s in self.sources if not sources or s.name in sources]
        tasks = {s.name: self._safe_search(s, keyword, limit) for s in selected}
        results = await asyncio.gather(*tasks.values(), return_exceptions=True)
        output: dict[str, list[TrackInfo]] = {}
        for name, batch in zip(tasks.keys(), results):
            output[name] = batch if isinstance(batch, list) else []
        return output

    @staticmethod
    async def _safe_search(scraper: BaseScraper, keyword: str, limit: int) -> list[TrackInfo]:
        try:
            return await scraper.search(keyword, limit)
        except Exception as exc:
            logger.warning("[%s] 搜索异常: %s", scraper.name, exc)
            return []

    async def enrich(self, track: TrackInfo,
                     need: tuple[str, ...] = ("lyrics", "cover_url", "year", "album"),
                     sources: Optional[list[str]] = None) -> TrackInfo:
        """多渠道兜底：从其他来源补全缺失字段"""
        missing = [f for f in need if not getattr(track, f, None)]
        if not missing:
            return track
        query = " ".join(p for p in (track.title, track.artist) if p).strip()
        if not query:
            return track
        try:
            candidates = await self.search(query, limit=5, sources=sources)
        except Exception:
            return track

        # 优先选择标题相似度高的候选
        def score(c: TrackInfo) -> int:
            s = 0
            if c.title and track.title and (c.title in track.title or track.title in c.title):
                s += 5
            if c.artist and track.artist and (c.artist in track.artist or track.artist in c.artist):
                s += 3
            return s + c.completeness()

        candidates.sort(key=score, reverse=True)
        for cand in candidates[:5]:
            cand_scraper = next((s for s in self.sources if s.name == cand.source), None)
            # 某些源（如网易云）搜索结果不含封面，尝试从详情接口补齐
            if "cover_url" in missing and not cand.cover_url and cand.id and cand_scraper:
                detail = await cand_scraper.get_detail(cand.id)
                if detail and detail.cover_url:
                    cand.cover_url = detail.cover_url
                    if "year" in missing and detail.year:
                        cand.year = detail.year
            for field in missing:
                if not getattr(track, field, None) and getattr(cand, field, None):
                    setattr(track, field, getattr(cand, field))
            # 如果歌词仍缺失，候选自带 id 来自其他源，尝试拉取歌词
            if "lyrics" in missing and not track.lyrics and cand.id:
                scraper = next((s for s in self.sources if s.name == cand.source), None)
                if scraper:
                    lyric = await scraper.get_lyrics(cand.id)
                    if lyric:
                        track.lyrics = lyric
            if not any(not getattr(track, f, None) for f in missing):
                break
        return track

    async def fetch_lyrics(self, track: TrackInfo) -> str:
        """获取歌词，优先本源，失败则多源兜底"""
        if track.lyrics:
            return track.lyrics
        scraper = next((s for s in self.sources if s.name == track.source), None)
        if scraper and track.id:
            lyric = await scraper.get_lyrics(track.id)
            if lyric:
                track.lyrics = lyric
                return lyric
        enriched = await self.enrich(track, need=("lyrics",))
        return enriched.lyrics

    async def fetch_cover(self, track: TrackInfo) -> Optional[tuple[bytes, str]]:
        """下载封面，若当前源无封面则多源兜底"""
        url = track.cover_url
        if not url:
            enriched = await self.enrich(track, need=("cover_url",))
            url = enriched.cover_url
        if not url:
            return None
        scraper = next((s for s in self.sources if s.name == track.source), None)
        if scraper:
            return await scraper.get_cover(url)
        return await self.sources[0].get_cover(url) if self.sources else None

    @staticmethod
    def _relevance(t: TrackInfo, title: str, artist: str) -> int:
        """候选与目标的匹配度：标题精确 > 标题包含；艺术家一致加权。
        避免 completeness 相近时把热门歌排在真正目标曲目前面。"""
        score = 0
        ct = clean_query(t.title).lower()
        target = title.lower()
        if ct and target:
            if ct == target:
                score += 100
            elif len(target) >= 2 and target in ct:
                # 候选标题包含完整目标（如“花妖 (Live)”）；不做反向包含，
                # 避免短标题“xyz”因被目标包含而误加分
                score += 40
        ca = clean_query(t.artist).lower()
        if ca and artist and (artist.lower() in ca or ca in artist.lower()):
            score += 20
        # 伴奏版降权，避免误匹配到正曲的伴奏
        if "伴奏" in ct or "伴奏" in t.title:
            score -= 15
        return score + t.completeness()

    async def auto_match(self, filename: str, existing_artist: str = "",
                         existing_title: str = "", limit: int = 10,
                         sources: Optional[list[str]] = None) -> list[TrackInfo]:
        """根据文件名/已有标签自动搜索最佳匹配（标题/艺术家匹配优先）"""
        title = clean_query(existing_title or filename)
        query = " ".join(p for p in (existing_artist, title) if p).strip() or clean_query(filename)
        results = await self.search(query, limit=limit, sources=sources)
        # 若带艺术家搜索无果，退化为纯标题搜索
        if not results and existing_artist:
            results = await self.search(title, limit=limit, sources=sources)
        # 按与目标标题/艺术家的匹配度重排：精确匹配优先，避免误用热门歌标签
        if title:
            results.sort(key=lambda t: (-self._relevance(t, title, existing_artist), t.title))
        return results
