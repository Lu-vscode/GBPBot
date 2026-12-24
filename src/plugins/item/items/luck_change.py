"""道具「转运」（编号 138）：黑色诅咒、诅咒型。

获得后不进入库存，由框架的诅咒获得流程先发送完整信息、随后自动使用：
获得持续 1 天的“转运”状态。状态有效期间经合成概率改写钩子改写本次合成
使用的概率：合成成功与失败的概率交换、大成功与大失败的概率交换（以当前
生效的 ITEM_CRAFT_* 配置概率为准，不修改配置本身）。概率改写与「灾难预言-
合成」（025）的强制大失败不在同一层：强制大失败先判定并直接按大失败档位
抽取，两者同时生效时互不冲突。

状态到期后静默解除，不发送任何提示消息。
"""

from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemUseContext,
    Quality,
    StateData,
    StateSpec,
    add_craft_odds_hook,
    get_state,
    register_item,
    register_state,
    set_state,
)

# 道具编号与显示名
_ITEM_ID = "138"

# “转运”状态的显示名与持续时长（秒）：1 天
_STATE_LABEL = "转运"
_DURATION_SECONDS = 86400.0

_LUCK_CHANGE_STATE: StateSpec[StateData] = register_state(
    StateSpec(
        key=f"{_ITEM_ID}.luck_change",
        item_id=_ITEM_ID,
        label=_STATE_LABEL,
        data_model=StateData,
    )
)


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：先登记持续 1 天的“转运”状态，再发送生效提示。"""
    await set_state(
        context.group_id,
        context.user_id,
        _LUCK_CHANGE_STATE,
        StateData(),
        duration_seconds=_DURATION_SECONDS,
    )
    await context.send(
        f"黑色诅咒生效，{context.user_name} 的运势被逆转了！\n"
        f"获得持续1天的“{_STATE_LABEL}”状态："
        "合成成功与失败的概率交换、大成功与大失败的概率交换。"
    )


async def _swap_craft_odds(
    group_id: int,
    user_id: int,
    odds: tuple[float, float, float, float],
) -> tuple[float, float, float, float] | None:
    """合成概率改写钩子：持有“转运”状态时交换成功/失败、大成功/大失败的概率。

    概率按（低两级、低一级、高一级、高两级）传入，交换后返回
    （原高两级、原高一级、原低一级、原低两级）。
    """
    if await get_state(group_id, user_id, _LUCK_CHANGE_STATE) is None:
        return None
    down2, down, up, up2 = odds
    return (up2, up, down, down2)


add_craft_odds_hook(_swap_craft_odds)

register_item(
    ItemDefinition(
        item_id=_ITEM_ID,
        name="转运",
        quality=Quality.BLACK_CURSE,
        description="逆转运势",
        effect=(
            "获得持续1天的“转运”状态：合成成功与失败的概率交换、"
            "大成功与大失败的概率交换。"
        ),
        timing="自动使用",
        note="转运后怎么更倒霉了？",
        behavior=ItemBehavior(
            use=_handle_use,
        ),
    )
)
