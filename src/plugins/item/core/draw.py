"""随机抽取道具：品质权重与品质池抽取。

抽取品质的权重由配置注入（见 config/resolve.py 的 DRAW_WEIGHTS 与
item/__init__.py 的注入），抽到品质后再从该品质的道具池中等概率抽取。

签到发放道具前可经 add_sign_item_hook 注册改写钩子（如「灾难预言-
签到」强制获得黑色诅咒），签到经 ItemService.grant_sign_reward 抽取时
按注册顺序询问（见 resolve_sign_item）。
"""

import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from nonebot import logger

from src.plugins.item.core.definition import ItemDefinition, Quality, quality_label
from src.plugins.item.core.registry import _ITEMS


@dataclass(frozen=True)
class SignItemOverride:
    """签到道具发放被道具效果改写时的结果（由 resolve_sign_item 返回）。"""

    definition: ItemDefinition
    """本次签到强制获得的道具（如黑色诅咒道具）。"""

    note: str = ""
    """附加提示文案（由道具服务在获得流程中发送，可为空字符串）。"""


SignItemHook = Callable[[int, int], Awaitable[SignItemOverride | None]]
"""签到道具改写钩子：(群号, 成员 QQ 号) -> 改写结果或 None。"""

# 已注册的签到道具改写钩子（按注册顺序）
_sign_item_hooks: list[SignItemHook] = []

# 钩子处理异常（单个钩子出错时不影响正常抽取与其它钩子）
_SIGN_HOOK_ERRORS = (Exception,)

# 抽取品质的权重（由插件主模块解析 ITEM_DRAW_* 配置后注入）：品质 -> 权重
_draw_weights: dict[Quality, float] = {}


def set_draw_weights(weights: dict[Quality, float]) -> None:
    """设置抽取品质的权重（主模块解析配置后调用）。"""
    _draw_weights.clear()
    _draw_weights.update(weights)


def _draw_quality() -> Quality | None:
    """按权重抽取品质；权重未设置或浮点误差导致未命中时返回 None。"""
    roll = random.random()
    for quality, weight in _draw_weights.items():
        roll -= weight
        if roll < 0:
            return quality
    return None


def draw_item_of_quality(quality: Quality) -> ItemDefinition | None:
    """从指定品质的道具池中等概率抽取一件，池为空时返回 None。"""
    pool = [item for item in _ITEMS.values() if item.quality == quality]
    if not pool:
        logger.warning(
            f"抽取失败：{quality_label(quality)}（品质 {quality.value}）的道具池为空"
        )
        return None
    return random.choice(pool)


def draw_random_item() -> ItemDefinition | None:
    """随机抽取一件道具：先按配置权重抽品质、再从该品质池等概率抽取。

    权重未设置（异常情况）或品质池为空时返回 None。
    """
    quality = _draw_quality()
    if quality is None:
        logger.warning("道具抽取未命中任何品质（抽取权重未设置），本次未抽到道具")
        return None
    return draw_item_of_quality(quality)


def add_sign_item_hook(hook: SignItemHook) -> None:
    """注册签到道具改写钩子（同一钩子重复注册会被忽略）。

    签到（含补签卡）发放随机道具前按注册顺序询问钩子：第一个返回非 None
    的钩子决定本次签到的道具与附加提示文案，不再按正常权重抽取；全部
    返回 None 时按配置权重正常抽取。钩子可在此时消耗自身状态（如
    「灾难预言-签到」减少一层）；单个钩子抛出的异常只记录错误日志并
    视为未改写。
    """
    if hook not in _sign_item_hooks:
        _sign_item_hooks.append(hook)


async def resolve_sign_item(group_id: int, user_id: int) -> SignItemOverride | None:
    """依次询问签到道具改写钩子，返回第一个改写结果（无改写时为 None）。"""
    for hook in _sign_item_hooks:
        try:
            override = await hook(group_id, user_id)
        except _SIGN_HOOK_ERRORS as exc:
            logger.error(
                f"签到道具改写钩子执行出错（群 {group_id}，成员 {user_id}）：{exc}"
            )
            continue
        if override is not None:
            return override
    return None
