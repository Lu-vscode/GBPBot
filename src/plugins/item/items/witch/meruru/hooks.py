"""670 冰上梅露露的诅咒拦截与失去钩子。"""

from nonebot import get_bots, logger
from nonebot.adapters.onebot.v11 import Bot

from src.plugins._shared.onebot import member_display_name, send_group_text
from src.plugins.item.core import (
    FACTOR_LAYER_LIMIT,
    ItemUseContext,
    Quality,
    StateData,
    add_curse_interceptor,
    add_item_loss_hook,
    get_state,
    set_state,
    update_state,
)
from src.plugins.item.items.witch._common import (
    acquire_factor_curse,
    factor_layers,
)
from src.plugins.item.items.witch.meruru.states import (
    ABANDONED_DURATION_SECONDS,
    ABANDONED_LABEL,
    ABANDONED_STATE,
    ITEM_ID,
    MERURU_STATE,
    SELF_CONSUMING,
    STATE_LABEL,
    WITCH_CURSE_ID,
)


def _online_bot() -> Bot | None:
    """返回当前在线的机器人实例，没有可用实例时返回 None。"""
    bot = next(iter(get_bots().values()), None)
    return bot if isinstance(bot, Bot) else None


async def _intercept_factor_overflow(context: ItemUseContext) -> bool:
    """黑色诅咒拦截：持有“冰上梅露露”时抵消第 14 层“魔女因子”。

    仅在获得 613 魔女化且“魔女因子”已达上限（13 层）时生效：消耗 1 层
    “冰上梅露露”并拦下本次诅咒，“魔女因子”保持 13 层，不会转化为
    “残骸”。未持有“冰上梅露露”时返回 False，交由其它拦截器与正常流程。
    """
    if context.item.item_id != WITCH_CURSE_ID:
        return False
    layers = await factor_layers(context.group_id, context.user_id)
    if layers < FACTOR_LAYER_LIMIT:
        return False
    state = await get_state(context.group_id, context.user_id, MERURU_STATE)
    if state is None or state.data.layers < 1:
        return False
    updated = await update_state(
        context.group_id,
        context.user_id,
        MERURU_STATE,
        lambda data: (
            data.model_copy(update={"layers": data.layers - 1})
            if data.layers > 1
            else None
        ),
    )
    remaining = updated.data.layers if updated is not None else 0
    logger.info(
        f"群 {context.group_id} 成员 {context.user_id} 的“{STATE_LABEL}”"
        f"抚平了第 14 层“魔女因子”，剩余 {remaining} 层"
    )
    if remaining:
        state_text = f"“{STATE_LABEL}”减少 1 层，剩余 {remaining} 层。"
    else:
        state_text = f"“{STATE_LABEL}”耗尽了最后一丝治愈之力，消散了。"
    await context.send(
        f"{context.user_name} 的“{STATE_LABEL}”泛起柔光，"
        f"黑色诅咒 {context.item.label} 带来的躁动被温柔地抚平了。\n"
        "第 14 层“魔女因子”被治愈，没能凝结成“残骸”；"
        f"“魔女因子”仍为 {layers} 层。\n{state_text}"
    )
    return True


async def _on_item_lost(group_id: int, user_id: int, item_id: str) -> None:
    """道具失去钩子：持有者失去 670 时触发隐藏效果。

    使用 670 自身（自定义 consume 期间）不触发；失去任意一件 670 即
    触发；已持有“遗弃者”状态时不触发。触发时获得持续 1 天的“遗弃者”
    状态与一件 613 魔女化（经 acquire_curse 走完整诅咒获得流程）。
    """
    if item_id != ITEM_ID or SELF_CONSUMING.get():
        return
    if await get_state(group_id, user_id, ABANDONED_STATE) is not None:
        return
    bot = _online_bot()
    if bot is None:
        logger.warning(
            f"冰上梅露露：机器人不在线，成员 {user_id} 失去 {ITEM_ID} 的"
            f"隐藏效果未触发（群 {group_id}）"
        )
        return
    name = await member_display_name(bot, group_id, user_id)
    await set_state(
        group_id,
        user_id,
        ABANDONED_STATE,
        StateData(),
        duration_seconds=ABANDONED_DURATION_SECONDS,
    )
    await send_group_text(
        bot,
        group_id,
        f"{name} 失去了 {ITEM_ID} {STATE_LABEL}。\n"
        "被留在暗处的少女缩成一团，眼泪无声地滑落——"
        f"你成为了“{ABANDONED_LABEL}”，获得一件 {WITCH_CURSE_ID} 魔女化，"
        "并陷入持续 1 天的“遗弃者”状态。",
        label="道具消息",
    )
    await acquire_factor_curse(bot, group_id, user_id, name, source="冰上梅露露")


add_curse_interceptor(_intercept_factor_overflow, priority=Quality.GOLD)
add_item_loss_hook(_on_item_lost)
