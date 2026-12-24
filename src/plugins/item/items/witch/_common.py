"""魔女组内共享的常量与操作辅助（不注册道具）。

本模块以下划线开头，组入口的自动发现会跳过它；组内各魔女模块统一从这里
引用 613 魔女化的编号、魔女因子层数读取/校验、诅咒发放与决斗消息发送，
避免后续拓展到多位魔女时重复实现。
"""

from nonebot import get_bots, logger
from nonebot.adapters.onebot.v11 import Bot

from src.plugins._shared.onebot import send_group_text
from src.plugins._shared.services import DuelEvent
from src.plugins.item.core import (
    FACTOR_STATE,
    ItemUseContext,
    Quality,
    acquire_curse,
    get_item,
    get_state,
)

# 613 魔女化：魔女因子的唯一来源（道具编号）
FACTOR_CURSE_ID = "613"


async def factor_layers(group_id: int, user_id: int) -> int:
    """返回成员当前的“魔女因子”层数（未持有视为 0 层）。"""
    factor = await get_state(group_id, user_id, FACTOR_STATE)
    return factor.data.layers if factor is not None else 0


async def require_factor(context: ItemUseContext) -> str | None:
    """使用前校验：必须持有活跃的“魔女因子”；返回错误文案时不消耗。"""
    if await factor_layers(context.group_id, context.user_id) < 1:
        return f"体内没有活跃的“魔女因子”，无法使用 {context.item.label}。"
    return None


async def acquire_factor_curse(
    bot: Bot,
    group_id: int,
    user_id: int,
    name: str,
    *,
    source: str,
) -> None:
    """按黑色诅咒获得流程向成员发放一件 613 魔女化。"""
    curse = get_item(FACTOR_CURSE_ID)
    if curse is None or curse.quality is not Quality.BLACK_CURSE:
        logger.error(
            f"{source}：道具 {FACTOR_CURSE_ID} 缺失或不是黑色诅咒，"
            f"本次未发放（群 {group_id}，成员 {user_id}）"
        )
        return
    await acquire_curse(bot, group_id, user_id, name, curse)


async def send_duel_text(event: DuelEvent, text: str, *, source: str) -> None:
    """向决斗所在群发送道具消息（机器人离线或发送失败仅记录日志）。"""
    bot = get_bots().get(str(event.bot_self_id))
    if not isinstance(bot, Bot):
        logger.warning(
            f"{source}消息未发送：机器人 {event.bot_self_id} 不在线"
            f"（群 {event.group_id}）"
        )
        return
    await send_group_text(bot, event.group_id, text, label="道具消息")
