"""图片编辑指令：/image.symmetry 与 /image.credits（仅群聊）。"""

import time

from nonebot import logger, on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message
from nonebot.params import CommandArg
from nonebot.permission import SUPERUSER
from nonebot.rule import is_type

from src.plugins._shared.config import TEST_GROUPS
from src.plugins._shared.onebot import send_group_image, send_group_text
from src.plugins.image import texts
from src.plugins.image.config import SETTINGS
from src.plugins.image.errors import ImageBusyError, UsageError
from src.plugins.image.pipeline import run_edit
from src.plugins.image.processing import parse_request
from src.plugins.image.runtime import memory_limiter, user_lock
from src.plugins.image.storage import add_credits, get_credits

# 指令层的兜底异常：未知错误只影响本次请求
_UNEXPECTED_ERRORS = (Exception,)

symmetry_cmd = on_command("image.symmetry", rule=is_type(GroupMessageEvent))
credits_cmd = on_command("image.credits", rule=is_type(GroupMessageEvent))
credits_add_cmd = on_command("image.credits.add", rule=is_type(GroupMessageEvent))


async def _reply(bot: Bot, event: GroupMessageEvent, text: str) -> None:
    """向群聊回复图片编辑提示（引用触发消息）。"""
    await send_group_text(
        bot,
        event.group_id,
        text,
        reply_to=event.message_id,
        label="图片编辑提示",
    )


@credits_cmd.handle()
async def handle_credits(bot: Bot, event: GroupMessageEvent) -> None:
    """处理 /image.credits：回复当前 credits 与获取方式。"""
    try:
        balance = await get_credits(event.group_id, event.user_id)
    except _UNEXPECTED_ERRORS as exc:
        logger.error(
            f"查询图片 credits 失败（群 {event.group_id} 成员 "
            f"{event.user_id}）：{exc!r}"
        )
        await _reply(bot, event, texts.PROCESS_FAILED)
        return
    await _reply(bot, event, texts.credits_status(balance))


@credits_add_cmd.handle()
async def handle_credits_add(
    bot: Bot, event: GroupMessageEvent, args: Message = CommandArg()
) -> None:
    """处理 /image.credits.add：测试群超级用户为自己增加 credits。

    仅共享配置 TEST_GROUPS 中的超级用户可用，且参数必须是正整数；条件
    不符或参数非法时静默返回，不暴露该指令（不写入用户手册）。成功后
    回复新余额。
    """
    if event.group_id not in TEST_GROUPS or not await SUPERUSER(bot, event):
        return
    tokens = args.extract_plain_text().split()
    if len(tokens) != 1 or not tokens[0].isascii() or not tokens[0].isdigit():
        return
    amount = int(tokens[0])
    if amount <= 0:
        return
    try:
        balance = await add_credits(event.group_id, event.user_id, amount)
    except _UNEXPECTED_ERRORS as exc:
        logger.error(
            f"增加图片 credits 失败（群 {event.group_id} 成员 "
            f"{event.user_id}）：{exc!r}"
        )
        return
    await _reply(bot, event, f"已增加 {amount} credits，当前 {balance} credits。")


@symmetry_cmd.handle()
async def handle_symmetry(
    bot: Bot, event: GroupMessageEvent, args: Message = CommandArg()
) -> None:
    """处理 /image.symmetry：引用图片进行对称编辑。"""
    try:
        request = parse_request(
            args.extract_plain_text(), default_budget=SETTINGS.default_budget
        )
    except UsageError as exc:
        await _reply(bot, event, str(exc))
        return

    start = time.monotonic()
    try:
        balance = await get_credits(event.group_id, event.user_id)
        # 预算包含基础费用，实际消耗不会超过预算
        if request.budget > balance:
            await _reply(
                bot,
                event,
                texts.budget_over_balance(request.budget, balance),
            )
            return
        async with user_lock(event.group_id, event.user_id), memory_limiter.slot():
            outcome = await run_edit(bot, event, request)
            if outcome.kind == "image" and outcome.image is not None:
                caption = texts.image_cost(outcome.cost)
                try:
                    balance = await get_credits(event.group_id, event.user_id)
                except _UNEXPECTED_ERRORS as exc:
                    logger.warning(
                        "读取图片 credits 余额失败，本次只提示消耗"
                        f"（群 {event.group_id} 成员 {event.user_id}）：{exc!r}"
                    )
                else:
                    caption = texts.image_cost(outcome.cost, balance)
                sent = await send_group_image(
                    bot,
                    event.group_id,
                    outcome.image,
                    reply_to=event.message_id,
                    caption=caption,
                )
                if not sent and outcome.charged:
                    await add_credits(event.group_id, event.user_id, outcome.cost)
                    logger.warning(
                        f"图片发送失败，已退回 {outcome.cost} credits"
                        f"（群 {event.group_id} 成员 {event.user_id}）"
                    )
            else:
                await _reply(bot, event, outcome.text)
    except ImageBusyError as exc:
        await _reply(bot, event, str(exc))
        return
    except _UNEXPECTED_ERRORS as exc:
        logger.error(
            f"图片编辑指令出现未预期错误（群 {event.group_id} 成员 "
            f"{event.user_id}）：{exc!r}"
        )
        await _reply(bot, event, texts.PROCESS_FAILED)
        return

    elapsed = time.monotonic() - start
    logger.info(
        f"图片编辑请求结束（群 {event.group_id} 成员 {event.user_id}）："
        f"预算 {request.budget}，消耗 {outcome.cost}，结果 {outcome.kind}，"
        f"耗时 {elapsed:.2f} 秒"
    )
