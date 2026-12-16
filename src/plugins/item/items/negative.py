"""道具「负号」组（编号 044、106、107、444）：由给决斗分数加负号衍生的道具。

- 044 自刎归天（灰色垃圾、消耗型）：使自己的决斗分数变为原始分数的负绝对值；
  若持有 659 二阶堂希罗，还会获得 613 魔女化（黑色诅咒获得流程：先发送
  完整信息、未被拦截时自动使用）。
- 106 反转（紫色史诗、可选型）：使用 /item.use 106 @成员 使该成员的决斗
  分数变为相反数（可以对自己使用）。
- 107 涅槃（蓝色稀有、消耗型）：50% 的概率使自己的决斗分数变为原始分数的
  绝对值，失败无副作用；仅当自己位列决斗低分榜第一名时可用。
- 444 阎王（蓝色稀有、可选型）：使用 /item.use 444 @成员 使该成员的决斗
  分数变为其原始分数的负绝对值；仅当自己位列决斗低分榜第一名时可用。
"""

import random

from nonebot import logger

from src.plugins._shared.onebot import member_display_name
from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemUseContext,
    Quality,
    acquire_curse,
    add_user_score,
    get_item,
    get_item_count,
    get_lowest_score_user,
    get_user_score,
    register_item,
)

# 涅槃的生效概率
_NIRVANA_CHANCE = 0.5

# 持有 659 时使用「自刎归天」触发的禁忌：获得 613 魔女化
_SELF_KILL_COMPANION_ID = "659"
_CURSE_ITEM_ID = "613"


async def _lowest_only_error(context: ItemUseContext) -> str | None:
    """校验使用者位列决斗低分榜第一名，不满足时返回错误文案。"""
    if await get_lowest_score_user(context.group_id) == context.user_id:
        return None
    return f"只有位列决斗低分榜第一名的成员才能使用 {context.item.label}。"


async def _handle_suicide(context: ItemUseContext) -> None:
    """自刎归天：使自己的决斗分数变为原始分数的负绝对值；
    持有 659 二阶堂希罗时获得 613 魔女化。

    分数没有变化（已经是负绝对值）时同样触发魔女化：本次使用已消耗。
    诅咒经黑色诅咒获得流程处理（先发送完整信息，未被拦截时自动使用）。
    """
    group_id = context.group_id
    user_id = context.user_id
    old = await get_user_score(group_id, user_id)
    new = -abs(old)
    if new == old:
        await context.send(f"你使用了 {context.item.label}，你的决斗分数没有变化。")
    else:
        await context.add_score(new - old)
        await context.send(
            f"你使用了 {context.item.label}，你的决斗分数从 {old} 变为 {new}。"
        )
    if await get_item_count(group_id, user_id, _SELF_KILL_COMPANION_ID) < 1:
        return
    curse = get_item(_CURSE_ITEM_ID)
    if curse is None:
        # 不可达：613 与本道具同属本插件，注册表运行期不变
        logger.error(f"自刎归天：诅咒道具 {_CURSE_ITEM_ID} 未注册（群 {group_id}）")
        return
    await context.send(
        f"你身上还带着 {_SELF_KILL_COMPANION_ID} 二阶堂希罗，"
        "临终的魔法被唤醒——魔女因子开始躁动。"
    )
    await acquire_curse(context.bot, group_id, user_id, context.user_name, curse)


async def _can_use_reverse(context: ItemUseContext) -> str | None:
    """反转的使用前校验：必须 @ 一位群成员（可以对自己使用）。"""
    if context.args or context.target_id is None:
        return f"请 @ 一位群成员，用法：/item.use {context.item.item_id} @群成员"
    return None


async def _handle_reverse(context: ItemUseContext) -> None:
    """反转：使被 @ 成员的决斗分数变为相反数。"""
    target_id = context.target_id
    if target_id is None:
        # 不可达：can_use 已校验目标存在
        return
    if target_id == context.user_id:
        target_name = context.user_name
        subject = "你的决斗分数"
    else:
        target_name = await member_display_name(
            context.bot, context.group_id, target_id
        )
        subject = f"{target_name} 的决斗分数"
    old = await get_user_score(context.group_id, target_id)
    if old == 0:
        await context.send(
            f"你使用了 {context.item.label}，但{subject}为 0，什么也没有发生。"
        )
        return
    await add_user_score(context.group_id, target_id, target_name, -2 * old)
    await context.send(
        f"你使用了 {context.item.label}，{subject}从 {old} 反转为 {-old}。"
    )


async def _can_use_nirvana(context: ItemUseContext) -> str | None:
    """涅槃的使用前校验：仅位列决斗低分榜第一名时可用。"""
    return await _lowest_only_error(context)


async def _handle_nirvana(context: ItemUseContext) -> None:
    """涅槃：50% 的概率使自己的决斗分数变为原始分数的绝对值。"""
    old = await get_user_score(context.group_id, context.user_id)
    if random.random() >= _NIRVANA_CHANCE:
        await context.send(
            f"你使用了 {context.item.label}，涅槃失败。亡者不亡，你的决斗分数没有变化。"
        )
        return
    await context.add_score(abs(old) - old)
    await context.send(
        f"你使用了 {context.item.label}，涅槃重生！"
        f"你的决斗分数从 {old} 变为 {abs(old)}。"
    )


async def _can_use_yama(context: ItemUseContext) -> str | None:
    """阎王的使用前校验：参数与低分榜条件；返回错误文案时本次不消耗。"""
    if context.args or context.target_id is None:
        return f"请 @ 一位群成员，用法：/item.use {context.item.item_id} @群成员"
    if context.target_id == context.user_id:
        return f"不能对自己使用 {context.item.label}。"
    return await _lowest_only_error(context)


async def _handle_yama(context: ItemUseContext) -> None:
    """阎王：使被 @ 成员的决斗分数变为其原始分数的负绝对值。"""
    if context.target_id is None:
        # 不可达：can_use 已校验目标存在
        return
    target_id = context.target_id
    target_name = await member_display_name(context.bot, context.group_id, target_id)
    old = await get_user_score(context.group_id, target_id)
    new = -abs(old)
    if new == old:
        await context.send(
            f"你使用了 {context.item.label}，{target_name} 的决斗分数没有变化。"
        )
        return
    await add_user_score(context.group_id, target_id, target_name, new - old)
    await context.send(
        f"你使用了 {context.item.label}，{target_name} 的决斗分数从 {old} 变为 {new}。"
    )


register_item(
    ItemDefinition(
        item_id="044",
        name="自刎归天",
        quality=Quality.GRAY,
        kind=ItemKind.CONSUMABLE,
        description="死是凉爽的夏夜。",
        effect=(
            "使用后使自己的决斗分数变为原始分数的负绝对值，"
            "若持有659 二阶堂希罗，则获得613 魔女化。"
        ),
        note="你死了，我们吃什么。",
        behavior=ItemBehavior(
            use=_handle_suicide,
        ),
    )
)

register_item(
    ItemDefinition(
        item_id="106",
        name="反转",
        quality=Quality.PURPLE,
        kind=ItemKind.OPTIONAL,
        description="反转一个人的决斗分数。",
        effect='使用"/item.use 106 @成员"将其决斗分数变为相反数（可以对自己使用）。',
        note="一念神魔",
        accepts_args=True,
        behavior=ItemBehavior(
            check=_can_use_reverse,
            use=_handle_reverse,
        ),
    )
)

register_item(
    ItemDefinition(
        item_id="107",
        name="涅槃",
        quality=Quality.BLUE,
        kind=ItemKind.CONSUMABLE,
        description="涅槃重生",
        effect="使用后有50%的概率使自己的决斗分数变为原始分数的绝对值。",
        condition="自身位列决斗低分榜第一名",
        note="亡者不亡",
        behavior=ItemBehavior(
            check=_can_use_nirvana,
            use=_handle_nirvana,
        ),
    )
)

register_item(
    ItemDefinition(
        item_id="444",
        name="阎王",
        quality=Quality.BLUE,
        kind=ItemKind.OPTIONAL,
        description="我从地狱归来。",
        effect=(
            '使用指令"/item.use 444 @成员"将该成员的决斗分数变为其原始分数的负绝对值。'
        ),
        condition="自身位列决斗低分榜第一名",
        note="小心线下真人快打。",
        accepts_args=True,
        behavior=ItemBehavior(
            check=_can_use_yama,
            use=_handle_yama,
        ),
    )
)
