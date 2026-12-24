"""659 二阶堂希罗“死亡回溯”的快照编解码、恢复与奖励辅助。"""

from nonebot.adapters.onebot.v11 import Bot

from src.plugins.item.core import add_user_scores, get_rank_entries
from src.plugins.item.items.witch._common import acquire_factor_curse
from src.plugins.item.items.witch.die.states import (
    STATE_LABEL,
    ScoreSnapshot,
)


def encode_items(inventory: dict[int, dict[str, int]]) -> dict[str, dict[str, int]]:
    """把库存快照编码为可 JSON 序列化的形式（QQ 号作为字符串键）。"""
    return {str(user_id): dict(items) for user_id, items in inventory.items() if items}


def count_item_differences(
    current: dict[int, dict[str, int]], snapshot: dict[int, dict[str, int]]
) -> int:
    """返回本群道具差异件数（各成员各道具数量之差的绝对值之和）。"""
    difference = 0
    for user_id in current.keys() | snapshot.keys():
        current_items = current.get(user_id, {})
        snapshot_items = snapshot.get(user_id, {})
        for item_id in current_items.keys() | snapshot_items.keys():
            difference += abs(
                snapshot_items.get(item_id, 0) - current_items.get(item_id, 0)
            )
    return difference


async def restore_scores(group_id: int, snapshot: ScoreSnapshot) -> int:
    """把本群决斗分数恢复为快照，返回分数被调整的成员数。

    快照中的成员补上与快照分数的差值；快照之后才获得分数的成员减去
    全部分数（回到快照时的 0 分）。变化量经决斗分数服务批量写入，仍会
    经过分数改变拦截器链（如被「无懈可击」抵消），实际生效的变化量
    可能与回溯目标不同。
    """
    current = {
        user_id: (name, score)
        for user_id, name, score in await get_rank_entries(group_id)
    }
    changes: list[tuple[int, str, int]] = []
    for user_id, (name, target) in snapshot.items():
        current_name, current_score = current.get(user_id, (name, 0))
        if target != current_score:
            changes.append((user_id, current_name or name, target - current_score))
    for user_id, (name, score) in current.items():
        if user_id not in snapshot:
            changes.append((user_id, name, -score))
    await add_user_scores(group_id, changes)
    return len(changes)


def backtrack_text(
    name: str, changed_members: int, changed_items: int, restored_states: int
) -> str:
    """生成回溯结果的提示文案。"""
    lines = [f"{name} 发动了“{STATE_LABEL}”。"]
    if changed_members or changed_items or restored_states:
        lines.append(
            "本群的决斗分数、道具与状态回到了被记住的那一刻："
            f"{changed_members} 名成员的决斗分数被改写，"
            f"{changed_items} 件道具被复原，"
            f"{restored_states} 个状态回到记录时的模样。"
        )
    else:
        lines.append("这一刻与记忆中的模样别无二致，什么也没有改变。")
    lines.append(f"{name} 失去了“{STATE_LABEL}”状态。")
    return "\n".join(lines)


async def grant_witch(bot: Bot, group_id: int, user_id: int, name: str) -> None:
    """回溯成功后让使用者获得一件 613 魔女化（走黑色诅咒获得流程）。

    与其它产出诅咒的道具一致：详细信息先以合并转发发送，再询问诅咒
    拦截钩子，未被拦下时自动使用（“魔女因子”加 1 层）。
    """
    await acquire_factor_curse(bot, group_id, user_id, name, source="死亡回溯")
