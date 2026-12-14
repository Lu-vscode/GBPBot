"""道具「宝生玛格」（编号 664）：让 Bot 在群消息中把持有者称呼为模仿对象。

664 是绿色精良的复合型道具（可选型 + 耐久型）：使用
/item.use 664 @模仿对象 让使用者获得持续 1 天的“模仿”状态，Bot 在群
消息中称呼持有者的名称变为模仿对象的名称。状态经 core/naming.py 的称呼
改写机制生效；与其它称呼类道具同时存在时按品质决定优先级（664 绿色
精良低于 130 识之律者的蓝色稀有，高于 680 化区成龙“龙”的灰色垃圾与
678“区”的黑色诅咒）。使用条件为持有“魔女因子”状态（判定在 check 钩子
中，不满足时本次不消耗）。

耐久 4/4；每次使用后若已消耗的耐久高于“魔女因子”层数 // 4，则该副本
被直接耗尽（从库存移除，见 core/durability.py 的 exhaust_damaged_instance）：
魔女因子越浓，这层伪装维持得越久——1~3 层只能用 1 次，4~7 层 2 次，
8~11 层 3 次，12 层及以上用满 4 点耐久后才消失。

文案参考《魔法少女的魔女审判》的设定：囚犯编号 664 的宝生玛格拥有
【模仿】的魔法，能完美复制他人的声音、语气与说话方式；她是一名以友善
姿态示人的诈骗师，以“不相信，不指望”为信条，原罪是【被给予爱】。
"""

from dataclasses import replace
from typing import TYPE_CHECKING, cast

from nonebot import logger

from src.plugins._shared.config import get_bot_list
from src.plugins._shared.onebot import member_display_name
from src.plugins.item.core import (
    ItemDefinition,
    ItemKind,
    ItemState,
    ItemUseContext,
    Quality,
    add_name_rule,
    add_state,
    durable_behavior,
    exhaust_damaged_instance,
    get_state,
    name_variants,
    register_item,
    remaining_durabilities,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

# 道具编号、状态键与状态显示名
_ITEM_ID = "664"
_STATE_KEY = f"{_ITEM_ID}.mimic"
_STATE_NAME = "模仿"

# “模仿”状态的持续时长（秒）：1 天
_DURATION_SECONDS = 86400.0

# 总耐久（4/4）：每使用一次扣 1 点
_DURABILITY_TOTAL = 4

# “魔女因子”状态键（由 613 魔女化定义，见 items/witch.py）：附加数据为
# {"layers": 层数}；已消耗耐久高于 层数 // 4 时整件副本崩解
_FACTOR_STATE_KEY = "613.factor"
_FACTOR_LAYERS_PER_USE = 4

# 状态附加数据中保存的键：模仿对象名称与“魔女因子”层数
_MIMIC_KEY = "mimic"
_LAYERS_KEY = "layers"

# 用法提示文案（使用对象须以 @ 形式给出）
_USAGE = f"请 @ 一位模仿对象，用法：/item.use {_ITEM_ID} @群成员"


def _layers_of(state: ItemState | None) -> int:
    """返回“魔女因子”的层数（状态缺失或数据异常时视为 0 层）。"""
    if state is None:
        return 0
    value = state.data.get(_LAYERS_KEY)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return 0
    return value


def _mimic_of(state: ItemState) -> str | None:
    """从状态附加数据中取出模仿对象名称，缺失时表示不改写称呼。"""
    value = state.data.get(_MIMIC_KEY)
    if isinstance(value, str) and value:
        return value
    return None


async def _can_use(context: ItemUseContext) -> str | None:
    """使用前校验：@ 模仿对象与“魔女因子”；返回错误文案时不消耗。"""
    target_id = context.target_id
    if context.args or target_id is None:
        return _USAGE
    if target_id in get_bot_list() or context.bot.self_id == str(target_id):
        return f"不能让机器人成为“{_STATE_NAME}”的对象。"
    state = await get_state(context.group_id, context.user_id, _FACTOR_STATE_KEY)
    if _layers_of(state) < 1:
        return f"体内没有活跃的“魔女因子”，无法使用 {context.item.label}。"
    return None


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：模仿 @ 的对象并登记持续 1 天的“模仿”状态。

    先发送提示再登记状态：发送钩子在提示消息发出前查询状态，此时状态
    尚未登记，提示中的称呼保持使用者原名；提示发出后“模仿”即刻生效。
    提示中的耐久取自本次使用后的耗损状态（消耗已在效果之前完成）——
    副本已被耗尽时没有耗损记录，此时说明伪装崩解。
    """
    target_id = context.target_id
    if target_id is None:
        # 不可达：_can_use 已校验 @ 目标存在
        return
    group_id = context.group_id
    user_id = context.user_id
    user_name = context.user_name
    existing = await get_state(group_id, user_id, _STATE_KEY)
    remaining = await remaining_durabilities(group_id, user_id, _ITEM_ID)
    if target_id == user_id:
        target_name = user_name
    else:
        target_name = await member_display_name(context.bot, group_id, target_id)
    lines = [f"{user_name} 使用了 {context.item.label}，喉咙里钻出另一个人的声音。"]
    if existing is not None:
        lines.append("原先的“模仿”被新的表演覆盖。")
    if target_id == user_id:
        lines.append(f"{user_name} 对着镜子反复练习，连镜中那个自己也学得惟妙惟肖。")
    else:
        lines.append(
            f"{user_name} 模仿 {target_name} 的嗓音、语气和习惯，连自己都快信了。"
        )
    lines.append(f"从现在起1天内，Bot 会称呼 {user_name} 为“{target_name}”。")
    if remaining:
        lines.append(
            f"这层伪装用掉 1 点耐久，剩余 {remaining[0]}/{_DURABILITY_TOTAL}。"
        )
    else:
        lines.append(f"魔女因子撑不住这场表演，{context.item.name} 从背包里消失了。")
    await context.send("\n".join(lines))
    await add_state(
        group_id,
        user_id,
        state=ItemState(
            key=_STATE_KEY,
            item_id=_ITEM_ID,
            data={"names": name_variants(user_name), _MIMIC_KEY: target_name},
        ),
        duration_seconds=_DURATION_SECONDS,
    )


# 耐久行为块：消耗、可交易数量与详情耐久由框架提供，校验与效果见本模块
_DURABILITY_BEHAVIOR = durable_behavior(
    total=_DURABILITY_TOTAL,
    check=_can_use,
    use=_handle_use,
)

_NORMAL_CONSUME = cast(
    "Callable[[ItemUseContext], Awaitable[bool]]", _DURABILITY_BEHAVIOR.consume
)


async def _consume(context: ItemUseContext) -> bool:
    """消耗：先按耐久型规则扣 1 点，再按“魔女因子”层数判断伪装是否崩解。

    已消耗的耐久（总耐久减去该副本剩余耐久）高于 层数 // 4 时整件副本
    被直接耗尽；耐久本就归零的副本已由框架从库存移除，此时没有耗损
    记录，报废无事发生。魔女因子在消耗前已由 check 校验存在，校验与
    消耗同处同步段，不会被同群的其它操作插入。
    """
    if not await _NORMAL_CONSUME(context):
        return False
    group_id = context.group_id
    user_id = context.user_id
    layers = _layers_of(await get_state(group_id, user_id, _FACTOR_STATE_KEY))
    remaining = await remaining_durabilities(group_id, user_id, _ITEM_ID)
    used = _DURABILITY_TOTAL - remaining[0] if remaining else _DURABILITY_TOTAL
    if used <= layers // _FACTOR_LAYERS_PER_USE:
        return True
    if await exhaust_damaged_instance(group_id, user_id, _ITEM_ID):
        logger.info(
            f"宝生玛格：已消耗耐久 {used} 高于“魔女因子”{layers} 层的上限，"
            f"该副本已耗尽（群 {group_id}，成员 {user_id}）"
        )
    return True


_BEHAVIOR = replace(_DURABILITY_BEHAVIOR, consume=_consume)


# 群消息中的称呼改写：持有“模仿”状态时以状态记录的模仿对象名称称呼；
# 与「改名」「区」「龙」等状态同时生效时按品质决定优先级（见 core/naming.py）
add_name_rule(_STATE_KEY, _mimic_of, priority=Quality.GREEN)


# 复合型：可选型（使用指令 @ 模仿对象）
#       + 耐久型（4/4 耐久，已消耗耐久超过“魔女因子”层数 // 4 时副本耗尽）
register_item(
    ItemDefinition(
        item_id=_ITEM_ID,
        name="宝生玛格",
        quality=Quality.GREEN,
        kind=ItemKind.COMPOSITE,
        description="模仿他人",
        effect=(
            f'使用"/item.use {_ITEM_ID} @模仿对象"获得持续1天的“模仿”状态，'
            "每次使用后若已消耗的耐久高于“魔女因子”层数//4，则消耗该道具。\n"
            "“模仿”状态：Bot会称呼你的名称变为模仿对象的名称。"
        ),
        condition="拥有“魔女因子”状态",
        note="囚徒编号664宝生玛格，拥有【模仿】的魔法",
        durability=f"{_DURABILITY_TOTAL}/{_DURABILITY_TOTAL}",
        accepts_args=True,
        labels=((_STATE_KEY, _STATE_NAME),),
        behavior=_BEHAVIOR,
    )
)
