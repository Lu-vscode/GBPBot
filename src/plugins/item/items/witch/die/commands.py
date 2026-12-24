"""659 二阶堂希罗的群指令 /item.659.die。"""

from nonebot import on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent
from nonebot.rule import is_type

from src.plugins._shared.onebot import send_group_text, sender_display_name
from src.plugins.item.core import (
    get_state,
    group_lock,
    restore_group_inventory,
    restore_group_states,
    snapshot_group_inventory,
)
from src.plugins.item.items.witch.die.snapshot import (
    backtrack_text,
    count_item_differences,
    grant_witch,
    restore_scores,
)
from src.plugins.item.items.witch.die.states import (
    DIE_STATE,
    ITEM_ID,
    ItemSnapshot,
    ScoreSnapshot,
)

die_cmd = on_command(f"item.{ITEM_ID}.die", rule=is_type(GroupMessageEvent))


@die_cmd.handle()
async def handle_item_die(bot: Bot, event: GroupMessageEvent) -> None:
    """处理 /item.659.die 命令：本群决斗分数、道具与状态回到记录的那一刻。

    仅限持有“死亡回溯”状态的成员使用，其它成员使用时静默失败。回溯
    成功后使用者还会按黑色诅咒获得流程得到一件 613 魔女化。
    """
    if await get_state(event.group_id, event.user_id, DIE_STATE) is None:
        # 不具有“死亡回溯”状态：静默失败
        return
    name = sender_display_name(event)
    backtracked = False
    # 群锁：库存与状态整群替换、分数回溯需要在同一段内完成，避免被
    # 同群的其它道具操作插入（也与 /item.use 等指令互斥）
    async with group_lock(event.group_id):
        state = await get_state(event.group_id, event.user_id, DIE_STATE)
        if state is None:
            # 不可达：并发的回溯指令已先一步消耗掉状态
            return
        scores: ScoreSnapshot = {
            line.user_id: (line.name, line.score) for line in state.data.scores
        }
        items: ItemSnapshot = {
            int(user_key): dict(counts) for user_key, counts in state.data.items.items()
        }
        current_items = await snapshot_group_inventory(event.group_id)
        changed_items = count_item_differences(current_items, items)
        # 先整群状态替换，再还原库存与分数：还原库存使成员失去 670 等
        # 道具时触发的效果（如 670 冰上梅露露的隐藏效果）会在状态还原
        # 之后生效，不会被随后的整群状态替换抹去
        await restore_group_states(event.group_id, state.data.states)
        await restore_group_inventory(event.group_id, items)
        changed_members = await restore_scores(event.group_id, scores)
        backtracked = True
        text = backtrack_text(
            name, changed_members, changed_items, len(state.data.states)
        )
    await send_group_text(bot, event.group_id, text, event.message_id, label="道具消息")
    if backtracked:
        # 锁外发放：613 只涉及状态与消息，不参与本群库存整体替换
        await grant_witch(bot, event.group_id, event.user_id, name)
