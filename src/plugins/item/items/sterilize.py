"""道具「无菌王」（编号 201）：黑色诅咒、诅咒型。

获得后不进入库存，由主模块先发送完整信息、随后自动使用：有 1/(n+1) 的概率
（n 指自己拥有的灰色垃圾道具数量）失去全部灰色垃圾道具。

灰色垃圾按品质判定（Quality.GRAY）：只要品质是灰色垃圾就计入数量并失去，
与展示分类无关（如耐久型的「華為手錶」）；耐久型道具的耗损副本仍在库存中，
同样计入数量并一并失去。没有灰色垃圾时概率为 1，但没有道具可失去。
"""

import random

from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemUseContext,
    Quality,
    list_user_items,
    quality_label,
    register_item,
    remove_items,
)

# 道具编号与被清除的品质（灰色垃圾）
_ITEM_ID = "201"
_TARGET_QUALITY = Quality.GRAY


async def _gray_items(group_id: int, user_id: int) -> list[tuple[str, int]]:
    """返回成员库存中的全部灰色垃圾道具（道具编号与数量）。"""
    return [
        (definition.item_id, count)
        for definition, count in await list_user_items(group_id, user_id)
        if definition.quality is _TARGET_QUALITY
    ]


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：按 1/(n+1) 的概率失去全部灰色垃圾道具。"""
    gray_items = await _gray_items(context.group_id, context.user_id)
    total = sum(count for _item_id, count in gray_items)
    if not total:
        await context.send(
            f"黑色诅咒生效，{context.user_name} 身上没有"
            f"{quality_label(_TARGET_QUALITY)}，无菌王无处下口。"
        )
        return
    # 同步段：判定后立即移除全部灰色垃圾（库存数据与判定取自同一份读取）
    if random.random() >= 1 / (total + 1):
        await context.send(
            f"黑色诅咒生效，无菌王洪龙杀了个空：{context.user_name} 的 "
            f"{total} 件{quality_label(_TARGET_QUALITY)}全部存活。"
        )
        return
    await remove_items(context.group_id, context.user_id, gray_items)
    item_ids = "、".join(item_id for item_id, _count in gray_items)
    await context.send(
        f"黑色诅咒生效，无菌王洪龙降临：{context.user_name} 的 {total} 件"
        f"{quality_label(_TARGET_QUALITY)}被一并灭菌，化为乌有。\n"
        f"失去的道具编号：{item_ids}。"
    )


register_item(
    ItemDefinition(
        item_id=_ITEM_ID,
        name="无菌王",
        quality=Quality.BLACK_CURSE,
        description="无菌王洪龙，杀灭所有菌",
        effect=(
            "使用后有 1/(n+1) 的概率（n 指自己拥有的"
            f"{quality_label(_TARGET_QUALITY)}道具数量）"
            f"失去全部{quality_label(_TARGET_QUALITY)}道具。"
        ),
        timing="自动使用",
        note="101 是微生物实验室，但编号被占用了",
        behavior=ItemBehavior(
            use=_handle_use,
        ),
    )
)
