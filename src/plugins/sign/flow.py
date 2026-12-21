"""签到主流程：写入签到记录、发放奖励并记录日志。"""

from datetime import UTC, datetime

from nonebot import logger

from src.plugins.sign.rewards import (
    SignResult,
    grant_credits,
    grant_item,
    grant_score,
    reward_parts,
)
from src.plugins.sign.storage import count_records, insert_record

# 奖励发放阶段的异常（单个步骤失败时只记日志，不回滚已写入的签到记录）
_REWARD_ERRORS = (Exception,)


def current_date() -> str:
    """返回当前日期（本地时区，YYYY-MM-DD），用于判断当天是否已签到。

    以本地时区的自然日为准，0 点后视为新的一天。
    """
    return datetime.now(UTC).astimezone().date().isoformat()


async def try_sign(
    group_id: int,
    user_id: int,
    name: str,
    date: str,
    *,
    makeup: bool = False,
) -> SignResult:
    """尝试为成员签到，返回本次签到结果。

    先写入 date 对应的签到记录（唯一约束判定是否重复签到）；写入成功
    后按各跨插件服务是否已注册发放奖励：决斗分数（基础分数与道具加成
    之和）、随机道具、图片编辑 credits。缺失的服务只跳过对应奖励；
    单个奖励发放失败只记日志，不影响其它奖励与已写入的记录。该日期
    已签到时不做任何修改，返回 signed=False。

    makeup 为 True 表示本次是补签（写入的是 date 指定的历史日期）：
    流程与签到完全一致，只影响日志文案——补签的奖励因此总以签到当刻
    的判定为准（见 SignMakeUpService）。
    """
    if not await insert_record(group_id, user_id, date):
        return SignResult(
            signed=False,
            granted=None,
            score_gain=0,
            credits_gain=0,
            item_available=False,
        )
    action = "补签" if makeup else "签到"
    awarded = await grant_score(group_id, user_id, name, action)
    granted, item_available = await grant_item(group_id, user_id, name, date, action)
    credits_gain = await grant_credits(group_id, user_id, name, action)

    result = SignResult(
        signed=True,
        granted=granted,
        score_gain=awarded,
        credits_gain=credits_gain,
        item_available=item_available,
    )
    try:
        total = await count_records(group_id, user_id)
    except _REWARD_ERRORS as exc:
        logger.error(f"读取累计签到次数失败（群 {group_id}，成员 {user_id}）：{exc!r}")
        total = 0
    reward_text = "，".join(reward_parts(result))
    logger.info(
        f"群 {group_id} 成员 {user_id}（{name}）{action}成功"
        f"（累计 {total} 次）" + (f"，{reward_text}" if reward_text else "")
    )
    return result
