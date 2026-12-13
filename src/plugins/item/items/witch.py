"""道具组「魔女」（613 魔女化、413 特雷德基姆）。

613 魔女化（黑色诅咒、诅咒型）：获得后不进入库存，由主模块先发送完整
信息、随后自动使用：增加 1 层永久“魔女因子”状态（层数累加；超过 13 层
即第 14 层时失去全部“魔女因子”并获得永久“残骸”状态）。“残骸”持有者
无法发起决斗——发起流程在 challenge 事件中被本模块阻断（见
_shared/services/ 的决斗事件服务），仍可被他人发起决斗；持有“残骸”时
再获得 613 只会播报信息，“魔女因子”无法再被活化。

413 特雷德基姆（灰色垃圾、消耗型）：使用后失去全部“魔女因子”与“残骸”
状态，决斗分数归零；使用条件为持有其中一个状态（校验在 check 钩子中，
不满足时本次不消耗）。

两个状态均为永久状态（不设过期时刻）：只会被 413 清除，或由 613 自身
转化为“残骸”。文案参考《魔法少女的魔女审判》的设定：魔女因子受精神
压力刺激而活跃，带来杀意与指甲变长等外貌异变；彻底魔女化者失去人形、
成为不死的“残骸”，同时失去魔法；【特雷德基姆】是能杀死魔女的药，
名称取自拉丁语的“13”，用以给不死怪物以死亡的救赎。
"""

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
    Quality,
    add_state,
    get_state,
    get_user_score,
    register_item,
    remove_states,
)

# 道具编号与状态键
_WITCH_ID = "613"
_TREDECIM_ID = "413"
_FACTOR_STATE_KEY = f"{_WITCH_ID}.factor"
_REMAINS_STATE_KEY = f"{_WITCH_ID}.remains"

# “魔女因子”的层数上限：超过（即第 14 层）时转化为“残骸”
_FACTOR_LIMIT = 13

# 阻断决斗发起时发送的提示文案
_BLOCK_REASON = "你已化为“残骸”，无法发起决斗。"

# 决斗事件服务（由决斗插件提供；core/scores.py 已 require("duel")
# 保证服务已注册；服务缺失时本道具模块加载失败并被加载器忽略）
_event_service = require_service(DuelEventService)


async def _has_state(group_id: int, user_id: int, key: str) -> bool:
    """判断成员是否持有指定键的有效状态（已过期等待清理的不计入）。"""
    return await get_state(group_id, user_id, key) is not None


def _layers_of(state: ItemState | None) -> int:
    """返回状态记录的层数（状态不存在或层数数据异常时视为 0 层）。"""
    if state is None:
        return 0
    value = state.data.get("layers")
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return 0
    return value


async def _on_duel_event(event: DuelEvent) -> None:
    """决斗事件处理：发起方持有有效的「残骸」状态时阻断本次发起。"""
    if event.kind is not DuelEventKind.CHALLENGE:
        return
    if await _has_state(event.group_id, event.challenger_id, _REMAINS_STATE_KEY):
        event.block_reason = _BLOCK_REASON


_event_service.subscribe(_on_duel_event)


async def _handle_witch_use(context: ItemUseContext) -> None:
    """使用效果（黑色诅咒自动使用）：增加 1 层“魔女因子”，超限转为“残骸”。

    持有“残骸”时“魔女因子”无法再获得：只播报信息，不做任何状态变更。
    第 14 层时清空“魔女因子”并登记永久“残骸”，此后决斗发起被阻断。
    """
    group_id = context.group_id
    user_id = context.user_id
    name = context.user_name
    if await _has_state(group_id, user_id, _REMAINS_STATE_KEY):
        await context.send(
            f"{name} 已化为“残骸”，魔法与自我都已被吞噬，魔女因子再也无法活化。"
        )
        return
    layers = _layers_of(await get_state(group_id, user_id, _FACTOR_STATE_KEY)) + 1
    if layers > _FACTOR_LIMIT:
        await remove_states(group_id, user_id, [_FACTOR_STATE_KEY])
        await add_state(
            group_id,
            user_id,
            state=ItemState(key=_REMAINS_STATE_KEY, item_id=_WITCH_ID),
        )
        await context.send(
            f"{name} 失去了全部“魔女因子”，人形彻底崩坏，成为了不死的“残骸”。\n"
            f"从此 {name} 无法发起决斗，体内也再无魔女因子可以活化。"
        )
        return
    await add_state(
        group_id,
        user_id,
        state=ItemState(
            key=_FACTOR_STATE_KEY,
            item_id=_WITCH_ID,
            data={"layers": layers},
        ),
    )
    await context.send(
        f"{name} 的魔女因子被刺激得活跃起来：获得 1 层“魔女因子”（当前 {layers} 层）。"
    )


async def _can_use_tredecim(context: ItemUseContext) -> str | None:
    """使用前校验：必须持有“魔女因子”或“残骸”状态；返回错误文案时不消耗。"""
    if await _has_state(context.group_id, context.user_id, _FACTOR_STATE_KEY):
        return None
    if await _has_state(context.group_id, context.user_id, _REMAINS_STATE_KEY):
        return None
    return f"只有体内仍有“魔女因子”或已化为“残骸”的成员才能使用 {context.item.label}。"


async def _handle_tredecim_use(context: ItemUseContext) -> None:
    """使用效果：中和全部“魔女因子”与“残骸”，并把决斗分数归零。"""
    group_id = context.group_id
    user_id = context.user_id
    name = context.user_name
    layers = _layers_of(await get_state(group_id, user_id, _FACTOR_STATE_KEY))
    has_remains = await _has_state(group_id, user_id, _REMAINS_STATE_KEY)
    await remove_states(group_id, user_id, [_FACTOR_STATE_KEY, _REMAINS_STATE_KEY])
    current = await get_user_score(group_id, user_id)
    if current:
        await context.add_score(-current)
    lines = [f"{name} 使用了 {context.item.label}。"]
    if layers:
        lines.append(f"{name} 的 {layers} 层“魔女因子”被药力尽数中和。")
    if has_remains:
        lines.append(f"{name} 的“残骸”终于安静下来，成了无名的灰烬。")
    lines.append(
        f"{name} 的决斗分数从 {current} 归零。" if current else "决斗分数本就为零。"
    )
    lines.append("死亡的救赎，就此降下。")
    await context.send("\n".join(lines))


register_item(
    ItemDefinition(
        item_id=_WITCH_ID,
        name="魔女化",
        quality=Quality.BLACK_CURSE,
        description="活化魔女因子",
        effect=(
            "使用后增加1层“魔女因子”状态。\n"
            "“魔女因子”状态：可以叠加多层，当超过13层时，"
            "失去全部“魔女因子”状态并获得“残骸”状态。\n"
            "“残骸”状态：无法发起决斗，无法获得“魔女因子”状态。"
        ),
        timing="自动使用",
        note="魔女化的进程无法逆转",
        labels=(
            (_FACTOR_STATE_KEY, "魔女因子"),
            (_REMAINS_STATE_KEY, "残骸"),
        ),
        behavior=ItemBehavior(
            use=_handle_witch_use,
        ),
    )
)

register_item(
    ItemDefinition(
        item_id=_TREDECIM_ID,
        name="特雷德基姆",
        quality=Quality.GRAY,
        kind=ItemKind.CONSUMABLE,
        description="中和魔女因子",
        effect="使用后失去全部“魔女因子”状态和“残骸”状态，决斗分数归零。",
        condition="拥有“魔女因子”状态或“残骸”状态",
        note="给予死亡的救赎",
        behavior=ItemBehavior(
            check=_can_use_tredecim,
            use=_handle_tredecim_use,
        ),
    )
)
