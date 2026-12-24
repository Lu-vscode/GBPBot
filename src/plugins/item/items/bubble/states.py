"""泡沫道具组的共享状态数据、状态声明与到期回调。"""

from src.plugins._shared.onebot import truncate_name
from src.plugins.item.core import (
    LayersData,
    StateExpireContext,
    StateSpec,
    add_user_score,
    register_state,
)
from src.plugins.item.items.bubble.deferred import defer_reminder

# 道具编号与状态 ID
BUBBLE_ITEM_ID = "924"
BUBBLE_STATE_KEY = "924.bubble"
HOT_POTATO_ITEM_ID = "925"
HOT_POTATO_STATE_KEY = "925.hot_potato"

# “泡沫”每 1 层对应的决斗分数：传递成功加分、传递失败与到期扣分
SCORE_PER_LAYER = 5

# “烫手山芋”每 1 层对应的决斗分数：传递失败扣 100(n+1)、到期扣 100n
HOT_PENALTY_PER_LAYER = 100


class BubbleData(LayersData):
    """“泡沫”/“烫手山芋”状态的数据：叠加层数与登记时的成员显示名快照。"""

    name: str


def _display_name(data: BubbleData, user_id: int) -> str:
    """从状态数据中取出成员显示名（缺失时回退为 QQ 号，并截断）。"""
    raw = data.name.strip()
    if not raw:
        return f"QQ {user_id}"
    return truncate_name(raw)


async def _handle_state_expire(context: StateExpireContext[BubbleData]) -> None:
    """状态到期回调：扣除分数并登记跟随发送的到期提示。"""
    data = context.state.data
    layers = data.layers
    if layers < 1:
        # 不可达：登记的“泡沫”状态层数至少为 1；数据异常时只做清理
        return
    name = _display_name(data, context.user_id)
    score = layers * SCORE_PER_LAYER
    await add_user_score(context.group_id, context.user_id, name, -score)
    defer_reminder(
        group_id=context.group_id,
        text=(
            f"@{name}\n鼓声停了，{name} 的 {layers} 层“泡沫”破了，决斗分数 -{score}。"
        ),
    )


async def _handle_hot_potato_expire(
    context: StateExpireContext[BubbleData],
) -> None:
    """状态到期回调：按层数扣除分数并登记跟随发送的到期提示。"""
    data = context.state.data
    layers = data.layers
    if layers < 1:
        # 不可达：登记的“烫手山芋”状态层数至少为 1；数据异常时只做清理
        return
    name = _display_name(data, context.user_id)
    penalty = layers * HOT_PENALTY_PER_LAYER
    await add_user_score(context.group_id, context.user_id, name, -penalty)
    defer_reminder(
        group_id=context.group_id,
        text=(
            f"@{name}\n“烫手山芋”凉透了，{name} 的 {layers} 层一齐发作，"
            f"决斗分数 -{penalty}。"
        ),
    )


BUBBLE_STATE: StateSpec[BubbleData] = register_state(
    StateSpec(
        key=BUBBLE_STATE_KEY,
        item_id=BUBBLE_ITEM_ID,
        label="泡沫",
        data_model=BubbleData,
        expire=_handle_state_expire,
    )
)

HOT_POTATO_STATE: StateSpec[BubbleData] = register_state(
    StateSpec(
        key=HOT_POTATO_STATE_KEY,
        item_id=HOT_POTATO_ITEM_ID,
        label="烫手山芋",
        data_model=BubbleData,
        expire=_handle_hot_potato_expire,
    )
)
