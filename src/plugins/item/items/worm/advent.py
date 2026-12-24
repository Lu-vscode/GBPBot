"""677 区从天降（白色普通、消耗型）。

使用后自己立即获得 678，随后每分钟使一名（最多三名）决斗分数非零的
其它群成员依次获得 678。待发放队列仅存内存（Bot 重启后丢失），由
nonebot_plugin_apscheduler 的定时任务检查到期条目并发放：机器人不在线
时保留到期条目等待重试，超过放弃时限则丢弃。
"""

import random
import time
from dataclasses import dataclass

from nonebot import get_bots, logger
from nonebot.adapters.onebot.v11 import Bot
from nonebot_plugin_apscheduler import scheduler

from src.plugins._shared.config import get_bot_list
from src.plugins._shared.onebot import member_display_name
from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemUseContext,
    Quality,
    acquire_curse,
    add_item,
    get_item,
    get_rank_entries,
    register_item,
)
from src.plugins.item.items.worm.states import ADVENT_ID, WORM_ID

# 区从天降的发放节奏：最多三名其它成员，每分钟发放一份「区」诅咒
_GRANT_COUNT = 3
_GRANT_INTERVAL_SECONDS = 60.0

# 区从天降待发放队列的检查间隔（秒）与机器人离线时的放弃时限（秒）
_GRANT_CHECK_INTERVAL_SECONDS = 10
_GRANT_GIVE_UP_SECONDS = 600.0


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
    curse = get_item(WORM_ID)
    if curse is None:
        # 不可达：678 与本组道具由同一子包注册；注册缺失时只能丢弃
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
    curse = get_item(WORM_ID)
    if curse is None:
        # 不可达：678 与 677 由同一子包注册；注册缺失时退还本道具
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
        item_id=ADVENT_ID,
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


scheduler.add_job(
    _deliver_grants,
    "interval",
    seconds=_GRANT_CHECK_INTERVAL_SECONDS,
    id="item_worm_deliver_grants",
    replace_existing=True,
    misfire_grace_time=30,
)
