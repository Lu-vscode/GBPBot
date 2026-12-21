"""道具「先验卜辞」（编号 025）：紫色史诗、复合型（可选型与永久型的复合）。

使用 /item.use 025 @使用对象 有 2^(-n) 的概率令使用对象获得 3n 层
以下三种永久状态之一（三种状态获得的概率相同）：

- 「灾难预言-决斗」：每次向 Q群管家Pro 发起决斗必定被拒绝并减少一层。
  决斗 challenge 事件中阻断发起（设置 block_reason，决斗不会被创建，
  见 _shared/services/ 的决斗事件服务）；
- 「灾难预言-合成」：每次合成必定发生保险不可抵御的大失败并减少一层。
  /item.craft 与保险道具共用 core/craft.py 的合成结果改写钩子：本次合成
  强制按大失败档位抽取结果，保险不返还材料；
- 「灾难预言-签到」：每次签到必定获得黑色诅咒道具（包括使用 996
  补签卡）并减少一层。签到经 ItemService.grant_sign_reward 走
  core/draw.py 的签到道具改写钩子，强制从黑色诅咒品质池中随机获得一件。

三种状态均为永久状态、层数叠加：同一状态再次获得时在原有层数上累加；
触发时减少一层，归零时状态消失。概率分布在代码中截断至 _MAX_LAYERS 层：
n < _MAX_LAYERS 时概率为 2^(-n)，n = _MAX_LAYERS 时为剩余概率
2^(1-_MAX_LAYERS)，总概率为 1；每次获得的层数为 3n（上限 30 层）。
"""

import random

from nonebot import logger

from src.plugins._shared.config import get_bot_list
from src.plugins._shared.onebot import member_display_name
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
    LayersData,
    Quality,
    SignItemOverride,
    StateSpec,
    add_craft_override_hook,
    add_sign_item_hook,
    draw_item_of_quality,
    get_state,
    register_item,
    register_state,
    set_state,
    update_state,
)

# 道具编号、层数概率上限、层数倍率与用法提示
_ITEM_ID = "025"
_MAX_LAYERS = 10
_LAYER_MULTIPLIER = 3
_HALF_CHANCE = 0.5
_USAGE = f"请 @ 一位群成员，用法：/item.use {_ITEM_ID} @群成员"

# 三种灾难预言状态的显示名
_DUEL_LABEL = "灾难预言-决斗"
_CRAFT_LABEL = "灾难预言-合成"
_SIGN_LABEL = "灾难预言-签到"

_DUEL_STATE: StateSpec[LayersData] = register_state(
    StateSpec(
        key=f"{_ITEM_ID}.duel",
        item_id=_ITEM_ID,
        label=_DUEL_LABEL,
        data_model=LayersData,
    )
)

_CRAFT_STATE: StateSpec[LayersData] = register_state(
    StateSpec(
        key=f"{_ITEM_ID}.craft",
        item_id=_ITEM_ID,
        label=_CRAFT_LABEL,
        data_model=LayersData,
    )
)

_SIGN_STATE: StateSpec[LayersData] = register_state(
    StateSpec(
        key=f"{_ITEM_ID}.sign",
        item_id=_ITEM_ID,
        label=_SIGN_LABEL,
        data_model=LayersData,
    )
)

# 使用道具时等概率抽取的三种状态
_PREDICTIONS: tuple[StateSpec[LayersData], ...] = (
    _DUEL_STATE,
    _CRAFT_STATE,
    _SIGN_STATE,
)

# 决斗事件服务（由决斗插件提供；core/scores.py 已 require("duel")
# 保证服务已注册；服务缺失时本道具模块加载失败并被加载器忽略）
_event_service = require_service(DuelEventService)


def _roll_layers() -> int:
    """按 2^(-n) 分布掷出参数 n（截断至 _MAX_LAYERS 层），返回获得的 3n 层。

    每多掷出一次正面 n 加 1，P(n) = 2^(-n)；达到上限后不再累加，
    上限参数获得剩余概率 2^(1-_MAX_LAYERS)，总概率为 1。
    """
    n = 1
    while n < _MAX_LAYERS and random.random() < _HALF_CHANCE:
        n += 1
    return n * _LAYER_MULTIPLIER


def _remaining_text(remaining: int) -> str:
    """返回层数减少后的剩余层数提示文案。"""
    if remaining <= 0:
        return "状态已耗尽消失"
    return f"剩余 {remaining} 层"


async def _consume_layer(
    group_id: int, user_id: int, spec: StateSpec[LayersData]
) -> int | None:
    """消耗一层指定预言状态，返回剩余层数（状态消失时为 0）。

    成员未持有该有效状态时返回 None 且不修改任何数据；层数为 1 时在
    事务内删除状态。触发判定与减层在同一事务内完成，避免并发重复消耗。
    """
    triggered = False

    def decrement(data: LayersData) -> LayersData | None:
        nonlocal triggered
        triggered = True
        if data.layers <= 1:
            return None
        return LayersData(layers=data.layers - 1)

    updated = await update_state(group_id, user_id, spec, decrement)
    if not triggered:
        return None
    return updated.data.layers if updated is not None else 0


async def _can_use(context: ItemUseContext) -> str | None:
    """使用前校验：@ 一位群成员（可以 @ 自己）且不是机器人。"""
    if context.args or context.target_id is None:
        return _USAGE
    target_id = context.target_id
    if target_id in get_bot_list() or context.bot.self_id == str(target_id):
        return f"不能对机器人使用 {context.item.label}。"
    return None


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：令使用对象随机获得一种预言状态的若干层（永久有效）。"""
    target_id = context.target_id
    if target_id is None:
        # 不可达：can_use 已校验参数与目标存在
        return
    target_name = (
        context.user_name
        if target_id == context.user_id
        else await member_display_name(context.bot, context.group_id, target_id)
    )
    layers = _roll_layers()
    spec = random.choice(_PREDICTIONS)
    existing = await get_state(context.group_id, target_id, spec)
    total = (existing.data.layers if existing is not None else 0) + layers
    await set_state(context.group_id, target_id, spec, LayersData(layers=total))
    label = spec.label or ""
    await context.send(
        f"{context.user_name} 使用了 {context.item.label}，"
        f"灾难的预言降临在 {target_name} 头上。\n"
        f"{target_name} 获得了 {layers} 层“{label}”（当前共 {total} 层）。"
    )


async def _on_duel_event(event: DuelEvent) -> None:
    """决斗事件：成员向机器人发起决斗且持有「灾难预言-决斗」时阻断发起。

    仅在本次发起尚未被其它道具阻断时消耗一层并设置 block_reason；
    决斗插件据此发送提示并取消决斗创建。
    """
    if event.kind is not DuelEventKind.CHALLENGE:
        return
    if event.opponent_id != event.bot_self_id or event.block_reason:
        return
    remaining = await _consume_layer(event.group_id, event.challenger_id, _DUEL_STATE)
    if remaining is None:
        return
    event.block_reason = (
        f"“{_DUEL_LABEL}”应验：{event.opponent_name}拒绝了你的决斗邀请。\n"
        f"“{_DUEL_LABEL}”减少一层（{_remaining_text(remaining)}）。"
    )


async def _on_craft(group_id: int, user_id: int, _quality: Quality) -> str | None:
    """合成结果改写钩子：持有「灾难预言-合成」时强制大失败（保险不返还）。"""
    remaining = await _consume_layer(group_id, user_id, _CRAFT_STATE)
    if remaining is None:
        return None
    return (
        f"“{_CRAFT_LABEL}”应验：本次合成必定大失败，保险无法抵御。\n"
        f"“{_CRAFT_LABEL}”减少一层（{_remaining_text(remaining)}）。"
    )


async def _on_sign(group_id: int, user_id: int) -> SignItemOverride | None:
    """签到道具改写钩子：持有「灾难预言-签到」时强制获得黑色诅咒道具。"""
    remaining = await _consume_layer(group_id, user_id, _SIGN_STATE)
    if remaining is None:
        return None
    curse = draw_item_of_quality(Quality.BLACK_CURSE)
    if curse is None:
        # 不可达：黑色诅咒品质池非空（契约测试保证）
        logger.error(
            f"“{_SIGN_LABEL}”应验但黑色诅咒道具池为空（群 {group_id}，成员 {user_id}）"
        )
        return None
    return SignItemOverride(
        definition=curse,
        note=(
            f"“{_SIGN_LABEL}”应验：本次签到必定获得黑色诅咒。\n"
            f"“{_SIGN_LABEL}”减少一层（{_remaining_text(remaining)}）。"
        ),
    )


_event_service.subscribe(_on_duel_event)
add_craft_override_hook(_on_craft)
add_sign_item_hook(_on_sign)


# 复合型（可选型与永久型的复合）：可选型体现在需 @ 使用对象并接受额外
# 参数校验（accepts_args），永久型体现在三种永久状态；效果由校验与
# 使用钩子及合成/签到/决斗钩子共同实现
register_item(
    ItemDefinition(
        item_id=_ITEM_ID,
        name="先验卜辞",
        quality=Quality.PURPLE,
        kind=ItemKind.COMPOSITE,
        description="灾难的预言家，请你为世人指引前路",
        effect=(
            f"使用“/item.use {_ITEM_ID} @使用对象”有2^(-n)的概率令使用对象获得"
            "3n层以下三种永久状态之一（三种状态获得的概率相同）：\n"
            f"“{_DUEL_LABEL}”状态：每次向Q群管家Pro发起决斗必定被拒绝并减少一层。\n"
            f"“{_CRAFT_LABEL}”状态：每次合成必定发生保险不可抵御的大失败并减少一层。\n"
            f"“{_SIGN_LABEL}”状态：每次签到必定获得黑色诅咒道具"
            "（包括使用996 补签卡）并减少一层。"
        ),
        note="那究竟是预言，还是灾难的宣告呢？",
        accepts_args=True,
        behavior=ItemBehavior(
            check=_can_use,
            use=_handle_use,
        ),
    )
)
