"""「区」道具组的共享常量与状态声明。

四件道具（677、678、679、680）的编号与共享状态声明集中在本模块：
678 的「区」状态（称呼改为“区宝宝”）、680 的永久「真龙」状态与持续
1 天的「龙」状态（称呼改为“龙”）。称呼类状态的群消息改写规则同样
在此登记（见 core/naming.py）。
"""

from src.plugins.item.core import (
    NameOverrideData,
    Quality,
    StateData,
    StateSpec,
    add_name_rule,
    register_state,
)

# 道具编号
ADVENT_ID = "677"
WORM_ID = "678"
WRATH_ID = "679"
DRAGON_ID = "680"

# 「区」与「龙」状态的持续时长（秒）：1 天
DURATION_SECONDS = 86400.0
DRAGON_DURATION_SECONDS = 86400.0

# 显示名替换的目标文案：「区」状态称呼为“区宝宝”，“龙”状态称呼为“龙”
WORM_REPLACEMENT = "区宝宝"
DRAGON_REPLACEMENT = "龙"

WORM_STATE: StateSpec[NameOverrideData] = register_state(
    StateSpec(
        key=f"{WORM_ID}.worm",
        item_id=WORM_ID,
        label="区",
        data_model=NameOverrideData,
    )
)

TRUE_DRAGON_STATE: StateSpec[StateData] = register_state(
    StateSpec(
        key=f"{DRAGON_ID}.true_dragon",
        item_id=DRAGON_ID,
        label="真龙",
        data_model=StateData,
    )
)

DRAGON_STATE: StateSpec[NameOverrideData] = register_state(
    StateSpec(
        key=f"{DRAGON_ID}.dragon",
        item_id=DRAGON_ID,
        label="龙",
        data_model=NameOverrideData,
    )
)

# 群消息中的称呼改写：持有「区」时称“区宝宝”，持有「龙」时称“龙”；
# 与其它称呼类道具同时生效时按品质决定优先级（见 core/naming.py）
add_name_rule(WORM_STATE, priority=Quality.BLACK_CURSE)
add_name_rule(DRAGON_STATE, priority=Quality.GRAY)
