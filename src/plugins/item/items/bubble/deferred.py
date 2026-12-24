"""到期提示的延迟跟随发送队列。

到期提示先在队列保留 10 分钟，期间机器人向同群发送其它消息时在其后
延迟 1 秒跟随发出，未能跟随则静默丢弃（与决斗超时提示的跟随发送机制
同理，见 duel/messaging/deferred.py；本模块经 Bot.on_calling_api 钩子
覆盖全部发送类 API，跟随不限消息来源）。
"""

import asyncio
import time
from dataclasses import dataclass
from typing import Any, cast

from nonebot import logger
from nonebot.adapters import Bot as BaseBot
from nonebot.adapters.onebot.v11 import Bot

from src.plugins._shared.onebot import send_group_text

# 到期提示的保留与延迟：到期后在队列保留该时长（秒）等待跟随机器人
# 其它消息，跟随时在其后延迟该时长（秒）发出，保留期内未能发出则静默丢弃
_REMINDER_LINGER_SECONDS = 600.0
_REMINDER_DELAY_SECONDS = 1.0

# 会被视为“机器人发出的其它消息”的发送类 API：数据中带群号时尝试跟发
_GROUP_SEND_APIS = frozenset(
    {"send_msg", "send_group_msg", "send_group_forward_msg", "send_forward_msg"}
)


@dataclass
class _DeferredReminder:
    """一条道具到期提示：先保留，跟随机器人在该群的其它消息延迟发出。"""

    group_id: int
    """提示所在群号。"""

    text: str
    """到期提示文案。"""

    deadline: float
    """保留截止时间（time.monotonic），超过后静默丢弃。"""


# 保留中的到期提示（到期后不立即发送，等待跟随机器人其它消息）
_deferred_reminders: list[_DeferredReminder] = []

# 正在延迟发送的群（防止同群重复调度）与延迟发送的任务集合
# （持有引用避免任务被垃圾回收，任务结束后自动移出）
_dispatching_groups: set[int] = set()
_reminder_tasks: set[asyncio.Task[None]] = set()


def defer_reminder(*, group_id: int, text: str) -> None:
    """把到期提示转入延迟发送队列（保留期内等待跟随机器人其它消息）。"""
    _deferred_reminders.append(
        _DeferredReminder(
            group_id=group_id,
            text=text,
            deadline=time.monotonic() + _REMINDER_LINGER_SECONDS,
        )
    )


def _drop_expired_reminders(now: float) -> None:
    """静默丢弃超过保留时间的到期提示。"""
    kept: list[_DeferredReminder] = []
    for reminder in _deferred_reminders:
        if reminder.deadline <= now:
            logger.debug(
                f"群 {reminder.group_id} 的道具到期提示超过保留时间，已静默丢弃"
            )
        else:
            kept.append(reminder)
    _deferred_reminders[:] = kept


def _on_reminder_task_done(task: asyncio.Task[None]) -> None:
    """延迟发送任务结束时移出任务集合，异常时记录日志避免静默失效。"""
    _reminder_tasks.discard(task)
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        logger.warning(f"道具到期提示的延迟发送任务异常：{error!r}")


def _schedule_reminder_send(bot: Bot, group_id: int) -> None:
    """机器人向群聊发送消息后，调度保留期内的到期提示延迟发出。

    该群已有等待中的延迟发送任务时不重复调度：跟随提示自身的发送也会
    触发本调度，由该判断拦住，避免自我循环。
    """
    if group_id in _dispatching_groups:
        return
    if not any(reminder.group_id == group_id for reminder in _deferred_reminders):
        return
    _dispatching_groups.add(group_id)
    task = asyncio.create_task(_send_reminders(bot, group_id))
    _reminder_tasks.add(task)
    task.add_done_callback(_on_reminder_task_done)


async def _send_reminders(bot: Bot, group_id: int) -> None:
    """延迟一段时间后发送群内保留期内的到期提示（同群提示合并为一条）。

    提示在发送成功后才移出队列；发送失败时保留，等待跟随下一次机器人
    消息重新尝试；超过保留期的提示由 _drop_expired_reminders 静默丢弃。
    """
    try:
        await asyncio.sleep(_REMINDER_DELAY_SECONDS)
        now = time.monotonic()
        _drop_expired_reminders(now)
        texts = [
            reminder.text
            for reminder in _deferred_reminders
            if reminder.group_id == group_id
        ]
        if not texts:
            return
        sent = await send_group_text(bot, group_id, "\n".join(texts), label="道具消息")
        if not sent:
            logger.debug(
                f"群 {group_id} 的道具到期提示发送失败，等待跟随下一次机器人消息"
            )
            return
        _deferred_reminders[:] = [
            reminder
            for reminder in _deferred_reminders
            if reminder.group_id != group_id
        ]
        logger.debug(f"群 {group_id} 的道具到期提示跟随机器人消息发出")
    finally:
        _dispatching_groups.discard(group_id)


def _as_group_id(value: Any) -> int | None:
    """把发送类 API 数据中的群号转换为 int，无效时返回 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


@Bot.on_calling_api
async def _handle_group_send(bot: BaseBot, api: str, data: dict[str, Any]) -> None:
    """发送类 API 被调用时，调度该群保留中的道具到期提示延迟发出。"""
    if not _deferred_reminders or api not in _GROUP_SEND_APIS:
        return
    group_id = _as_group_id(data.get("group_id"))
    if group_id is None:
        return
    _drop_expired_reminders(time.monotonic())
    # 本项目仅注册 OneBot V11 适配器，钩子传入的机器人实例必为 V11 Bot
    _schedule_reminder_send(cast("Bot", bot), group_id)
