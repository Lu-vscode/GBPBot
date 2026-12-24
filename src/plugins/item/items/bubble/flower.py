"""924 击鼓传花（白色普通、复合型）。"""

import random

from src.plugins._shared.config import get_bot_list
from src.plugins._shared.onebot import member_display_name
from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemUseContext,
    Quality,
    add_item,
    get_state,
    register_item,
    remove_state,
    set_state,
)
from src.plugins.item.items.bubble.states import (
    BUBBLE_ITEM_ID,
    BUBBLE_STATE,
    SCORE_PER_LAYER,
    BubbleData,
)

# “泡沫”状态的倒计时时长（秒）：1 小时，层数变化后重置
_STATE_SECONDS = 3600.0

# 传递成功的概率底数：1.1^(-n)（n 为“泡沫”状态层数）
_CHANCE_BASE = 1.1

# 参数不合法的提示文案（传递对象须以 @ 形式给出）
_USAGE = f"请 @ 一位群成员，用法：/item.use {BUBBLE_ITEM_ID} @群成员"


async def _can_use(context: ItemUseContext) -> str | None:
    """使用前校验：@ 传递对象且不为自己或机器人；返回错误文案时本次不消耗。"""
    target_id = context.target_id
    if context.args or target_id is None:
        return _USAGE
    if target_id == context.user_id:
        return f"不能对自己使用 {context.item.label}。"
    if target_id in get_bot_list() or context.bot.self_id == str(target_id):
        return "不能把花传递给机器人。"
    return None


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：按概率把花传给被 @ 的成员并结算双方状态与分数。"""
    target_id = context.target_id
    if target_id is None:
        # 不可达：can_use 已校验目标存在
        return
    state = await get_state(context.group_id, context.user_id, BUBBLE_STATE)
    layers = state.data.layers if state is not None else 0
    target_name = await member_display_name(context.bot, context.group_id, target_id)
    gained = layers + 1
    score = gained * SCORE_PER_LAYER
    # 同步段：判定并完成全部数据变更（状态、道具与分数），再发送播报
    if random.random() < _CHANCE_BASE ** (-layers):
        await remove_state(context.group_id, context.user_id, BUBBLE_STATE)
        await context.add_score(score)
        target_state = await get_state(context.group_id, target_id, BUBBLE_STATE)
        target_layers = target_state.data.layers if target_state is not None else 0
        total_layers = target_layers + gained
        await set_state(
            context.group_id,
            target_id,
            BUBBLE_STATE,
            BubbleData(layers=total_layers, name=target_name),
            duration_seconds=_STATE_SECONDS,
        )
        await add_item(context.group_id, target_id, BUBBLE_ITEM_ID)
        total = f"（共 {total_layers} 层）" if target_layers else ""
        await context.send(
            f"{context.user_name} 使用了 {context.item.label}，花传了出去。\n"
            f"{target_name} 一把接住：获得 {gained} 层“泡沫”{total}"
            f"和一件 {context.item.label}。\n"
            f"{context.user_name} 决斗分数 +{score}。"
        )
        return
    await remove_state(context.group_id, context.user_id, BUBBLE_STATE)
    await context.add_score(-score)
    await context.send(
        f"{context.user_name} 使用了 {context.item.label}，鼓声一停，花掉了。\n"
        f"{context.user_name} 的 {layers} 层“泡沫”散了，决斗分数 -{score}。"
    )


register_item(
    ItemDefinition(
        item_id=BUBBLE_ITEM_ID,
        name="击鼓传花",
        quality=Quality.WHITE,
        kind=ItemKind.COMPOSITE,
        description=(
            "咚咚咚，鼓儿敲，红花一朵绕圈跑。你也捧，我也抛，"
            "越捧越高越热闹。鼓声一停风也小，花在谁手谁心焦。"
        ),
        effect=(
            f'使用"/item.use {BUBBLE_ITEM_ID} @传递对象"后，有 1.1^(-n) 的概率'
            "（n 指自己的“泡沫”状态层数）传递成功：决斗分数增加 (n+1)×5，"
            "清空自己的“泡沫”状态，传递对象获得 n+1 层“泡沫”状态和"
            "一个击鼓传花道具；否则传递失败：清空自己的“泡沫”状态，"
            "自己的决斗分数减少 (n+1)×5。\n"
            "“泡沫”状态：获得后开始 1 小时倒计时，层数可累加，层数变化后"
            "倒计时重置，倒计时归零时使拥有者失去<层数>×5 点决斗分数并"
            "清空“泡沫”状态。"
        ),
        note="只是童年小游戏而已",
        accepts_args=True,
        behavior=ItemBehavior(
            check=_can_use,
            use=_handle_use,
        ),
    )
)
