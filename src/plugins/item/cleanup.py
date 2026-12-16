"""定时清理：过期的道具状态与过期的交换请求。

过期状态先按状态声明（StateSpec.expire）分发到期回调（如黑色诅咒的到期
结算），回调失败只记录错误；交换请求为静默清理。清理由 APScheduler 按
固定间隔调用。
"""

from nonebot import logger
from nonebot_plugin_apscheduler import scheduler

from src.plugins.item.core import dispatch_expired_states, purge_expired_states
from src.plugins.item.exchange.queue import current_time, expire_exchanges

# 过期状态与交换请求的定时清理间隔（秒）
CLEANUP_INTERVAL_SECONDS = 30


async def cleanup_items() -> None:
    """清理过期的道具状态与交换请求，并分发出状态到期效果。

    过期状态先按状态声明分发到期回调（如黑色诅咒的到期结算），回调
    失败只记录错误；交换请求为静默清理。
    """
    expired = await purge_expired_states()
    if expired:
        logger.debug(f"已清理 {len(expired)} 条过期的道具状态")
        await dispatch_expired_states(expired)
    expire_exchanges(current_time())


scheduler.add_job(
    cleanup_items,
    "interval",
    seconds=CLEANUP_INTERVAL_SECONDS,
    id="item_cleanup",
    replace_existing=True,
    misfire_grace_time=30,
)
