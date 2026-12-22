"""道具「二阶堂希罗」（编号 659）：金色传说、Buff型。

使用后把本群此刻的决斗分数、道具与状态记入“死亡回溯”状态，持续时长
按“魔女因子”（613）层数计算（层数 // 3 + 1 天）；使用“/item.659.die”
让它们回到记录的那一刻、获得一件 613 魔女化，并失去该状态。

使用条件：本群无人拥有“死亡回溯”状态且使用者拥有“魔女因子”状态。
“魔女因子”的层数状态读取共享声明 FACTOR_STATE（613 魔女化，见
items/witch.py）。

快照规则：

- 决斗分数只记录非零的成员：0 分与没有分数记录在分数服务中等价，恢复
  时快照中没有的成员按 0 分处理；
- 道具记录本群全部库存：快照在本次使用消耗之后采集，因此不包含正在
  使用的这一件 659，使用者手上其余的副本照常记录；
- 状态记录本群全部成员的有效状态（含多实例槽位与附加数据）：到期时刻
  按距快照时刻的剩余秒数保存（永久状态记为 None），回溯时用当前时间
  加剩余秒数得到新的到期时间；未注册或数据非法的条目记 warning 并跳过；
  回溯时整群状态整体替换为快照，当前持有的“死亡回溯”状态随之消失，
  已过期状态静默失效（不分发到期回调）；
- 状态到期后静默消失，不改变决斗分数、库存与其它状态；
- 回溯成功（无论是否真的改动了数据）后，使用者按黑色诅咒获得流程
  得到一件 613 魔女化：详细信息照常发送、可被其它道具的诅咒拦截钩子
  拦下，未被拦下时自动使用（“魔女因子”加 1 层）；回溯记录已损坏
  （状态数据无法解码）时按未持有处理，不回溯也不发放。

快照保存在状态的强类型附加数据（DieData）中：

- scores：成员分数记录列表（user_id、name、score），只含快照时的非零
  分数成员；
- items：{QQ 号字符串: {道具编号: 数量}}，本群全部库存；
- states：本群全部有效状态的记录列表（StateSnapshotRecord）。
"""

from nonebot import logger, on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent
from nonebot.rule import is_type
from pydantic import field_validator

from src.plugins._shared.onebot import send_group_text, sender_display_name
from src.plugins.item.core import (
    FACTOR_STATE,
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemUseContext,
    Quality,
    StateData,
    StateSnapshotRecord,
    StateSpec,
    acquire_curse,
    add_user_scores,
    get_item,
    get_rank_entries,
    get_state,
    group_lock,
    list_holders,
    register_item,
    register_state,
    restore_group_inventory,
    restore_group_states,
    set_state,
    snapshot_group_inventory,
    snapshot_group_states,
)

# 道具编号与状态 ID
_ITEM_ID = "659"
_STATE_LABEL = "死亡回溯"

# “魔女因子”的层数换算与回溯成功后发放的黑色诅咒（613 魔女化，见 items/witch.py）
_FACTOR_LAYERS_PER_DAY = 3
_SECONDS_PER_DAY = 86400.0
_WITCH_ID = "613"

# 快照：分数为 {QQ 号: (昵称, 分数)}，库存为 {QQ 号: {道具编号: 数量}}
type _ScoreSnapshot = dict[int, tuple[str, int]]
type _ItemSnapshot = dict[int, dict[str, int]]


class DieScoreLine(StateData):
    """死亡回溯快照中的一条成员分数记录。"""

    user_id: int
    name: str
    score: int


class DieData(StateData):
    """“死亡回溯”状态的快照数据。"""

    scores: list[DieScoreLine]
    items: dict[str, dict[str, int]]
    states: list[StateSnapshotRecord]

    @field_validator("items")
    @classmethod
    def _check_items(
        cls, value: dict[str, dict[str, int]]
    ) -> dict[str, dict[str, int]]:
        """校验库存快照：QQ 号键为数字字符串、每个成员至少一件且数量为正整数。"""
        for user_key, counts in value.items():
            if not (isinstance(user_key, str) and user_key.isdigit()):
                message = "库存快照的 QQ 号键必须为数字字符串"
                raise ValueError(message)
            if not counts:
                message = "库存快照的成员道具表不能为空"
                raise ValueError(message)
            if any(count <= 0 for count in counts.values()):
                message = "库存快照的道具数量必须为正整数"
                raise ValueError(message)
        return value

    @field_validator("states")
    @classmethod
    def _check_states(
        cls, value: list[StateSnapshotRecord]
    ) -> list[StateSnapshotRecord]:
        """校验状态快照：同一 (成员, 状态 ID, 槽位) 不可重复。"""
        keys = [(record.user_id, record.state_id, record.slot) for record in value]
        if len(keys) != len(set(keys)):
            message = "状态快照中存在重复的 (成员, 状态 ID, 槽位) 记录"
            raise ValueError(message)
        return value


_DIE_STATE: StateSpec[DieData] = register_state(
    StateSpec(
        key=f"{_ITEM_ID}.die",
        item_id=_ITEM_ID,
        label=_STATE_LABEL,
        data_model=DieData,
    )
)


def _encode_items(inventory: dict[int, dict[str, int]]) -> dict[str, dict[str, int]]:
    """把库存快照编码为可 JSON 序列化的形式（QQ 号作为字符串键）。"""
    return {str(user_id): dict(items) for user_id, items in inventory.items() if items}


def _count_item_differences(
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


async def _check(context: ItemUseContext) -> str | None:
    """使用条件：本群无人拥有“死亡回溯”状态且自己拥有“魔女因子”状态。"""
    holders = await list_holders(context.group_id, _DIE_STATE)
    if holders:
        if any(user_id == context.user_id for user_id, _state in holders):
            return f"你正处于“{_STATE_LABEL}”之中，无法再次使用 {context.item.label}。"
        return f"本群已有人处于“{_STATE_LABEL}”之中，无法使用 {context.item.label}。"
    if await get_state(context.group_id, context.user_id, FACTOR_STATE) is None:
        return f"体内没有活跃的“魔女因子”，无法使用 {context.item.label}。"
    return None


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：记录本群此刻的决斗分数、道具与状态并登记状态。

    状态持续时长由使用时的“魔女因子”层数决定：层数 // 3 + 1 天。
    """
    factor = await get_state(context.group_id, context.user_id, FACTOR_STATE)
    layers = factor.data.layers if factor is not None else 0
    days = layers // _FACTOR_LAYERS_PER_DAY + 1
    scores = await get_rank_entries(context.group_id)
    inventory = await snapshot_group_inventory(context.group_id)
    states = await snapshot_group_states(
        context.group_id, exclude_state_ids={_DIE_STATE.key}
    )
    await set_state(
        context.group_id,
        context.user_id,
        _DIE_STATE,
        DieData(
            scores=[
                DieScoreLine(user_id=user_id, name=name, score=score)
                for user_id, name, score in scores
            ],
            items=_encode_items(inventory),
            states=states,
        ),
        duration_seconds=days * _SECONDS_PER_DAY,
    )
    item_total = sum(count for items in inventory.values() for count in items.values())
    await context.send(
        f"{context.user_name} 使用了 {context.item.label}。\n"
        f"囚徒编号659的魔法开始刻录：本群 {len(scores)} 名决斗者的分数、"
        f"{item_total} 件道具与 {len(states)} 个状态被记了下来。\n"
        f"“{_STATE_LABEL}”状态持续{days}天（魔女因子 {layers} 层）：\n"
        f"使用“/item.{_ITEM_ID}.die”让本群的决斗分数、道具与状态回到这一刻，"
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


def _backtrack_text(
    name: str, changed_members: int, changed_items: int, restored_states: int
) -> str:
    """生成回溯结果的提示文案。"""
    lines = [f"{name} 发动了“{_STATE_LABEL}”。"]
    if changed_members or changed_items or restored_states:
        lines.append(
            "本群的决斗分数、道具与状态回到了被记住的那一刻："
            f"{changed_members} 名成员的决斗分数被改写，"
            f"{changed_items} 件道具被复原，"
            f"{restored_states} 个状态回到记录时的模样。"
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
    """处理 /item.659.die 命令：本群决斗分数、道具与状态回到记录的那一刻。

    仅限持有“死亡回溯”状态的成员使用，其它成员使用时静默失败。回溯
    成功后使用者还会按黑色诅咒获得流程得到一件 613 魔女化。
    """
    if await get_state(event.group_id, event.user_id, _DIE_STATE) is None:
        # 不具有“死亡回溯”状态：静默失败
        return
    name = sender_display_name(event)
    backtracked = False
    # 群锁：库存与状态整群替换、分数回溯需要在同一段内完成，避免被
    # 同群的其它道具操作插入（也与 /item.use 等指令互斥）
    async with group_lock(event.group_id):
        state = await get_state(event.group_id, event.user_id, _DIE_STATE)
        if state is None:
            # 不可达：并发的回溯指令已先一步消耗掉状态
            return
        scores: _ScoreSnapshot = {
            line.user_id: (line.name, line.score) for line in state.data.scores
        }
        items: _ItemSnapshot = {
            int(user_key): dict(counts) for user_key, counts in state.data.items.items()
        }
        current_items = await snapshot_group_inventory(event.group_id)
        changed_items = _count_item_differences(current_items, items)
        # 先整群状态替换，再还原库存与分数：还原库存使成员失去 670 等
        # 道具时触发的效果（如 670 冰上梅露露的隐藏效果）会在状态还原
        # 之后生效，不会被随后的整群状态替换抹去
        await restore_group_states(event.group_id, state.data.states)
        await restore_group_inventory(event.group_id, items)
        changed_members = await _restore_scores(event.group_id, scores)
        backtracked = True
        text = _backtrack_text(
            name, changed_members, changed_items, len(state.data.states)
        )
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
            "使用后记录本群的决斗分数、道具、状态，获得持续"
            "（“魔女因子”层数//3+1）天的“死亡回溯”状态：\n"
            f'使用"/item.{_ITEM_ID}.die"回溯本群的全部决斗分数、道具和状态，'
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
