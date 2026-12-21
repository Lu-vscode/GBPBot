"""签到指令：`/sign`。

在本群签到（每人每天一次）。签到成功后按实际发放的奖励拼接文案
（缺失的服务直接省略对应片段）；获得随机道具时先发送签到文案，再由
道具服务处理黑色诅咒的信息播报与自动使用。
"""

from nonebot import logger, on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent
from nonebot.rule import is_type

from src.plugins._shared.onebot import send_group_text
from src.plugins._shared.services import ItemService, get_service
from src.plugins.sign.commands.args import sender_name
from src.plugins.sign.flow import current_date, try_sign
from src.plugins.sign.rewards import reward_parts
from src.plugins.sign.texts import DUPLICATE, SIGN_SUCCESS_PREFIX

# /sign 命令：仅限群聊使用
sign_cmd = on_command("sign", rule=is_type(GroupMessageEvent))


@sign_cmd.handle()
async def handle_sign(bot: Bot, event: GroupMessageEvent) -> None:
    """处理 /sign 命令：每日签到，按已加载的插件发放奖励。"""
    name = sender_name(event)
    # 当天唯一性由记录的唯一约束保证：并发签到只有一个事件能写入记录
    result = await try_sign(event.group_id, event.user_id, name, current_date())
    if not result.signed:
        logger.debug(f"群 {event.group_id} 成员 {event.user_id} 今天已签到，跳过")
        await send_group_text(
            bot,
            event.group_id,
            DUPLICATE,
            reply_to=event.message_id,
            label="签到消息",
        )
        return
    parts = reward_parts(result)
    text = SIGN_SUCCESS_PREFIX + ("，".join(parts) + "。" if parts else "")
    await send_group_text(
        bot, event.group_id, text, reply_to=event.message_id, label="签到消息"
    )
    if result.granted is not None:
        item_service = get_service(ItemService)
        if item_service is not None:
            # 先发送签到文案，再由道具服务处理黑色诅咒的信息播报与自动使用
            await item_service.handle_acquisition(
                bot, event.group_id, event.user_id, name, result.granted
            )
