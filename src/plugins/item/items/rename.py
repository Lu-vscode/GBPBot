"""道具「识之律者」（编号 130）：让成员获得持续 1 天的“改名”状态。

130 是蓝色稀有的复合型道具（耐久 3/3、可指定使用对象、状态为 Buff 型），
使用 /item.use 130 [@使用对象] <名称> 让使用对象（默认为自己）获得持续
1 天的“改名”状态：Bot 在群消息中称呼持有者的名称变为指定名称。

名称长度不超过共享配置 NICKNAME_MAX_LENGTH，且须经内容审核插件
（TextModerationService）审核；审核不可用或判定违规时本次使用不消耗
耐久。状态经 core/naming.py 的称呼改写规则生效，与「区」「龙」等状态
同时存在时按品质优先（130 > 680 > 678）；重复获得时同键覆盖并刷新
持续时间。状态期间成员修改群昵称不会被跟踪（与「区」等称呼类道具
相同，属未覆盖的边界情况）。
"""

from nonebot import logger

from src.plugins._shared.config import NICKNAME_MAX_LENGTH, get_bot_list
from src.plugins._shared.onebot import member_display_name
from src.plugins._shared.services import (
    ModerationUnavailableError,
    TextModerationService,
    get_service,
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

# 道具编号、状态键与状态持续时长（秒）：1 天
_ITEM_ID = "130"
_STATE_KEY = f"{_ITEM_ID}.rename"
_STATE_NAME = "改名"
_DURATION_SECONDS = 86400.0

# 总耐久：每使用一次扣 1 点
_DURABILITY_TOTAL = 3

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


async def _check_name(name: str) -> str | None:
    """校验新名称：长度限制与内容审核（审核不可用或违规时不可用）。"""
    if len(name) > NICKNAME_MAX_LENGTH:
        return f"新名称不能超过 {NICKNAME_MAX_LENGTH} 个字符。"
    service = get_service(TextModerationService)
    if service is None:
        return "内容审核服务不可用，本次未消耗道具，请稍后再试。"
    try:
        result = await service.check_text(name, scene=_MODERATION_SCENE)
    except ModerationUnavailableError as exc:
        logger.warning(f"识之律者：改名内容审核不可用：{exc}")
        return "内容审核暂不可用，本次未消耗道具，请稍后再试。"
    if result.allowed:
        return None
    parts = [part for part in ("、".join(result.categories), result.reason) if part]
    details = "；".join(parts)
    return f"新名称未通过内容审核（{details or '未给出理由'}），本次未消耗道具。"


async def _can_use(context: ItemUseContext) -> str | None:
    """使用前校验：新名称、使用对象与内容审核；返回错误文案时本次不消耗。"""
    name = _new_name(context)
    if not name:
        return _USAGE
    error = _check_target(context)
    if error is not None:
        return error
    return await _check_name(name)


def _rename_of(state: ItemState) -> str | None:
    """从状态附加数据中取出新名称，缺失时表示不改写称呼。"""
    value = state.data.get(_NEW_NAME_KEY)
    if isinstance(value, str) and value:
        return value
    return None


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：先发送提示，再登记持续 1 天的“改名”状态。

    先发送提示再登记状态：发送钩子在提示消息发出前查询状态，此时状态
    尚未登记，提示中的称呼保持原名；提示发出后改名即刻生效。
    """
    name = _new_name(context)
    target_id = _target_id(context)
    if target_id == context.user_id:
        target_name = context.user_name
        message = (
            f"{context.user_name} 使用了 {context.item.label}。\n"
            f"识之律者女士修改了意识：从现在起，Bot 会称呼 TA 为“{name}”，"
            "持续1天。"
        )
    else:
        target_name = await member_display_name(
            context.bot, context.group_id, target_id
        )
        message = (
            f"{context.user_name} 使用了 {context.item.label}，"
            f"对 {target_name} 的意识动了手脚。\n"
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
            f'使用"/item.use {_ITEM_ID} [@使用对象] <名称>"让使用对象'
            "（不指定时为自己）获得持续1天的“改名”状态。\n"
            "“改名”状态：Bot称呼持有者的名称变为指定<名称>。"
        ),
        note="符华不能成为律者，但律者可以成为符华",
        durability=f"{_DURABILITY_TOTAL}/{_DURABILITY_TOTAL}",
        accepts_args=True,
        labels=((_STATE_KEY, _STATE_NAME),),
        behavior=durable_behavior(
            total=_DURABILITY_TOTAL,
            check=_can_use,
            use=_handle_use,
        ),
    )
)
