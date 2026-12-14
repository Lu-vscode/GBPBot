"""道具「二阶堂希罗」（编号 659）：金色传说、Buff型。

使用后把本群此刻的决斗分数与品质低于金色传说的道具记入“死亡回溯”
状态，持续时长按“魔女因子”（613）层数计算（层数 // 3 + 1 天）；使用
“/item.659.die”让它们回到记录的那一刻、获得一件 613 魔女化，并失去
该状态。

使用条件：拥有“魔女因子”状态且自己没有“死亡回溯”状态。“魔女因子”的
状态键与层数格式由 613 魔女化（items/witch.py）定义，层数数据异常时
按 0 层处理（回溯持续 1 天）。

快照规则：

- 决斗分数只记录非零的成员：0 分与没有分数记录在分数服务中等价，恢复
  时快照中没有的成员按 0 分处理；
- 道具只记录品质低于金色传说的已注册编号：金色传说道具与未注册编号
  不参与回溯，保持回溯时的当前库存；
- 库存按使用后的现状记录，因此不包含本次被消耗的这一件 659，使用者
  手上其余的副本照常记录；
- 状态到期后静默消失，不改变决斗分数与库存；
- 回溯成功（无论是否真的改动了数据）后，使用者按黑色诅咒获得流程
  得到一件 613 魔女化：详细信息照常发送、可被其它道具的诅咒拦截钩子
  拦下，未被拦下时自动使用（“魔女因子”加 1 层）；回溯记录已损坏
  时不发放。

快照保存在状态的附加数据（ItemState.data）中：

- scores：[[QQ 号, 昵称, 分数], ...]，只含快照时的非零分数成员；
- items：{QQ 号字符串: {道具编号: 数量}}，只含快照时品质低于
  金色传说的道具。
"""

from typing import Any

from nonebot import logger, on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent
from nonebot.rule import is_type

from src.plugins._shared.onebot import send_group_text, sender_display_name
from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemState,
    ItemUseContext,
    Quality,
    acquire_curse,
    add_state,
    add_user_scores,
    get_item,
    get_rank_entries,
    get_state,
    group_lock,
    register_item,
    remove_state,
    restore_group_inventory,
    snapshot_group_inventory,
)

# 道具编号与状态键
_ITEM_ID = "659"
_STATE_KEY = f"{_ITEM_ID}.die"
_STATE_LABEL = "死亡回溯"

# “魔女因子”状态（由 613 魔女化定义，见 items/witch.py）：附加数据为
# {"layers": 层数}；回溯持续时长为层数 // 3 + 1 天
_FACTOR_STATE_KEY = "613.factor"
_FACTOR_LAYERS_PER_DAY = 3
_SECONDS_PER_DAY = 86400.0

# 回溯成功后发放的黑色诅咒（613 魔女化，见 items/witch.py）
_WITCH_ID = "613"

# 状态附加数据中的快照键
_SCORES_KEY = "scores"
_ITEMS_KEY = "items"

# 分数快照中单条记录的字段数（QQ 号、昵称、分数）
_SCORE_ENTRY_SIZE = 3

# 快照：分数为 {QQ 号: (昵称, 分数)}，库存为 {QQ 号: {道具编号: 数量}}
type _ScoreSnapshot = dict[int, tuple[str, int]]
type _ItemSnapshot = dict[int, dict[str, int]]


def _parse_scores(raw: Any) -> _ScoreSnapshot | None:
    """解析状态附加数据中的分数快照（格式异常时返回 None）。"""
    if not isinstance(raw, list):
        return None
    snapshot: _ScoreSnapshot = {}
    for entry in raw:
        if not isinstance(entry, list) or len(entry) != _SCORE_ENTRY_SIZE:
            return None
        user_id, name, score = entry
        if not isinstance(user_id, int) or isinstance(user_id, bool):
            return None
        if not isinstance(name, str):
            return None
        if not isinstance(score, int) or isinstance(score, bool):
            return None
        snapshot[user_id] = (name, score)
    return snapshot


def _parse_items(raw: Any) -> _ItemSnapshot | None:
    """解析状态附加数据中的库存快照（格式异常时返回 None）。"""
    if not isinstance(raw, dict):
        return None
    snapshot: _ItemSnapshot = {}
    for user_key, items in raw.items():
        if not isinstance(user_key, str) or not user_key.isdigit():
            return None
        if not isinstance(items, dict):
            return None
        counts: dict[str, int] = {}
        for item_id, count in items.items():
            if not isinstance(item_id, str):
                return None
            if not isinstance(count, int) or isinstance(count, bool) or count <= 0:
                return None
            counts[item_id] = count
        if counts:
            snapshot[int(user_key)] = counts
    return snapshot


def _encode_items(inventory: dict[int, dict[str, int]]) -> dict[str, dict[str, int]]:
    """把库存快照编码为可 JSON 序列化的形式（QQ 号作为字符串键）。"""
    return {str(user_id): dict(items) for user_id, items in inventory.items() if items}


def _is_replayable(item_id: str) -> bool:
    """判断库存编号是否属于回溯范围（已注册且品质低于金色传说）。

    未注册的编号无法判断品质，不参与回溯（保持回溯时的当前库存）。
    """
    definition = get_item(item_id)
    return definition is not None and definition.quality < Quality.GOLD


def _filter_snapshot(
    inventory: dict[int, dict[str, int]],
) -> dict[int, dict[str, int]]:
    """从整群库存中筛出回溯范围内的条目（品质低于金色传说的道具）。"""
    snapshot: _ItemSnapshot = {}
    for user_id, items in inventory.items():
        kept = {
            item_id: count
            for item_id, count in items.items()
            if _is_replayable(item_id)
        }
        if kept:
            snapshot[user_id] = kept
    return snapshot


def _merge_inventory(
    current: dict[int, dict[str, int]], snapshot: dict[int, dict[str, int]]
) -> dict[int, dict[str, int]]:
    """把当前库存与快照合并：回溯范围内的道具取快照值，其余保留当前值。

    快照之后新增的范围内道具因快照中没有记录而被移除（数量归零）；金色
    传说与未注册编号不属于回溯范围，保持当前库存。
    """
    merged: dict[int, dict[str, int]] = {}
    for user_id in current.keys() | snapshot.keys():
        items = {
            item_id: count
            for item_id, count in current.get(user_id, {}).items()
            if not _is_replayable(item_id)
        }
        items.update(snapshot.get(user_id, {}))
        if items:
            merged[user_id] = items
    return merged


def _count_item_differences(
    current: dict[int, dict[str, int]], snapshot: dict[int, dict[str, int]]
) -> int:
    """返回回溯范围内的道具差异件数（各成员各道具数量之差的绝对值之和）。

    只比较品质低于金色传说的已注册编号：金色传说道具与未注册编号
    不参与回溯。
    """
    difference = 0
    for user_id in current.keys() | snapshot.keys():
        current_items = current.get(user_id, {})
        snapshot_items = snapshot.get(user_id, {})
        item_ids = {
            item_id
            for item_id in current_items.keys() | snapshot_items.keys()
            if _is_replayable(item_id)
        }
        for item_id in item_ids:
            difference += abs(
                snapshot_items.get(item_id, 0) - current_items.get(item_id, 0)
            )
    return difference


def _factor_layers(state: ItemState | None) -> int:
    """返回“魔女因子”状态的层数（状态缺失或层数数据异常时视为 0 层）。"""
    if state is None:
        return 0
    value = state.data.get("layers")
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return 0
    return value


async def _check(context: ItemUseContext) -> str | None:
    """使用条件：拥有“魔女因子”状态且自己身上没有“死亡回溯”状态。"""
    if await get_state(context.group_id, context.user_id, _STATE_KEY) is not None:
        return f"你正处于“{_STATE_LABEL}”之中，无法再次使用 {context.item.label}。"
    if await get_state(context.group_id, context.user_id, _FACTOR_STATE_KEY) is None:
        return f"体内没有活跃的“魔女因子”，无法使用 {context.item.label}。"
    return None


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：记录本群此刻的决斗分数与回溯范围内的道具并登记状态。

    状态持续时长由使用时的“魔女因子”层数决定：层数 // 3 + 1 天。
    """
    layers = _factor_layers(
        await get_state(context.group_id, context.user_id, _FACTOR_STATE_KEY)
    )
    days = layers // _FACTOR_LAYERS_PER_DAY + 1
    scores = await get_rank_entries(context.group_id)
    inventory = _filter_snapshot(await snapshot_group_inventory(context.group_id))
    await add_state(
        context.group_id,
        context.user_id,
        state=ItemState(
            key=_STATE_KEY,
            item_id=_ITEM_ID,
            data={
                _SCORES_KEY: [
                    [user_id, name, score] for user_id, name, score in scores
                ],
                _ITEMS_KEY: _encode_items(inventory),
            },
        ),
        duration_seconds=days * _SECONDS_PER_DAY,
    )
    item_total = sum(count for items in inventory.values() for count in items.values())
    await context.send(
        f"{context.user_name} 使用了 {context.item.label}。\n"
        f"囚徒编号659的魔法开始刻录：本群 {len(scores)} 名决斗者的分数、"
        f"{item_total} 件品质低于金色传说的道具被记了下来。\n"
        f"“{_STATE_LABEL}”状态持续{days}天（魔女因子 {layers} 层）：\n"
        f"使用“/item.{_ITEM_ID}.die”让本群的决斗分数与这些道具回到这一刻，"
        f"并失去“{_STATE_LABEL}”状态。"
    )


async def _restore_scores(group_id: int, snapshot: _ScoreSnapshot) -> int:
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


def _backtrack_text(name: str, changed_members: int, changed_items: int) -> str:
    """生成回溯结果的提示文案。"""
    lines = [f"{name} 发动了“{_STATE_LABEL}”。"]
    if changed_members or changed_items:
        lines.append(
            "本群的决斗分数与品质低于金色传说的道具回到了被记住的那一刻："
            f"{changed_members} 名成员的决斗分数被改写，"
            f"{changed_items} 件道具被复原。"
        )
    else:
        lines.append("这一刻与记忆中的模样别无二致，什么也没有改变。")
    lines.append(f"{name} 失去了“{_STATE_LABEL}”状态。")
    return "\n".join(lines)


async def _grant_witch(bot: Bot, group_id: int, user_id: int, name: str) -> None:
    """回溯成功后让使用者获得一件 613 魔女化（走黑色诅咒获得流程）。

    与其它产出诅咒的道具一致：详细信息先以合并转发发送，再询问诅咒
    拦截钩子，未被拦下时自动使用（“魔女因子”加 1 层）。
    """
    curse = get_item(_WITCH_ID)
    if curse is None or curse.quality is not Quality.BLACK_CURSE:
        # 不可达：613 由 items/witch.py 注册为黑色诅咒
        logger.error(
            f"死亡回溯：道具 {_WITCH_ID} 缺失或不是黑色诅咒，本次未发放"
            f"（群 {group_id}，成员 {user_id}）"
        )
        return
    await acquire_curse(bot, group_id, user_id, name, curse)


die_cmd = on_command(f"item.{_ITEM_ID}.die", rule=is_type(GroupMessageEvent))


@die_cmd.handle()
async def handle_item_die(bot: Bot, event: GroupMessageEvent) -> None:
    """处理 /item.659.die 命令：本群决斗分数与道具回到记录的那一刻。

    仅限持有“死亡回溯”状态的成员使用，其它成员使用时静默失败。回溯
    成功后使用者还会按黑色诅咒获得流程得到一件 613 魔女化。
    """
    if await get_state(event.group_id, event.user_id, _STATE_KEY) is None:
        # 不具有“死亡回溯”状态：静默失败
        return
    name = sender_display_name(event)
    backtracked = False
    # 群锁：库存整群替换与分数回溯需要在同一段内完成，避免被同群的
    # 其它道具操作插入（也与 /item.use 等指令互斥）
    async with group_lock(event.group_id):
        state = await get_state(event.group_id, event.user_id, _STATE_KEY)
        if state is None:
            # 不可达：并发的回溯指令已先一步消耗掉状态
            return
        scores = _parse_scores(state.data.get(_SCORES_KEY))
        items = _parse_items(state.data.get(_ITEMS_KEY))
        if scores is None or items is None:
            await remove_state(event.group_id, event.user_id, _STATE_KEY)
            text = (
                f"{name} 的“{_STATE_LABEL}”记录已损坏，无法回溯，"
                f"失去了“{_STATE_LABEL}”状态。"
            )
        else:
            current_items = await snapshot_group_inventory(event.group_id)
            changed_items = _count_item_differences(current_items, items)
            await restore_group_inventory(
                event.group_id, _merge_inventory(current_items, items)
            )
            changed_members = await _restore_scores(event.group_id, scores)
            await remove_state(event.group_id, event.user_id, _STATE_KEY)
            backtracked = True
            text = _backtrack_text(name, changed_members, changed_items)
    await send_group_text(bot, event.group_id, text, event.message_id, label="道具消息")
    if backtracked:
        # 锁外发放：613 只涉及状态与消息，不参与本群库存整体替换
        await _grant_witch(bot, event.group_id, event.user_id, name)


register_item(
    ItemDefinition(
        item_id=_ITEM_ID,
        name="二阶堂希罗",
        quality=Quality.GOLD,
        kind=ItemKind.BUFF,
        description="囚徒编号659二阶堂希罗，拥有【死亡回溯】的魔法",
        effect=(
            "使用后记录本群的决斗分数与品质低于金色传说的道具，获得持续"
            "（“魔女因子”层数//3+1）天的“死亡回溯”状态：\n"
            f'使用"/item.{_ITEM_ID}.die"让本群的决斗分数与品质低于金色传说的'
            "道具回到记录的那一刻，并获得黑色诅咒“613 魔女化”，"
            "失去“死亡回溯”状态。"
        ),
        condition="拥有“魔女因子”状态且自己没有“死亡回溯”状态",
        timing="任意",
        note="囚徒编号659二阶堂希罗，拥有【死亡回溯】的魔法",
        labels=((_STATE_KEY, _STATE_LABEL),),
        behavior=ItemBehavior(
            check=_check,
            use=_handle_use,
        ),
    )
)
