"""659 二阶堂希罗的使用前校验、使用效果与道具注册。"""

from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemUseContext,
    Quality,
    get_rank_entries,
    list_holders,
    register_item,
    set_state,
    snapshot_group_inventory,
    snapshot_group_states,
)
from src.plugins.item.items.witch._common import factor_layers, require_factor
from src.plugins.item.items.witch.die.snapshot import encode_items
from src.plugins.item.items.witch.die.states import (
    DIE_STATE,
    FACTOR_LAYERS_PER_DAY,
    ITEM_ID,
    SECONDS_PER_DAY,
    STATE_LABEL,
    DieData,
    DieScoreLine,
)


async def _check(context: ItemUseContext) -> str | None:
    """使用条件：本群无人拥有“死亡回溯”状态且自己拥有“魔女因子”状态。"""
    holders = await list_holders(context.group_id, DIE_STATE)
    if holders:
        if any(user_id == context.user_id for user_id, _state in holders):
            return f"你正处于“{STATE_LABEL}”之中，无法再次使用 {context.item.label}。"
        return f"本群已有人处于“{STATE_LABEL}”之中，无法使用 {context.item.label}。"
    return await require_factor(context)


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：记录本群此刻的决斗分数、道具与状态并登记状态。

    状态持续时长由使用时的“魔女因子”层数决定：层数 // 3 + 1 天。
    """
    layers = await factor_layers(context.group_id, context.user_id)
    days = layers // FACTOR_LAYERS_PER_DAY + 1
    scores = await get_rank_entries(context.group_id)
    inventory = await snapshot_group_inventory(context.group_id)
    states = await snapshot_group_states(
        context.group_id, exclude_state_ids={DIE_STATE.key}
    )
    await set_state(
        context.group_id,
        context.user_id,
        DIE_STATE,
        DieData(
            scores=[
                DieScoreLine(user_id=user_id, name=name, score=score)
                for user_id, name, score in scores
            ],
            items=encode_items(inventory),
            states=states,
        ),
        duration_seconds=days * SECONDS_PER_DAY,
    )
    item_total = sum(count for items in inventory.values() for count in items.values())
    await context.send(
        f"{context.user_name} 使用了 {context.item.label}。\n"
        f"囚徒编号659的魔法开始刻录：本群 {len(scores)} 名决斗者的分数、"
        f"{item_total} 件道具与 {len(states)} 个状态被记了下来。\n"
        f"“{STATE_LABEL}”状态持续{days}天（魔女因子 {layers} 层）：\n"
        f"使用“/item.{ITEM_ID}.die”让本群的决斗分数、道具与状态回到这一刻，"
        f"并失去“{STATE_LABEL}”状态。"
    )


register_item(
    ItemDefinition(
        item_id=ITEM_ID,
        name="二阶堂希罗",
        quality=Quality.GOLD,
        kind=ItemKind.BUFF,
        description="囚徒编号659二阶堂希罗，拥有【死亡回溯】的魔法",
        effect=(
            "使用后记录本群的决斗分数、道具、状态，获得持续"
            "（“魔女因子”层数//3+1）天的“死亡回溯”状态：\n"
            f'使用"/item.{ITEM_ID}.die"回溯本群的全部决斗分数、道具和状态，'
            "获得黑色诅咒“613 魔女化”并失去“死亡回溯”状态。"
        ),
        condition="本群无人拥有“死亡回溯”状态且自己拥有“魔女因子”状态",
        timing="任意",
        note="囚徒编号659二阶堂希罗，拥有【死亡回溯】的魔法",
        behavior=ItemBehavior(
            check=_check,
            use=_handle_use,
        ),
    )
)
