"""跨模块共享的状态数据模型与状态声明。

本模块定义可被多个道具模块复用的状态数据模型，以及会被其它道具读取的
共享状态声明（随 core 导入自动注册；产生方与读取方都从 core 包导入同一
对象，避免字面量状态键与字段名直读）：

- `LayersData`：层数类状态数据（613.factor、411.plus_one 及带层状态的基类）；
- `NameOverrideData`：称呼改写类状态数据（678.worm、680.dragon、130.rename、
  664.mimic）；
- `TimeZoneData`：时区状态数据（722.time_zone，`label` 为派生计算属性）；
- `DurabilityData`：耐久型道具耗损副本状态数据（`<道具编号>.durability`）；
- `FACTOR_STATE`：613 魔女化的“魔女因子”状态（666/659/669/664/670 读取）；
- `REMAINS_STATE`：613 魔女化的“残骸”状态（670 读取）；
- `FACTOR_LAYER_LIMIT`：魔女因子层数上限（第 14 层转化为“残骸”，670 读取）；
- `TIME_ZONE_STATE`：722 晨昏颠倒的时区状态（251 華為手錶读取）。
"""

from pydantic import Field, field_validator

from src.plugins.item.core.state_spec import (
    StateData,
    StateSpec,
    register_state,
)

# 一小时的分钟数（时区偏移的换算基数）
_MINUTES_PER_HOUR = 60


class LayersData(StateData):
    """层数类状态数据：叠加层数（正整数）。"""

    layers: int = Field(ge=1)


class NameOverrideData(StateData):
    """称呼改写类状态数据：候选原名列表与替换后的称呼。"""

    names: list[str]
    """成员显示名的候选原名（name_variants 生成，替换时按名称匹配）。"""

    replacement: str
    """群消息中替换后的称呼（空字符串视为不改写）。"""


class TimeZoneData(StateData):
    """时区状态数据：基于 UTC 的分钟偏移（UTC-12 ~ UTC+14）。"""

    offset_minutes: int = Field(ge=-12 * _MINUTES_PER_HOUR, le=14 * _MINUTES_PER_HOUR)

    @property
    def label(self) -> str:
        """返回 UTC 偏移的显示文本（"UTC±H" 或 "UTC±H:MM"）。"""
        sign = "-" if self.offset_minutes < 0 else "+"
        hours, minutes = divmod(abs(self.offset_minutes), _MINUTES_PER_HOUR)
        if minutes:
            return f"UTC{sign}{hours}:{minutes:02d}"
        return f"UTC{sign}{hours}"


class DurabilityData(StateData):
    """耐久型道具的耗损副本数据：各副本剩余耐久列表（按开始耗损先后排列）。"""

    remaining: list[int]

    @field_validator("remaining")
    @classmethod
    def _check_remaining(cls, value: list[int]) -> list[int]:
        """校验剩余耐久列表非空且每项为正整数（归零副本已从库存移除）。"""
        if not value:
            message = "remaining 不能为空列表"
            raise ValueError(message)
        if any(item < 1 for item in value):
            message = "remaining 每项必须 >= 1"
            raise ValueError(message)
        return value


# 魔女因子层数上限：超过（即第 14 层）时转化为“残骸”
FACTOR_LAYER_LIMIT = 13

# 共享状态：613 魔女化产生的“魔女因子”（层数；读取方 666/659/669/664/670）
FACTOR_STATE: StateSpec[LayersData] = register_state(
    StateSpec(
        key="613.factor",
        item_id="613",
        label="魔女因子",
        data_model=LayersData,
    )
)

# 共享状态：613 魔女化转化后的“残骸”（读取方 670）
REMAINS_STATE: StateSpec[StateData] = register_state(
    StateSpec(
        key="613.remains",
        item_id="613",
        label="残骸",
        data_model=StateData,
    )
)

# 共享状态：722 晨昏颠倒产生的时区（读取方 251 華為手錶）
TIME_ZONE_STATE: StateSpec[TimeZoneData] = register_state(
    StateSpec(
        key="722.time_zone",
        item_id="722",
        label="晨昏颠倒",
        data_model=TimeZoneData,
    )
)
