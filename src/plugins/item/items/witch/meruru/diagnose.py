"""670 冰上梅露露的 /item.670.diagnose 指令。"""

import math
import time
from typing import Any

from nonebot import on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent
from nonebot.rule import is_type

from src.plugins._shared.onebot import send_group_text, sender_display_name
from src.plugins.item.core import (
    DurabilityData,
    ItemState,
    LayersData,
    NameOverrideData,
    TimeZoneData,
    get_item,
    get_state,
    list_states,
    state_label,
)
from src.plugins.item.items.witch.meruru.states import (
    ITEM_ID,
    MERURU_STATE,
    PROTECTED_STATE_KEYS,
    STATE_LABEL,
    recover_cost,
)

# 剩余时间展示的最大单位数
_MAX_TIME_UNITS = 2


def _format_remaining(seconds: float) -> str:
    """把剩余秒数转为简洁的中文时长（最多显示两个非零单位）。"""
    total = max(1, math.ceil(seconds))
    parts: list[str] = []
    for unit_seconds, unit in ((86400, "天"), (3600, "小时"), (60, "分钟")):
        if len(parts) >= _MAX_TIME_UNITS:
            break
        value, total = divmod(total, unit_seconds)
        if value:
            parts.append(f"{value}{unit}")
    if total and len(parts) < _MAX_TIME_UNITS:
        parts.append(f"{total}秒")
    return "".join(parts) or "1秒"


def _state_data_text(state: ItemState[Any]) -> str:
    """返回状态附加数据的简要展示文本（不支持的模型返回空字符串）。"""
    data = state.data
    if isinstance(data, LayersData):
        return f"层数 {data.layers}"
    if isinstance(data, DurabilityData):
        remaining = "、".join(str(value) for value in data.remaining)
        return f"耗损副本剩余耐久 {remaining}"
    if isinstance(data, TimeZoneData):
        return f"时区 {data.label}"
    if isinstance(data, NameOverrideData):
        return f"称呼 {data.replacement}"
    return ""


def _diagnose_line(index: int, state: ItemState[Any], now: float) -> str:
    """生成单个状态在 diagnose 中的展示行。"""
    location = state.key if not state.slot else f"{state.key}，槽位 {state.slot}"
    parts: list[str] = []
    data_text = _state_data_text(state)
    if data_text:
        parts.append(data_text)
    if state.expires_at is None:
        parts.append("期限永久")
    else:
        parts.append(f"期限剩余 {_format_remaining(state.expires_at - now)}")
    if state.key in PROTECTED_STATE_KEYS:
        parts.append("不可消除")
    else:
        definition = get_item(state.item_id)
        if definition is None:
            parts.append("无法消除")
        else:
            parts.append(f"消除消耗 {recover_cost(definition.quality)} 层")
    details = "，".join(parts)
    return f"{index}. “{state_label(state)}”（{location}）：{details}"


diagnose_cmd = on_command(f"item.{ITEM_ID}.diagnose", rule=is_type(GroupMessageEvent))


@diagnose_cmd.handle()
async def handle_item_diagnose(bot: Bot, event: GroupMessageEvent) -> None:
    """处理 /item.670.diagnose：查看自己的全部状态（仅限持有状态者）。"""
    state = await get_state(event.group_id, event.user_id, MERURU_STATE)
    if state is None:
        # 不具有“冰上梅露露”状态：静默失败
        return
    name = sender_display_name(event)
    states = await list_states(event.group_id, event.user_id)
    now = time.time()
    lines = [f"{name} 的状态（“{STATE_LABEL}”共 {state.data.layers} 层）："]
    lines.extend(
        _diagnose_line(index, item_state, now)
        for index, item_state in enumerate(states, start=1)
    )
    lines.append(
        f"使用“/item.{ITEM_ID}.recover <状态键> [<槽位>]”消除状态，"
        "状态键与槽位见每条状态后的括号。"
    )
    await send_group_text(
        bot, event.group_id, "\n".join(lines), event.message_id, label="道具消息"
    )
