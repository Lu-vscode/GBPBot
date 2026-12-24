"""670 冰上梅露露的 /item.670.kill 指令。"""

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
    FACTOR_STATE,
    REMAINS_STATE,
    LayersData,
    add_user_score,
    get_state,
    get_user_score,
    group_lock,
    remove_state,
    remove_states,
    set_state,
)
from src.plugins.item.items.witch.meruru.states import (
    ITEM_ID,
    KILL_COST,
    MERURU_STATE,
    STATE_LABEL,
)

# 指令用法提示
_USAGE_KILL = f"请 @ 一位群成员，用法：/item.{ITEM_ID}.kill @使用对象"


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


async def _resolve_kill(
    group_id: int,
    user_id: int,
    user_name: str,
    target_id: int,
    target_name: str,
) -> str | None:
    """在群锁内执行一次 /item.670.kill 的校验与结算，返回回复文案。

    不具有“冰上梅露露”状态（并发下被消耗）时返回 None（静默失败）。
    """
    meruru = await get_state(group_id, user_id, MERURU_STATE)
    if meruru is None:
        return None
    layers = meruru.data.layers
    if layers < KILL_COST:
        return (
            f"使用“杀死魔女”的魔法需要消耗 {KILL_COST} 层“{STATE_LABEL}”，"
            f"你只有 {layers} 层，无法施展。"
        )
    factor = await get_state(group_id, target_id, FACTOR_STATE)
    remains = await get_state(group_id, target_id, REMAINS_STATE)
    if factor is None and remains is None:
        return f"{target_name} 没有“魔女因子”或“残骸”状态，无法被抹除。"
    remaining = layers - KILL_COST
    if remaining > 0:
        await set_state(group_id, user_id, MERURU_STATE, LayersData(layers=remaining))
        layers_text = f"“{STATE_LABEL}”剩余 {remaining} 层。"
    else:
        await remove_state(group_id, user_id, MERURU_STATE, dispatch_expire=False)
        layers_text = f"“{STATE_LABEL}”耗尽了最后 {KILL_COST} 层，消散了。"
    await remove_states(
        group_id,
        target_id,
        [(FACTOR_STATE, ""), (REMAINS_STATE, "")],
        dispatch_expire=False,
    )
    before = await get_user_score(group_id, target_id)
    after = before
    if before:
        after = await add_user_score(group_id, target_id, target_name, -before)
    lines = [
        f"{user_name} 消耗 {KILL_COST} 层“{STATE_LABEL}”，"
        "施放了冰上梅露露“杀死魔女”的魔法。",
        f"治愈之力化作利刃落在 {target_name} 身上：",
    ]
    if factor is not None:
        lines.append(f"{target_name} 的 {factor.data.layers} 层“魔女因子”尽数消散。")
    if remains is not None:
        lines.append(f"{target_name} 的“残骸”重新恢复了原本的形态。")
    if before == 0:
        lines.append(f"{target_name} 的决斗分数本就为 0。")
    elif after == 0:
        lines.append(f"{target_name} 的决斗分数从 {before} 归零。")
    else:
        lines.append(f"{target_name} 的决斗分数从 {before} 变为 {after}。")
    lines.append(layers_text)
    return "\n".join(lines)


kill_cmd = on_command(f"item.{ITEM_ID}.kill", rule=is_type(GroupMessageEvent))


@kill_cmd.handle()
async def handle_item_kill(
    bot: Bot, event: GroupMessageEvent, args: Message = CommandArg()
) -> None:
    """处理 /item.670.kill @使用对象：抹除目标的状态并令其决斗分数归零。"""
    if await get_state(event.group_id, event.user_id, MERURU_STATE) is None:
        # 不具有“冰上梅露露”状态：静默失败
        return
    targets = _parse_at_targets(args)
    if args.extract_plain_text().strip() or len(targets) != 1:
        await send_group_text(
            bot, event.group_id, _USAGE_KILL, event.message_id, label="道具消息"
        )
        return
    target_id = targets[0]
    if target_id in get_bot_list() or event.self_id == target_id:
        await send_group_text(
            bot,
            event.group_id,
            f"不能对机器人使用 /item.{ITEM_ID}.kill。",
            event.message_id,
            label="道具消息",
        )
        return
    name = sender_display_name(event)
    target_name = (
        name
        if target_id == event.user_id
        else await member_display_name(bot, event.group_id, target_id)
    )
    async with group_lock(event.group_id):
        text = await _resolve_kill(
            event.group_id, event.user_id, name, target_id, target_name
        )
    if text is None:
        return
    await send_group_text(bot, event.group_id, text, event.message_id, label="道具消息")
