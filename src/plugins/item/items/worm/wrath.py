"""679 狂区之怒（灰色垃圾、可选型）。

使用 "/item.use 679 @成员" 使对方获得 678，条件是使用者自己持有「区」
状态且目标不是机器人；使用前校验不通过时不消耗道具。
"""

from nonebot import logger

from src.plugins._shared.config import get_bot_list
from src.plugins._shared.onebot import member_display_name
from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemUseContext,
    Quality,
    acquire_curse,
    add_item,
    get_item,
    get_state,
    register_item,
)
from src.plugins.item.items.worm.states import WORM_ID, WORM_STATE, WRATH_ID

# 狂区之怒的参数提示文案（使用对象须以 @ 形式给出）
_USAGE_WRATH = f"请 @ 一位群成员，用法：/item.use {WRATH_ID} @群成员"


async def _can_use_wrath(context: ItemUseContext) -> str | None:
    """使用前校验：@ 使用对象、自身的“区”状态与目标；返回错误文案时本次不消耗。"""
    target_id = context.target_id
    if context.args or target_id is None:
        return _USAGE_WRATH
    if await get_state(context.group_id, context.user_id, WORM_STATE) is None:
        return f"只有拥有“区”状态的成员才能使用 {context.item.label}。"
    if target_id in get_bot_list() or context.bot.self_id == str(target_id):
        return f"不能对机器人使用 {context.item.label}。"
    return None


async def _handle_wrath_use(context: ItemUseContext) -> None:
    """使用效果：让被 @ 的成员获得 678 并按诅咒获得流程自动使用。"""
    target_id = context.target_id
    if target_id is None:
        # 不可达：can_use 已校验参数与目标存在
        return
    curse = get_item(WORM_ID)
    if curse is None:
        # 不可达：678 与 679 由同一子包注册；注册缺失时退还本道具
        logger.error(
            "狂区之怒：道具 678 未注册，已退还"
            f"（群 {context.group_id}，成员 {context.user_id}）"
        )
        await add_item(context.group_id, context.user_id, context.item.item_id)
        await context.send("使用失败：道具 678 不存在，道具已退还。")
        return
    if target_id == context.user_id:
        target_name = context.user_name
    else:
        target_name = await member_display_name(
            context.bot, context.group_id, target_id
        )
    await context.send(
        f"{context.user_name} 使用了 {context.item.label}。\n"
        f"{target_name} 的周围响起了扭曲的蠕动与阴暗的爬行声……"
    )
    await acquire_curse(context.bot, context.group_id, target_id, target_name, curse)


register_item(
    ItemDefinition(
        item_id=WRATH_ID,
        name="狂区之怒",
        quality=Quality.GRAY,
        kind=ItemKind.OPTIONAL,
        description="损人不利己",
        effect=f'使用"/item.use {WRATH_ID} @使用对象"使其获得"678 ！？区区？！"',
        condition="自己拥有“区”状态",
        note="扭曲的蠕动，阴暗的爬行！",
        accepts_args=True,
        behavior=ItemBehavior(
            check=_can_use_wrath,
            use=_handle_wrath_use,
        ),
    )
)
