"""
音频元数据读写核心模块
基于 mutagen 支持：FLAC, APE, WAV, AIFF, WV, TTA, MP3, M4A, OGG, MPC, OPUS, WMA, DSF, MP4
提供统一的标签抽象：标题/专辑/艺术家/专辑艺术家/流派/年份/曲目号/碟号/作曲/评论/歌词/版权/编码器/封面
"""

from __future__ import annotations

import base64
import logging
import os
from pathlib import Path
from typing import Any, Optional

import mutagen
from mutagen import File as MutagenFile
from mutagen.aiff import AIFF
from mutagen.trueaudio import TrueAudio
from mutagen.flac import FLAC, Picture
from mutagen.id3 import (
    ID3, APIC, COMM, TALB, TCOM, TCOP, TCON, TDRC, TIT2, TPE1, TPE2,
    TPOS, TRCK, TSSE, TXXX, USLT,
)
from mutagen.mp4 import MP4, MP4Cover, MP4Tags
from mutagen.apev2 import APEv2, APEValue, BINARY, TEXT

logger = logging.getLogger(__name__)

# 扫描列表时代表“存在封面”的哨兵值，避免读取整张图片
_COVER_SENTINEL = b"\x01"

# 支持的音频扩展名（全小写）
SUPPORTED_EXTENSIONS = {
    ".mp3", ".flac", ".ape", ".wav", ".wave", ".aiff", ".aif", ".aifc",
    ".wv", ".tta", ".mpc", ".mpp", ".mp+", ".ogg", ".oga", ".opus",
    ".mp4", ".m4a", ".m4b", ".m4p", ".wma", ".asf", ".dsf", ".dff",
}

# 统一的文本字段名
TEXT_FIELDS = [
    "title", "artist", "album", "albumartist", "genre", "date",
    "tracknumber", "tracktotal", "discnumber", "disctotal", "composer",
    "comment", "lyrics", "copyright", "encoder", "language",
]

# ID3 帧映射
ID3_TEXT_MAP = {
    "title": TIT2, "artist": TPE1, "album": TALB, "albumartist": TPE2,
    "genre": TCON, "date": TDRC, "composer": TCOM, "copyright": TCOP,
    "encoder": TSSE,
}

# Vorbis Comment 键映射（FLAC / OGG / OPUS）
VORBIS_MAP = {
    "title": "TITLE", "artist": "ARTIST", "album": "ALBUM",
    "albumartist": "ALBUMARTIST", "genre": "GENRE", "date": "DATE",
    "tracknumber": "TRACKNUMBER", "tracktotal": "TRACKTOTAL",
    "discnumber": "DISCNUMBER", "disctotal": "DISCTOTAL",
    "composer": "COMPOSER", "comment": "COMMENT", "lyrics": "LYRICS",
    "copyright": "COPYRIGHT", "encoder": "ENCODER", "language": "LANGUAGE",
}

# MP4 原子映射
MP4_MAP = {
    "title": "\u00a9nam", "artist": "\u00a9ART", "album": "\u00a9alb",
    "albumartist": "aART", "genre": "\u00a9gen", "date": "\u00a9day",
    "composer": "\u00a9wrt", "comment": "\u00a9cmt", "lyrics": "\u00a9lyr",
    "copyright": "cprt", "encoder": "\u00a9too",
}

# APEv2 键映射（APE / WV / TTA / MPC）
APE_MAP = {
    "title": "Title", "artist": "Artist", "album": "Album",
    "albumartist": "Album Artist", "genre": "Genre", "date": "Year",
    "tracknumber": "Track", "tracktotal": "Track Total",
    "discnumber": "Disc", "disctotal": "Disc Total",
    "composer": "Composer", "comment": "Comment", "lyrics": "Lyrics",
    "copyright": "Copyright", "encoder": "Encoder",
}

# ASF/WMA 键映射
ASF_MAP = {
    "title": "Title", "artist": "Author", "album": "Album",
    "albumartist": "AlbumArtist", "genre": "Genre", "date": "Year",
    "tracknumber": "TrackNumber", "composer": "Composer",
    "comment": "Description", "copyright": "Copyright",
    "lyrics": "Lyrics", "tracktotal": "TrackTotal",
    "discnumber": "DiscNumber", "language": "Language",
}


def is_supported(path: str | Path) -> bool:
    """判断文件是否为支持的音频格式"""
    return Path(path).suffix.lower() in SUPPORTED_EXTENSIONS


def _first(values: Any) -> Optional[str]:
    """取 mutagen 列表值的第一个元素并转为字符串"""
    if values is None:
        return None
    if isinstance(values, (list, tuple)):
        if not values:
            return None
        values = values[0]
    if isinstance(values, bytes):
        try:
            return values.decode("utf-8", "replace")
        except Exception:
            return None
    if values is None:
        return None
    return str(values) if str(values) else None


def _clean(value: Any) -> Optional[str]:
    """清理空值"""
    if value is None:
        return None
    s = str(value).strip()
    return s if s else None


class AudioMetadata:
    """统一音频元数据访问器"""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.audio = MutagenFile(str(self.path))
        if self.audio is None:
            raise ValueError(f"不支持或无法解析的音频文件: {self.path}")
        self.family = self._detect_family()

    def _detect_family(self) -> str:
        audio = self.audio
        tags = getattr(audio, "tags", None)
        class_name = type(audio).__name__.lower()
        module = type(audio).__module__.lower()

        if isinstance(tags, ID3) or "id3" in class_name or "dsf" in class_name:
            return "id3"
        # AIFF / TTA 新建时无标签，写入时 add_tags() 会生成 ID3
        if tags is None and isinstance(audio, (AIFF, TrueAudio)):
            return "id3"
        if isinstance(tags, MP4Tags) or "mp4" in module or isinstance(audio, MP4):
            return "mp4"
        if isinstance(tags, APEv2) or any(k in class_name for k in ("apev2", "wavpack", "tta", "musepack")):
            return "ape"
        if "asf" in module or "asf" in class_name:
            return "asf"
        if any(k in class_name for k in ("flac", "oggvorbis", "oggopus", "vorbis", "opus")):
            return "vorbis"
        # 兜底：尝试按接口判断
        if tags is not None and hasattr(tags, "get"):
            return "vorbis"
        return "unknown"

    # ---------- 读取 ----------
    def read(self, include_cover: bool = True) -> dict[str, Any]:
        # 扫描列表时无需封面二进制，只保留“是否存在”的哨兵值，可显著加速大目录
        self._include_cover = include_cover
        result: dict[str, Any] = {field: "" for field in TEXT_FIELDS}
        result["cover"] = None
        result["cover_mime"] = None
        try:
            if self.family == "id3":
                self._read_id3(result)
            elif self.family == "vorbis":
                self._read_vorbis(result)
            elif self.family == "mp4":
                self._read_mp4(result)
            elif self.family == "ape":
                self._read_ape(result)
            elif self.family == "asf":
                self._read_asf(result)
        except Exception as exc:
            logger.warning("读取标签失败 %s: %s", self.path, exc)

        # 文件级信息
        try:
            result["duration"] = round(float(getattr(self.audio.info, "length", 0) or 0), 2)
            result["bitrate"] = int(getattr(self.audio.info, "bitrate", 0) or 0)
            result["samplerate"] = int(getattr(self.audio.info, "sample_rate", 0) or 0)
        except Exception:
            result["duration"] = 0
            result["bitrate"] = 0
            result["samplerate"] = 0
        result["format"] = self.path.suffix.lower().lstrip(".")
        result["filename"] = self.path.name
        result["size"] = self.path.stat().st_size if self.path.exists() else 0
        result["family"] = self.family
        return result

    def _read_id3(self, out: dict) -> None:
        tags = self.audio.tags
        if not tags:
            return
        for field, frame_cls in ID3_TEXT_MAP.items():
            frame = tags.get(frame_cls.__name__)
            if frame is not None:
                value = _first(getattr(frame, "text", None))
                if value:
                    out[field] = value
        # 曲目号/总数
        trck = tags.get("TRCK")
        if trck is not None:
            parts = _first(getattr(trck, "text", None)) or ""
            if "/" in parts:
                a, b = parts.split("/", 1)
                out["tracknumber"], out["tracktotal"] = a.strip(), b.strip()
            else:
                out["tracknumber"] = parts.strip()
        tpos = tags.get("TPOS")
        if tpos is not None:
            parts = _first(getattr(tpos, "text", None)) or ""
            if "/" in parts:
                a, b = parts.split("/", 1)
                out["discnumber"], out["disctotal"] = a.strip(), b.strip()
            else:
                out["discnumber"] = parts.strip()
        # 评论 / 歌词（ID3 中这些帧名带语言/描述后缀，需遍历）
        for frame in tags.values():
            if isinstance(frame, COMM) and not out["comment"]:
                out["comment"] = _first(getattr(frame, "text", None)) or ""
            if isinstance(frame, USLT) and not out["lyrics"]:
                out["lyrics"] = getattr(frame, "text", "") or ""
        # TXXX 兜底
        for frame in tags.values():
            if isinstance(frame, TXXX) and frame.desc:
                key = frame.desc.lower().strip()
                if key in out and not out[key]:
                    out[key] = _first(frame.text) or ""
        # 封面
        for frame in tags.values():
            if isinstance(frame, APIC):
                if getattr(self, "_include_cover", True):
                    out["cover"] = bytes(frame.data)
                    out["cover_mime"] = frame.mime
                else:
                    out["cover"] = _COVER_SENTINEL
                    out["cover_mime"] = frame.mime
                break

    def _read_vorbis(self, out: dict) -> None:
        tags = self.audio.tags
        if not tags:
            return
        for field, key in VORBIS_MAP.items():
            values = tags.get(key) or tags.get(key.upper()) or tags.get(key.lower())
            if values:
                out[field] = _first(values) or ""
        # 常见别名兜底
        if not out["date"]:
            out["date"] = _first(tags.get("YEAR")) or ""
        if not out["lyrics"]:
            out["lyrics"] = _first(tags.get("UNSYNCEDLYRICS")) or ""
        if not out["albumartist"]:
            out["albumartist"] = _first(tags.get("ALBUM ARTIST")) or ""
        # 封面
        if isinstance(self.audio, FLAC):
            if self.audio.pictures:
                pic = self.audio.pictures[0]
                out["cover"] = bytes(pic.data) if getattr(self, "_include_cover", True) else _COVER_SENTINEL
                out["cover_mime"] = pic.mime
        else:
            pics = tags.get("metadata_block_picture")
            if pics:
                try:
                    if getattr(self, "_include_cover", True):
                        pic = Picture(base64.b64decode(_first(pics)))
                        out["cover"] = bytes(pic.data)
                        out["cover_mime"] = pic.mime
                    else:
                        out["cover"] = _COVER_SENTINEL
                except Exception as exc:
                    logger.debug("解析 OGG 封面失败: %s", exc)

    def _read_mp4(self, out: dict) -> None:
        tags = self.audio.tags
        if not tags:
            return
        for field, atom in MP4_MAP.items():
            values = tags.get(atom)
            if values:
                out[field] = _first(values) or ""
        trkn = tags.get("trkn")
        if trkn:
            try:
                out["tracknumber"] = str(trkn[0][0]) if trkn[0][0] else ""
                out["tracktotal"] = str(trkn[0][1]) if len(trkn[0]) > 1 and trkn[0][1] else ""
            except Exception:
                pass
        disk = tags.get("disk")
        if disk:
            try:
                out["discnumber"] = str(disk[0][0]) if disk[0][0] else ""
                out["disctotal"] = str(disk[0][1]) if len(disk[0]) > 1 and disk[0][1] else ""
            except Exception:
                pass
        cover = tags.get("covr")
        if cover:
            out["cover"] = bytes(cover[0]) if getattr(self, "_include_cover", True) else _COVER_SENTINEL
            out["cover_mime"] = "image/jpeg" if cover[0].imageformat == MP4Cover.FORMAT_JPEG else "image/png"

    def _read_ape(self, out: dict) -> None:
        tags = self.audio.tags
        if not tags:
            return
        for field, key in APE_MAP.items():
            try:
                value = tags.get(key)
                if value is not None:
                    out[field] = _first(getattr(value, "value", value)) or ""
            except Exception:
                pass
        # 封面
        for key in ("Cover Art (Front)", "Cover Art", "Cover Art (back)"):
            try:
                item = tags.get(key)
                if item is not None:
                    raw = item.value
                    if isinstance(raw, bytes):
                        nul = raw.find(b"\x00")
                        if nul >= 0:
                            raw = raw[nul + 1:] if getattr(self, "_include_cover", True) else b""
                            out["cover"] = raw or _COVER_SENTINEL
                            out["cover_mime"] = "image/jpeg" if raw[:2] == b"\xff\xd8" else "image/png"
                    break
            except Exception:
                pass

    def _read_asf(self, out: dict) -> None:
        tags = self.audio.tags
        if not tags:
            return
        for field, key in ASF_MAP.items():
            try:
                value = tags.get(key)
                if value is not None:
                    out[field] = _first(getattr(value, "value", value)) or ""
            except Exception:
                pass
        try:
            pics = tags.get("WM/Picture")
            if pics:
                data = pics[0].value
                # ASF 封面结构：type(1)+数据长度(4)+mime长度(4)+mime+desc长度(4)+desc+数据
                import struct
                pos = 1
                size = struct.unpack_from("<I", data, pos)[0]; pos += 4
                mlen = struct.unpack_from("<I", data, pos)[0]; pos += 4
                mime = data[pos:pos + mlen].decode("utf-8", "replace"); pos += mlen
                dlen = struct.unpack_from("<I", data, pos)[0]; pos += 4
                pos += dlen
                out["cover"] = bytes(data[pos:pos + size]) if getattr(self, "_include_cover", True) else _COVER_SENTINEL
                out["cover_mime"] = mime
        except Exception as exc:
            logger.debug("解析 WMA 封面失败: %s", exc)

    # ---------- 写入 ----------
    def write(self, tags: dict[str, Any], cover: Optional[tuple[bytes, str]] = None,
              remove_cover: bool = False) -> dict[str, Any]:
        """写入标签。tags 为字段字典，cover 为 (bytes, mime)。"""
        updates = {k: _clean(v) for k, v in tags.items() if k in TEXT_FIELDS}
        if self.family == "id3":
            self._write_id3(updates, cover, remove_cover)
        elif self.family == "vorbis":
            self._write_vorbis(updates, cover, remove_cover)
        elif self.family == "mp4":
            self._write_mp4(updates, cover, remove_cover)
        elif self.family == "ape":
            self._write_ape(updates, cover, remove_cover)
        elif self.family == "asf":
            self._write_asf(updates, cover, remove_cover)
        else:
            raise ValueError(f"暂不支持写入该格式: {self.family}")
        self.audio.save()
        return self.read()

    def _write_id3(self, tags: dict, cover, remove_cover: bool) -> None:
        audio = self.audio
        if audio.tags is None:
            audio.add_tags()
        t = audio.tags
        for field, frame_cls in ID3_TEXT_MAP.items():
            value = tags.get(field)
            if value is None:
                continue
            if value:
                t[frame_cls.__name__] = frame_cls(encoding=3, text=[value])
            elif frame_cls.__name__ in t:
                del t[frame_cls.__name__]

        # 曲目/碟号
        if tags.get("tracknumber") is not None:
            num = tags.get("tracknumber") or ""
            total = tags.get("tracktotal") or ""
            text = f"{num}/{total}" if total else num
            if text:
                t["TRCK"] = TRCK(encoding=3, text=[text])
            elif "TRCK" in t:
                del t["TRCK"]
        if tags.get("discnumber") is not None:
            num = tags.get("discnumber") or ""
            total = tags.get("disctotal") or ""
            text = f"{num}/{total}" if total else num
            if text:
                t["TPOS"] = TPOS(encoding=3, text=[text])
            elif "TPOS" in t:
                del t["TPOS"]
        if tags.get("comment") is not None:
            for key in list(t.keys()):
                if key.startswith("COMM"):
                    del t[key]
            if tags["comment"]:
                t["COMM"] = COMM(encoding=3, lang="eng", desc="", text=[tags["comment"]])
        if tags.get("lyrics") is not None:
            for key in list(t.keys()):
                if key.startswith("USLT"):
                    del t[key]
            if tags["lyrics"]:
                t["USLT"] = USLT(encoding=3, lang="eng", desc="", text=tags["lyrics"])
        # 封面
        if remove_cover:
            for key in list(t.keys()):
                if key.startswith("APIC"):
                    del t[key]
        elif cover:
            data, mime = cover
            for key in list(t.keys()):
                if key.startswith("APIC"):
                    del t[key]
            t["APIC"] = APIC(encoding=3, mime=mime, type=3, desc="Front Cover", data=data)

    def _write_vorbis(self, tags: dict, cover, remove_cover: bool) -> None:
        audio = self.audio
        if audio.tags is None:
            audio.add_tags()
        t = audio.tags
        for field, key in VORBIS_MAP.items():
            if field not in tags:
                continue
            value = tags[field]
            if value:
                t[key] = [value]
            elif key in t:
                del t[key]
        if isinstance(audio, FLAC):
            if remove_cover:
                audio.clear_pictures()
            elif cover:
                data, mime = cover
                pic = Picture()
                pic.type = 3
                pic.mime = mime
                pic.desc = "Front Cover"
                pic.data = data
                audio.clear_pictures()
                audio.add_picture(pic)
        else:
            if remove_cover:
                if "metadata_block_picture" in t:
                    del t["metadata_block_picture"]
            elif cover:
                data, mime = cover
                pic = Picture()
                pic.type = 3
                pic.mime = mime
                pic.desc = "Front Cover"
                pic.data = data
                t["metadata_block_picture"] = [base64.b64encode(pic.write()).decode("ascii")]

    def _write_mp4(self, tags: dict, cover, remove_cover: bool) -> None:
        audio = self.audio
        if audio.tags is None:
            audio.add_tags()
        t = audio.tags
        for field, atom in MP4_MAP.items():
            if field not in tags:
                continue
            value = tags[field]
            if value:
                t[atom] = [value]
            elif atom in t:
                del t[atom]
        if tags.get("tracknumber") is not None or tags.get("tracktotal") is not None:
            num = int(tags.get("tracknumber") or 0) or 0
            total = int(tags.get("tracktotal") or 0) or 0
            if num or total:
                t["trkn"] = [(num, total)]
            elif "trkn" in t:
                del t["trkn"]
        if tags.get("discnumber") is not None or tags.get("disctotal") is not None:
            num = int(tags.get("discnumber") or 0) or 0
            total = int(tags.get("disctotal") or 0) or 0
            if num or total:
                t["disk"] = [(num, total)]
            elif "disk" in t:
                del t["disk"]
        if remove_cover:
            if "covr" in t:
                del t["covr"]
        elif cover:
            data, mime = cover
            fmt = MP4Cover.FORMAT_JPEG if "jpeg" in mime or "jpg" in mime else MP4Cover.FORMAT_PNG
            t["covr"] = [MP4Cover(data, imageformat=fmt)]

    def _write_ape(self, tags: dict, cover, remove_cover: bool) -> None:
        audio = self.audio
        if audio.tags is None:
            audio.add_tags()
        t = audio.tags
        for field, key in APE_MAP.items():
            if field not in tags:
                continue
            value = tags[field]
            if value:
                t[key] = APEValue(value, TEXT)
            elif key in t:
                del t[key]
        if remove_cover:
            for key in ("Cover Art (Front)", "Cover Art"):
                if key in t:
                    del t[key]
        elif cover:
            data, mime = cover
            t["Cover Art (Front)"] = APEValue(b"cover" + b"\x00" + data, BINARY)

    def _write_asf(self, tags: dict, cover, remove_cover: bool) -> None:
        audio = self.audio
        if audio.tags is None:
            audio.add_tags()
        t = audio.tags
        for field, key in ASF_MAP.items():
            if field not in tags:
                continue
            value = tags[field]
            if value:
                try:
                    t[key] = [value]
                except Exception:
                    pass
            elif key in t:
                del t[key]
        # 封面写入较复杂，尽力而为
        if cover:
            try:
                import struct
                from mutagen.asf import ASFByteArrayAttribute
                data, mime = cover
                mime_b = mime.encode("utf-8")
                blob = (b"\x03" + struct.pack("<I", len(data)) +
                        struct.pack("<I", len(mime_b)) + mime_b +
                        struct.pack("<I", 0) + data)
                t["WM/Picture"] = [ASFByteArrayAttribute(blob)]
            except Exception as exc:
                logger.warning("写入 WMA 封面失败: %s", exc)

    # ---------- 封面辅助 ----------
    def get_cover(self) -> Optional[tuple[bytes, str]]:
        data = self.read()
        if data.get("cover"):
            return data["cover"], data.get("cover_mime") or "image/jpeg"
        return None

    @staticmethod
    def guess_mime(data: bytes) -> str:
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return "image/png"
        if data[:3] == b"\xff\xd8\xff":
            return "image/jpeg"
        if data[:6] in (b"GIF87a", b"GIF89a"):
            return "image/gif"
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return "image/webp"
        return "image/jpeg"


def read_tags(path: str | Path, include_cover: bool = True) -> dict[str, Any]:
    """读取音频标签的便捷函数；include_cover=False 时只判断封面是否存在"""
    return AudioMetadata(path).read(include_cover=include_cover)


def write_tags(path: str | Path, tags: dict[str, Any],
               cover: Optional[tuple[bytes, str]] = None,
               remove_cover: bool = False) -> dict[str, Any]:
    """写入音频标签的便捷函数"""
    return AudioMetadata(path).write(tags, cover, remove_cover)
