"""680 化区成龙（灰色垃圾、永久型）与「真龙」的两个群指令。

使用后按群内「区」状态人数（含自己）决定蜕变成功概率（n%）：成功则
失去「区」状态并获得永久「真龙」状态，失败则获得随机黑色诅咒道具。
「真龙」可用 /item.680.dragon 获得持续 1 天的「龙」状态（显示名替换
为“龙”），也可用 /item.680.debug 清除自己的「区」状态（状态声明见
states.py）。
"""

import random

from nonebot import logger, on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent
from nonebot.rule import is_type

from src.plugins._shared.onebot import send_group_text, sender_display_name
from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemUseContext,
    NameOverrideData,
    Quality,
    StateData,
    acquire_curse,
    draw_item_of_quality,
    get_state,
    list_holders,
    name_variants,
    register_item,
    remove_state,
    set_state,
)
from src.plugins.item.items.worm.states import (
    DRAGON_DURATION_SECONDS,
    DRAGON_ID,
    DRAGON_REPLACEMENT,
    DRAGON_STATE,
    TRUE_DRAGON_STATE,
    WORM_STATE,
)


async def _can_use_dragon(context: ItemUseContext) -> str | None:
    """使用前校验：必须持有「区」状态；返回错误文案时本次不消耗。"""
    if await get_state(context.group_id, context.user_id, WORM_STATE) is None:
        return f"只有拥有“区”状态的成员才能使用 {context.item.label}。"
    return None


async def _handle_dragon_use(context: ItemUseContext) -> None:
    """使用效果：按群内「区」状态人数决定蜕变成功或遭诅咒反噬。

    n 为群内持有「区」状态的成员数（含使用者自己），成功概率为 n%。
    成功时失去「区」状态并获得永久「真龙」状态，失败时保持「区」状态
    并获得一件随机黑色诅咒道具（经 acquire_curse 走完整获得流程）。
    状态变更在发送消息前完成：成功后发送的文案不再按「区」改写称呼。
    """
    group_id = context.group_id
    user_id = context.user_id
    user_name = context.user_name
    holders = len(await list_holders(group_id, WORM_STATE))
    chance = f"本群 {holders} 名“区”宝宝，蜕变成功的概率为 {holders}%。"
    if random.random() * 100 < holders:
        await remove_state(group_id, user_id, WORM_STATE)
        await set_state(group_id, user_id, TRUE_DRAGON_STATE, StateData())
        await context.send(
            f"{user_name} 使用了 {context.item.label}。\n"
            f"{chance}\n"
            f"蜕变成功：{user_name} 蜕去区皮，升华成龙，获得了永久的“真龙”状态。\n"
            f"“真龙”可以使用“/item.{DRAGON_ID}.dragon”获得持续1天的“龙”状态，"
            f"使用“/item.{DRAGON_ID}.debug”清除自己的“区”状态。"
        )
        return
    curse = draw_item_of_quality(Quality.BLACK_CURSE)
    await context.send(
        f"{user_name} 使用了 {context.item.label}。\n"
        f"{chance}\n"
        f"蜕变失败：{user_name} 的区皮纹丝未动，阴影里爬出了别的东西。"
    )
    if curse is None:
        logger.warning(
            "化区成龙：黑色诅咒道具池为空，本次未发放诅咒"
            f"（群 {group_id}，成员 {user_id}）"
        )
        return
    logger.info(
        f"群 {group_id} 成员 {user_id}（{user_name}）的“化区成龙”蜕变失败，"
        f"获得诅咒 {curse.label}"
    )
    await acquire_curse(context.bot, group_id, user_id, user_name, curse)


register_item(
    ItemDefinition(
        item_id=DRAGON_ID,
        name="化区成龙",
        quality=Quality.GRAY,
        kind=ItemKind.PERMANENT,
        description="蜕去区皮，升华成龙",
        effect=(
            "使用后有n%的概率（n为群聊中拥有“区”状态的人数）失去“区”状态，"
            "获得永久“真龙”状态，否则获得随机黑色诅咒道具。\n"
            f'“真龙”状态：可以使用"/item.{DRAGON_ID}.dragon"获得持续1天的'
            f'“龙”状态，使用"/item.{DRAGON_ID}.debug"清除自己的“区”状态。\n'
            "“龙”状态：Bot称呼你的名字变成“龙”。"
        ),
        condition="拥有“区”状态",
        note="一将功成万骨枯",
        behavior=ItemBehavior(
            check=_can_use_dragon,
            use=_handle_dragon_use,
        ),
    )
)


dragon_cmd = on_command(f"item.{DRAGON_ID}.dragon", rule=is_type(GroupMessageEvent))


@dragon_cmd.handle()
async def handle_item_dragon(bot: Bot, event: GroupMessageEvent) -> None:
    """处理 /item.680.dragon 命令：获得持续 1 天的「龙」状态。"""
    if await get_state(event.group_id, event.user_id, TRUE_DRAGON_STATE) is None:
        # 不具有“真龙”状态：静默失败
        return
    name = sender_display_name(event)
    # 先发送提示再登记状态：提示中的称呼保持成员当前显示名
    await send_group_text(
        bot,
        event.group_id,
        f"{name} 的头顶浮起一道龙影。\n1天之内，Bot 会一直称呼 TA 为“龙”。",
        event.message_id,
        label="道具消息",
    )
    await set_state(
        event.group_id,
        event.user_id,
        DRAGON_STATE,
        NameOverrideData(names=name_variants(name), replacement=DRAGON_REPLACEMENT),
        duration_seconds=DRAGON_DURATION_SECONDS,
    )


debug_cmd = on_command(f"item.{DRAGON_ID}.debug", rule=is_type(GroupMessageEvent))


@debug_cmd.handle()
async def handle_item_debug(bot: Bot, event: GroupMessageEvent) -> None:
    """处理 /item.680.debug 命令：清除自己的「区」状态（须持有「真龙」）。"""
    if await get_state(event.group_id, event.user_id, TRUE_DRAGON_STATE) is None:
        # 不具有“真龙”状态：静默失败
        return
    name = sender_display_name(event)
    if not await remove_state(event.group_id, event.user_id, WORM_STATE):
        await send_group_text(
            bot,
            event.group_id,
            f"{name} 当前没有“区”状态。",
            event.message_id,
            label="道具消息",
        )
        return
    await send_group_text(
        bot,
        event.group_id,
        f"{name} 洗去了残留的区皮，“区”状态已清除。",
        event.message_id,
        label="道具消息",
    )
