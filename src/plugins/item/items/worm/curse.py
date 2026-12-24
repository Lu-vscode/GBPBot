"""678 ！？区区？！（黑色诅咒）。

获得后不进入库存，由框架的诅咒获得流程先发送完整信息、随后自动使用：
获得持续 1 天的「区」状态，期间 Bot 群消息中该成员的显示名替换为
“区宝宝”（状态声明与改写规则见 states.py）。
"""

from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemUseContext,
    NameOverrideData,
    Quality,
    name_variants,
    register_item,
    set_state,
)
from src.plugins.item.items.worm.states import (
    DURATION_SECONDS,
    WORM_ID,
    WORM_REPLACEMENT,
    WORM_STATE,
)


async def _handle_worm_use(context: ItemUseContext) -> None:
    """使用效果：发送提示后登记持续 1 天的「区」状态。

    先发送提示再登记状态：发送钩子在提示消息发出前查询状态，此时
    状态尚未登记，提示中的称呼保持成员原名；提示发出后「区」状态
    即刻生效。
    """
    await context.send(
        f"{context.user_name} 变成了“区”！\n1天之内，Bot 会一直称呼 TA 为“区宝宝”。"
    )
    await set_state(
        context.group_id,
        context.user_id,
        WORM_STATE,
        NameOverrideData(
            names=name_variants(context.user_name), replacement=WORM_REPLACEMENT
        ),
        duration_seconds=DURATION_SECONDS,
    )


register_item(
    ItemDefinition(
        item_id=WORM_ID,
        name="！？区区？！",
        quality=Quality.BLACK_CURSE,
        description="你是一个可爱的区宝宝🥰",
        effect="使用后获得持续1天的“区”状态：Bot称呼你的名字变成“区宝宝”。",
        timing="自动使用",
        note="？！区区？！",
        behavior=ItemBehavior(
            use=_handle_worm_use,
        ),
    )
)
