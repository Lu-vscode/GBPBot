"""670 冰上梅露露的 /item.670.recover 指令。"""

from dataclasses import dataclass
from typing import Any

from nonebot import logger, on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message
from nonebot.params import CommandArg
from nonebot.rule import is_type

from src.plugins._shared.onebot import send_group_text, sender_display_name
from src.plugins.item.core import (
    ItemDefinition,
    ItemState,
    LayersData,
    StateScope,
    StateSpec,
    get_item,
    get_state,
    get_state_spec,
    group_lock,
    quality_label,
    remove_state,
    set_state,
)
from src.plugins.item.items.witch.meruru.states import (
    ITEM_ID,
    MERURU_STATE,
    PROTECTED_STATE_KEYS,
    STATE_LABEL,
    recover_cost,
    spec_display_label,
)

# 指令用法与最大参数个数
_USAGE_RECOVER = f"用法：/item.{ITEM_ID}.recover <状态键> [<槽位>]"
_RECOVER_MAX_ARGS = 2


def _parse_recover_target(
    tokens: list[str],
) -> tuple[StateSpec[Any], str, str] | str:
    """解析并校验 /item.670.recover 的状态键与槽位参数。

    返回 (状态声明, 状态显示名, 槽位) 或错误提示文案。
    """
    if len(tokens) not in (1, _RECOVER_MAX_ARGS):
        return _USAGE_RECOVER
    key = tokens[0]
    slot = tokens[1] if len(tokens) == _RECOVER_MAX_ARGS else ""
    spec = get_state_spec(key)
    if spec is None:
        return f"状态 {key} 不存在。"
    label = spec_display_label(spec)
    if key in PROTECTED_STATE_KEYS:
        return f"“{label}”状态无法被消除。"
    if spec.scope is StateScope.MEMBER_MULTI:
        if not slot:
            return f"状态 {key} 为多实例状态，请指定槽位。{_USAGE_RECOVER}"
    elif slot:
        return f"状态 {key} 没有槽位，无需指定槽位。{_USAGE_RECOVER}"
    return (spec, label, slot)


@dataclass(frozen=True)
class _RecoverContext:
    """一次 /item.670.recover 的请求信息（成员、操作者显示名与目标状态）。"""

    group_id: int
    user_id: int
    name: str
    spec: StateSpec[Any]
    label: str
    slot: str


async def _apply_recover(
    request: _RecoverContext,
    meruru: ItemState[LayersData],
    definition: ItemDefinition,
) -> str:
    """结算一次 /item.670.recover：消耗层数并消除目标状态。"""
    cost = recover_cost(definition.quality)
    layers = meruru.data.layers
    if layers < cost:
        return (
            f"消除“{request.label}”需要消耗 {cost} 层“{STATE_LABEL}”"
            f"（{definition.label}为{quality_label(definition.quality)}品质），"
            f"你只有 {layers} 层，无法消除。"
        )
    slot_text = f"，槽位 {request.slot}" if request.slot else ""
    if request.spec.key == MERURU_STATE.key:
        await remove_state(
            request.group_id, request.user_id, MERURU_STATE, dispatch_expire=False
        )
        return (
            f"{request.name} 消耗 {cost} 层“{STATE_LABEL}”的治愈之力，"
            f"将“{STATE_LABEL}”状态自身也一并消除了。"
        )
    remaining = layers - cost
    if remaining > 0:
        await set_state(
            request.group_id,
            request.user_id,
            MERURU_STATE,
            LayersData(layers=remaining),
        )
        layers_text = f"“{STATE_LABEL}”剩余 {remaining} 层。"
    else:
        await remove_state(
            request.group_id, request.user_id, MERURU_STATE, dispatch_expire=False
        )
        layers_text = f"“{STATE_LABEL}”耗尽了最后 {cost} 层，消散了。"
    await remove_state(
        request.group_id,
        request.user_id,
        request.spec,
        slot=request.slot,
        dispatch_expire=False,
    )
    return (
        f"{request.name} 消耗 {cost} 层“{STATE_LABEL}”，"
        f"将异常状态“{request.label}”（{request.spec.key}{slot_text}）"
        "恢复到了原本的形态。\n"
        f"{layers_text}"
    )


async def _recover_state(
    request: _RecoverContext, meruru: ItemState[LayersData]
) -> str:
    """校验目标状态与来源道具后结算 /item.670.recover。"""
    target = await get_state(
        request.group_id, request.user_id, request.spec, slot=request.slot
    )
    if target is None:
        slot_text = f"（槽位 {request.slot}）" if request.slot else ""
        return f"你没有状态“{request.label}”{slot_text}。"
    definition = get_item(request.spec.item_id)
    if definition is None:
        logger.error(
            f"冰上梅露露：状态 {request.spec.key} 的来源道具 "
            f"{request.spec.item_id} 未注册"
            f"（群 {request.group_id}，成员 {request.user_id}）"
        )
        return f"无法识别状态“{request.label}”的来源道具，未能消除。"
    return await _apply_recover(request, meruru, definition)


async def _resolve_recover(
    group_id: int, user_id: int, name: str, tokens: list[str]
) -> str | None:
    """在群锁内执行一次 /item.670.recover 的校验与结算，返回回复文案。

    不具有“冰上梅露露”状态（并发下被消耗）时返回 None（静默失败）。
    """
    parsed = _parse_recover_target(tokens)
    if isinstance(parsed, str):
        return parsed
    spec, label, slot = parsed
    meruru = await get_state(group_id, user_id, MERURU_STATE)
    if meruru is None:
        return None
    request = _RecoverContext(group_id, user_id, name, spec, label, slot)
    return await _recover_state(request, meruru)


recover_cmd = on_command(f"item.{ITEM_ID}.recover", rule=is_type(GroupMessageEvent))


@recover_cmd.handle()
async def handle_item_recover(
    bot: Bot, event: GroupMessageEvent, args: Message = CommandArg()
) -> None:
    """处理 /item.670.recover：消耗层数消除自己身上的指定状态。"""
    if await get_state(event.group_id, event.user_id, MERURU_STATE) is None:
        # 不具有“冰上梅露露”状态：静默失败
        return
    tokens = args.extract_plain_text().split()
    name = sender_display_name(event)
    async with group_lock(event.group_id):
        text = await _resolve_recover(event.group_id, event.user_id, name, tokens)
    if text is None:
        return
    await send_group_text(bot, event.group_id, text, event.message_id, label="道具消息")
