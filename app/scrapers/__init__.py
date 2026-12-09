"""多源音乐元数据刮削模块"""

from .base import TrackInfo, BaseScraper
from .netease import NeteaseScraper
from .qq import QQMusicScraper
from .kugou import KugouScraper
from .kuwo import KuwoScraper
from .manager import ScraperManager

__all__ = [
    "TrackInfo", "BaseScraper", "NeteaseScraper", "QQMusicScraper",
    "KugouScraper", "KuwoScraper", "ScraperManager",
]
