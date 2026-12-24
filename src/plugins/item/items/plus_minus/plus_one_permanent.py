"""道具「+1」（编号 411）：蓝色稀有、永久型。

使用后获得 1 层永久状态「+1」：每持有 1 层，每日签到获得的决斗分数
额外 +1（层数登记在状态数据的 LayersData 中，永久有效、不因时间流逝
而减少）。

签到分数加成经跨插件服务提供给签到插件（见 _shared/services/ 的
SignScoreBonusService）：本模块只负责按状态层数登记加成提供者，签到
时由框架汇总（见 core/sign_bonus.py 的 sign_bonus）。
"""

from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemUseContext,
    LayersData,
    Quality,
    StateSpec,
    get_state,
    register_item,
    register_state,
    set_sign_bonus_provider,
    set_state,
)

# 道具编号与状态 ID
_ITEM_ID = "411"

_PLUS_ONE_STATE: StateSpec[LayersData] = register_state(
    StateSpec(
        key=f"{_ITEM_ID}.plus_one",
        item_id=_ITEM_ID,
        label="+1",
        data_model=LayersData,
    )
)


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：获得 1 层永久状态「+1」并发送提示。"""
    state = await get_state(context.group_id, context.user_id, _PLUS_ONE_STATE)
    layers = (state.data.layers if state is not None else 0) + 1
    await set_state(
        context.group_id,
        context.user_id,
        _PLUS_ONE_STATE,
        LayersData(layers=layers),
    )
    if state is None:
        await context.send(
            f"{context.user_name} 使用了 {context.item.label}，"
            f"获得永久状态“+1”（当前 1 层）。\n"
            f"每日签到获得的决斗分数+1。"
        )
        return
    await context.send(
        f"{context.user_name} 又使用了 {context.item.label}，"
        f"“+1”的层数增加到 {layers} 层。\n"
        f"每日签到获得的决斗分数+{layers}。"
    )


async def _sign_bonus(group_id: int, user_id: int) -> int:
    """签到分数加成：每层「+1」为签到获得的决斗分数+1。"""
    state = await get_state(group_id, user_id, _PLUS_ONE_STATE)
    return state.data.layers if state is not None else 0


set_sign_bonus_provider(_ITEM_ID, _sign_bonus)

register_item(
    ItemDefinition(
        item_id=_ITEM_ID,
        name="+1",
        quality=Quality.BLUE,
        kind=ItemKind.PERMANENT,
        description="永久+1",
        effect="使用后获得1层永久状态“+1”：每日签到获得的决斗分数+[层数]。",
        note="等我启动",
        behavior=ItemBehavior(
            use=_handle_use,
        ),
    )
)
