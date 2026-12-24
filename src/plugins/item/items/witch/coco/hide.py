"""附属道具「躲藏」（编号 569，归属魔女 669 泽渡可可）：白色普通、Buff型。

使用后获得持续 1 小时的“躲藏”状态；若持有 669 泽渡可可，还会获得
613 魔女化（黑色诅咒获得流程：先发送完整信息、未被拦截时自动使用，即
增加 1 层“魔女因子”）。“躲藏”状态有效期间：

- 被他人发起决斗时，发起流程在 challenge 事件中被本模块阻断；
- 被他人发起道具交换时，/item.exchange 在登记前被本模块阻断；
- 被他人指定为道具使用对象时，/item.use 在消耗前被本模块阻断；
- 自己发起决斗（决斗创建后）、发起交换（登记成功后）或使用道具（使用
  后钩子）时，状态立即解除——诅咒的自动使用与「躲藏」自身不算主动使用。

重复使用 569 时新状态覆盖旧状态。

本模块经以下扩展点与其它子系统协作：决斗事件服务（challenge/created
事件，见 _shared/services/）、使用对象拦截与交换发起拦截/通知（见
core/actions.py）、道具使用后钩子（见 core/use.py）。

文案参考《魔法少女的魔女审判》的设定：“躲藏”是泽渡可可目睹家人被害后
留下的禁忌。
"""

from nonebot.adapters.onebot.v11 import Bot

from src.plugins._shared.onebot import send_group_text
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
    ItemUseContext,
    Quality,
    StateData,
    StateSpec,
    add_exchange_guard,
    add_exchange_hook,
    add_item_use_hook,
    add_use_target_guard,
    get_item_count,
    get_state,
    register_item,
    register_state,
    remove_state,
    set_state,
)
from src.plugins.item.items.witch._common import (
    acquire_factor_curse,
    send_duel_text,
)

# “躲藏”与所属魔女“泽渡可可”的道具编号、状态显示名
_ITEM_ID = "569"
_COCO_ITEM_ID = "669"
_STATE_LABEL = "躲藏"

# “躲藏”状态的持续时长（秒）：1 小时
_DURATION_SECONDS = 3600.0

# 决斗事件服务（由决斗插件提供；core/scores.py 已 require("duel")
# 保证服务已注册；服务缺失时本道具模块加载失败并被加载器忽略）
_event_service = require_service(DuelEventService)

_HIDE_STATE: StateSpec[StateData] = register_state(
    StateSpec(
        key=f"{_ITEM_ID}.hide",
        item_id=_ITEM_ID,
        label=_STATE_LABEL,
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
        duration_seconds=_DURATION_SECONDS,
    )
    await context.send(
        f"{context.user_name} 使用了 {context.item.label}，缩进阴影里屏住了呼吸。\n"
        "1 小时内，没有人能向你发起决斗、道具交换，"
        "也没有人能把你当作道具的使用对象。\n"
        "一旦自己发起决斗、发起交换或使用道具，就会暴露行踪。"
    )
    if await get_item_count(group_id, user_id, _COCO_ITEM_ID) < 1:
        return
    await context.send(
        f"{context.user_name} 怀里还揣着 {_COCO_ITEM_ID} 泽渡可可，"
        "而“躲藏”正是她最深的禁忌——魔女因子开始躁动。"
    )
    await acquire_factor_curse(
        context.bot, group_id, user_id, context.user_name, source="躲藏"
    )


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
        f"{initiator_name} 探出手去，“{_STATE_LABEL}”状态解除。",
        label="道具消息",
    )


async def _break_hide_on_item_use(context: ItemUseContext) -> None:
    """使用后钩子：主动使用道具时暴露行踪，“躲藏”状态解除。

    诅咒是获得后自动使用的，不算成员主动使用；「躲藏」自身只是继续
    躲藏，也不会解除状态。
    """
    if context.item.item_id == _ITEM_ID:
        return
    if context.item.quality is Quality.BLACK_CURSE:
        return
    if not await _has_hide(context.group_id, context.user_id):
        return
    await remove_state(context.group_id, context.user_id, _HIDE_STATE)
    await context.send(
        f"{context.user_name} 的动作掀开了遮蔽，“{_STATE_LABEL}”状态解除。"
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
    await send_duel_text(
        event,
        f"{event.challenger_name} 从阴影中现身，“{_STATE_LABEL}”状态解除。",
        source="躲藏",
    )


_event_service.subscribe(_block_challenge_to_hidden)
_event_service.subscribe(_break_hide_on_duel)
add_use_target_guard(_guard_use_target)
add_exchange_guard(_guard_exchange_target)
add_exchange_hook(_break_hide_on_exchange)
add_item_use_hook(_break_hide_on_item_use)

register_item(
    ItemDefinition(
        item_id=_ITEM_ID,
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
