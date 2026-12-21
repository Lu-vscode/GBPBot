"""签到奖励发放与结果文案片段拼接。

签到成功后的奖励全部经跨插件服务发放（见 _shared/services/）：决斗分数
（基础分数与道具加成之和）、随机道具与图片编辑 credits。各服务惰性
get_service 取用，缺失的服务只跳过对应奖励；单个奖励发放失败只记日志，
不影响其它奖励与已写入的签到记录。
"""

from dataclasses import dataclass

from nonebot import logger

from src.plugins._shared.services import (
    DuelScoreService,
    GrantedItem,
    ImageCreditsService,
    ItemService,
    SignScoreBonusService,
    get_service,
)
from src.plugins.sign.config import CREDITS_GAIN, SCORE_GAIN
from src.plugins.sign.storage import set_record_item

# 奖励发放阶段的异常（单个步骤失败时只记日志，不回滚已写入的签到记录）
_REWARD_ERRORS = (Exception,)


@dataclass(frozen=True)
class SignResult:
    """一次签到的结果（用于拼接文案与补签服务返回）。"""

    signed: bool
    """是否签到成功（当天已签到时为 False）。"""

    granted: GrantedItem | None
    """获得的随机道具（道具服务缺失/抽取失败时为 None）。"""

    score_gain: int
    """实际发放的决斗分数（分数服务缺失/发放失败时为 0）。"""

    credits_gain: int
    """实际发放的图片编辑 credits（服务缺失/发放失败时为 0）。"""

    item_available: bool
    """道具服务是否可用（用于区分“未加载道具插件”与“抽取失败”）。"""


def reward_parts(result: SignResult) -> list[str]:
    """按实际发放的奖励拼接文案片段（缺失的依赖直接省略）。"""
    parts: list[str] = []
    if result.score_gain > 0:
        parts.append(f"决斗分数+{result.score_gain}")
    if result.granted is not None:
        parts.append(f"获得道具 {result.granted.item_id} {result.granted.item_name}")
    elif result.item_available:
        parts.append("道具抽取失败")
    if result.credits_gain > 0:
        parts.append(f"credits+{result.credits_gain}")
    return parts


async def grant_score(group_id: int, user_id: int, name: str, action: str) -> int:
    """发放决斗分数（分数服务可用时），返回实际发放的分数。"""
    gain = SCORE_GAIN
    bonus_service = get_service(SignScoreBonusService)
    if bonus_service is not None:
        try:
            gain += await bonus_service.extra_score(group_id, user_id)
        except _REWARD_ERRORS as exc:
            logger.error(f"签到分数加成的服务调用出错，本次按基础分数发放：{exc!r}")
    score_service = get_service(DuelScoreService)
    if score_service is None:
        return 0
    try:
        await score_service.add_score(group_id, user_id, name, gain)
    except _REWARD_ERRORS as exc:
        logger.error(
            f"群 {group_id} 成员 {user_id}（{name}）的{action}决斗分数发放失败，"
            f"记录已写入且不补发：{exc!r}"
        )
        return 0
    return gain


async def grant_item(
    group_id: int, user_id: int, name: str, date: str, action: str
) -> tuple[GrantedItem | None, bool]:
    """发放随机道具（道具服务可用时），返回 (道具, 道具服务是否可用)。"""
    item_service = get_service(ItemService)
    if item_service is None:
        return None, False
    try:
        granted = await item_service.grant_sign_reward(group_id, user_id, name)
    except _REWARD_ERRORS as exc:
        logger.error(
            f"群 {group_id} 成员 {user_id}（{name}）的{action}道具发放失败，"
            f"记录已写入且不补发：{exc!r}"
        )
        return None, True
    if granted is not None:
        try:
            await set_record_item(group_id, user_id, date, granted.item_id)
        except _REWARD_ERRORS as exc:
            logger.error(
                f"回填签到道具编号失败（群 {group_id}，成员 {user_id}）：{exc!r}"
            )
    return granted, True


async def grant_credits(group_id: int, user_id: int, name: str, action: str) -> int:
    """发放图片编辑 credits（服务可用时），返回实际发放数量。"""
    credits_service = get_service(ImageCreditsService)
    if credits_service is None:
        return 0
    try:
        await credits_service.add_credits(group_id, user_id, CREDITS_GAIN)
    except _REWARD_ERRORS as exc:
        logger.error(
            f"群 {group_id} 成员 {user_id}（{name}）的{action} credits "
            f"发放失败，记录已写入且不补发：{exc!r}"
        )
        return 0
    return CREDITS_GAIN
