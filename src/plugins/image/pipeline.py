"""图片编辑流水线：下载 → 解码 → 对称 → 压缩 → 审核 → 扣费。

本模块只负责编排与计费，不发送最终消息：指令层根据 EditOutcome 决定发送
图片还是提示文案，并在图片发送失败时退回本次消耗。
"""

import asyncio
from dataclasses import dataclass
from typing import Literal

from nonebot import logger
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent

from src.plugins._shared.services import (
    ImageModerationService,
    ModerationUnavailableError,
    require_service,
)
from src.plugins.image import texts
from src.plugins.image.config import MODERATION_SCENE, SETTINGS
from src.plugins.image.errors import ImageEditError
from src.plugins.image.processing import (
    SymmetryRequest,
    apply_symmetry,
    cost_of,
    download_image,
    fit_budget,
    prepare_image,
    resolve_image_ref,
)
from src.plugins.image.storage import spend_credits

# 审核服务在插件加载期已由 require("moderation") 保证注册
_moderation = require_service(ImageModerationService)

# 流水线兜底异常：单个请求的未知错误只影响本次编辑
_UNEXPECTED_ERRORS = (Exception,)


@dataclass(frozen=True)
class EditOutcome:
    """一次编辑的结果（由指令层负责发送）。"""

    kind: Literal["image", "text"]
    """image：发送图片；text：发送提示文案。"""

    image: bytes | None = None
    """成功时的图片字节。"""

    text: str = ""
    """提示文案（失败、审核拦截或余额不足）。"""

    cost: int = 0
    """本次实际消耗的 credits（未扣费时为 0）。"""

    charged: bool = False
    """是否已经扣费（图片发送失败时据此退回）。"""

    width: int = 0
    """成功图片的宽度。"""

    height: int = 0
    """成功图片的高度。"""

    image_format: str = ""
    """成功图片的格式（PNG / JPEG）。"""


async def run_edit(
    bot: Bot, event: GroupMessageEvent, request: SymmetryRequest
) -> EditOutcome:
    """执行一次图片编辑：失败时返回可直接发送的提示，不抛预期异常。"""
    try:
        ref = await resolve_image_ref(bot, event)
        source = await download_image(bot, ref)
        prepared = await asyncio.to_thread(prepare_image, source)
        processed = await asyncio.to_thread(apply_symmetry, prepared, request)
        encoded = await asyncio.to_thread(
            fit_budget,
            processed,
            has_alpha=prepared.has_alpha,
            quality=SETTINGS.jpeg_quality,
            budget=request.budget,
        )
        # 审核与扣费只需要最终字节；尽早释放下载原图、解码图与对称画布，
        # 避免大对象一直占内存到审核（最长 15 秒）结束。
        original_width = prepared.original_width
        original_height = prepared.original_height
        source_size = len(source)
        del processed, prepared, source
        result = await _moderation.check_image(encoded.data, scene=MODERATION_SCENE)
        cost = cost_of(encoded.data)
        spent = await spend_credits(event.group_id, event.user_id, cost)
    except ModerationUnavailableError as exc:
        logger.warning(
            f"图片审核不可用（群 {event.group_id} 成员 {event.user_id}）：{exc}"
        )
        return EditOutcome(kind="text", text=texts.MODERATION_UNAVAILABLE)
    except ImageEditError as exc:
        logger.info(f"图片编辑失败（群 {event.group_id} 成员 {event.user_id}）：{exc}")
        return EditOutcome(kind="text", text=str(exc))
    except _UNEXPECTED_ERRORS as exc:
        logger.error(
            f"图片编辑出现未预期错误（群 {event.group_id} 成员 "
            f"{event.user_id}）：{exc!r}"
        )
        return EditOutcome(kind="text", text=texts.PROCESS_FAILED)

    if not spent:
        logger.warning(
            f"图片扣费失败（群 {event.group_id} 成员 {event.user_id}，"
            f"需要 {cost} credits）"
        )
        return EditOutcome(kind="text", text=texts.SPEND_FAILED)

    if not result.allowed:
        logger.info(
            f"图片未通过审核（群 {event.group_id} 成员 {event.user_id}，"
            f"类别：{'、'.join(result.categories) or '未给出'}，"
            f"理由：{result.reason or '未给出'}），消耗 {cost} credits"
        )
        return EditOutcome(
            kind="text",
            text=texts.blocked(cost, result.categories, result.reason),
            cost=cost,
            charged=True,
        )

    logger.info(
        f"图片编辑完成（群 {event.group_id} 成员 {event.user_id}）："
        f"{original_width}x{original_height} / {source_size} 字节"
        f" -> {encoded.width}x{encoded.height} / {len(encoded.data)} 字节，"
        f"格式 {encoded.image_format}，消耗 {cost} credits"
    )
    return EditOutcome(
        kind="image",
        image=encoded.data,
        cost=cost,
        charged=True,
        width=encoded.width,
        height=encoded.height,
        image_format=encoded.image_format,
    )
