"""道具「冰上梅露露」（编号 670）：金色传说、永久型。

使用后以“魔女因子”层数 n 为引，获得 2n 层永久“冰上梅露露”状态（层数
累加）。“冰上梅露露”状态提供以下能力：

- “/item.670.diagnose”查看自己的全部状态（状态键、槽位、层数、期限与
  消除消耗）；
- “/item.670.recover <状态键> [<槽位>]”消耗 3m+4 层“冰上梅露露”状态
  消除指定状态（m 为产生该状态的道具品质：黑色诅咒 -1、灰色垃圾 0……
  金色传说 5），可消除包括道具耐久状态与“冰上梅露露”自身在内的状态，
  不能消除“魔女因子”与“残骸”；消除不触发到期回调；“冰上梅露露”
  层数不足时指令不生效且不消耗层数；
- “/item.670.kill @使用对象”消耗 4 层“冰上梅露露”状态，令拥有“魔女
  因子”或“残骸”状态的对象失去全部“魔女因子”与“残骸”状态且决斗
  分数归零。

以上三个指令仅限持有“冰上梅露露”状态的成员使用，不具有该状态时静默
失败。使用条件为持有“魔女因子”状态（在 check 钩子中校验，不满足时
本次不消耗）。

自动抵消第 14 层“魔女因子”：本模块经黑色诅咒拦截钩子（
add_curse_interceptor，优先级为道具自身的品质金色传说）在获得 613
魔女化时询问：当持有“冰上梅露露”状态且“魔女因子”已达上限（13 层，
共享声明 FACTOR_LAYER_LIMIT）时，消耗 1 层“冰上梅露露”状态并拦下
本次诅咒，使“魔女因子”保持 13 层，优先于“魔女因子”转化为“残骸”。

隐藏效果：持有者失去 670 时（使用 670 自身除外，其余任何失去原因均
包括在内），获得一件 613 魔女化与持续 1 天的“遗弃者”状态；若已持有
“遗弃者”状态则不再触发。失去经框架的道具失去钩子（add_item_loss_hook）
检测：失去任意一件 670 即触发；使用 670 经自定义 consume 在移除期间
标记为自身消耗；隐藏效果经 acquire_curse 走完整的黑色诅咒获得流程。

文案参考《魔法少女的魔女审判》的设定：囚徒编号 670 的冰上梅露露拥有
【治愈】的魔法，能如倒转时间一般将对象恢复到原本形态，无论生物与
无机体都能复原；魔女化后连心灵的创伤也能治愈。她胆小爱哭、容易自责，
最害怕被抛弃，被留在暗处的她只能默默流泪。
"""

import math
import time
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

from nonebot import get_bots, logger, on_command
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
    FACTOR_LAYER_LIMIT,
    FACTOR_STATE,
    REMAINS_STATE,
    DurabilityData,
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemState,
    ItemUseContext,
    LayersData,
    NameOverrideData,
    Quality,
    StateData,
    StateScope,
    StateSpec,
    TimeZoneData,
    acquire_curse,
    add_curse_interceptor,
    add_item_loss_hook,
    add_user_score,
    get_item,
    get_state,
    get_state_spec,
    get_user_score,
    group_lock,
    list_states,
    quality_label,
    register_item,
    register_state,
    remove_item,
    remove_state,
    remove_states,
    set_state,
    state_label,
    update_state,
)

# 道具编号、状态显示名与 613 魔女化/魔女因子相关常量
_ITEM_ID = "670"
_STATE_LABEL = "冰上梅露露"
_ABANDONED_LABEL = "遗弃者"
_WITCH_ID = "613"

# 使用后获得的层数：魔女因子层数的 2 倍
_GAIN_MULTIPLIER = 2

# 恢复与抹除的层数消耗
_RECOVER_COST_BASE = 4
_RECOVER_COST_PER_QUALITY = 3
_KILL_COST = 4

# “遗弃者”状态的持续时间（秒）：1 天
_ABANDONED_DURATION_SECONDS = 86400.0

# 不能以 /item.670.recover 消除的共享状态
_PROTECTED_STATE_KEYS = frozenset({FACTOR_STATE.key, REMAINS_STATE.key})

# 指令用法与提示文案
_USAGE_RECOVER = f"用法：/item.{_ITEM_ID}.recover <状态键> [<槽位>]"
_USAGE_KILL = f"请 @ 一位群成员，用法：/item.{_ITEM_ID}.kill @使用对象"

# 剩余时间展示的最大单位数与 recover 的最大参数个数
_MAX_TIME_UNITS = 2
_RECOVER_MAX_ARGS = 2

# 当前任务是否正处于“使用 670 自身”的消耗过程（用于跳过隐藏效果）
_SELF_CONSUMING: ContextVar[bool] = ContextVar("meruru_self_consuming", default=False)

_MERURU_STATE: StateSpec[LayersData] = register_state(
    StateSpec(
        key=f"{_ITEM_ID}.meruru",
        item_id=_ITEM_ID,
        label=_STATE_LABEL,
        data_model=LayersData,
    )
)

_ABANDONED_STATE: StateSpec[StateData] = register_state(
    StateSpec(
        key=f"{_ITEM_ID}.abandoned",
        item_id=_ITEM_ID,
        label=_ABANDONED_LABEL,
        data_model=StateData,
    )
)


def _online_bot() -> Bot | None:
    """返回当前在线的机器人实例，没有可用实例时返回 None。"""
    bot = next(iter(get_bots().values()), None)
    return bot if isinstance(bot, Bot) else None


def _spec_display_label(spec: StateSpec[Any]) -> str:
    """返回状态声明的显示名（与 core.state_label 的回退顺序一致）。"""
    if spec.label is not None:
        return spec.label
    definition = get_item(spec.item_id)
    if definition is not None:
        return definition.name
    return spec.key


def _recover_cost(quality: Quality) -> int:
    """返回消除指定品质道具产生的状态所需的层数（3m+4）。"""
    return _RECOVER_COST_PER_QUALITY * quality.value + _RECOVER_COST_BASE


async def _check(context: ItemUseContext) -> str | None:
    """使用前校验：必须持有“魔女因子”状态；返回错误文案时不消耗。"""
    factor = await get_state(context.group_id, context.user_id, FACTOR_STATE)
    if factor is None or factor.data.layers < 1:
        return f"体内没有活跃的“魔女因子”，无法使用 {context.item.label}。"
    return None


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：以魔女因子层数 n 获得 2n 层“冰上梅露露”状态（层数累加）。"""
    group_id = context.group_id
    user_id = context.user_id
    factor = await get_state(group_id, user_id, FACTOR_STATE)
    layers = factor.data.layers if factor is not None else 0
    if layers < 1:
        # 不可达：check 已校验“魔女因子”，校验与消耗同处同步段
        logger.error(
            f"冰上梅露露：消耗后“魔女因子”已不活跃（群 {group_id}，成员 {user_id}）"
        )
        await context.send(f"体内没有活跃的“魔女因子”，{context.item.label} 没能生效。")
        return
    gained = layers * _GAIN_MULTIPLIER
    existing = await get_state(group_id, user_id, _MERURU_STATE)
    total = (existing.data.layers if existing is not None else 0) + gained
    await set_state(group_id, user_id, _MERURU_STATE, LayersData(layers=total))
    lines = [f"{context.user_name} 使用了 {context.item.label}。"]
    if existing is not None:
        lines.append(f"原有的“{_STATE_LABEL}”在治愈之光中继续叠加。")
    lines.extend(
        [
            "冰冷的手指拂过全身，时间仿佛倒退了一瞬——"
            f"以 {layers} 层“魔女因子”为引，获得 {gained} 层“{_STATE_LABEL}”"
            f"（共 {total} 层）。",
            f"使用“/item.{_ITEM_ID}.diagnose”查看自己的全部状态；",
            f"使用“/item.{_ITEM_ID}.recover <状态键> [<槽位>]”消耗 3m+4 层"
            "消除指定状态；",
            f"使用“/item.{_ITEM_ID}.kill @使用对象”消耗 {_KILL_COST} 层，"
            "抹除对方的“魔女因子”与“残骸”并令其决斗分数归零。",
        ]
    )
    await context.send("\n".join(lines))


async def _consume(context: ItemUseContext) -> bool:
    """消耗：移除一件 670，且不触发“失去 670”的隐藏效果。"""
    token = _SELF_CONSUMING.set(True)
    try:
        return await remove_item(context.group_id, context.user_id, _ITEM_ID)
    finally:
        _SELF_CONSUMING.reset(token)


async def _intercept_factor_overflow(context: ItemUseContext) -> bool:
    """黑色诅咒拦截：持有“冰上梅露露”时抵消第 14 层“魔女因子”。

    仅在获得 613 魔女化且“魔女因子”已达上限（13 层）时生效：消耗 1 层
    “冰上梅露露”并拦下本次诅咒，“魔女因子”保持 13 层，不会转化为
    “残骸”。未持有“冰上梅露露”时返回 False，交由其它拦截器与正常流程。
    """
    if context.item.item_id != _WITCH_ID:
        return False
    factor = await get_state(context.group_id, context.user_id, FACTOR_STATE)
    if factor is None or factor.data.layers < FACTOR_LAYER_LIMIT:
        return False
    state = await get_state(context.group_id, context.user_id, _MERURU_STATE)
    if state is None or state.data.layers < 1:
        return False
    updated = await update_state(
        context.group_id,
        context.user_id,
        _MERURU_STATE,
        lambda data: (
            data.model_copy(update={"layers": data.layers - 1})
            if data.layers > 1
            else None
        ),
    )
    remaining = updated.data.layers if updated is not None else 0
    logger.info(
        f"群 {context.group_id} 成员 {context.user_id} 的“{_STATE_LABEL}”"
        f"抚平了第 14 层“魔女因子”，剩余 {remaining} 层"
    )
    if remaining:
        state_text = f"“{_STATE_LABEL}”减少 1 层，剩余 {remaining} 层。"
    else:
        state_text = f"“{_STATE_LABEL}”耗尽了最后一丝治愈之力，消散了。"
    await context.send(
        f"{context.user_name} 的“{_STATE_LABEL}”泛起柔光，"
        f"黑色诅咒 {context.item.label} 带来的躁动被温柔地抚平了。\n"
        "第 14 层“魔女因子”被治愈，没能凝结成“残骸”；"
        f"“魔女因子”仍为 {factor.data.layers} 层。\n{state_text}"
    )
    return True


async def _on_item_lost(group_id: int, user_id: int, item_id: str) -> None:
    """道具失去钩子：持有者失去 670 时触发隐藏效果。

    使用 670 自身（自定义 consume 期间）不触发；失去任意一件 670 即
    触发；已持有“遗弃者”状态时不触发。触发时获得持续 1 天的“遗弃者”
    状态与一件 613 魔女化（经 acquire_curse 走完整诅咒获得流程）。
    """
    if item_id != _ITEM_ID or _SELF_CONSUMING.get():
        return
    if await get_state(group_id, user_id, _ABANDONED_STATE) is not None:
        return
    bot = _online_bot()
    if bot is None:
        logger.warning(
            f"冰上梅露露：机器人不在线，成员 {user_id} 失去 {_ITEM_ID} 的"
            f"隐藏效果未触发（群 {group_id}）"
        )
        return
    name = await member_display_name(bot, group_id, user_id)
    await set_state(
        group_id,
        user_id,
        _ABANDONED_STATE,
        StateData(),
        duration_seconds=_ABANDONED_DURATION_SECONDS,
    )
    await send_group_text(
        bot,
        group_id,
        f"{name} 失去了 {_ITEM_ID} {_STATE_LABEL}。\n"
        "被留在暗处的少女缩成一团，眼泪无声地滑落——"
        f"你成为了“{_ABANDONED_LABEL}”，获得一件 {_WITCH_ID} 魔女化，"
        "并陷入持续 1 天的“遗弃者”状态。",
        label="道具消息",
    )
    curse = get_item(_WITCH_ID)
    if curse is None or curse.quality is not Quality.BLACK_CURSE:
        logger.error(
            f"冰上梅露露：道具 {_WITCH_ID} 缺失或不是黑色诅咒，"
            f"隐藏效果未发放诅咒（群 {group_id}，成员 {user_id}）"
        )
        return
    await acquire_curse(bot, group_id, user_id, name, curse)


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
    if state.key in _PROTECTED_STATE_KEYS:
        parts.append("不可消除")
    else:
        definition = get_item(state.item_id)
        if definition is None:
            parts.append("无法消除")
        else:
            parts.append(f"消除消耗 {_recover_cost(definition.quality)} 层")
    details = "，".join(parts)
    return f"{index}. “{state_label(state)}”（{location}）：{details}"


diagnose_cmd = on_command(f"item.{_ITEM_ID}.diagnose", rule=is_type(GroupMessageEvent))


@diagnose_cmd.handle()
async def handle_item_diagnose(bot: Bot, event: GroupMessageEvent) -> None:
    """处理 /item.670.diagnose：查看自己的全部状态（仅限持有状态者）。"""
    state = await get_state(event.group_id, event.user_id, _MERURU_STATE)
    if state is None:
        # 不具有“冰上梅露露”状态：静默失败
        return
    name = sender_display_name(event)
    states = await list_states(event.group_id, event.user_id)
    now = time.time()
    lines = [f"{name} 的状态（“{_STATE_LABEL}”共 {state.data.layers} 层）："]
    lines.extend(
        _diagnose_line(index, item_state, now)
        for index, item_state in enumerate(states, start=1)
    )
    lines.append(
        f"使用“/item.{_ITEM_ID}.recover <状态键> [<槽位>]”消除状态，"
        "状态键与槽位见每条状态后的括号。"
    )
    await send_group_text(
        bot, event.group_id, "\n".join(lines), event.message_id, label="道具消息"
    )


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
    label = _spec_display_label(spec)
    if key in _PROTECTED_STATE_KEYS:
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
    cost = _recover_cost(definition.quality)
    layers = meruru.data.layers
    if layers < cost:
        return (
            f"消除“{request.label}”需要消耗 {cost} 层“{_STATE_LABEL}”"
            f"（{definition.label}为{quality_label(definition.quality)}品质），"
            f"你只有 {layers} 层，无法消除。"
        )
    slot_text = f"，槽位 {request.slot}" if request.slot else ""
    if request.spec.key == _MERURU_STATE.key:
        await remove_state(
            request.group_id, request.user_id, _MERURU_STATE, dispatch_expire=False
        )
        return (
            f"{request.name} 消耗 {cost} 层“{_STATE_LABEL}”的治愈之力，"
            f"将“{_STATE_LABEL}”状态自身也一并消除了。"
        )
    remaining = layers - cost
    if remaining > 0:
        await set_state(
            request.group_id,
            request.user_id,
            _MERURU_STATE,
            LayersData(layers=remaining),
        )
        layers_text = f"“{_STATE_LABEL}”剩余 {remaining} 层。"
    else:
        await remove_state(
            request.group_id, request.user_id, _MERURU_STATE, dispatch_expire=False
        )
        layers_text = f"“{_STATE_LABEL}”耗尽了最后 {cost} 层，消散了。"
    await remove_state(
        request.group_id,
        request.user_id,
        request.spec,
        slot=request.slot,
        dispatch_expire=False,
    )
    return (
        f"{request.name} 消耗 {cost} 层“{_STATE_LABEL}”，"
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
    meruru = await get_state(group_id, user_id, _MERURU_STATE)
    if meruru is None:
        return None
    request = _RecoverContext(group_id, user_id, name, spec, label, slot)
    return await _recover_state(request, meruru)


recover_cmd = on_command(f"item.{_ITEM_ID}.recover", rule=is_type(GroupMessageEvent))


@recover_cmd.handle()
async def handle_item_recover(
    bot: Bot, event: GroupMessageEvent, args: Message = CommandArg()
) -> None:
    """处理 /item.670.recover：消耗层数消除自己身上的指定状态。"""
    if await get_state(event.group_id, event.user_id, _MERURU_STATE) is None:
        # 不具有“冰上梅露露”状态：静默失败
        return
    tokens = args.extract_plain_text().split()
    name = sender_display_name(event)
    async with group_lock(event.group_id):
        text = await _resolve_recover(event.group_id, event.user_id, name, tokens)
    if text is None:
        return
    await send_group_text(bot, event.group_id, text, event.message_id, label="道具消息")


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
    meruru = await get_state(group_id, user_id, _MERURU_STATE)
    if meruru is None:
        return None
    layers = meruru.data.layers
    if layers < _KILL_COST:
        return (
            f"使用“杀死魔女”的魔法需要消耗 {_KILL_COST} 层“{_STATE_LABEL}”，"
            f"你只有 {layers} 层，无法施展。"
        )
    factor = await get_state(group_id, target_id, FACTOR_STATE)
    remains = await get_state(group_id, target_id, REMAINS_STATE)
    if factor is None and remains is None:
        return f"{target_name} 没有“魔女因子”或“残骸”状态，无法被抹除。"
    remaining = layers - _KILL_COST
    if remaining > 0:
        await set_state(group_id, user_id, _MERURU_STATE, LayersData(layers=remaining))
        layers_text = f"“{_STATE_LABEL}”剩余 {remaining} 层。"
    else:
        await remove_state(group_id, user_id, _MERURU_STATE, dispatch_expire=False)
        layers_text = f"“{_STATE_LABEL}”耗尽了最后 {_KILL_COST} 层，消散了。"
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
        f"{user_name} 消耗 {_KILL_COST} 层“{_STATE_LABEL}”，"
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


kill_cmd = on_command(f"item.{_ITEM_ID}.kill", rule=is_type(GroupMessageEvent))


@kill_cmd.handle()
async def handle_item_kill(
    bot: Bot, event: GroupMessageEvent, args: Message = CommandArg()
) -> None:
    """处理 /item.670.kill @使用对象：抹除目标的状态并令其决斗分数归零。"""
    if await get_state(event.group_id, event.user_id, _MERURU_STATE) is None:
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
            f"不能对机器人使用 /item.{_ITEM_ID}.kill。",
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


add_curse_interceptor(_intercept_factor_overflow, priority=Quality.GOLD)
add_item_loss_hook(_on_item_lost)

register_item(
    ItemDefinition(
        item_id=_ITEM_ID,
        name="冰上梅露露",
        quality=Quality.GOLD,
        kind=ItemKind.PERMANENT,
        description="修复异常状态",
        effect=(
            "使用后获得2n层“冰上梅露露”状态（n为“魔女因子”层数）。\n"
            "“冰上梅露露”状态：\n"
            f'可以使用"/item.{_ITEM_ID}.diagnose"查看自己的所有状态；\n'
            f'可以消耗3m+4层“冰上梅露露”状态使用"/item.{_ITEM_ID}.recover '
            '<状态键> [<槽位>]"消除指定状态（m指产生该状态的道具的品质，'
            "黑色诅咒为-1，灰色垃圾为0……金色传说为5，不能消除“魔女因子”"
            "和“残骸”状态）；\n"
            f'可以消耗4层“冰上梅露露”状态使用"/item.{_ITEM_ID}.kill @使用对象"'
            "令拥有“魔女因子”或“残骸”状态的使用对象失去全部“魔女因子”和"
            "“残骸”状态且决斗分数归零；\n"
            "获得613 魔女化时，若已拥有13层魔女因子，"
            "自动消耗1层“冰上梅露露”状态抵消该诅咒。"
        ),
        condition="拥有“魔女因子”状态",
        note="囚徒编号670冰上梅露露，拥有【治愈】的魔法",
        behavior=ItemBehavior(
            check=_check,
            use=_handle_use,
            consume=_consume,
        ),
    )
)
