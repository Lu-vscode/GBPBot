"""成员行动与使用对象的拦截钩子（道具子系统内部的扩展点）。

道具模块在导入期注册这些钩子，按注册顺序依次询问：

- 使用对象拦截（add_use_target_guard）：/item.use 带 @ 目标时、消耗道具
  前询问目标能否被指定为使用对象（如「躲藏」持有者不可被他人指定）；
- 交换发起拦截（add_exchange_guard）：/item.exchange 登记前询问目标能否
  被发起交换（如「躲藏」持有者不可被发起交换）；
- 交换发起通知（add_exchange_hook）：交换登记成功后通知（供道具在成员
  主动发起交换时生效，如破除「躲藏」）。

拦截器返回非空错误文案表示本次行动被取消，此时不应产生任何副作用；
通知钩子抛出的异常只记录错误日志，不影响交换流程与其它钩子。拦截器
不接收使用上下文，需要显示名等信息的道具模块自行查询（交换发起通知
已携带发起者群昵称）。
"""

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from nonebot import logger

if TYPE_CHECKING:
    from nonebot.adapters.onebot.v11 import Bot

UseTargetGuard = Callable[[int, int, int], Awaitable[str | None]]
"""使用对象拦截器：(群号, 使用者 QQ 号, 目标 QQ 号) -> 错误文案或 None。"""

ExchangeGuard = Callable[[int, int, int], Awaitable[str | None]]
"""交换发起拦截器：(群号, 发起者 QQ 号, 目标 QQ 号) -> 错误文案或 None。"""

ExchangeStartedHook = Callable[["Bot", int, int, str], Awaitable[None]]
"""交换发起通知钩子：(机器人, 群号, 发起者 QQ 号, 发起者群昵称)。"""

# 钩子处理异常（单个钩子出错时不影响交换流程与其它钩子）
_HOOK_ERRORS = (Exception,)

# 已注册的使用对象拦截器（按注册顺序）
_use_target_guards: list[UseTargetGuard] = []

# 已注册的交换发起拦截器（按注册顺序）
_exchange_guards: list[ExchangeGuard] = []

# 已注册的交换发起通知钩子（按注册顺序）
_exchange_hooks: list[ExchangeStartedHook] = []


def add_use_target_guard(guard: UseTargetGuard) -> None:
    """注册使用对象拦截器（同一拦截器重复注册会被忽略）。

    由 /item.use 在消耗道具前对每个 @ 目标调用（以使用者自身为目标时
    不调用），返回非空错误文案即取消本次使用且不消耗道具。
    """
    if guard not in _use_target_guards:
        _use_target_guards.append(guard)


async def use_target_error(group_id: int, user_id: int, target_id: int) -> str | None:
    """依次询问使用对象拦截器，返回第一个非空错误文案（无拦截时为 None）。"""
    for guard in _use_target_guards:
        error = await guard(group_id, user_id, target_id)
        if error:
            return error
    return None


def add_exchange_guard(guard: ExchangeGuard) -> None:
    """注册交换发起拦截器（同一拦截器重复注册会被忽略）。

    由 /item.exchange 在登记交换前调用（此时双方道具已复查通过），
    返回非空错误文案即取消本次发起。
    """
    if guard not in _exchange_guards:
        _exchange_guards.append(guard)


async def exchange_target_error(
    group_id: int, initiator_id: int, target_id: int
) -> str | None:
    """依次询问交换发起拦截器，返回第一个非空错误文案（无拦截时为 None）。"""
    for guard in _exchange_guards:
        error = await guard(group_id, initiator_id, target_id)
        if error:
            return error
    return None


def add_exchange_hook(hook: ExchangeStartedHook) -> None:
    """注册交换发起通知钩子（同一钩子重复注册会被忽略）。

    交换登记成功后、发起播报发送后按注册顺序调用；供道具在成员主动
    发起交换时生效（如破除「躲藏」），异常只记录错误日志。
    """
    if hook not in _exchange_hooks:
        _exchange_hooks.append(hook)


async def run_exchange_hooks(
    bot: "Bot", group_id: int, initiator_id: int, initiator_name: str
) -> None:
    """依次调用交换发起通知钩子（由 /item.exchange 调用）。"""
    for hook in _exchange_hooks:
        try:
            await hook(bot, group_id, initiator_id, initiator_name)
        except _HOOK_ERRORS as exc:
            logger.error(
                f"交换发起钩子执行出错（群 {group_id}，成员 {initiator_id}）：{exc}"
            )
