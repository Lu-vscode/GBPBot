"""道具「保险」组（编号 132~136）：灰色垃圾至紫色史诗各一件、复合型
（可选型与耐久型的复合）。

使用 /item.use <保险编号> <道具1编号> <道具2编号> 合成两件与保险同品质的
道具：合成产物与概率和默认合成（/item.craft）完全相同，两者共用
core/craft.py 的抽取与材料校验（含合成结果改写钩子）。合成失败（抽到
低一级品质）或大失败（抽到低两级）时，重新获得消耗的两件材料、失败的
产物照常保留；合成成功与大成功不返还材料。被道具效果强制的大失败
（如「灾难预言-合成」）保险无法抵御：产物照常获得且不返还材料。
本组保险可作为合成材料：只有非本次使用、未耗损的全新副本才计入材料
（已耗损的副本不可交易/合成；没有耗损副本时本次使用会开始耗损一件
全新副本，材料之外还需多准备一件，见 _self_material_error）。

耐久 3/3：每使用一次对已耗损副本扣 1 点耐久（归零时道具消失），没有
耗损副本时开始耗损一件全新副本（库存数量不变，耐久记录进入状态）；
未使用过的副本可正常交换/合成，已耗损的副本不可。
"""

from nonebot import logger

from src.plugins.item.core import (
    FAILED_PREFIX,
    GREAT_FAILED_PREFIX,
    ItemDefinition,
    ItemKind,
    ItemUseContext,
    Quality,
    acquire_curse,
    add_items,
    craft_error,
    durable_behavior,
    get_item,
    get_item_count,
    is_item_id,
    quality_label,
    register_item,
    remaining_durabilities,
    remove_items,
    resolve_craft_results,
)

# 本组道具编号 -> 品质（编号按设计文档顺序由低到高分配：132 灰 ~ 136 紫）
_INSURANCE_QUALITIES: dict[str, Quality] = {
    "132": Quality.GRAY,
    "133": Quality.WHITE,
    "134": Quality.GREEN,
    "135": Quality.BLUE,
    "136": Quality.PURPLE,
}

# 名称中品质对应的颜色后缀
_QUALITY_COLORS = {
    Quality.GRAY: "灰",
    Quality.WHITE: "白",
    Quality.GREEN: "绿",
    Quality.BLUE: "蓝",
    Quality.PURPLE: "紫",
}

# 每件保险的总耐久与合成材料数量（两件）
_DURABILITY_TOTAL = 3
_ARG_COUNT = 2


def _usage(item_id: str) -> str:
    """返回使用指令的用法提示。"""
    return f"请提供两个道具编号，用法：/item.use {item_id} <道具编号1> <道具编号2>"


def _materials(args: tuple[str, ...]) -> tuple[ItemDefinition, ItemDefinition] | None:
    """按参数取两件合成材料的定义（数量不符或编号未注册时返回 None）。"""
    if len(args) != _ARG_COUNT:
        return None
    first = get_item(args[0])
    second = get_item(args[1])
    if first is None or second is None:
        return None
    return first, second


async def _self_material_error(
    context: ItemUseContext, first: ItemDefinition, second: ItemDefinition
) -> str | None:
    """校验本组保险作为材料时的副本数：本次使用的副本不参与合成。

    有耗损中的副本时消耗落在最早耗损的那一件上，材料只需另有足够
    全新副本（craft_error 的 transferable_count 校验已覆盖）；没有耗损
    副本时消耗会把一件全新副本记为耗损中，因此材料之外还需多一件。
    """
    needed = sum(
        1
        for definition in (first, second)
        if definition.item_id == context.item.item_id
    )
    if needed == 0:
        return None
    group_id = context.group_id
    user_id = context.user_id
    item_id = context.item.item_id
    if await remaining_durabilities(group_id, user_id, item_id):
        return None
    if await get_item_count(group_id, user_id, item_id) - 1 < needed:
        return (
            f"合成需要 {context.item.label}×{needed}"
            f"（不含本次使用的一件），你的数量不足。"
        )
    return None


async def _can_use(context: ItemUseContext) -> str | None:
    """使用前校验：两个道具编号、与本保险同品质、数量足够且可交易；
    返回错误文案时本次不消耗。"""
    args = context.args
    if len(args) != _ARG_COUNT or not all(is_item_id(arg) for arg in args):
        return _usage(context.item.item_id)
    first = get_item(args[0])
    second = get_item(args[1])
    if first is None or second is None:
        missing = args[0] if first is None else args[1]
        return f"道具 {missing} 不存在。"
    if (
        first.quality is not context.item.quality
        or second.quality is not context.item.quality
    ):
        return (
            f"{context.item.label} 只能合成两件"
            f"{quality_label(context.item.quality)}道具，"
            f"{first.label}、{second.label} 不符合要求。"
        )
    error = await craft_error(context.group_id, context.user_id, first, second)
    if error:
        return error
    return await _self_material_error(context, first, second)


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：按默认合成的产物与概率合成两件材料，失败时返还材料。"""
    materials = _materials(context.args)
    if materials is None:
        # 不可达：can_use 已校验参数与编号存在
        logger.error(
            f"保险：合成材料参数异常（群 {context.group_id}，"
            f"成员 {context.user_id}）：{context.args}"
        )
        await context.send("使用失败：合成材料无法识别。")
        return
    first, second = materials
    outcome = await resolve_craft_results(
        context.group_id, context.user_id, context.item.quality
    )
    if outcome is None:
        # 不可达：灰色至紫色的道具池均非空
        logger.error(
            "保险：合成结果抽取失败，合成材料未消耗"
            f"（群 {context.group_id}，成员 {context.user_id}）"
        )
        await context.send("使用失败：目标品质的道具池为空，合成材料未消耗。")
        return
    prefix, results = outcome.prefix, outcome.results
    # 同步段：消耗材料并登记产物（黑色诅咒不写入库存，走诅咒获得流程）
    await remove_items(
        context.group_id,
        context.user_id,
        [(first.item_id, 1), (second.item_id, 1)],
    )
    await add_items(
        context.group_id,
        context.user_id,
        [
            result.item_id
            for result in results
            if result.quality is not Quality.BLACK_CURSE
        ],
    )
    result_labels = "、".join(result.label for result in results)
    material_labels = f"{first.label}、{second.label}"
    if prefix in (FAILED_PREFIX, GREAT_FAILED_PREFIX) and not outcome.forced:
        # 合成失败或大失败：返还两件材料，失败的产物保留
        await add_items(
            context.group_id, context.user_id, [first.item_id, second.item_id]
        )
        await context.send(
            f"{context.user_name} 使用了 {context.item.label}，{prefix}，"
            f"获得了 {result_labels}。\n"
            f"{context.item.name}生效：消耗的 {material_labels} 已返还。"
        )
    else:
        # 成功类结果，或被道具效果强制的大失败（保险无法抵御，不返还材料）
        text = (
            f"{context.user_name} 使用了 {context.item.label}，{prefix}，"
            f"消耗了 {material_labels}，获得了 {result_labels}。"
        )
        if outcome.note:
            text = f"{text}\n{outcome.note}"
        await context.send(text)
    for result in results:
        if result.quality is Quality.BLACK_CURSE:
            await acquire_curse(
                context.bot,
                context.group_id,
                context.user_id,
                context.user_name,
                result,
            )


# 本组五件道具的耐久行为完全相同（消耗、可交易数量与详情耐久），
# 共用同一个行为块；校验与效果按道具自身属性（品质）区分
_BEHAVIOR = durable_behavior(
    total=_DURABILITY_TOTAL,
    check=_can_use,
    use=_handle_use,
)

for _item_id, _quality in _INSURANCE_QUALITIES.items():
    register_item(
        ItemDefinition(
            item_id=_item_id,
            name=f"保险（{_QUALITY_COLORS[_quality]}）",
            quality=_quality,
            kind=ItemKind.COMPOSITE,
            description="让合成不再提心吊胆",
            effect=(
                f'使用"/item.use {_item_id} <道具1编号> <道具2编号>"'
                f"合成两件{quality_label(_quality)}道具，合成产物和概率与默认"
                "合成相同。若合成失败或大失败，重新获得合成消耗的两个道具，"
                "合成产物不回收。"
            ),
            note="保险不是免费的",
            durability=f"{_DURABILITY_TOTAL}/{_DURABILITY_TOTAL}",
            accepts_args=True,
            behavior=_BEHAVIOR,
        )
    )
