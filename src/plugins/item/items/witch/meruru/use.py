"""670 冰上梅露露的使用、消耗与道具注册。"""

from nonebot import logger

from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemUseContext,
    LayersData,
    Quality,
    get_state,
    register_item,
    remove_item,
    set_state,
)
from src.plugins.item.items.witch._common import factor_layers, require_factor
from src.plugins.item.items.witch.meruru.states import (
    GAIN_MULTIPLIER,
    ITEM_ID,
    KILL_COST,
    MERURU_STATE,
    SELF_CONSUMING,
    STATE_LABEL,
)


async def _check(context: ItemUseContext) -> str | None:
    """使用前校验：必须持有“魔女因子”状态；返回错误文案时不消耗。"""
    return await require_factor(context)


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：以魔女因子层数 n 获得 2n 层“冰上梅露露”状态（层数累加）。"""
    group_id = context.group_id
    user_id = context.user_id
    layers = await factor_layers(group_id, user_id)
    if layers < 1:
        # 不可达：check 已校验“魔女因子”，校验与消耗同处同步段
        logger.error(
            f"冰上梅露露：消耗后“魔女因子”已不活跃（群 {group_id}，成员 {user_id}）"
        )
        await context.send(f"体内没有活跃的“魔女因子”，{context.item.label} 没能生效。")
        return
    gained = layers * GAIN_MULTIPLIER
    existing = await get_state(group_id, user_id, MERURU_STATE)
    total = (existing.data.layers if existing is not None else 0) + gained
    await set_state(group_id, user_id, MERURU_STATE, LayersData(layers=total))
    lines = [f"{context.user_name} 使用了 {context.item.label}。"]
    if existing is not None:
        lines.append(f"原有的“{STATE_LABEL}”在治愈之光中继续叠加。")
    lines.extend(
        [
            "冰冷的手指拂过全身，时间仿佛倒退了一瞬——"
            f"以 {layers} 层“魔女因子”为引，获得 {gained} 层“{STATE_LABEL}”"
            f"（共 {total} 层）。",
            f"使用“/item.{ITEM_ID}.diagnose”查看自己的全部状态；",
            f"使用“/item.{ITEM_ID}.recover <状态键> [<槽位>]”消耗 3m+4 层"
            "消除指定状态；",
            f"使用“/item.{ITEM_ID}.kill @使用对象”消耗 {KILL_COST} 层，"
            "抹除对方的“魔女因子”与“残骸”并令其决斗分数归零。",
        ]
    )
    await context.send("\n".join(lines))


async def _consume(context: ItemUseContext) -> bool:
    """消耗：移除一件 670，且不触发“失去 670”的隐藏效果。"""
    token = SELF_CONSUMING.set(True)
    try:
        return await remove_item(context.group_id, context.user_id, ITEM_ID)
    finally:
        SELF_CONSUMING.reset(token)


register_item(
    ItemDefinition(
        item_id=ITEM_ID,
        name="冰上梅露露",
        quality=Quality.GOLD,
        kind=ItemKind.PERMANENT,
        description="修复异常状态",
        effect=(
            "使用后获得2n层“冰上梅露露”状态（n为“魔女因子”层数）。\n"
            "“冰上梅露露”状态：\n"
            f'可以使用"/item.{ITEM_ID}.diagnose"查看自己的所有状态；\n'
            f'可以消耗3m+4层“冰上梅露露”状态使用"/item.{ITEM_ID}.recover '
            '<状态键> [<槽位>]"消除指定状态（m指产生该状态的道具的品质，'
            "黑色诅咒为-1，灰色垃圾为0……金色传说为5，不能消除“魔女因子”"
            "和“残骸”状态）；\n"
            f'可以消耗4层“冰上梅露露”状态使用"/item.{ITEM_ID}.kill @使用对象"'
            "令拥有“魔女因子”或“残骸”状态的使用对象失去全部“魔女因子”和"
            "“残骸”状态且决斗分数归零；\n"
            "获得613 魔女化时，若已拥有13层魔女因子，"
            "自动消耗1层“冰上梅露露”状态抵消该诅咒。"
        ),
        condition="拥有“魔女因子”状态",
        note="囚徒编号670冰上梅露露，拥有【治愈】的魔法",
        behavior=ItemBehavior(
            check=_check,
            use=_handle_use,
            consume=_consume,
        ),
    )
)
