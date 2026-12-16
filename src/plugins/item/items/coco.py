"""道具组「泽渡可可」（669 泽渡可可、569 躲藏）。

669 泽渡可可（绿色精良、Buff型）：使用后获得持续 n 天的“千里眼”状态
（n 为使用时的“魔女因子”层数，即 1~13 天）。使用条件：持有“魔女因子”
状态（校验在 check 钩子中，不满足时本次不消耗）。“千里眼”状态有效
期间，其他人向持有者发起决斗时，本模块在决斗创建后（订阅 created 事件）
于群里播报发起者的决斗分数、道具与状态：千里眼能知晓正在注视自己之
人的状况，有人向你发起决斗时正是对方在注视你。

569 躲藏（白色普通、Buff型）：使用后获得持续 1 小时的“躲藏”状态；
若持有 669 泽渡可可，还会获得 613 魔女化（黑色诅咒获得流程：先发送
完整信息、未被拦截时自动使用，即增加 1 层“魔女因子”）。“躲藏”状态
有效期间：

- 被他人发起决斗时，发起流程在 challenge 事件中被本模块阻断；
- 被他人发起道具交换时，/item.exchange 在登记前被本模块阻断；
- 被他人指定为道具使用对象时，/item.use 在消耗前被本模块阻断；
- 自己发起决斗（决斗创建后）、发起交换（登记成功后）或使用道具（使用
  后钩子）时，状态立即解除——诅咒的自动使用与「躲藏」自身不算主动使用。

重复使用 669 或 569 时新状态覆盖旧状态（669 按当时层数重算时长）。

本模块经以下扩展点与其它子系统协作：决斗事件服务（challenge/created
事件，见 _shared/services/）、使用对象拦截与交换发起拦截/通知（见
core/actions.py）、道具使用后钩子（见 core/use.py）。

文案参考《魔法少女的魔女审判》的设定：囚犯编号 669 的泽渡可可拥有
【千里眼】的魔法，能知晓正在注视自己之人的状况，也能经照片或影像看到
远处之人的情形；她是靠游戏实况与闲聊谋生的主播，毒舌、见风使舵，
而“躲藏”正是她目睹家人被害后留下的禁忌。
"""

from typing import Any

from nonebot import get_bots, logger
from nonebot.adapters.onebot.v11 import Bot

from src.plugins._shared.onebot import send_group_text
from src.plugins._shared.services import (
    DuelEvent,
    DuelEventKind,
    DuelEventService,
    require_service,
)
from src.plugins.item.core import (
    FACTOR_STATE,
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemState,
    ItemUseContext,
    LayersData,
    Quality,
    StateData,
    StateSpec,
    acquire_curse,
    add_exchange_guard,
    add_exchange_hook,
    add_item_use_hook,
    add_use_target_guard,
    get_item,
    get_item_count,
    get_state,
    get_user_score,
    list_states,
    list_user_items,
    register_item,
    register_state,
    remove_state,
    set_state,
    state_label,
)

# 道具编号与状态显示名
_ITEM_ID = "669"
_STATE_LABEL = "千里眼"

# 613 魔女化（黑色诅咒，见 items/witch.py）的道具编号：“千里眼”的持续
# 时长为“魔女因子”层数 × 1 天（层数状态读取共享声明 FACTOR_STATE）
_FACTOR_ITEM_ID = "613"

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


async def _send_duel_text(event: DuelEvent, text: str) -> None:
    """向决斗所在群发送道具消息（机器人离线或发送失败仅记录日志）。"""
    bot = get_bots().get(str(event.bot_self_id))
    if not isinstance(bot, Bot):
        logger.warning(
            f"千里眼消息未发送：机器人 {event.bot_self_id} 不在线"
            f"（群 {event.group_id}）"
        )
        return
    await send_group_text(bot, event.group_id, text, label="道具消息")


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
    await _send_duel_text(event, await _intel_text(event))


_event_service.subscribe(_on_duel_event)


async def _check(context: ItemUseContext) -> str | None:
    """使用前校验：必须持有“魔女因子”状态；返回错误文案时不消耗。"""
    factor = await get_state(context.group_id, context.user_id, FACTOR_STATE)
    if factor is None or factor.data.layers < 1:
        return f"体内没有活跃的“魔女因子”，无法使用 {context.item.label}。"
    return None


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：以“魔女因子”层数为天数，获得“千里眼”状态。"""
    group_id = context.group_id
    user_id = context.user_id
    factor = await get_state(group_id, user_id, FACTOR_STATE)
    layers = factor.data.layers if factor is not None else 0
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

# 「躲藏」的道具编号与状态显示名
_HIDE_ID = "569"
_HIDE_STATE_LABEL = "躲藏"

# “躲藏”状态的持续时长（秒）：1 小时
_HIDE_DURATION_SECONDS = 3600.0

# 持有 669 时使用「躲藏」触发的禁忌：获得 613 魔女化
_CURSE_ITEM_ID = "613"

_HIDE_STATE: StateSpec[StateData] = register_state(
    StateSpec(
        key=f"{_HIDE_ID}.hide",
        item_id=_HIDE_ID,
        label=_HIDE_STATE_LABEL,
        data_model=StateData,
    )
)


async def _has_hide(group_id: int, user_id: int) -> bool:
    """判断成员是否持有有效的“躲藏”状态（已过期等待清理的不计入）。"""
    return await get_state(group_id, user_id, _HIDE_STATE) is not None


async def _handle_hide_use(context: ItemUseContext) -> None:
    """使用效果：获得持续 1 小时的“躲藏”；持有 669 时获得 613 魔女化。

    先登记状态再发送提示：提示经发送排队期间状态已生效，期间到来的
    决斗/交换/道具使用都能被正常拦截。诅咒经黑色诅咒获得流程处理
    （先发送完整信息，未被拦截时自动使用）。
    """
    group_id = context.group_id
    user_id = context.user_id
    await set_state(
        group_id,
        user_id,
        _HIDE_STATE,
        StateData(),
        duration_seconds=_HIDE_DURATION_SECONDS,
    )
    await context.send(
        f"{context.user_name} 使用了 {context.item.label}，缩进阴影里屏住了呼吸。\n"
        "1 小时内，没有人能向你发起决斗、道具交换，"
        "也没有人能把你当作道具的使用对象。\n"
        "一旦自己发起决斗、发起交换或使用道具，就会暴露行踪。"
    )
    if await get_item_count(group_id, user_id, _ITEM_ID) < 1:
        return
    curse = get_item(_CURSE_ITEM_ID)
    if curse is None:
        # 不可达：613 与本道具同属本插件，注册表运行期不变
        logger.error(f"躲藏：诅咒道具 {_CURSE_ITEM_ID} 未注册（群 {group_id}）")
        return
    await context.send(
        f"{context.user_name} 怀里还揣着 {_ITEM_ID} 泽渡可可，"
        "而“躲藏”正是她最深的禁忌——魔女因子开始躁动。"
    )
    await acquire_curse(context.bot, group_id, user_id, context.user_name, curse)


async def _guard_use_target(group_id: int, user_id: int, target_id: int) -> str | None:
    """使用对象拦截：正在“躲藏”的成员不能被他人指定为道具使用对象。"""
    if user_id == target_id or not await _has_hide(group_id, target_id):
        return None
    return "对方正在躲藏，无法被指定为道具的使用对象。"


async def _guard_exchange_target(
    group_id: int, _initiator_id: int, target_id: int
) -> str | None:
    """交换发起拦截：无法向正在“躲藏”的成员发起道具交换。"""
    if not await _has_hide(group_id, target_id):
        return None
    return "对方正在躲藏，无法向他发起道具交换。"


async def _break_hide_on_exchange(
    bot: Bot, group_id: int, initiator_id: int, initiator_name: str
) -> None:
    """交换发起通知：发起交换的成员暴露行踪，“躲藏”状态解除。"""
    if not await _has_hide(group_id, initiator_id):
        return
    await remove_state(group_id, initiator_id, _HIDE_STATE)
    await send_group_text(
        bot,
        group_id,
        f"{initiator_name} 探出手去，“{_HIDE_STATE_LABEL}”状态解除。",
        label="道具消息",
    )


async def _break_hide_on_item_use(context: ItemUseContext) -> None:
    """使用后钩子：主动使用道具时暴露行踪，“躲藏”状态解除。

    诅咒是获得后自动使用的，不算成员主动使用；「躲藏」自身只是继续
    躲藏，也不会解除状态。
    """
    if context.item.item_id == _HIDE_ID:
        return
    if context.item.quality is Quality.BLACK_CURSE:
        return
    if not await _has_hide(context.group_id, context.user_id):
        return
    await remove_state(context.group_id, context.user_id, _HIDE_STATE)
    await context.send(
        f"{context.user_name} 的动作掀开了遮蔽，“{_HIDE_STATE_LABEL}”状态解除。"
    )


async def _block_challenge_to_hidden(event: DuelEvent) -> None:
    """决斗事件处理：被发起方持有有效的“躲藏”时阻断本次发起。"""
    if event.kind is not DuelEventKind.CHALLENGE:
        return
    if await _has_hide(event.group_id, event.opponent_id):
        event.block_reason = f"{event.opponent_name} 正在躲藏，无法向他发起决斗。"


async def _break_hide_on_duel(event: DuelEvent) -> None:
    """决斗事件处理：决斗创建后发起方暴露行踪，“躲藏”状态解除。"""
    if event.kind is not DuelEventKind.CREATED:
        return
    if not await _has_hide(event.group_id, event.challenger_id):
        return
    await remove_state(event.group_id, event.challenger_id, _HIDE_STATE)
    await _send_duel_text(
        event,
        f"{event.challenger_name} 从阴影中现身，“{_HIDE_STATE_LABEL}”状态解除。",
    )


_event_service.subscribe(_block_challenge_to_hidden)
_event_service.subscribe(_break_hide_on_duel)
add_use_target_guard(_guard_use_target)
add_exchange_guard(_guard_exchange_target)
add_exchange_hook(_break_hide_on_exchange)
add_item_use_hook(_break_hide_on_item_use)

register_item(
    ItemDefinition(
        item_id=_HIDE_ID,
        name="躲藏",
        quality=Quality.WHITE,
        kind=ItemKind.BUFF,
        description="躲起来",
        effect=(
            "使用后获得持续1小时的“躲藏”状态；"
            "若持有669泽渡可可，则获得613 魔女化。\n"
            "“躲藏”状态：无法被发起决斗，无法被发起道具交换请求，"
            "无法成为他人使用道具的使用对象；"
            "自己发起决斗、发起道具交换请求或使用道具时状态消失。"
        ),
        note="不要被发现",
        behavior=ItemBehavior(
            use=_handle_hide_use,
        ),
    )
)
