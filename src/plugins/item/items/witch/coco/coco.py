"""669 泽渡可可（绿色精良、Buff型）：“千里眼”魔女。

使用后获得持续 n 天的“千里眼”状态（n 为使用时的“魔女因子”层数，即
1~13 天）。使用条件：持有“魔女因子”状态（校验在 check 钩子中，不满足
时本次不消耗）。“千里眼”状态有效期间，其他人向持有者发起决斗时，本模块
在决斗创建后（订阅 created 事件）于群里播报发起者的决斗分数、道具与状态：
千里眼能知晓正在注视自己之人的状况，有人向你发起决斗时正是对方在注视你。

重复使用 669 时新状态覆盖旧状态（按当时层数重算时长）。

本模块经决斗事件服务（created 事件，见 _shared/services/）协作，消息发送
经魔女组共享辅助完成。

文案参考《魔法少女的魔女审判》的设定：囚犯编号 669 的泽渡可可拥有
【千里眼】的魔法，能知晓正在注视自己之人的状况，也能经照片或影像看到
远处之人的情形；她是靠游戏实况与闲聊谋生的主播，毒舌、见风使舵。
"""

from typing import Any

from nonebot import logger

from src.plugins._shared.services import (
    DuelEvent,
    DuelEventKind,
    DuelEventService,
    require_service,
)
from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemState,
    ItemUseContext,
    LayersData,
    Quality,
    StateData,
    StateSpec,
    get_state,
    get_user_score,
    list_states,
    list_user_items,
    register_item,
    register_state,
    set_state,
    state_label,
)
from src.plugins.item.items.witch._common import (
    factor_layers,
    require_factor,
    send_duel_text,
)

# 道具编号与状态显示名
_ITEM_ID = "669"
_STATE_LABEL = "千里眼"

# 一天的秒数：“千里眼”的持续时长为“魔女因子”层数 × 1 天
_SECONDS_PER_DAY = 86400.0

# 决斗事件服务（由决斗插件提供；core/scores.py 已 require("duel")
# 保证服务已注册；服务缺失时本道具模块加载失败并被加载器忽略）
_event_service = require_service(DuelEventService)

_CLAIRVOYANCE_STATE: StateSpec[StateData] = register_state(
    StateSpec(
        key=f"{_ITEM_ID}.clairvoyance",
        item_id=_ITEM_ID,
        label=_STATE_LABEL,
        data_model=StateData,
    )
)


def _state_text(state: ItemState[Any]) -> str:
    """返回单个状态的显示文本：显示名，层数类状态附上层数。"""
    label = state_label(state)
    if isinstance(state.data, LayersData):
        return f"“{label}”（{state.data.layers}层）"
    return f"“{label}”"


def _format_states(states: list[ItemState[Any]]) -> str:
    """把状态列表格式化为顿号分隔的显示文本（按状态 ID 升序、去重）。"""
    if not states:
        return "无"
    texts = dict.fromkeys(_state_text(state) for state in states)
    return "、".join(texts)


def _format_items(entries: list[tuple[ItemDefinition, int]]) -> str:
    """把道具清单格式化为“<编号> <名称>×数量”的顿号分隔文本。"""
    if not entries:
        return "无"
    return "、".join(f"{definition.label}×{count}" for definition, count in entries)


async def _intel_text(event: DuelEvent) -> str:
    """生成千里眼的视野播报：发起者的决斗分数、道具与状态。"""
    group_id = event.group_id
    challenger_id = event.challenger_id
    score = await get_user_score(group_id, challenger_id)
    items = await list_user_items(group_id, challenger_id)
    states = await list_states(group_id, challenger_id)
    return "\n".join(
        (
            f"{event.opponent_name} 的“{_STATE_LABEL}”捕捉到了目光。",
            f"{event.challenger_name} 向你发起了决斗——",
            f"决斗分数：{score}",
            f"道具：{_format_items(items)}",
            f"状态：{_format_states(states)}",
        )
    )


async def _on_duel_event(event: DuelEvent) -> None:
    """决斗事件处理：决斗创建后，被发起方持有有效的“千里眼”状态时
    播报发起者的决斗分数、道具与状态。

    订阅 created 事件（而非发起前的 challenge 事件）：本次发起被其它
    道具阻断时不会创建决斗，也就不会产生视野播报。
    """
    if event.kind is not DuelEventKind.CREATED:
        return
    if await get_state(event.group_id, event.opponent_id, _CLAIRVOYANCE_STATE) is None:
        return
    await send_duel_text(event, await _intel_text(event), source="千里眼")


_event_service.subscribe(_on_duel_event)


async def _check(context: ItemUseContext) -> str | None:
    """使用前校验：必须持有“魔女因子”状态；返回错误文案时不消耗。"""
    return await require_factor(context)


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：以“魔女因子”层数为天数，获得“千里眼”状态。"""
    group_id = context.group_id
    user_id = context.user_id
    layers = await factor_layers(group_id, user_id)
    if layers < 1:
        # 不可达：check 已校验“魔女因子”，校验与消耗同处同步段
        logger.error(
            f"千里眼：消耗后“魔女因子”已不活跃（群 {group_id}，成员 {user_id}）"
        )
        await context.send(f"体内没有活跃的“魔女因子”，{context.item.label} 没能生效。")
        return
    existing = await get_state(group_id, user_id, _CLAIRVOYANCE_STATE)
    await set_state(
        group_id,
        user_id,
        _CLAIRVOYANCE_STATE,
        StateData(),
        duration_seconds=layers * _SECONDS_PER_DAY,
    )
    lines = [
        f"{context.user_name} 使用了 {context.item.label}。",
        f"以 {layers} 层“魔女因子”为天线，“{_STATE_LABEL}”睁开了，将持续 {layers} 天。",
        "此后有人向你发起决斗时，他的分数、道具与状态都会被一眼看穿。",
    ]
    if existing is not None:
        lines.insert(
            1, f"原有的“{_STATE_LABEL}”被镜头重新对焦，持续时长按当前层数重算。"
        )
    await context.send("\n".join(lines))


register_item(
    ItemDefinition(
        item_id=_ITEM_ID,
        name="泽渡可可",
        quality=Quality.GREEN,
        kind=ItemKind.BUFF,
        description="看到决斗发起者的状态",
        effect=(
            "使用后获得持续n天的“千里眼”状态（n为“魔女因子”层数）。\n"
            "“千里眼”状态：当其他人向你发起决斗时，"
            "bot会显示发起者的决斗分数、道具和状态。"
        ),
        condition="拥有“魔女因子”状态",
        note="囚徒编号669泽渡可可，拥有【千里眼】的魔法",
        behavior=ItemBehavior(
            check=_check,
            use=_handle_use,
        ),
    )
)
