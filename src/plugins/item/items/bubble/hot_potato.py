"""925 烫手山芋（黑色诅咒、诅咒型）与 /item.925.throw 指令。"""

import random

from nonebot import on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message
from nonebot.params import CommandArg
from nonebot.rule import is_type

from src.plugins._shared.config import get_bot_list
from src.plugins._shared.onebot import (
    member_display_name,
    send_group_text,
    sender_display_name,
)
from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemUseContext,
    Quality,
    add_user_score,
    get_state,
    get_user_score,
    group_lock,
    register_item,
    remove_state,
    set_state,
)
from src.plugins.item.items.bubble.states import (
    HOT_PENALTY_PER_LAYER,
    HOT_POTATO_ITEM_ID,
    HOT_POTATO_STATE,
    BubbleData,
)

# “烫手山芋”状态的倒计时时长（秒）：12 小时，层数变化后重置
_HOT_STATE_SECONDS = 12 * 3600.0

# 烫手山芋的指令用法提示
_HOT_USAGE = f"请 @ 一位群成员，用法：/item.{HOT_POTATO_ITEM_ID}.throw @群成员"


async def _handle_hot_potato_use(context: ItemUseContext) -> None:
    """使用效果（黑色诅咒自动使用）：获得 1 层“烫手山芋”并重置倒计时。"""
    state = await get_state(context.group_id, context.user_id, HOT_POTATO_STATE)
    existing = state.data.layers if state is not None else 0
    layers = existing + 1
    await set_state(
        context.group_id,
        context.user_id,
        HOT_POTATO_STATE,
        BubbleData(layers=layers, name=context.user_name),
        duration_seconds=_HOT_STATE_SECONDS,
    )
    if existing:
        await context.send(
            f"{context.user_name} 又接到一颗“烫手山芋”，"
            f"手里共有 {layers} 层，12 小时倒计时重新开始。\n"
            f"使用“/item.{HOT_POTATO_ITEM_ID}.throw @群成员”"
            "把它丢给决斗分数非零的成员。"
        )
        return
    await context.send(
        f"{context.user_name} 被“烫手山芋”烫得直跳脚：获得 {layers} 层"
        "“烫手山芋”，12 小时内必须丢出去。\n"
        f"使用“/item.{HOT_POTATO_ITEM_ID}.throw @群成员”把它丢给决斗分数非零的成员。"
    )


def _parse_at_targets(args: Message) -> tuple[int, ...]:
    """从指令参数中取出全部被 @ 的成员 QQ 号（按出现顺序）。"""
    targets: list[int] = []
    for segment in args:
        if segment.type != "at":
            continue
        qq = str(segment.data.get("qq", ""))
        if qq.isdigit():
            targets.append(int(qq))
    return tuple(targets)


throw_cmd = on_command(
    f"item.{HOT_POTATO_ITEM_ID}.throw", rule=is_type(GroupMessageEvent)
)


@throw_cmd.handle()
async def handle_hot_potato_throw(
    bot: Bot, event: GroupMessageEvent, args: Message = CommandArg()
) -> None:
    """处理 /item.925.throw：把“烫手山芋”按概率丢给决斗分数非零的成员。"""
    name = sender_display_name(event)
    # 群锁：状态读取、判定与双方结算在同一段内完成，避免被同群其它
    # 道具操作插入（也与 /item.use 等指令互斥）
    async with group_lock(event.group_id):
        state = await get_state(event.group_id, event.user_id, HOT_POTATO_STATE)
        layers = state.data.layers if state is not None else 0
        if layers < 1:
            await send_group_text(
                bot,
                event.group_id,
                "你身上没有“烫手山芋”，无处可丢。",
                event.message_id,
                label="道具消息",
            )
            return
        targets = _parse_at_targets(args)
        if args.extract_plain_text().strip() or len(targets) != 1:
            await send_group_text(
                bot, event.group_id, _HOT_USAGE, event.message_id, label="道具消息"
            )
            return
        target_id = targets[0]
        if target_id == event.user_id:
            await send_group_text(
                bot,
                event.group_id,
                "不能把“烫手山芋”丢给自己。",
                event.message_id,
                label="道具消息",
            )
            return
        if target_id in get_bot_list() or event.self_id == target_id:
            await send_group_text(
                bot,
                event.group_id,
                "不能把“烫手山芋”丢给机器人。",
                event.message_id,
                label="道具消息",
            )
            return
        if await get_user_score(event.group_id, target_id) == 0:
            await send_group_text(
                bot,
                event.group_id,
                "只能把“烫手山芋”丢给决斗分数非零的群成员。",
                event.message_id,
                label="道具消息",
            )
            return
        target_name = await member_display_name(bot, event.group_id, target_id)
        gained = layers + 1
        # 同步段：判定并完成状态与分数结算，再统一发送播报
        if random.random() < 1 / gained:
            await remove_state(event.group_id, event.user_id, HOT_POTATO_STATE)
            target_state = await get_state(event.group_id, target_id, HOT_POTATO_STATE)
            target_layers = target_state.data.layers if target_state is not None else 0
            total = target_layers + gained
            await set_state(
                event.group_id,
                target_id,
                HOT_POTATO_STATE,
                BubbleData(layers=total, name=target_name),
                duration_seconds=_HOT_STATE_SECONDS,
            )
            suffix = f"（共 {total} 层）" if target_layers else ""
            text = (
                f"{name} 把“烫手山芋”甩了出去。\n"
                f"{target_name} 手忙脚乱地接住：获得 {gained} 层"
                f"“烫手山芋”{suffix}，得在 12 小时内想办法丢掉。\n"
                f"{name} 长舒一口气。"
            )
        else:
            penalty = gained * HOT_PENALTY_PER_LAYER
            await remove_state(event.group_id, event.user_id, HOT_POTATO_STATE)
            await add_user_score(event.group_id, event.user_id, name, -penalty)
            text = (
                f"{name} 想把“烫手山芋”丢给 {target_name}，却烫得缩了手。\n"
                f"{name} 的 {layers} 层“烫手山芋”当场炸开，"
                f"决斗分数 -{penalty}。"
            )
    await send_group_text(bot, event.group_id, text, event.message_id, label="道具消息")


register_item(
    ItemDefinition(
        item_id=HOT_POTATO_ITEM_ID,
        name="烫手山芋",
        quality=Quality.BLACK_CURSE,
        description="一颗烫手山芋",
        effect=(
            "使用后获得 1 层倒计时 12 小时的“烫手山芋”状态。\n"
            f'使用"/item.{HOT_POTATO_ITEM_ID}.throw @传递对象"向决斗分数非零的群成员'
            "丢出“烫手山芋”：有 1/(n+1) 的概率（n 指自己的“烫手山芋”状态"
            "层数）传递成功：清空自己的“烫手山芋”状态，传递对象获得 n+1 层"
            "“烫手山芋”状态；否则传递失败：清空自己的“烫手山芋”状态，"
            "自己的决斗分数减少 100(n+1)。\n"
            "“烫手山芋”状态：获得后开始 12 小时倒计时，层数可累加，层数"
            "变化后倒计时重置，倒计时归零时使拥有者失去<层数>×100 点决斗"
            "分数并清空“烫手山芋”状态。"
        ),
        note="快把它丢出去！",
        behavior=ItemBehavior(
            use=_handle_hot_potato_use,
        ),
    )
)
