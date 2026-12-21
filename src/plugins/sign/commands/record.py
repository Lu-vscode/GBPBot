"""签到记录指令：`/sign.record`。

按日期由近到远查看自己的签到记录（含每次获得的道具编号），以合并转发
的聊天记录形式发送：首条为累计次数、最近签到日期与道具抽取运气，其余
节点按页分条。
"""

from nonebot import logger, on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent
from nonebot.rule import is_type

from src.plugins._shared.onebot import send_group_forward, send_group_text
from src.plugins._shared.services import ItemDrawInfoService, get_service
from src.plugins.sign.commands.args import sender_name
from src.plugins.sign.luck import (
    MAX_DRAW_COUNT,
    LuckResult,
    compute_luck,
    quality_units,
)
from src.plugins.sign.models import SignRecord
from src.plugins.sign.storage import (
    count_records,
    recent_item_records,
    recent_records,
)
from src.plugins.sign.texts import (
    RECORD_DISPLAY_LIMIT,
    RECORD_EMPTY,
    RECORD_LUCK_LINE,
    RECORD_NODE_NAME,
    RECORD_PAGE_SIZE,
)

# 运气计算阶段的异常（运气展示失败不影响签到记录的发送）
_LUCK_ERRORS = (Exception,)


def record_line(record: SignRecord) -> str:
    """返回一条签到记录的展示文本：日期与本次获得的道具编号。"""
    if not record.item_id:
        return f"{record.date} 未获得道具"
    return f"{record.date} 获得道具 {record.item_id}"


def record_nodes(
    name: str,
    total: int,
    records: list[SignRecord],
    luck: LuckResult | None = None,
) -> list[str]:
    """生成签到记录的合并转发节点文本：首条为汇总，其余按页分条。"""
    lines = [f"{name} 在本群的签到记录：累计签到 {total} 次。"]
    if records:
        lines.append(f"最近签到 {records[0].date}。")
    if luck is not None:
        lines.append(RECORD_LUCK_LINE.format(tier=luck.tier, score=luck.score))
    if total > len(records):
        lines.append(f"记录较多，以下仅显示最近 {len(records)} 次。")
    body = [record_line(record) for record in records]
    return ["\n".join(lines)] + [
        "\n".join(body[index : index + RECORD_PAGE_SIZE])
        for index in range(0, len(body), RECORD_PAGE_SIZE)
    ]


async def record_luck(group_id: int, user_id: int) -> LuckResult | None:
    """按最近的签到道具抽取记录计算运气评分；无法计算时返回 None。"""
    item_service = get_service(ItemDrawInfoService)
    if item_service is None:
        return None
    try:
        weights = item_service.draw_weights()
        records = await recent_item_records(group_id, user_id, MAX_DRAW_COUNT)
        draw_count = 0
        total_units = 0
        for record in records:
            quality = item_service.item_quality(record.item_id)
            if quality is None:
                continue
            units = quality_units(quality)
            if units is None:
                continue
            draw_count += 1
            total_units += units
        return compute_luck(draw_count, total_units, weights)
    except _LUCK_ERRORS as exc:
        logger.warning(
            f"计算群 {group_id} 成员 {user_id} 的签到道具抽取运气失败：{exc!r}"
        )
        return None


# /sign.record 命令：仅限群聊使用
sign_record_cmd = on_command("sign.record", rule=is_type(GroupMessageEvent))


@sign_record_cmd.handle()
async def handle_sign_record(bot: Bot, event: GroupMessageEvent) -> None:
    """处理 /sign.record 命令：以合并转发发送自己的签到记录。"""
    name = sender_name(event)
    total = await count_records(event.group_id, event.user_id)
    if total < 1:
        await send_group_text(
            bot,
            event.group_id,
            RECORD_EMPTY.format(name=name),
            reply_to=event.message_id,
            label="签到消息",
        )
        return
    records = await recent_records(event.group_id, event.user_id, RECORD_DISPLAY_LIMIT)
    luck = await record_luck(event.group_id, event.user_id)
    await send_group_forward(
        bot,
        event.group_id,
        record_nodes(name, total, records, luck),
        node_name=RECORD_NODE_NAME,
        label=RECORD_NODE_NAME,
    )
