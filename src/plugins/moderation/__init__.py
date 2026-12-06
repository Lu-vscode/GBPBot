"""内容审核插件（主模块）。

经 httpx 直连 OpenAI 兼容接口调用大模型（默认 qwen3.7-flash），按 QQ
平台的内容安全规范判定一段纯文本或一张图片是否放行，并经跨插件服务
注册中心（见 _shared/services/）对外提供 TextModerationService 与
ImageModerationService，供其它插件在发送、展示或落盘内容前调用。本插件
不监听事件、不含用户指令，审核标准与类别见 prompt.py（文本与图片各一套）。

本模块只负责插件元数据、配置注入、服务注册、启动日志与连接池回收：

- config.py：配置模型与解析结果（MODERATION_* 变量）；
- prompt.py：审核标准（违规类别）与系统提示词；
- parsing.py：解析模型输出的 JSON；
- client.py：按 OpenAI 兼容协议请求模型的 HTTP 客户端；
- service.py：审核服务实现（超时、结果缓存与并发限流）。
"""

from nonebot import get_driver, logger
from nonebot.plugin import PluginMetadata

from src.plugins._shared.services import (
    ImageModerationService,
    TextModerationService,
    register_service,
)
from src.plugins.moderation.config import SETTINGS
from src.plugins.moderation.service import moderation_service

__plugin_meta__ = PluginMetadata(
    name="内容审核",
    description="调用大模型按 QQ 内容规范审核纯文本与图片，经跨插件服务提供给其它插件",
    usage=(
        '不提供用户指令；其它插件 require("moderation") 后经 '
        "TextModerationService.check_text / ImageModerationService.check_image 调用"
    ),
    type="application",
    supported_adapters={"~onebot.v11"},
)

register_service(TextModerationService, moderation_service)
register_service(ImageModerationService, moderation_service)

if not moderation_service.available:
    logger.warning(
        "内容审核未配置模型接口（MODERATION_BASE_URL、MODERATION_API_KEY），"
        "调用方会收到审核不可用"
    )

logger.info(
    f"内容审核已启用，文本模型 {SETTINGS.model}（超时 {SETTINGS.timeout} 秒），"
    f"图片模型 {SETTINGS.image_model}（超时 {SETTINGS.image_timeout} 秒，"
    f"上限 {SETTINGS.image_max_bytes / 1024 / 1024:.1f} MiB），"
    f"缓存 {SETTINGS.cache_size} 条 / {SETTINGS.cache_ttl} 秒，"
    f"并发上限 {SETTINGS.concurrency}"
    f"{'，已关闭思考模式' if SETTINGS.disable_thinking else ''}"
)


@get_driver().on_shutdown
async def _close_moderation_client() -> None:
    """进程退出前关闭审核用的 HTTP 连接池。"""
    await moderation_service.close()
