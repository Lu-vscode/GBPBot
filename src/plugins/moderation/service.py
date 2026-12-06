"""内容审核服务的实现（契约见 _shared/services/moderation.py）。

审核经 client.py 直连 OpenAI 兼容接口完成，并按插件配置做结果缓存与并发
限流：文本按正文（含场景）缓存，图片按原始字节摘要（含场景）缓存，两者
共用同一份缓存容量与有效期。审核不携带任何对话上下文，同一内容无论何时
送审都得到同一份提示词（温度固定为 0），结果可缓存、可复现。

文本与图片共用同一个连接池与信号量，避免图片请求把并发额度全部占满；
图片超时单独配置（MODERATION_IMAGE_TIMEOUT），因为编码与上传更慢。
"""

import asyncio
import hashlib
import time
from base64 import b64encode
from dataclasses import dataclass

from nonebot import logger

from src.plugins._shared.services import (
    ModerationResult,
    ModerationUnavailableError,
)
from src.plugins.moderation.client import ChatClient
from src.plugins.moderation.config import SETTINGS, Settings
from src.plugins.moderation.parsing import parse_result
from src.plugins.moderation.prompt import (
    IMAGE_CATEGORIES,
    build_image_content,
    build_user_content,
)

PREVIEW_LENGTH = 60
"""拦截日志中保留的文本长度（超出部分截断）。"""

_IMAGE_SIGNATURES: tuple[tuple[bytes, str], ...] = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"BM", "image/bmp"),
)
"""按文件头识别的图片格式与前缀（WebP 结构特殊，单独判断）。"""

_SUPPORTED_FORMATS = "PNG、JPEG、GIF、WebP、BMP"
"""支持送审的图片格式（用于异常文案）。"""


@dataclass(frozen=True)
class _CacheEntry:
    """一条审核缓存：过期时刻（time.monotonic 时间轴）与结果。"""

    expires_at: float
    result: ModerationResult


def _prepare(text: str, max_chars: int) -> str:
    """规范化送审文本：去首尾空白，超长时截断。"""
    return text.strip()[:max_chars]


def _cache_key(content: str, scene: str) -> str:
    """按场景与正文生成缓存键（正文可能很长，用摘要作键）。"""
    return hashlib.sha256(f"{scene}\x00{content}".encode()).hexdigest()


def _preview(content: str) -> str:
    """返回用于日志的文本预览（超长时截断并加省略号）。"""
    if len(content) <= PREVIEW_LENGTH:
        return content.replace("\n", " ")
    return content[:PREVIEW_LENGTH].replace("\n", " ") + "…"


def _detect_mime(image: bytes) -> str | None:
    """按文件头识别图片格式，无法识别时返回 None。"""
    for signature, mime in _IMAGE_SIGNATURES:
        if image.startswith(signature):
            return mime
    if image[:4] == b"RIFF" and image[8:12] == b"WEBP":
        return "image/webp"
    return None


def _data_url(image: bytes, mime: str) -> str:
    """把图片编码为 OpenAI 兼容接口接受的内联 data URL。"""
    return f"data:{mime};base64,{b64encode(image).decode('ascii')}"


def _image_cache_key(image: bytes, scene: str) -> str:
    """按场景与图片摘要生成缓存键（不把整张图片放进键里）。"""
    return _cache_key(hashlib.sha256(image).hexdigest(), f"image\x00{scene}")


class _ModerationService:
    """内容审核服务的实现：同时满足文本与图片两份契约。"""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = ChatClient(settings)
        self._semaphore = asyncio.Semaphore(settings.concurrency)
        self._cache: dict[str, _CacheEntry] = {}

    @property
    def available(self) -> bool:
        """模型接口是否已配置（未配置时每次审核都会报不可用）。"""
        return self._client.configured

    async def close(self) -> None:
        """关闭模型接口连接池（进程退出时调用）。"""
        await self._client.close()

    async def check_text(self, text: str, *, scene: str = "") -> ModerationResult:
        """审核一段纯文本，返回是否放行（空文本直接放行，不请求模型）。"""
        content = _prepare(text, self._settings.max_chars)
        if not content:
            return ModerationResult(allowed=True)
        key = _cache_key(content, scene)
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        result = await self._audit(content, scene)
        self._cache_put(key, result)
        return result

    async def check_image(self, image: bytes, *, scene: str = "") -> ModerationResult:
        """审核一张图片，返回是否放行（空数据直接放行，不请求模型）。

        异常:
            ModerationUnavailableError: 格式不受支持、超出大小上限，或模型
                接口不可用。
        """
        if not image:
            return ModerationResult(allowed=True)
        mime = _detect_mime(image)
        if mime is None:
            message = f"图片内容审核只支持 {_SUPPORTED_FORMATS} 格式"
            raise ModerationUnavailableError(message)
        limit = self._settings.image_max_bytes
        if len(image) > limit:
            message = (
                f"图片内容审核超出大小上限（{len(image)} 字节 > {limit} 字节，"
                "MODERATION_IMAGE_MAX_BYTES 可调）"
            )
            raise ModerationUnavailableError(message)
        key = _image_cache_key(image, scene)
        cached = self._cache_get(key)
        if cached is not None:
            return cached
        result = await self._audit_image(image, mime, scene)
        self._cache_put(key, result)
        return result

    async def _audit(self, content: str, scene: str) -> ModerationResult:
        """请求模型并解析文本审核结果，拦截时记录日志。"""
        timeout = self._settings.timeout
        raw = await self._ask(
            build_user_content(content, scene),
            model=self._settings.model,
            timeout_seconds=timeout,
            timeout_hint=(
                f"内容审核超时（{timeout} 秒，含排队等待；"
                "MODERATION_TIMEOUT 或 MODERATION_CONCURRENCY 可调）"
            ),
        )
        result = parse_result(raw)
        if not result.allowed:
            logger.info(
                f"内容审核拦截（类别：{'、'.join(result.categories) or '未给出'}，"
                f"理由：{result.reason or '未给出'}）：{_preview(content)}"
            )
        return result

    async def _audit_image(
        self, image: bytes, mime: str, scene: str
    ) -> ModerationResult:
        """请求模型并解析图片审核结果，拦截时记录日志。"""
        timeout = self._settings.image_timeout
        raw = await self._ask(
            build_image_content(_data_url(image, mime), scene),
            model=self._settings.image_model,
            timeout_seconds=timeout,
            timeout_hint=(
                f"图片内容审核超时（{timeout} 秒，含排队等待；"
                "MODERATION_IMAGE_TIMEOUT 或 MODERATION_CONCURRENCY 可调）"
            ),
        )
        result = parse_result(raw, categories=IMAGE_CATEGORIES)
        if not result.allowed:
            scene_text = f"，场景：{scene}" if scene else ""
            logger.info(
                f"图片内容审核拦截（类别：{'、'.join(result.categories) or '未给出'}，"
                f"理由：{result.reason or '未给出'}）：{mime}，{len(image)} 字节"
                f"{scene_text}"
            )
        return result

    async def _ask(
        self,
        user_content: str | list[dict[str, object]],
        *,
        model: str,
        timeout_seconds: int,
        timeout_hint: str,
    ) -> str:
        """请求模型返回原始输出。

        参数:
            user_content: 文本字符串或图片的多模态片段列表。
            model: 本次请求使用的模型名。
            timeout_seconds: 单次请求的超时秒数（含排队等待）。
            timeout_hint: 超时时抛出的异常文案。

        异常:
            ModerationUnavailableError: 超时、接口异常或返回为空。
        """
        try:
            async with self._semaphore:
                raw = await asyncio.wait_for(
                    self._client.complete(user_content, model=model),
                    timeout=timeout_seconds,
                )
        except TimeoutError as exc:
            raise ModerationUnavailableError(timeout_hint) from exc
        if not raw.strip():
            message = "内容审核接口返回为空"
            raise ModerationUnavailableError(message)
        return raw

    def _cache_get(self, key: str) -> ModerationResult | None:
        """读取缓存，过期或未命中时返回 None；命中时刷新其最近使用顺序。"""
        entry = self._cache.get(key)
        if entry is None:
            return None
        if entry.expires_at <= time.monotonic():
            self._cache.pop(key, None)
            return None
        self._cache[key] = self._cache.pop(key)
        return entry.result

    def _cache_put(self, key: str, result: ModerationResult) -> None:
        """写入缓存；缓存已满时先丢弃最久未使用的条目。"""
        if self._settings.cache_ttl <= 0:
            return
        if key not in self._cache and len(self._cache) >= self._settings.cache_size:
            oldest = next(iter(self._cache), None)
            if oldest is not None:
                self._cache.pop(oldest, None)
        expires_at = time.monotonic() + self._settings.cache_ttl
        self._cache[key] = _CacheEntry(expires_at=expires_at, result=result)


moderation_service = _ModerationService(SETTINGS)
"""审核服务实例：插件加载时以文本、图片两份契约分别注册到注册中心。"""
