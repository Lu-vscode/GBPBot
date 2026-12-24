"""道具「理之律者」（编号 129）：蓝色稀有、复合型（可选型与耐久型的复合）。

使用 /item.use 129 <道具编号> 创造一个指定的、品质不高于白色普通（包括
黑色诅咒）的道具：参数为任意已注册道具的编号，无需自己拥有该道具；参数
不符、编号不存在或目标品质高于白色普通时不消耗耐久。目标为黑色诅咒时
不写入库存，改经框架的 acquire_curse 完整获得流程处理（先发送详情合并
转发、再询问诅咒拦截器、未被拦截时自动使用）。

耐久 3/3：每使用一次对已耗损副本扣 1 点耐久（归零时道具消失），没有耗损
副本时开始耗损一件全新副本（库存数量不变，耐久记录进入状态）；未使用过
的副本可正常交换/合成，已耗损的副本不可。
"""

from src.plugins.item.core import (
    ItemDefinition,
    ItemKind,
    ItemUseContext,
    Quality,
    acquire_curse,
    add_item,
    durable_behavior,
    get_item,
    is_item_id,
    quality_label,
    register_item,
)

# 道具编号与总耐久
_ITEM_ID = "129"
_DURABILITY_TOTAL = 3

# 可创造的道具品质上限（黑色诅咒品质值更低，同样在允许范围内）
_MAX_QUALITY = Quality.WHITE


async def _can_use(context: ItemUseContext) -> str | None:
    """使用前校验：一个道具编号、编号已注册且品质不高于白色普通；
    返回错误文案时本次不消耗。"""
    if len(context.args) != 1 or not is_item_id(context.args[0]):
        return (
            f"请提供要创造的道具编号，用法：/item.use {context.item.item_id} <道具编号>"
        )
    target_id = context.args[0]
    target = get_item(target_id)
    if target is None:
        return f"道具 {target_id} 不存在。"
    if target.quality > _MAX_QUALITY:
        return (
            f"{context.item.label} 只能创造品质不高于"
            f"{quality_label(_MAX_QUALITY)}的道具，无法创造 {target.label}。"
        )
    return None


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：创造一件指定道具；黑色诅咒不写入库存，走诅咒获得流程。"""
    target = get_item(context.args[0])
    if target is None:
        # 不可达：can_use 已校验目标道具存在
        return
    if target.quality is Quality.BLACK_CURSE:
        await context.send(
            f"{context.user_name} 使用了 {context.item.label}。\n"
            f"构造完成——出现的竟是黑色诅咒 {target.label}……"
        )
        await acquire_curse(
            context.bot,
            context.group_id,
            context.user_id,
            context.user_name,
            target,
        )
        return
    await add_item(context.group_id, context.user_id, target.item_id)
    await context.send(
        f"{context.user_name} 使用了 {context.item.label}。\n"
        f"构造完成，获得 {target.label}。"
    )


# 129 的分类为复合型：可选型（必须传入道具编号）与耐久型
# （耐久 3/3，使用后开始耗损副本）的复合
register_item(
    ItemDefinition(
        item_id=_ITEM_ID,
        name="理之律者",
        quality=Quality.BLUE,
        kind=ItemKind.COMPOSITE,
        description="创造道具",
        effect=(
            f'使用"/item.use {_ITEM_ID} <道具编号>"获得一个指定的'
            "品质不高于白色普通（包括黑色诅咒）的道具。"
        ),
        note="重装小兔0019，启动",
        durability=f"{_DURABILITY_TOTAL}/{_DURABILITY_TOTAL}",
        accepts_args=True,
        behavior=durable_behavior(
            total=_DURABILITY_TOTAL,
            check=_can_use,
            use=_handle_use,
        ),
    )
)
