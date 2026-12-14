"""道具「紫藤亚里沙」（编号 666）：紫色史诗、复合型（永久型 + 可选型）。

复合构成：永久型——使用后获得永久有效的“点火”状态；可选型——使用
指令需要额外指定黑色诅咒道具编号。两者叠加，故记为复合型。

使用 /item.use 666 <黑色诅咒道具编号> 消耗一件 666，指定一种黑色诅咒
（不能指定 613 魔女化），并获得 n² 层永久“点火”状态（n 为使用时的
“魔女因子”层数）。使用条件：持有“魔女因子”状态。

“点火”状态有效期间，获得所指定的黑色诅咒时，诅咒先被烧毁：诅咒的
详细信息照常发送，但诅咒失去（诅咒本就不写入库存）、效果不执行，
同时减少一层“点火”；层数耗尽时状态消失。

本模块经框架的黑色诅咒拦截钩子（add_curse_interceptor）实现，只拦下
使用 666 时指定的那一种诅咒。拦截优先级为道具自身的品质（紫色史诗），
高于白色普通的「一次性纸箱」（060）与灰色垃圾的「坚如磐石」（723）：
持有这些道具时，被指定的诅咒也会先被“点火”烧毁。

重复获得“点火”时新状态覆盖旧状态：按当时的“魔女因子”层数重新计算
层数，并改为只焚毁新指定的诅咒。

文案参考《魔法少女的魔女审判》的设定：囚犯编号 666 的紫藤亚里沙拥有
【点火】的魔法，能从指尖放出打火机大小的火焰；她厌恶自己到了近乎
自罚成瘾的程度，习惯用火焰把看不顺眼的东西烧个干净。
"""

from nonebot import logger

from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemState,
    ItemUseContext,
    Quality,
    add_curse_interceptor,
    add_state,
    get_item,
    get_state,
    is_item_id,
    register_item,
    remove_state,
    set_state_data,
)

# 道具编号、品质、状态键与状态显示名
_ITEM_ID = "666"
_QUALITY = Quality.PURPLE
_STATE_KEY = f"{_ITEM_ID}.ignite"
_STATE_LABEL = "点火"

# “魔女因子”状态键（由 613 魔女化定义，见 items/witch.py）：附加数据为
# {"layers": 层数}；“点火”的层数为使用时魔女因子层数的平方。613 本身
# 不能被指定为焚毁目标（它就是魔女因子的来源）
_FACTOR_ITEM_ID = "613"
_FACTOR_STATE_KEY = f"{_FACTOR_ITEM_ID}.factor"

# 状态附加数据中的层数与指定诅咒编号
_LAYERS_KEY = "layers"
_CURSE_KEY = "curse_id"


def _layers_of(state: ItemState | None) -> int:
    """返回状态附加数据中的层数（状态缺失或数据异常时视为 0 层）。"""
    if state is None:
        return 0
    value = state.data.get(_LAYERS_KEY)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return 0
    return value


async def _check(context: ItemUseContext) -> str | None:
    """使用前校验：参数、目标诅咒与“魔女因子”；返回错误文案时不消耗。"""
    if len(context.args) != 1 or not is_item_id(context.args[0]):
        return (
            f"请提供需要焚毁的黑色诅咒道具编号，用法："
            f"/item.use {_ITEM_ID} <黑色诅咒道具编号>"
        )
    target = get_item(context.args[0])
    if target is None:
        return f"道具 {context.args[0]} 不存在。"
    if target.quality is not Quality.BLACK_CURSE:
        return f"{target.label} 不是黑色诅咒，{context.item.label} 只能焚毁黑色诅咒。"
    if target.item_id == _FACTOR_ITEM_ID:
        return f"不能焚毁 {target.label}：它就是“魔女因子”的来源。"
    factor = await get_state(context.group_id, context.user_id, _FACTOR_STATE_KEY)
    if _layers_of(factor) < 1:
        return f"体内没有活跃的“魔女因子”，无法使用 {context.item.label}。"
    return None


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：指定一种黑色诅咒并登记 n² 层永久“点火”。"""
    target = get_item(context.args[0])
    if target is None:  # 不可达：check 已校验目标道具存在
        return
    existing = await get_state(context.group_id, context.user_id, _STATE_KEY)
    factor_layers = _layers_of(
        await get_state(context.group_id, context.user_id, _FACTOR_STATE_KEY)
    )
    layers = factor_layers * factor_layers
    await add_state(
        context.group_id,
        context.user_id,
        state=ItemState(
            key=_STATE_KEY,
            item_id=_ITEM_ID,
            data={_LAYERS_KEY: layers, _CURSE_KEY: target.item_id},
        ),
    )
    lines = [
        f"{context.user_name} 使用了 {context.item.label}，指尖窜起一簇火苗。",
        f"以 {factor_layers} 层“魔女因子”为燃料，点燃了 {layers} 层“{_STATE_LABEL}”。",
        f"此后获得 {target.label} 时，它会先被烧成灰（每烧毁一次消耗 1 层）。",
    ]
    if existing is not None:
        lines.insert(1, f"原有的“{_STATE_LABEL}”被新的火焰覆盖。")
    await context.send("\n".join(lines))


async def _intercept_curse(context: ItemUseContext) -> bool:
    """黑色诅咒拦截：烧毁指定的诅咒并消耗一层“点火”，返回是否拦截。

    只拦下使用 666 时指定的黑色诅咒；其它诅咒不受影响，交给优先级更低
    的拦截器（如「一次性纸箱」「坚如磐石」）处理。
    """
    state = await get_state(context.group_id, context.user_id, _STATE_KEY)
    if state is None or state.data.get(_CURSE_KEY) != context.item.item_id:
        return False
    layers = _layers_of(state)
    if layers < 1:
        return False
    remaining = layers - 1
    if remaining:
        await set_state_data(
            context.group_id,
            context.user_id,
            _STATE_KEY,
            {**state.data, _LAYERS_KEY: remaining},
        )
    else:
        await remove_state(context.group_id, context.user_id, _STATE_KEY)
    logger.info(
        f"群 {context.group_id} 成员 {context.user_id} 的“{_STATE_LABEL}”"
        f"烧毁了黑色诅咒 {context.item.label}，剩余 {remaining} 层"
    )
    if remaining:
        layers_text = f"“{_STATE_LABEL}”减少一层，剩余 {remaining} 层。"
    else:
        layers_text = f"“{_STATE_LABEL}”烧尽了最后一点火种，熄灭了。"
    await context.send(
        f"{context.user_name} 的“{_STATE_LABEL}”猛地腾起，"
        f"黑色诅咒 {context.item.label} 在生效前被烧成了灰！\n"
        f"诅咒没有留下任何效果。\n{layers_text}"
    )
    return True


add_curse_interceptor(_intercept_curse, priority=_QUALITY)

# 复合型：永久型（获得永久有效的“点火”状态）
#       + 可选型（使用指令指定一种黑色诅咒编号）
register_item(
    ItemDefinition(
        item_id=_ITEM_ID,
        name="紫藤亚里沙",
        quality=_QUALITY,
        kind=ItemKind.COMPOSITE,
        description="点火焚毁一种诅咒",
        effect=(
            f"使用“/item.use {_ITEM_ID} <黑色诅咒道具编号>”获得针对特定黑色"
            "诅咒道具（613 魔女化除外）的n^2层永久“点火”状态"
            "（n为“魔女因子”层数）。\n"
            "“点火”状态：当获得特定的黑色诅咒道具时，"
            "在其生效前销毁该道具并减少一层“点火”状态。"
        ),
        condition="拥有“魔女因子”状态",
        note="囚徒编号666紫藤亚里沙，拥有【点火】的魔法",
        accepts_args=True,
        labels=((_STATE_KEY, _STATE_LABEL),),
        behavior=ItemBehavior(
            check=_check,
            use=_handle_use,
        ),
    )
)
