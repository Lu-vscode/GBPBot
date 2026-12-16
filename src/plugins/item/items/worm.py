"""道具组「区」（677 区从天降、678 ！？区区？！、679 狂区之怒、680 化区成龙）。

“区”是“蛆”的谐音。三件道具共用同一份「区」状态：678 是黑色诅咒，
获得后不进入库存，由主模块先发送完整信息、随后自动使用，获得持续
1 天的「区」状态。状态有效期间，Bot 发送的群消息中涉及该成员显示名
的部分全部替换为"区宝宝"。

677 使用后自己立即获得 678，随后每分钟使一名（最多三名）决斗分数
非零的其它群成员依次获得 678；679 使用 /item.use 679 @成员 使对方
获得 678，条件是使用者自己持有「区」状态。本组道具发放的 678 一律经
框架的 acquire_curse 走完整的诅咒获得流程（信息播报、拦截、自动使用）。

680 使用后按群内「区」状态人数（含自己）决定成功概率：成功则失去
「区」状态并获得永久「真龙」状态，失败则获得随机黑色诅咒道具。
「真龙」可用 /item.680.dragon 获得持续 1 天的「龙」状态（显示名替换
为"龙"），也可用 /item.680.debug 清除自己的「区」状态；同时持有「区」
与「龙」时「龙」优先生效。

显示名替换由 core/naming.py 的群消息改写机制统一完成（本模块声明
称呼类状态 678.worm、680.dragon 的改写规则，数据模型为 NameOverrideData，
候选名与替换称呼存于状态数据）；状态持续期间成员修改群昵称属于未覆盖的
边界情况。多个称呼类状态同时生效时按品质决定优先级（蓝色稀有的“改名”
优先于“龙”，灰色垃圾的“龙”优先于“区”）。
"""

import random
import time
from dataclasses import dataclass

from nonebot import get_bots, logger, on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent
from nonebot.rule import is_type
from nonebot_plugin_apscheduler import scheduler

from src.plugins._shared.config import get_bot_list
from src.plugins._shared.onebot import (
    member_display_name,
    send_group_text,
    sender_display_name,
)
from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemUseContext,
    NameOverrideData,
    Quality,
    StateData,
    StateSpec,
    acquire_curse,
    add_item,
    add_name_rule,
    draw_item_of_quality,
    get_item,
    get_rank_entries,
    get_state,
    list_holders,
    name_variants,
    register_item,
    register_state,
    remove_state,
    set_state,
)

# 道具编号
_ADVENT_ID = "677"
_WORM_ID = "678"
_WRATH_ID = "679"
_DRAGON_ID = "680"

# 「区」状态的持续时长（秒）：1 天
_DURATION_SECONDS = 86400.0

# 680 的两个状态：「真龙」永久有效，「龙」持续 1 天
_DRAGON_DURATION_SECONDS = 86400.0

# 显示名替换的目标文案：「区」状态称呼为“区宝宝”，「龙」状态称呼为“龙”
_WORM_REPLACEMENT = "区宝宝"
_DRAGON_REPLACEMENT = "龙"

# 区从天降的发放节奏：最多三名其它成员，每分钟发放一份「区」诅咒
_GRANT_COUNT = 3
_GRANT_INTERVAL_SECONDS = 60.0

# 区从天降待发放队列的检查间隔（秒）与机器人离线时的放弃时限（秒）
_GRANT_CHECK_INTERVAL_SECONDS = 10
_GRANT_GIVE_UP_SECONDS = 600.0

_WORM_STATE: StateSpec[NameOverrideData] = register_state(
    StateSpec(
        key=f"{_WORM_ID}.worm",
        item_id=_WORM_ID,
        label="区",
        data_model=NameOverrideData,
    )
)

_TRUE_DRAGON_STATE: StateSpec[StateData] = register_state(
    StateSpec(
        key=f"{_DRAGON_ID}.true_dragon",
        item_id=_DRAGON_ID,
        label="真龙",
        data_model=StateData,
    )
)

_DRAGON_STATE: StateSpec[NameOverrideData] = register_state(
    StateSpec(
        key=f"{_DRAGON_ID}.dragon",
        item_id=_DRAGON_ID,
        label="龙",
        data_model=NameOverrideData,
    )
)

# 群消息中的称呼改写：持有「区」时称“区宝宝”，持有「龙」时称“龙”；
# 与其它称呼类道具同时生效时按品质决定优先级（见 core/naming.py）
add_name_rule(_WORM_STATE, priority=Quality.BLACK_CURSE)
add_name_rule(_DRAGON_STATE, priority=Quality.GRAY)


async def _handle_worm_use(context: ItemUseContext) -> None:
    """使用效果：发送提示后登记持续 1 天的「区」状态。

    先发送提示再登记状态：发送钩子在提示消息发出前查询状态，此时
    状态尚未登记，提示中的称呼保持成员原名；提示发出后「区」状态
    即刻生效。
    """
    await context.send(
        f"{context.user_name} 变成了“区”！\n1天之内，Bot 会一直称呼 TA 为“区宝宝”。"
    )
    await set_state(
        context.group_id,
        context.user_id,
        _WORM_STATE,
        NameOverrideData(
            names=name_variants(context.user_name), replacement=_WORM_REPLACEMENT
        ),
        duration_seconds=_DURATION_SECONDS,
    )


register_item(
    ItemDefinition(
        item_id=_WORM_ID,
        name="！？区区？！",
        quality=Quality.BLACK_CURSE,
        description="你是一个可爱的区宝宝🥰",
        effect="使用后获得持续1天的“区”状态：Bot称呼你的名字变成“区宝宝”。",
        timing="自动使用",
        note="？！区区？！",
        behavior=ItemBehavior(
            use=_handle_worm_use,
        ),
    )
)


async def _pick_grant_targets(group_id: int, user_id: int) -> list[int]:
    """随机选取最多三名决斗分数非零的其它群成员（不含自己与机器人）。

    候选取自决斗分数总榜（0 分或没有分数记录的成员不在榜上）；候选
    不足三名时按实际人数返回，没有候选时返回空列表。
    """
    bots = get_bot_list()
    candidates = [
        entry_user
        for entry_user, _name, _score in await get_rank_entries(group_id)
        if entry_user != user_id and entry_user not in bots
    ]
    return random.sample(candidates, min(_GRANT_COUNT, len(candidates)))


@dataclass
class _PendingGrant:
    """一份等待发放的「区」诅咒（仅存内存，Bot 重启后丢失）。"""

    group_id: int
    """发放所在群号。"""

    target_id: int
    """获得诅咒的成员 QQ 号。"""

    due_at: float
    """计划发放时刻（time.monotonic）。"""

    deadline: float
    """放弃发放的时限（time.monotonic）：期满仍未发出则丢弃。"""


# 等待发放的「区」诅咒（按计划时刻先后入列）
_pending_grants: list[_PendingGrant] = []

# 发放流程是否正在执行（单元素列表：上一轮未结束时跳过本轮检查）
_delivering = [False]


def _schedule_grants(group_id: int, target_ids: list[int]) -> None:
    """把「区」诅咒按第 1、2、3 分钟排入待发放队列。"""
    now = time.monotonic()
    for index, target_id in enumerate(target_ids, start=1):
        due_at = now + _GRANT_INTERVAL_SECONDS * index
        _pending_grants.append(
            _PendingGrant(
                group_id=group_id,
                target_id=target_id,
                due_at=due_at,
                deadline=due_at + _GRANT_GIVE_UP_SECONDS,
            )
        )


def _online_bot() -> Bot | None:
    """返回当前在线的机器人实例，没有可用实例时返回 None。"""
    bot = next(iter(get_bots().values()), None)
    return bot if isinstance(bot, Bot) else None


async def _deliver_due_grants() -> None:
    """把到期的「区」诅咒发放给对应成员（由 _deliver_grants 调用）。

    机器人不在线时保留到期条目、等待下次检查重试；超过放弃时限的
    条目直接丢弃并记录日志。
    """
    now = time.monotonic()
    due = [grant for grant in _pending_grants if grant.due_at <= now]
    if not due:
        return
    curse = get_item(_WORM_ID)
    if curse is None:
        # 不可达：678 与本组道具由同一模块注册；注册缺失时只能丢弃
        logger.error("区从天降：道具 678 未注册，待发放的“区”诅咒已全部丢弃")
        _pending_grants.clear()
        return
    bot = _online_bot()
    if bot is None:
        kept = [
            grant
            for grant in _pending_grants
            if grant not in due or now < grant.deadline
        ]
        dropped = len(_pending_grants) - len(kept)
        if dropped:
            logger.warning(f"区从天降：机器人长时间不在线，已丢弃 {dropped} 份“区”诅咒")
            _pending_grants[:] = kept
        return
    _pending_grants[:] = [grant for grant in _pending_grants if grant not in due]
    for grant in due:
        name = await member_display_name(bot, grant.group_id, grant.target_id)
        await acquire_curse(bot, grant.group_id, grant.target_id, name, curse)


async def _deliver_grants() -> None:
    """定时检查待发放队列：本轮发放未结束时跳过重复执行。"""
    if _delivering[0] or not _pending_grants:
        return
    _delivering[0] = True
    try:
        await _deliver_due_grants()
    finally:
        _delivering[0] = False


async def _handle_advent_use(context: ItemUseContext) -> None:
    """使用效果：自己立即获得 678，随后每分钟让一名其它成员获得 678。"""
    curse = get_item(_WORM_ID)
    if curse is None:
        # 不可达：678 与 677 由同一模块注册；注册缺失时退还本道具
        logger.error(
            "区从天降：道具 678 未注册，已退还"
            f"（群 {context.group_id}，成员 {context.user_id}）"
        )
        await add_item(context.group_id, context.user_id, context.item.item_id)
        await context.send("使用失败：道具 678 不存在，道具已退还。")
        return
    targets = await _pick_grant_targets(context.group_id, context.user_id)
    _schedule_grants(context.group_id, targets)
    lines = [f"{context.user_name} 使用了 {context.item.label}。", "感染相生了……"]
    if targets:
        lines.append(
            f"接下来 {len(targets)} 分钟内，{len(targets)} 名决斗分数非零的"
            "群成员将依次被“区”感染。"
        )
    else:
        lines.append("本群没有其它决斗分数非零的成员，只有自己被“区”感染了。")
    await context.send("\n".join(lines))
    await acquire_curse(
        context.bot, context.group_id, context.user_id, context.user_name, curse
    )


register_item(
    ItemDefinition(
        item_id=_ADVENT_ID,
        name="区从天降",
        quality=Quality.WHITE,
        kind=ItemKind.CONSUMABLE,
        description="感染相生了",
        effect=(
            "使用后自己立即获得“678 ！？区区？！”，随后每分钟使一名"
            "（最多三名）决斗分数非零的其它群成员依次获得“678 ！？区区？！”。"
        ),
        note="区从天降，愤怒狰狞",
        behavior=ItemBehavior(
            use=_handle_advent_use,
        ),
    )
)


# 狂区之怒的参数提示文案（使用对象须以 @ 形式给出）
_USAGE_WRATH = f"请 @ 一位群成员，用法：/item.use {_WRATH_ID} @群成员"


async def _can_use_wrath(context: ItemUseContext) -> str | None:
    """使用前校验：@ 使用对象、自身的“区”状态与目标；返回错误文案时本次不消耗。"""
    target_id = context.target_id
    if context.args or target_id is None:
        return _USAGE_WRATH
    if await get_state(context.group_id, context.user_id, _WORM_STATE) is None:
        return f"只有拥有“区”状态的成员才能使用 {context.item.label}。"
    if target_id in get_bot_list() or context.bot.self_id == str(target_id):
        return f"不能对机器人使用 {context.item.label}。"
    return None


async def _handle_wrath_use(context: ItemUseContext) -> None:
    """使用效果：让被 @ 的成员获得 678 并按诅咒获得流程自动使用。"""
    target_id = context.target_id
    if target_id is None:
        # 不可达：can_use 已校验参数与目标存在
        return
    curse = get_item(_WORM_ID)
    if curse is None:
        # 不可达：678 与 679 由同一模块注册；注册缺失时退还本道具
        logger.error(
            "狂区之怒：道具 678 未注册，已退还"
            f"（群 {context.group_id}，成员 {context.user_id}）"
        )
        await add_item(context.group_id, context.user_id, context.item.item_id)
        await context.send("使用失败：道具 678 不存在，道具已退还。")
        return
    if target_id == context.user_id:
        target_name = context.user_name
    else:
        target_name = await member_display_name(
            context.bot, context.group_id, target_id
        )
    await context.send(
        f"{context.user_name} 使用了 {context.item.label}。\n"
        f"{target_name} 的周围响起了扭曲的蠕动与阴暗的爬行声……"
    )
    await acquire_curse(context.bot, context.group_id, target_id, target_name, curse)


register_item(
    ItemDefinition(
        item_id=_WRATH_ID,
        name="狂区之怒",
        quality=Quality.GRAY,
        kind=ItemKind.OPTIONAL,
        description="损人不利己",
        effect=f'使用"/item.use {_WRATH_ID} @使用对象"使其获得"678 ！？区区？！"',
        condition="自己拥有“区”状态",
        note="扭曲的蠕动，阴暗的爬行！",
        accepts_args=True,
        behavior=ItemBehavior(
            check=_can_use_wrath,
            use=_handle_wrath_use,
        ),
    )
)


async def _can_use_dragon(context: ItemUseContext) -> str | None:
    """使用前校验：必须持有「区」状态；返回错误文案时本次不消耗。"""
    if await get_state(context.group_id, context.user_id, _WORM_STATE) is None:
        return f"只有拥有“区”状态的成员才能使用 {context.item.label}。"
    return None


async def _handle_dragon_use(context: ItemUseContext) -> None:
    """使用效果：按群内「区」状态人数决定蜕变成功或遭诅咒反噬。

    n 为群内持有「区」状态的成员数（含使用者自己），成功概率为 n%。
    成功时失去「区」状态并获得永久「真龙」状态，失败时保持「区」状态
    并获得一件随机黑色诅咒道具（经 acquire_curse 走完整获得流程）。
    状态变更在发送消息前完成：成功后发送的文案不再按「区」改写称呼。
    """
    group_id = context.group_id
    user_id = context.user_id
    user_name = context.user_name
    holders = len(await list_holders(group_id, _WORM_STATE))
    chance = f"本群 {holders} 名“区”宝宝，蜕变成功的概率为 {holders}%。"
    if random.random() * 100 < holders:
        await remove_state(group_id, user_id, _WORM_STATE)
        await set_state(group_id, user_id, _TRUE_DRAGON_STATE, StateData())
        await context.send(
            f"{user_name} 使用了 {context.item.label}。\n"
            f"{chance}\n"
            f"蜕变成功：{user_name} 蜕去区皮，升华成龙，获得了永久的“真龙”状态。\n"
            f"“真龙”可以使用“/item.{_DRAGON_ID}.dragon”获得持续1天的“龙”状态，"
            f"使用“/item.{_DRAGON_ID}.debug”清除自己的“区”状态。"
        )
        return
    curse = draw_item_of_quality(Quality.BLACK_CURSE)
    await context.send(
        f"{user_name} 使用了 {context.item.label}。\n"
        f"{chance}\n"
        f"蜕变失败：{user_name} 的区皮纹丝未动，阴影里爬出了别的东西。"
    )
    if curse is None:
        logger.warning(
            "化区成龙：黑色诅咒道具池为空，本次未发放诅咒"
            f"（群 {group_id}，成员 {user_id}）"
        )
        return
    logger.info(
        f"群 {group_id} 成员 {user_id}（{user_name}）的“化区成龙”蜕变失败，"
        f"获得诅咒 {curse.label}"
    )
    await acquire_curse(context.bot, group_id, user_id, user_name, curse)


register_item(
    ItemDefinition(
        item_id=_DRAGON_ID,
        name="化区成龙",
        quality=Quality.GRAY,
        kind=ItemKind.PERMANENT,
        description="蜕去区皮，升华成龙",
        effect=(
            "使用后有n%的概率（n为群聊中拥有“区”状态的人数）失去“区”状态，"
            "获得永久“真龙”状态，否则获得随机黑色诅咒道具。\n"
            f'“真龙”状态：可以使用"/item.{_DRAGON_ID}.dragon"获得持续1天的'
            f'“龙”状态，使用"/item.{_DRAGON_ID}.debug"清除自己的“区”状态。\n'
            "“龙”状态：Bot称呼你的名字变成“龙”。"
        ),
        condition="拥有“区”状态",
        note="一将功成万骨枯",
        behavior=ItemBehavior(
            check=_can_use_dragon,
            use=_handle_dragon_use,
        ),
    )
)


dragon_cmd = on_command(f"item.{_DRAGON_ID}.dragon", rule=is_type(GroupMessageEvent))


@dragon_cmd.handle()
async def handle_item_dragon(bot: Bot, event: GroupMessageEvent) -> None:
    """处理 /item.680.dragon 命令：获得持续 1 天的「龙」状态。"""
    if await get_state(event.group_id, event.user_id, _TRUE_DRAGON_STATE) is None:
        # 不具有“真龙”状态：静默失败
        return
    name = sender_display_name(event)
    # 先发送提示再登记状态：提示中的称呼保持成员当前显示名
    await send_group_text(
        bot,
        event.group_id,
        f"{name} 的头顶浮起一道龙影。\n1天之内，Bot 会一直称呼 TA 为“龙”。",
        event.message_id,
        label="道具消息",
    )
    await set_state(
        event.group_id,
        event.user_id,
        _DRAGON_STATE,
        NameOverrideData(names=name_variants(name), replacement=_DRAGON_REPLACEMENT),
        duration_seconds=_DRAGON_DURATION_SECONDS,
    )


debug_cmd = on_command(f"item.{_DRAGON_ID}.debug", rule=is_type(GroupMessageEvent))


@debug_cmd.handle()
async def handle_item_debug(bot: Bot, event: GroupMessageEvent) -> None:
    """处理 /item.680.debug 命令：清除自己的「区」状态（须持有「真龙」）。"""
    if await get_state(event.group_id, event.user_id, _TRUE_DRAGON_STATE) is None:
        # 不具有“真龙”状态：静默失败
        return
    name = sender_display_name(event)
    if not await remove_state(event.group_id, event.user_id, _WORM_STATE):
        await send_group_text(
            bot,
            event.group_id,
            f"{name} 当前没有“区”状态。",
            event.message_id,
            label="道具消息",
        )
        return
    await send_group_text(
        bot,
        event.group_id,
        f"{name} 洗去了残留的区皮，“区”状态已清除。",
        event.message_id,
        label="道具消息",
    )


scheduler.add_job(
    _deliver_grants,
    "interval",
    seconds=_GRANT_CHECK_INTERVAL_SECONDS,
    id="item_worm_deliver_grants",
    replace_existing=True,
    misfire_grace_time=30,
)
