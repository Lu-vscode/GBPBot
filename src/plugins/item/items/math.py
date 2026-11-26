"""道具「挑戰數學有趣的難題」（编号 250）与「華為手錶」（编号 251）。

250 为黑色诅咒、诅咒型：获得后自动使用，随机出一道高等数学难题（题库
见 _PROBLEMS，答案为整数、公式为 LaTeX 源码），限时 10 分钟
（_SOLVE_SECONDS），用 /item.250.answer <答案> 回答。答对即解除诅咒，
并按作答时的剩余回答时长决定是否发放奖品：剩余 x 分钟即有 x/10 的
概率获得一件 251，未获奖时只有提示文案。答错、参数不合法或到期未答则
把决斗分数归零（到期结算在过期状态被清理时立即尝试发送，机器人不在线
或发送失败时只记录日志、不补发）。所有 @ 均为伪 @（"@昵称"为纯文本，
非 at 消息段）。

251 为灰色垃圾、耐久型：使用后发送当前时间（精确到秒、含日期），
并引用触发指令的消息；持有「晨昏颠倒」（722）状态时按该状态的时区显示
时间并标注对应的 UTC 偏移。耐久 3/3：每使用一次对已耗损副本扣 1 点耐久
（归零时道具消失），没有耗损副本时开始耗损一件全新副本。
"""

import random
import re
import time
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from nonebot import get_bots, logger, on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message
from nonebot.params import CommandArg
from nonebot.rule import is_type

from src.plugins._shared.onebot import send_group_text, truncate_name
from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemState,
    ItemStateExpireContext,
    ItemUseContext,
    Quality,
    add_item,
    add_state,
    add_user_score,
    durable_behavior,
    get_state,
    get_user_score,
    register_item,
    remove_state,
)

# 道具编号与状态键
_ITEM_ID = "250"
_STATE_KEY = "curse.250"

# 奖品「華為手錶」的编号与总耐久：答对时按剩余回答时长决定是否发放
_WATCH_ITEM_ID = "251"
_WATCH_DURABILITY_TOTAL = 3

# 「晨昏颠倒」（722）的状态键：持有该状态时手表显示对应时区的时间
# （状态由道具模块 items/time_zone.py 登记）
_TIME_ZONE_STATE_KEY = "722.time_zone"

# 解题限时（分钟）与换算后的秒数：自出题时刻起共 10 分钟
_SOLVE_MINUTES = 10
_SOLVE_SECONDS = _SOLVE_MINUTES * 60.0

# 题库：题面（纯文本，公式为 LaTeX 源码）与答案（均为整数）
_PROBLEMS: tuple[tuple[str, int], ...] = (
    (
        r"求级数 $\sum_{n=0}^{\infty}\frac{n^2}{2^n}$ 的值。",
        6,
    ),
    (
        r"求无穷根式 $\sqrt{1+2\sqrt{1+3\sqrt{1+4\sqrt{1+\cdots}}}}$ 的值。",
        3,
    ),
    (
        r"计算定积分 $\int_0^{\pi/2}\ln(\tan x)\,\mathrm{d}x$ 的值。",
        0,
    ),
    (
        r"求级数 $\sum_{n=1}^{\infty}\frac{F_n}{2^n}$ 的值，"
        r"其中斐波那契数列满足 $F_1=F_2=1$。",
        2,
    ),
)


def _parse_answer(text: str) -> int | None:
    """把回答文本解析为整数，参数不合法（含空参数）时返回 None。"""
    if not re.fullmatch(r"[+-]?\d+", text):
        return None
    return int(text)


def _reward_chance(expires_at: float | None, now: float) -> float:
    """按作答时刻的剩余回答时长计算获得奖品的概率。

    剩余时长向下取整到分钟（秒级余数不增加概率），剩余 0 分钟时概率
    为 0、剩余 _SOLVE_MINUTES 分钟时概率为 1，按分钟线性递减。
    """
    if expires_at is None or expires_at <= now:
        return 0.0
    remaining_minutes = int((expires_at - now) // 60)
    return min(remaining_minutes / _SOLVE_MINUTES, 1.0)


def _state_name(data: dict[str, Any], user_id: int) -> str:
    """从状态附加数据中取出成员显示名（缺失时回退为 QQ 号，并截断）。"""
    raw = str(data.get("user_name") or "").strip()
    if not raw:
        return f"QQ {user_id}"
    return truncate_name(raw)


async def _zero_score(group_id: int, user_id: int, name: str) -> None:
    """把成员的决斗分数严格归零（正负分都设为 0，已是 0 时不动）。"""
    current = await get_user_score(group_id, user_id)
    if current != 0:
        await add_user_score(group_id, user_id, name, -current)


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：随机出一道题并登记限时状态，再发送题面消息。

    先登记状态再发送题面：题面经发送节流排队期间状态已就绪，
    用户马上作答也能被正常受理。
    """
    statement, answer = random.choice(_PROBLEMS)
    await add_state(
        context.group_id,
        context.user_id,
        state=ItemState(
            key=_STATE_KEY,
            item_id=_ITEM_ID,
            data={
                "answer": answer,
                "user_name": context.user_name,
                "bot_self_id": context.bot.self_id,
            },
        ),
        duration_seconds=_SOLVE_SECONDS,
    )
    await context.send(
        f"@{context.user_name}\n"
        "请解答以下数学难题，答案一定是整数：\n"
        f"{statement}\n\n"
        f"限时 {_SOLVE_MINUTES} 分钟，在规定时间内使用 "
        f"/item.{_ITEM_ID}.answer <答案> 回答。"
    )


answer_cmd = on_command(f"item.{_ITEM_ID}.answer", rule=is_type(GroupMessageEvent))


@answer_cmd.handle()
async def handle_item_math_answer(
    bot: Bot, event: GroupMessageEvent, args: Message = CommandArg()
) -> None:
    """处理 /item.250.answer 命令：回答进行中的数学难题。"""
    state = await get_state(event.group_id, event.user_id, _STATE_KEY)
    if state is None:
        # 没有进行中的挑战：静默忽略
        return
    data = state.data
    name = _state_name(data, event.user_id)
    # 同步段：先删除状态再判定与结算，避免并发指令重复回答
    await remove_state(event.group_id, event.user_id, _STATE_KEY)
    answer = data.get("answer")
    correct = (
        isinstance(answer, int)
        and not isinstance(answer, bool)
        and _parse_answer(args.extract_plain_text().strip()) == answer
    )
    if correct:
        chance = _reward_chance(state.expires_at, time.time())
        if random.random() >= chance:
            await send_group_text(
                bot,
                event.group_id,
                f"@{name}\n獎一塊華為手錶",
                event.message_id,
                label="道具消息",
            )
            return
        # 先发放奖品再发送文案：文案发送失败也不影响成员获得道具
        await add_item(event.group_id, event.user_id, _WATCH_ITEM_ID)
        await send_group_text(
            bot,
            event.group_id,
            f"@{name}\n獎一塊華為手錶！",
            event.message_id,
            label="道具消息",
        )
        return
    await _zero_score(event.group_id, event.user_id, name)
    await send_group_text(
        bot,
        event.group_id,
        f"@{name}\n羞也不羞",
        event.message_id,
        label="道具消息",
    )


async def _handle_state_expire(context: ItemStateExpireContext) -> None:
    """状态到期回调：分数归零并立即尝试发送到期提示。

    机器人不在线或发送失败时只记录日志、不补发（发送失败已由
    send_group_text 内部记录 warning）。
    """
    data = context.state.data
    name = _state_name(data, context.user_id)
    await _zero_score(context.group_id, context.user_id, name)
    bot_id = str(data.get("bot_self_id") or "")
    bot = get_bots().get(bot_id)
    if not isinstance(bot, Bot):
        logger.warning(
            f"数学难题到期提示未发送：机器人 {bot_id or '未知'} 不在线"
            f"（群 {context.group_id}，成员 {context.user_id}）"
        )
        return
    await send_group_text(
        bot, context.group_id, f"@{name}\n不會受到任何處分", label="道具消息"
    )


async def _time_zone(context: ItemUseContext) -> tuple[int, str] | None:
    """返回「晨昏颠倒」状态的时区 (分钟偏移, 显示文本)，未持有时返回 None。

    状态由道具模块 items/time_zone.py 登记：道具模块之间只经 core 的状态
    API 交互，故此处直接使用该模块约定的状态键与附加数据字段
    （offset_minutes 为整型分钟偏移、label 为 UTC±H[:MM] 显示文本）。
    附加数据缺失或类型异常时按未持有状态处理。
    """
    state = await get_state(context.group_id, context.user_id, _TIME_ZONE_STATE_KEY)
    if state is None:
        return None
    offset = state.data.get("offset_minutes")
    label = state.data.get("label")
    if not isinstance(offset, int) or isinstance(offset, bool):
        return None
    if not isinstance(label, str) or not label:
        return None
    return offset, label


async def _handle_watch_use(context: ItemUseContext) -> None:
    """使用效果：发送当前时间（含日期、精确到秒）。

    持有「晨昏颠倒」状态时按该状态的时区换算并标注 UTC 偏移；未持有时
    按机器人本地时区显示。
    """
    zone = await _time_zone(context)
    if zone is None:
        now = datetime.now(UTC).astimezone().strftime("%Y-%m-%d %H:%M:%S")
        await context.send(f"现在是{now}")
        return
    offset_minutes, label = zone
    now = datetime.now(timezone(timedelta(minutes=offset_minutes))).strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    await context.send(f"现在是{now}（{label}）")


register_item(
    ItemDefinition(
        item_id=_ITEM_ID,
        name="挑戰數學有趣的難題",
        quality=Quality.BLACK_CURSE,
        description="花點時間挑戰數學有趣的難題",
        effect=(
            "Bot会发送随机高等数学难题，答案一定是整数，限时10min。"
            '在规定时间内使用"/item.250.answer <答案>"回答，'
            "回答正确即可解除诅咒，回答错误或超时决斗分数直接归零。"
        ),
        timing="自动使用",
        note="發自我的手機",
        behavior=ItemBehavior(
            use=_handle_use,
            expire=_handle_state_expire,
        ),
    )
)

register_item(
    ItemDefinition(
        item_id=_WATCH_ITEM_ID,
        name="華為手錶",
        quality=Quality.GRAY,
        kind=ItemKind.DURABLE,
        description="告诉学生們，去修birkar的課，交論文，得分最高的，獎一个华为手表。",
        effect="使用后bot会告诉你当前时间。",
        note="發自我的手機",
        durability=f"{_WATCH_DURABILITY_TOTAL}/{_WATCH_DURABILITY_TOTAL}",
        behavior=durable_behavior(
            total=_WATCH_DURABILITY_TOTAL,
            use=_handle_watch_use,
        ),
    )
)
