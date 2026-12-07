"""图片编辑插件的配置模型与解析结果。

可在 `.env.{environment}` 文件中通过 `IMAGE_*` 系列变量配置，缺失或为空时
使用默认值。plugin_config 在导入时读取一次，解析结果集中在 SETTINGS。
"""

from dataclasses import dataclass
from typing import Any

from nonebot import get_plugin_config, logger
from pydantic import BaseModel

DEFAULT_BUDGET = 10
"""credits 预算默认值（含基础费用）。"""

MAX_BUDGET = 100
"""credits 预算上限（含 6 credits 基础费用；剩余的 94 credits 对应图片大小，
约 9.2 MiB，仍在 moderation 默认 10 MiB 上限内）。"""

DEFAULT_MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024
"""单张图片下载字节上限默认值（20 MiB）。"""

DEFAULT_MAX_INPUT_PIXELS = 16_000_000
"""解码后输入图片的像素上限默认值（超过则先等比缩小）。"""

DEFAULT_MAX_OUTPUT_PIXELS = 24_000_000
"""对称结果的像素上限默认值。"""

DEFAULT_DOWNLOAD_TIMEOUT = 15
"""下载超时秒数默认值。"""

DEFAULT_JPEG_QUALITY = 85
"""JPEG 输出质量默认值。"""

MAX_JPEG_QUALITY = 95
"""JPEG 输出质量上限。"""

DEFAULT_MAX_CONCURRENCY = 3
"""图片编辑并发的硬上限默认值。"""

DEFAULT_MEMORY_RESERVE_MB = 256
"""为系统、QQ 与机器人预留的内存默认值（MB）。"""

DEFAULT_MEMORY_PER_TASK_MB = 384
"""单个编辑任务的内存估算默认值（MB）。"""

DEFAULT_MEMORY_WAIT_TIMEOUT = 15
"""内存不足时等待槽位的最长秒数默认值。"""

CREDIT_BYTES = 100 * 1024
"""1 credit 对应的字节数（100 KiB）。"""

CREDIT_SURCHARGE = 6
"""每次图片编辑在按图片大小计费之外另收的 credits（基础费用）。"""

MIN_CREDITS_COST = CREDIT_SURCHARGE + 1
"""一次图片编辑的最低 credits 消耗（最小图片的 1 credit + 基础费用），
同时也是 credits 预算的下限。"""

MEMORY_CHECK_INTERVAL = 1.0
"""等待内存槽时重新读取系统可用内存的间隔（秒）。"""

MAX_OUTPUT_DIMENSION = 65_500
"""输出图片单边像素上限（JPEG 编码上限为 65535）。"""

MODERATION_SCENE = "图片对称"
"""送审场景说明（参与审核缓存键）。"""


class Config(BaseModel):
    """图片编辑插件配置。"""

    image_default_budget: Any = None
    """未指定预算时的默认值（7~100，预算包含 6 credits 基础费用），默认 10。"""

    image_max_download_bytes: Any = None
    """单张图片下载字节上限（正整数），默认 20 MiB。"""

    image_max_input_pixels: Any = None
    """解码后输入图片像素上限（正整数），默认 16 MP，超过则先缩小。"""

    image_max_output_pixels: Any = None
    """对称结果像素上限（正整数），默认 24 MP。"""

    image_download_timeout: Any = None
    """下载超时秒数（正整数），默认 15。"""

    image_jpeg_quality: Any = None
    """JPEG 输出质量（1~95），默认 85。"""

    image_max_concurrency: Any = None
    """图片编辑并发的硬上限（正整数），默认 3。"""

    image_memory_reserve_mb: Any = None
    """为系统/QQ/机器人预留的内存（正整数，MB），默认 256。"""

    image_memory_per_task_mb: Any = None
    """单个编辑任务的内存估算（正整数，MB），默认 384。"""

    image_memory_wait_timeout: Any = None
    """内存不足时等待槽位的最长秒数（正整数），默认 15。"""


plugin_config = get_plugin_config(Config)


@dataclass(frozen=True)
class Settings:
    """解析后的图片编辑配置。"""

    default_budget: int
    """未指定预算时的默认值。"""

    max_download_bytes: int
    """单张图片下载字节上限。"""

    max_input_pixels: int
    """输入图片像素上限（超过则先等比缩小）。"""

    max_output_pixels: int
    """对称结果像素上限。"""

    download_timeout: int
    """下载超时秒数。"""

    jpeg_quality: int
    """JPEG 输出质量。"""

    max_concurrency: int
    """图片编辑并发的硬上限。"""

    memory_reserve_mb: int
    """为系统/QQ/机器人预留的内存（MB）。"""

    memory_per_task_mb: int
    """单个编辑任务的内存估算（MB）。"""

    memory_wait_timeout: int
    """内存不足时等待槽位的最长秒数。"""


def _positive_int_or_default(name: str, value: Any, default: int) -> int:
    """把配置项转换为正整数；缺失/为空用默认值，无效值告警后用默认值。"""
    if value is None:
        return default
    text = str(value).strip()
    if not text:
        return default
    try:
        number = int(text)
    except ValueError:
        number = 0
    if number > 0:
        return number
    logger.warning(
        f"图片编辑配置 {name}={value!r} 无效（需为正整数），已使用默认值 {default}"
    )
    return default


def _budget_or_default(value: Any) -> int:
    """解析默认预算：必须是 7~100 的整数，无效时告警并用 10。"""
    if value is None:
        return DEFAULT_BUDGET
    text = str(value).strip()
    if not text:
        return DEFAULT_BUDGET
    try:
        number = int(text)
    except ValueError:
        number = 0
    if MIN_CREDITS_COST <= number <= MAX_BUDGET:
        return number
    logger.warning(
        f"图片编辑配置 IMAGE_DEFAULT_BUDGET={value!r} 无效"
        f"（需为 {MIN_CREDITS_COST}~{MAX_BUDGET} 的整数），"
        f"已使用默认值 {DEFAULT_BUDGET}"
    )
    return DEFAULT_BUDGET


def _quality_or_default(value: Any) -> int:
    """解析 JPEG 质量：必须是 1~95 的整数，无效时告警并用 85。"""
    if value is None:
        return DEFAULT_JPEG_QUALITY
    text = str(value).strip()
    if not text:
        return DEFAULT_JPEG_QUALITY
    try:
        number = int(text)
    except ValueError:
        number = 0
    if 1 <= number <= MAX_JPEG_QUALITY:
        return number
    logger.warning(
        f"图片编辑配置 IMAGE_JPEG_QUALITY={value!r} 无效"
        f"（需为 1~{MAX_JPEG_QUALITY} 的整数），已使用默认值 {DEFAULT_JPEG_QUALITY}"
    )
    return DEFAULT_JPEG_QUALITY


SETTINGS = Settings(
    default_budget=_budget_or_default(plugin_config.image_default_budget),
    max_download_bytes=_positive_int_or_default(
        "IMAGE_MAX_DOWNLOAD_BYTES",
        plugin_config.image_max_download_bytes,
        DEFAULT_MAX_DOWNLOAD_BYTES,
    ),
    max_input_pixels=_positive_int_or_default(
        "IMAGE_MAX_INPUT_PIXELS",
        plugin_config.image_max_input_pixels,
        DEFAULT_MAX_INPUT_PIXELS,
    ),
    max_output_pixels=_positive_int_or_default(
        "IMAGE_MAX_OUTPUT_PIXELS",
        plugin_config.image_max_output_pixels,
        DEFAULT_MAX_OUTPUT_PIXELS,
    ),
    download_timeout=_positive_int_or_default(
        "IMAGE_DOWNLOAD_TIMEOUT",
        plugin_config.image_download_timeout,
        DEFAULT_DOWNLOAD_TIMEOUT,
    ),
    jpeg_quality=_quality_or_default(plugin_config.image_jpeg_quality),
    max_concurrency=_positive_int_or_default(
        "IMAGE_MAX_CONCURRENCY",
        plugin_config.image_max_concurrency,
        DEFAULT_MAX_CONCURRENCY,
    ),
    memory_reserve_mb=_positive_int_or_default(
        "IMAGE_MEMORY_RESERVE_MB",
        plugin_config.image_memory_reserve_mb,
        DEFAULT_MEMORY_RESERVE_MB,
    ),
    memory_per_task_mb=_positive_int_or_default(
        "IMAGE_MEMORY_PER_TASK_MB",
        plugin_config.image_memory_per_task_mb,
        DEFAULT_MEMORY_PER_TASK_MB,
    ),
    memory_wait_timeout=_positive_int_or_default(
        "IMAGE_MEMORY_WAIT_TIMEOUT",
        plugin_config.image_memory_wait_timeout,
        DEFAULT_MEMORY_WAIT_TIMEOUT,
    ),
)
