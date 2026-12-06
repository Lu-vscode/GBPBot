"""解析被引用的消息并下载其中第一张图片。

优先使用图片段的 HTTP(S) URL；没有 URL 时尝试协议端的 get_image 返回
本地路径（NapCat 在 Docker 中时宿主通常不可读，按下载失败处理）。
"""

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import urlparse

import httpx
from nonebot import logger
from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment
from nonebot.adapters.onebot.v11.exception import ActionFailed, NetworkError

from src.plugins.image import texts
from src.plugins.image.config import SETTINGS, Settings
from src.plugins.image.errors import DownloadError, ImageEditError, ImageTooLargeError

# get_msg 返回的消息可能是段数组或 CQ 码字符串


@dataclass(frozen=True)
class ImageRef:
    """被引用消息中的一张图片（URL 与协议端文件标识至少有一个）。"""

    url: str | None
    """图片的 HTTP(S) URL（优先使用）。"""

    file: str | None
    """协议端文件标识（没有 URL 时用于 get_image 兜底）。"""


def _image_ref(message: Message) -> ImageRef | None:
    """取消息中的第一张图片；没有图片段时返回 None。"""
    for segment in message:
        if segment.type != "image":
            continue
        url = str(segment.data.get("url") or "").strip() or None
        file = str(segment.data.get("file") or "").strip() or None
        return ImageRef(url=url, file=file)
    return None


def _parse_raw_message(raw: Any) -> Message | None:
    """把 get_msg 返回的原始消息解析为 Message。"""
    if isinstance(raw, str):
        return Message(raw)
    if isinstance(raw, list):
        segments = [
            MessageSegment(**segment) for segment in raw if isinstance(segment, dict)
        ]
        return Message(segments)
    return None


def _find_reply_id(message: Message) -> int | None:
    """从消息段中提取引用消息 ID。"""
    for segment in message:
        if segment.type != "reply":
            continue
        reply_id = str(segment.data.get("id", "")).strip()
        if reply_id.isdigit():
            return int(reply_id)
    return None


async def _quoted_message(bot: Bot, message: Message) -> Message | None:
    """返回被引用的消息；没有引用或拉取失败时返回 None。

    优先使用适配器已解析的 event.reply；缺失时按 reply 段重新 get_msg，
    与 react.py 的引用补偿逻辑一致。
    """
    reply_id = _find_reply_id(message)
    if reply_id is None:
        return None
    try:
        info = await bot.call_api("get_msg", message_id=reply_id)
    except (ActionFailed, NetworkError) as exc:
        logger.debug(f"获取被引用消息失败：{exc}")
        return None
    return _parse_raw_message((info or {}).get("message"))


async def resolve_image_ref(bot: Bot, event: Any) -> ImageRef:
    """解析被引用消息中的第一张图片。

    异常:
        ImageEditError: 没有引用消息或引用消息中没有图片。
    """
    reply = getattr(event, "reply", None)
    message = getattr(reply, "message", None) if reply is not None else None
    if not message:
        message = await _quoted_message(bot, event.message)
    if not message:
        raise ImageEditError(texts.NO_REPLY)
    ref = _image_ref(message)
    if ref is None:
        raise ImageEditError(texts.NO_IMAGE)
    return ref


def _is_http_url(url: str) -> bool:
    """只允许 http/https 图片地址。"""
    return urlparse(url).scheme in {"http", "https"}


def _raise_download_failed() -> NoReturn:
    """抛出下载失败的预期异常。"""
    raise DownloadError(texts.DOWNLOAD_FAILED)


def _raise_too_large(max_bytes: int) -> NoReturn:
    """抛出超过下载字节上限的预期异常。"""
    raise ImageTooLargeError(texts.image_too_large(max_bytes))


def _read_file(path: Path, max_bytes: int) -> bytes:
    """在作线程中读取协议端返回的本地图片路径。"""
    if not path.is_file():
        logger.debug(f"协议端图片路径在宿主不可读：{path}")
        _raise_download_failed()
    if path.stat().st_size > max_bytes:
        _raise_too_large(max_bytes)
    return path.read_bytes()


async def _download_url(url: str, max_bytes: int, timeout_seconds: int) -> bytes:
    """流式下载 URL，超过字节上限立即中止。"""
    try:
        async with (
            httpx.AsyncClient(
                follow_redirects=True, timeout=httpx.Timeout(timeout_seconds)
            ) as client,
            client.stream("GET", url) as response,
        ):
            response.raise_for_status()
            length = response.headers.get("Content-Length", "")
            if length.isdigit() and int(length) > max_bytes:
                _raise_too_large(max_bytes)
            chunks = bytearray()
            async for chunk in response.aiter_bytes():
                chunks.extend(chunk)
                if len(chunks) > max_bytes:
                    _raise_too_large(max_bytes)
            if not chunks:
                _raise_download_failed()
            return bytes(chunks)
    except (ImageTooLargeError, DownloadError):
        raise
    except (httpx.HTTPError, OSError) as exc:
        logger.warning(f"下载图片失败（{url[:120]}）：{exc}")
        _raise_download_failed()


async def _read_protocol_file(bot: Bot, file: str, max_bytes: int) -> bytes:
    """尝试读取协议端 get_image 返回的本地路径（容器外通常不可读）。"""
    try:
        info = await bot.call_api("get_image", file=file)
    except (ActionFailed, NetworkError) as exc:
        logger.debug(f"协议端 get_image 失败：{exc}")
        _raise_download_failed()
    path_text = str((info or {}).get("file") or "").strip()
    if not path_text:
        _raise_download_failed()
    path = Path(path_text)
    try:
        data = await asyncio.to_thread(_read_file, path, max_bytes)
    except (ImageTooLargeError, DownloadError):
        raise
    except OSError as exc:
        logger.debug(f"读取协议端图片失败（{path}）：{exc}")
        _raise_download_failed()
    if not data:
        _raise_download_failed()
    return data


async def download_image(
    bot: Bot,
    ref: ImageRef,
    settings: Settings = SETTINGS,
) -> bytes:
    """下载图片字节；优先 URL，其次协议端文件兜底。

    异常:
        DownloadError: 下载失败。
        ImageTooLargeError: 超过 IMAGE_MAX_DOWNLOAD_BYTES。
    """
    if ref.url and _is_http_url(ref.url):
        return await _download_url(
            ref.url, settings.max_download_bytes, settings.download_timeout
        )
    if ref.file:
        return await _read_protocol_file(bot, ref.file, settings.max_download_bytes)
    raise DownloadError(texts.DOWNLOAD_FAILED)
