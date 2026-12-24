"""道具「拆解」（编号 137）：白色普通、可选型。

使用 /item.use 137 <道具编号> 拆解自己拥有的一件品质不低于白色普通的
道具，获得 2^n 件随机灰色垃圾道具（n 为被拆解道具的品质：白色普通为 1
、绿色精良为 2、蓝色稀有为 3、紫色史诗为 4、金色传说为 5），即白色普通
2 件、绿色精良 4 件、蓝色稀有 8 件、紫色史诗 16 件、金色传说 32 件。

耐久型道具只能拆解全新副本：可交易数量（ItemBehavior.transferable，
排除耗损副本）不足 1 时不可拆解（如只拥有耐久已损耗的副本）。
"""

from nonebot import logger

from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemUseContext,
    Quality,
    add_item,
    add_items,
    draw_item_of_quality,
    get_item,
    get_item_count,
    is_item_id,
    quality_label,
    register_item,
    remove_item,
    transferable_count,
)

# 道具编号、可拆解的最低品质、回收产出的品质与拆解自身所需的最少拥有数
_ITEM_ID = "137"
_MIN_QUALITY = Quality.WHITE
_PRODUCE_QUALITY = Quality.GRAY
_SELF_MIN_COPIES = 2


async def _target_error(context: ItemUseContext, target_id: str) -> str | None:
    """校验要拆解的目标道具；返回错误文案或 None。"""
    target = get_item(target_id)
    if target is None:
        return f"道具 {target_id} 不存在。"
    count = await get_item_count(context.group_id, context.user_id, target_id)
    if count < 1:
        return f"你未拥有道具 {target.label}。"
    if target.quality < _MIN_QUALITY:
        return (
            f"{context.item.label} 只能拆解品质不低于"
            f"{quality_label(_MIN_QUALITY)}的道具，无法拆解 {target.label}。"
        )
    if await transferable_count(context.group_id, context.user_id, target_id) < 1:
        return f"{target.label} 的副本耐久已损耗，无法拆解。"
    if target_id == context.item.item_id and count < _SELF_MIN_COPIES:
        # 使用时先消耗一件拆解，再移除被拆解的道具；只剩这一件时无法拆自己
        return f"不能拆解正在使用的 {context.item.label} 本身，请至少拥有 2 件。"
    return None


async def _can_use(context: ItemUseContext) -> str | None:
    """使用前校验：参数与要拆解的目标道具；返回错误文案时本次不消耗。"""
    if len(context.args) != 1 or not is_item_id(context.args[0]):
        return (
            f"请提供需要拆解的道具编号，用法：/item.use {context.item.item_id} "
            "<道具编号>"
        )
    return await _target_error(context, context.args[0])


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：移除被拆解的道具，按 2^n 件发放随机灰色垃圾道具。"""
    target = get_item(context.args[0]) if len(context.args) == 1 else None
    if target is None:  # 不可达：can_use 已校验目标道具存在
        return
    if not await remove_item(context.group_id, context.user_id, target.item_id):
        # 不可达：校验、消耗与效果同处同步段，库存不会在此期间改变
        logger.error(
            f"拆解：道具 {target.label} 未能从库存移除，{context.item.label} 已退还"
            f"（群 {context.group_id}，成员 {context.user_id}）"
        )
        await add_item(context.group_id, context.user_id, _ITEM_ID)
        await context.send(f"使用失败：道具状态异常，{context.item.label} 已退还。")
        return
    total = int(2**target.quality.value)
    produced: list[ItemDefinition] = []
    for _ in range(total):
        item = draw_item_of_quality(_PRODUCE_QUALITY)
        if item is None:
            # 不可达：灰色垃圾道具池恒非空，且注册表运行期不变
            logger.error(
                f"拆解抽取失败：{quality_label(_PRODUCE_QUALITY)}的道具池为空"
                f"（道具 {context.item.item_id}）"
            )
            break
        produced.append(item)
    await add_items(
        context.group_id, context.user_id, [item.item_id for item in produced]
    )
    # 按抽取顺序聚合同一件道具的显示文本（label 含编号，可作唯一键）
    counts: dict[str, int] = {}
    for item in produced:
        counts[item.label] = counts.get(item.label, 0) + 1
    gained_text = "、".join(f"{label}×{count}" for label, count in counts.items())
    await context.send(
        f"你使用了 {context.item.label}，把 {target.label}"
        f"（{quality_label(target.quality)}）拆解得七零八落，"
        f"回收出 {len(produced)} 件{quality_label(_PRODUCE_QUALITY)}道具："
        f"{gained_text}。"
    )


register_item(
    ItemDefinition(
        item_id=_ITEM_ID,
        name="拆解",
        quality=Quality.WHITE,
        kind=ItemKind.OPTIONAL,
        description="拆解无用道具",
        effect=(
            f'使用指令"/item.use {_ITEM_ID} <道具编号>"拆解自己拥有的某件'
            f"品质不低于{quality_label(_MIN_QUALITY)}的道具，获得2^n件随机"
            f"{quality_label(_PRODUCE_QUALITY)}道具（n为拆解掉的道具的品质，"
            "白色普通为1……金色传说为5）。"
        ),
        note="品质越高，回收率越低",
        accepts_args=True,
        behavior=ItemBehavior(
            check=_can_use,
            use=_handle_use,
        ),
    )
)
