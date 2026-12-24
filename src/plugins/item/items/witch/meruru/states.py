"""670 冰上梅露露的状态声明、组内常量与自身消耗标记。"""

from contextvars import ContextVar
from typing import Any

from src.plugins.item.core import (
    FACTOR_STATE,
    REMAINS_STATE,
    LayersData,
    Quality,
    StateData,
    StateSpec,
    get_item,
    register_state,
)
from src.plugins.item.items.witch._common import FACTOR_CURSE_ID

ITEM_ID = "670"
STATE_LABEL = "冰上梅露露"
ABANDONED_LABEL = "遗弃者"
WITCH_CURSE_ID = FACTOR_CURSE_ID

# 使用后获得的层数：魔女因子层数的 2 倍
GAIN_MULTIPLIER = 2

# 恢复与抹除的层数消耗
RECOVER_COST_BASE = 4
RECOVER_COST_PER_QUALITY = 3
KILL_COST = 4

# “遗弃者”状态的持续时间（秒）：1 天
ABANDONED_DURATION_SECONDS = 86400.0

# 不能以 /item.670.recover 消除的共享状态
PROTECTED_STATE_KEYS = frozenset({FACTOR_STATE.key, REMAINS_STATE.key})

# 当前任务是否正处于“使用 670 自身”的消耗过程（用于跳过隐藏效果）
SELF_CONSUMING: ContextVar[bool] = ContextVar("meruru_self_consuming", default=False)

MERURU_STATE: StateSpec[LayersData] = register_state(
    StateSpec(
        key=f"{ITEM_ID}.meruru",
        item_id=ITEM_ID,
        label=STATE_LABEL,
        data_model=LayersData,
    )
)

ABANDONED_STATE: StateSpec[StateData] = register_state(
    StateSpec(
        key=f"{ITEM_ID}.abandoned",
        item_id=ITEM_ID,
        label=ABANDONED_LABEL,
        data_model=StateData,
    )
)


def recover_cost(quality: Quality) -> int:
    """返回消除指定品质道具产生的状态所需的层数（3m+4）。"""
    return RECOVER_COST_PER_QUALITY * quality.value + RECOVER_COST_BASE


def spec_display_label(spec: StateSpec[Any]) -> str:
    """返回状态声明的显示名（与 core.state_label 的回退顺序一致）。"""
    if spec.label is not None:
        return spec.label
    definition = get_item(spec.item_id)
    if definition is not None:
        return definition.name
    return spec.key
