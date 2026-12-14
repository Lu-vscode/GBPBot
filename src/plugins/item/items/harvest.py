"""道具「五谷丰登」（编号 125）：白色普通、消耗型。

使用后所有决斗分数非零的群成员决斗分数 +1（含分数非零的使用者本人，
分数为 0 或没有记录的成员不受影响）；效果按决斗分数总榜（即全部非零
分数的成员）逐人加 1 分。

隐藏效果：背包中拥有「664 宝生玛格」本体的成员受到五谷丰登影响（即在
本次 +1 分的名单内）时，额外获得黑色诅咒「613 魔女化」。触发时先发送
一段说明（交代这些成员为何会获得 613：丰收的馈赠挑开了玛格“被给予爱”
的伤口，魔女因子因此苏醒），再逐人走框架的 acquire_curse 完整获得流程
（先发详情合并转发、再询问诅咒拦截器、未被拦截时自动使用），与「区从
天降」「狂区之怒」发放诅咒的方式一致。该效果不写入道具详情的功能文案
（属隐藏彩蛋），只在触发时按上述消息体现；受影响的成员顺序取自决斗分数
总榜。
"""

from nonebot import logger

from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemUseContext,
    Quality,
    acquire_curse,
    add_user_scores,
    get_item,
    get_item_count,
    get_rank_entries,
    register_item,
)

# 隐藏效果：背包里有其本体的成员会额外获得黑色诅咒 613 魔女化
_MARGO_ID = "664"
_WITCH_ID = "613"
_MARGO_LABEL = "664 宝生玛格"


def _reason_text(holder_names: list[str]) -> str:
    """返回隐藏效果触发时、诅咒获得流程之前的说明文案。

    诅咒本身的消息只讲“获得了什么”，这里补上“为什么会获得”：丰收的
    馈赠撬动了玛格身上“被给予爱”的伤口，魔女因子因此苏醒。
    """
    names = "、".join(holder_names)
    return (
        f"{names} 背包里的 {_MARGO_LABEL} 忽然发烫。\n"
        f"对玛格来说，被给予的从来不是善意——这份丰收的馈赠挑开了伪装下的伤口，"
        f"沉睡的魔女因子苏醒了。\n"
        f"{len(holder_names)} 人即将获得黑色诅咒「613 魔女化」。"
    )


async def _grant_witch_curses(
    context: ItemUseContext, entries: list[tuple[int, str, int]]
) -> None:
    """隐藏效果：让本次获得加分的 664 持有者额外获得 613 魔女化。

    entries 为本次加分的决斗分数总榜条目；没有任何持有者时什么也不做。
    613 未注册（理论上不可达）时只记录错误日志，不影响本次加分结果。
    咒获得流程之前先发送一段说明，交代这些成员为何会获得 613。
    """
    group_id = context.group_id
    holders = [
        (user_id, name)
        for user_id, name, _score in entries
        if await get_item_count(group_id, user_id, _MARGO_ID) >= 1
    ]
    if not holders:
        return
    curse = get_item(_WITCH_ID)
    if curse is None:
        # 不可达：613 与其它道具由加载器统一注册；注册缺失时只能跳过
        logger.error("五谷丰登：道具 613 未注册，隐藏效果未生效")
        return
    await context.send(_reason_text([name for _user_id, name in holders]))
    logger.info(
        f"五谷丰登的隐藏效果触发（群 {group_id}）："
        f"{len(holders)} 名持有 {_MARGO_ID} 的成员获得 {_WITCH_ID}"
    )
    for user_id, name in holders:
        await acquire_curse(context.bot, group_id, user_id, name, curse)


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：所有决斗分数非零的群成员决斗分数 +1；随后结算隐藏效果。

    加分消息先于诅咒发放发送，避免详情合并转发与本道具的提示交错。
    """
    entries = await get_rank_entries(context.group_id)
    if entries:
        await add_user_scores(
            context.group_id,
            [(user_id, user_name, 1) for user_id, user_name, _ in entries],
        )
        await context.send(
            f"{context.user_name} 使用了 {context.item.label}，风调雨顺，国泰民安！\n"
            f"群内 {len(entries)} 名决斗分数非零的成员各 +1 分。"
        )
        await _grant_witch_curses(context, entries)
        return
    await context.send(
        f"{context.user_name} 使用了 {context.item.label}，"
        "可惜群内没有决斗分数非零的成员，颗粒无收。"
    )


register_item(
    ItemDefinition(
        item_id="125",
        name="五谷丰登",
        quality=Quality.WHITE,
        kind=ItemKind.CONSUMABLE,
        description="五谷丰登",
        effect="使用后所有决斗分数非零的群成员决斗分数+1。",
        note="给三国杀差评谢谢喵",
        behavior=ItemBehavior(
            use=_handle_use,
        ),
    )
)
