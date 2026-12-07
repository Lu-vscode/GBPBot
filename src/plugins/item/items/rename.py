"""道具「识之律者」（编号 130）：让成员获得持续 1 天的“改名”状态。

130 是蓝色稀有的复合型道具（耐久 3/3、可指定使用对象、状态为 Buff 型），
使用 /item.use 130 [@使用对象] <名称> 让使用对象（默认为自己）获得持续
1 天的“改名”状态：Bot 在群消息中称呼持有者的名称变为指定名称。每次
使用消耗 7 图片编辑 credits（自己的 credits ≥ 7 才可使用），credits 与
1 点耐久在审核后一并扣除。图片编辑插件是硬依赖：本模块导入期
require("src.plugins.image") 并 require_service(ImageCreditsService)，
credits 服务不可用时道具模块加载失败（与 996 补签卡对签到的硬依赖一致）。

名称长度不超过共享配置 NICKNAME_MAX_LENGTH，且须经内容审核插件
（TextModerationService）审核：审核不可用时不消耗道具，审核不通过时
照常消耗耐久与 credits（与图片审核一致，只说明原因、不登记状态）。
状态经 core/naming.py 的称呼改写规则生效，与「区」「龙」等状态
同时存在时按品质优先（130 > 680 > 678）；重复获得时同键覆盖并刷新
持续时间。状态期间成员修改群昵称不会被跟踪（与「区」等称呼类道具
相同，属未覆盖的边界情况）。
"""

from dataclasses import replace
from typing import TYPE_CHECKING, cast

from nonebot import logger
from nonebot.plugin import require

require("src.plugins.image")

from src.plugins._shared.config import NICKNAME_MAX_LENGTH, get_bot_list
from src.plugins._shared.onebot import member_display_name
from src.plugins._shared.services import (
    ImageCreditsService,
    ModerationResult,
    ModerationUnavailableError,
    TextModerationService,
    get_service,
    require_service,
)
from src.plugins.item.core import (
    ItemDefinition,
    ItemKind,
    ItemState,
    ItemUseContext,
    Quality,
    add_name_rule,
    add_state,
    durable_behavior,
    name_variants,
    register_item,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

# credits 服务的硬依赖：图片编辑插件加载时已注册，缺失时本模块直接加载失败
_credits_service = require_service(ImageCreditsService)

# 道具编号、状态键与状态持续时长（秒）：1 天
_ITEM_ID = "130"
_STATE_KEY = f"{_ITEM_ID}.rename"
_STATE_NAME = "改名"
_DURATION_SECONDS = 86400.0

# 总耐久：每使用一次扣 1 点
_DURABILITY_TOTAL = 3

# 每次使用消耗的图片编辑 credits（自己持有足额 credits 才可使用）
_CREDITS_COST = 7

# 跨插件服务调用异常：出错时本次使用不消耗道具与 credits
_SERVICE_ERRORS = (Exception,)

# 状态附加数据中保存新名称的键（候选原名列表见 core/naming.py 的 NAMES_KEY）
_NEW_NAME_KEY = "rename"

# 送审时说明的文本场景
_MODERATION_SCENE = "道具改名"

# 用法提示文案
_USAGE = f"请指定新名称，用法：/item.use {_ITEM_ID} [@群成员] <名称>"


def _new_name(context: ItemUseContext) -> str:
    """返回参数中指定的新名称（参数按空白拆分后重新合并，保留词间空格）。"""
    return " ".join(context.args).strip()


def _target_id(context: ItemUseContext) -> int:
    """返回使用对象：指定了 @ 时为其 QQ 号，否则为使用者自己。"""
    if context.target_id is not None:
        return context.target_id
    return context.user_id


def _check_target(context: ItemUseContext) -> str | None:
    """校验使用对象：至多一个 @，且不能是机器人。"""
    if len(context.target_ids) > 1:
        return _USAGE
    target_id = _target_id(context)
    if target_id in get_bot_list() or context.bot.self_id == str(target_id):
        return f"不能让机器人获得“{_STATE_NAME}”状态。"
    return None


def _check_name_length(name: str) -> str | None:
    """校验新名称长度（内容审核在效果阶段进行，审核不通过也照常消耗）。"""
    if len(name) > NICKNAME_MAX_LENGTH:
        return f"新名称不能超过 {NICKNAME_MAX_LENGTH} 个字符。"
    return None


async def _review(name: str) -> ModerationResult | None:
    """送审新名称，返回审核结果；服务缺失或审核不可用时返回 None。

    返回 None 表示本次使用不消耗道具（审核不可用）；审核不通过并不是
    None，而是 allowed=False 的结果：由调用方在消耗后告知原因。
    """
    service = get_service(TextModerationService)
    if service is None:
        logger.warning("识之律者：内容审核服务未注册，本次未消耗道具")
        return None
    try:
        return await service.check_text(name, scene=_MODERATION_SCENE)
    except ModerationUnavailableError as exc:
        logger.warning(f"识之律者：改名内容审核不可用：{exc}")
        return None


async def _check_credits(context: ItemUseContext) -> str | None:
    """校验自己持有的 credits 是否足够（余额不足时返回错误文案）。"""
    try:
        balance = await _credits_service.get_balance(context.group_id, context.user_id)
    except _SERVICE_ERRORS as exc:
        logger.error(
            f"识之律者：读取 credits 余额失败（群 {context.group_id}，"
            f"成员 {context.user_id}）：{exc!r}"
        )
        return "读取 credits 余额失败，本次未消耗道具，请稍后再试。"
    if balance < _CREDITS_COST:
        return (
            f"你的 credits 不足：使用“{_STATE_NAME}”需消耗 {_CREDITS_COST} credits，"
            f"当前只有 {balance}。"
        )
    return None


async def _can_use(context: ItemUseContext) -> str | None:
    """使用前校验：新名称、使用对象、名称长度与自己持有的 credits；
    返回错误文案时本次不消耗。内容审核在效果阶段进行（审核不通过仍消耗）。"""
    name = _new_name(context)
    if not name:
        return _USAGE
    error = _check_target(context)
    if error is not None:
        return error
    error = _check_name_length(name)
    if error is not None:
        return error
    return await _check_credits(context)


def _rename_of(state: ItemState) -> str | None:
    """从状态附加数据中取出新名称，缺失时表示不改写称呼。"""
    value = state.data.get(_NEW_NAME_KEY)
    if isinstance(value, str) and value:
        return value
    return None


def _blocked_text(result: ModerationResult) -> str:
    """审核不通过时的提示：说明原因与本次已消耗的耐久与 credits。"""
    parts = [part for part in ("、".join(result.categories), result.reason) if part]
    details = "；".join(parts)
    return (
        f"新名称未通过内容审核（{details or '未给出理由'}），"
        f"本次消耗 1 点耐久与 {_CREDITS_COST} credits。"
    )


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：审核新名称 → 扣除 credits 与耐久 → 登记“改名”状态。

    审核不可用时不消耗道具；审核不通过时照常消耗（与图片审核一致），
    只说明原因、不登记状态。通过时先发送提示再登记状态：发送钩子在
    提示消息发出前查询状态，此时状态尚未登记，提示中的称呼保持原名；
    提示发出后改名即刻生效。
    """
    name = _new_name(context)
    target_id = _target_id(context)
    result = await _review(name)
    if result is None:
        await context.send("内容审核暂不可用，本次未消耗道具，请稍后再试。")
        return
    if not await _charge(context):
        return
    if not result.allowed:
        await context.send(_blocked_text(result))
        return
    if target_id == context.user_id:
        target_name = context.user_name
        message = (
            f"{context.user_name} 使用了 {context.item.label}，"
            f"消耗 {_CREDITS_COST} credits。\n"
            f"识之律者女士修改了意识：从现在起，Bot 会称呼 TA 为“{name}”，"
            "持续1天。"
        )
    else:
        target_name = await member_display_name(
            context.bot, context.group_id, target_id
        )
        message = (
            f"{context.user_name} 使用了 {context.item.label}，"
            f"消耗 {_CREDITS_COST} credits，对 {target_name} 的意识动了手脚。\n"
            f"从现在起1天内，Bot 会称呼 {target_name} 为“{name}”。"
        )
    await context.send(message)
    await add_state(
        context.group_id,
        target_id,
        state=ItemState(
            key=_STATE_KEY,
            item_id=_ITEM_ID,
            data={
                "names": name_variants(target_name),
                _NEW_NAME_KEY: name,
            },
        ),
        duration_seconds=_DURATION_SECONDS,
    )


# 耐久、校验与效果的行为块（消耗方式在效果阶段由 _charge 调用的本块 consume）
_DURABILITY_BEHAVIOR = durable_behavior(
    total=_DURABILITY_TOTAL,
    check=_can_use,
    use=_handle_use,
)


async def _spend_credits(context: ItemUseContext) -> bool:
    """扣除本次使用的 credits，返回是否扣除成功（失败时已发送提示）。"""
    try:
        spent = await _credits_service.spend_credits(
            context.group_id, context.user_id, _CREDITS_COST
        )
    except _SERVICE_ERRORS as exc:
        logger.error(
            f"识之律者：扣除 credits 出错（群 {context.group_id}，"
            f"成员 {context.user_id}）：{exc!r}"
        )
        await context.send(f"扣除 credits 失败，本次未消耗“{_STATE_NAME}”。")
        return False
    if not spent:
        await context.send(
            f"你的 credits 不足 {_CREDITS_COST}，本次未消耗“{_STATE_NAME}”。"
        )
    return spent


async def _refund_credits(context: ItemUseContext) -> None:
    """返还本次已扣除的 credits（耐久未能消耗时避免白白扣费）。"""
    try:
        await _credits_service.add_credits(
            context.group_id, context.user_id, _CREDITS_COST
        )
    except _SERVICE_ERRORS as exc:
        logger.error(
            f"识之律者：退还 {_CREDITS_COST} credits 出错（群 {context.group_id}，"
            f"成员 {context.user_id}）：{exc!r}"
        )


async def _charge(context: ItemUseContext) -> bool:
    """扣除本次使用的 credits 与 1 点耐久，返回是否扣除成功。

    credits 先于耐久扣除；耐久未能扣除（库存或状态不一致）时退还
    credits，并发送失败提示。失败时调用方不应再执行效果。
    """
    if not await _spend_credits(context):
        return False
    consume_durability = cast(
        "Callable[[ItemUseContext], Awaitable[bool]]",
        _DURABILITY_BEHAVIOR.consume,
    )
    if await consume_durability(context):
        return True
    logger.error(
        f"识之律者：耐久消耗失败（群 {context.group_id}，"
        f"成员 {context.user_id}）：库存或状态不一致"
    )
    await _refund_credits(context)
    await context.send("道具使用失败：道具状态异常，本次未消耗道具。")
    return False


async def _defer_consume(_context: ItemUseContext) -> bool:
    """消耗延后到效果阶段（见 _handle_use 与 _charge），此处只放行。

    内容审核的结论要到效果阶段才确定（审核不可用时不应消耗道具），而
    框架在调用效果前就会执行本钩子，因此这里不扣 credits 与耐久。
    """
    return True


_BEHAVIOR = replace(_DURABILITY_BEHAVIOR, consume=_defer_consume)


# 群消息中的称呼改写：持有“改名”状态时按状态记录的新名称称呼；
# 与「区」「龙」等状态同时生效时按品质决定优先级（见 core/naming.py）
add_name_rule(_STATE_KEY, _rename_of, priority=Quality.BLUE)


register_item(
    ItemDefinition(
        item_id=_ITEM_ID,
        name="识之律者",
        quality=Quality.BLUE,
        kind=ItemKind.COMPOSITE,
        description="识之律者女士修改了你的意识",
        effect=(
            f'使用"/item.use {_ITEM_ID} [@使用对象] <名称>"消耗 {_CREDITS_COST} '
            "credits，让使用对象（不指定时为自己）获得持续1天的“改名”状态。\n"
            "“改名”状态：Bot称呼持有者的名称变为指定<名称>。"
        ),
        condition=f"自己持有的 credits ≥ {_CREDITS_COST}",
        note="符华不能成为律者，但律者可以成为符华",
        durability=f"{_DURABILITY_TOTAL}/{_DURABILITY_TOTAL}",
        accepts_args=True,
        labels=((_STATE_KEY, _STATE_NAME),),
        behavior=_BEHAVIOR,
    )
)
