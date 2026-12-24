"""合成的公共逻辑：合成概率、结果抽取与材料校验。

/item.craft 指令与「保险」道具组（items/insurance.py）共用本模块，保证
两处的合成产物、概率与材料校验完全一致。合成概率由插件主模块解析
ITEM_CRAFT_* 配置后经 set_craft_odds 注入，未注入时使用默认概率
（见 DEFAULT_CRAFT_ODDS）。

品质运算见 shift_quality：灰色垃圾的"低一级"为黑色诅咒，而"低两级"
（大失败）与紫色史诗的"高一级"（大成功）越过品质边界时，改为获得
两件黑色诅咒 / 两件金色传说（见 draw_craft_results）。

道具模块可经 add_craft_override_hook 注册合成结果改写钩子（如「灾难
预言-合成」强制大失败且保险不返还材料），/item.craft 与保险经
resolve_craft_results 抽取结果时按注册顺序询问；也可经
add_craft_odds_hook 注册合成概率改写钩子（如「转运」交换成功/失败与
大成功/大失败的概率），在未被强制大失败时按成员改写本次抽取的合成
概率。
"""

import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from nonebot import logger

from src.plugins.item.core.definition import ItemDefinition, Quality
from src.plugins.item.core.draw import draw_item_of_quality
from src.plugins.item.core.inventory import get_item_count, transferable_count

# 合成概率的默认值：品质低两级（大失败）/ 低一级 / 高一级 / 高两级
DEFAULT_CRAFT_ODDS = (0.05, 0.19, 0.75, 0.01)

# 合成结果文案的前缀：抽到低两级品质即"合成大失败"、低一级即"合成失败"
GREAT_FAILED_PREFIX = "合成大失败"
FAILED_PREFIX = "合成失败"
SUCCESS_PREFIX = "合成成功"
GREAT_SUCCESS_PREFIX = "合成大成功"


@dataclass(frozen=True)
class CraftOutcome:
    """一次合成结果抽取的完整结果（由 resolve_craft_results 返回）。"""

    prefix: str
    """结果档位文案前缀（合成大失败/失败/成功/大成功）。"""

    results: list[ItemDefinition]
    """合成获得的道具列表。"""

    forced: bool = False
    """是否被道具效果强制为大失败（如「灾难预言-合成」：保险不返还材料）。"""

    note: str = ""
    """道具效果强制本次结果时的附加提示文案（未强制时为空字符串）。"""


CraftOverrideHook = Callable[[int, int, Quality], Awaitable[str | None]]
"""合成结果改写钩子：(群号, 成员 QQ 号, 材料品质) -> 触发时返回附加提示文案。"""

CraftOddsHook = Callable[
    [int, int, tuple[float, float, float, float]],
    Awaitable[tuple[float, float, float, float] | None],
]
"""合成概率改写钩子：(群号, 成员 QQ 号, 当前合成概率) -> 改写后的合成概率
（返回 None 表示不改写）；合成概率顺序为（低两级、低一级、高一级、高两级）。"""

# 当前生效的合成概率（低两级、低一级、高一级、高两级）
_craft_odds: list[float] = list(DEFAULT_CRAFT_ODDS)

# 已注册的合成结果改写钩子（按注册顺序）
_craft_override_hooks: list[CraftOverrideHook] = []

# 已注册的合成概率改写钩子（按注册顺序）
_craft_odds_hooks: list[CraftOddsHook] = []

# 钩子处理异常（单个钩子出错时不影响正常抽取与其它钩子）
_CRAFT_HOOK_ERRORS = (Exception,)


def set_craft_odds(odds: tuple[float, float, float, float]) -> None:
    """设置合成概率（主模块解析 ITEM_CRAFT_* 配置后调用）。"""
    _craft_odds[:] = odds


def shift_quality(quality: Quality, delta: int) -> Quality:
    """按档位升降品质，并夹取到合法品质范围。

    库存中出现黑色诅咒等异常数据时，品质运算不得越界（否则构造
    Quality 会抛 ValueError）；夹取后仍保持原有合成语义（如灰色
    “低一级”得到黑色诅咒）。
    """
    value = max(
        Quality.BLACK_CURSE.value,
        min(Quality.GOLD.value, quality.value + delta),
    )
    return Quality(value)


def _draw_one(prefix: str, quality: Quality) -> tuple[str, list[ItemDefinition]] | None:
    """从指定品质的池中抽一件作为合成结果；池为空时返回 None。"""
    item = draw_item_of_quality(quality)
    if item is None:
        return None
    return prefix, [item]


def _draw_two(prefix: str, quality: Quality) -> tuple[str, list[ItemDefinition]] | None:
    """从指定品质的池中抽两件作为合成结果；任一件抽不到时返回 None。"""
    first = draw_item_of_quality(quality)
    second = draw_item_of_quality(quality)
    if first is None or second is None:
        return None
    return prefix, [first, second]


def _great_failure_result(
    quality: Quality,
) -> tuple[str, list[ItemDefinition]] | None:
    """抽取大失败结果：低两级品质（灰色垃圾改为两件黑色诅咒）。"""
    if quality is Quality.GRAY:
        return _draw_two(GREAT_FAILED_PREFIX, Quality.BLACK_CURSE)
    return _draw_one(GREAT_FAILED_PREFIX, shift_quality(quality, -2))


def draw_craft_results(
    quality: Quality, odds: tuple[float, float, float, float] | None = None
) -> tuple[str, list[ItemDefinition]] | None:
    """抽取合成结果（结果文案前缀与获得的道具列表）；目标品质的道具池
    为空时返回 None。

    odds 为本次抽取使用的合成概率（低两级、低一级、高一级、高两级），
    None 表示使用当前生效的合成概率（见 set_craft_odds）。

    结果前缀按抽取档位为"合成大失败"（低两级）、"合成失败"（低一级）、
    "合成成功"（高一级）与"合成大成功"（高两级）；灰色垃圾"低两级"
    越过黑色诅咒时改为获得两件黑色诅咒，紫色史诗"高两级"超出最高品质
    时改为获得两件金色传说。
    """
    current = _craft_odds if odds is None else odds
    down2, down, up = current[0], current[1], current[2]
    roll = random.random()
    if roll < down2:
        return _great_failure_result(quality)
    if roll < down2 + down:
        return _draw_one(FAILED_PREFIX, shift_quality(quality, -1))
    if roll < down2 + down + up:
        return _draw_one(SUCCESS_PREFIX, shift_quality(quality, 1))
    if quality is Quality.PURPLE:
        return _draw_two(GREAT_SUCCESS_PREFIX, Quality.GOLD)
    return _draw_one(GREAT_SUCCESS_PREFIX, shift_quality(quality, 2))


def add_craft_override_hook(hook: CraftOverrideHook) -> None:
    """注册合成结果改写钩子（同一钩子重复注册会被忽略）。

    /item.craft 与保险道具抽取合成结果前按注册顺序询问钩子：第一个返回
    非空文案的钩子把本次合成强制改为大失败（结果按大失败档位抽取、
    文案附带该提示，保险不返还材料）；全部返回 None 时按正常概率抽取。
    钩子可在此时消耗自身状态（如「灾难预言-合成」减少一层）；单个钩子
    抛出的异常只记录错误日志并视为未触发。
    """
    if hook not in _craft_override_hooks:
        _craft_override_hooks.append(hook)


def add_craft_odds_hook(hook: CraftOddsHook) -> None:
    """注册合成概率改写钩子（同一钩子重复注册会被忽略）。

    /item.craft 与保险道具抽取合成结果前（未被合成结果改写钩子强制
    大失败时）按注册顺序询问钩子：每个钩子拿到当前的合成概率（低两级、
    低一级、高一级、高两级），返回改写后的概率或 None（不改写）；改写
    结果继续传给后续钩子，最终用于本次抽取。钩子抛出的异常只记录错误
    日志并跳过。概率改写与结果改写不在同一层：结果改写钩子先判定，触发
    时直接按大失败档位抽取，不受概率改写影响。
    """
    if hook not in _craft_odds_hooks:
        _craft_odds_hooks.append(hook)


async def _resolve_odds(
    group_id: int, user_id: int
) -> tuple[float, float, float, float]:
    """按注册顺序询问合成概率改写钩子，返回本次合成使用的概率。"""
    odds = (
        float(_craft_odds[0]),
        float(_craft_odds[1]),
        float(_craft_odds[2]),
        float(_craft_odds[3]),
    )
    for hook in _craft_odds_hooks:
        try:
            modified = await hook(group_id, user_id, odds)
        except _CRAFT_HOOK_ERRORS as exc:
            logger.error(
                f"合成概率改写钩子执行出错（群 {group_id}，成员 {user_id}）：{exc}"
            )
            continue
        if modified is not None:
            odds = modified
    return odds


async def resolve_craft_results(
    group_id: int, user_id: int, quality: Quality
) -> CraftOutcome | None:
    """为成员抽取一次合成结果：先询问合成结果改写钩子，再按正常概率抽取。

    任一钩子返回非空提示文案时，本次合成强制为大失败（结果按大失败档位
    抽取、forced 为 True、note 为该提示文案）；否则经合成概率改写钩子
    取得本次合成概率后正常抽取（forced 为 False、note 为空字符串）。
    目标品质的道具池为空时返回 None。
    """
    for hook in _craft_override_hooks:
        try:
            note = await hook(group_id, user_id, quality)
        except _CRAFT_HOOK_ERRORS as exc:
            logger.error(
                f"合成结果改写钩子执行出错（群 {group_id}，成员 {user_id}）：{exc}"
            )
            continue
        if note:
            drawn = _great_failure_result(quality)
            if drawn is None:
                return None
            prefix, results = drawn
            return CraftOutcome(prefix=prefix, results=results, forced=True, note=note)
    odds = await _resolve_odds(group_id, user_id)
    drawn = draw_craft_results(quality, odds)
    if drawn is None:
        return None
    prefix, results = drawn
    return CraftOutcome(prefix=prefix, results=results)


async def craft_error(
    group_id: int, user_id: int, first: ItemDefinition, second: ItemDefinition
) -> str | None:
    """校验两件合成材料（品质相同、非金色、数量足够且可交易），
    返回错误文案或 None。"""
    if first.quality != second.quality:
        return f"{first.label} 与 {second.label} 的品质不同，无法合成。"
    if first.quality is Quality.GOLD:
        return "金色传说道具无法合成。"
    if first.quality is Quality.BLACK_CURSE:
        return "黑色诅咒无法作为合成材料。"
    needed = 2 if first.item_id == second.item_id else 1
    if first.item_id == second.item_id:
        need_text = f"{first.label}×2"
    else:
        need_text = f"{first.label}、{second.label} 各一件"
    if (
        await get_item_count(group_id, user_id, first.item_id) < needed
        or await get_item_count(group_id, user_id, second.item_id) < needed
    ):
        return f"合成需要 {need_text}，你的数量不足。"
    for definition in (first, second):
        if await transferable_count(group_id, user_id, definition.item_id) < needed:
            return f"合成需要 {need_text}，但 {definition.label} 目前无法用于合成。"
    return None
