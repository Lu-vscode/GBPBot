"""659 二阶堂希罗“死亡回溯”的状态声明与快照数据模型。"""

from pydantic import field_validator

from src.plugins.item.core import (
    StateData,
    StateSnapshotRecord,
    StateSpec,
    register_state,
)

ITEM_ID = "659"
STATE_LABEL = "死亡回溯"

# “魔女因子”的层数换算
FACTOR_LAYERS_PER_DAY = 3
SECONDS_PER_DAY = 86400.0

# 快照：分数为 {QQ 号: (昵称, 分数)}，库存为 {QQ 号: {道具编号: 数量}}
type ScoreSnapshot = dict[int, tuple[str, int]]
type ItemSnapshot = dict[int, dict[str, int]]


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


DIE_STATE: StateSpec[DieData] = register_state(
    StateSpec(
        key=f"{ITEM_ID}.die",
        item_id=ITEM_ID,
        label=STATE_LABEL,
        data_model=DieData,
    )
)
