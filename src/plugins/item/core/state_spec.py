"""状态声明、强类型数据模型基类与状态注册表。

每个道具状态由一份 `StateSpec` 声明：状态键（全局唯一，形如
"<三位道具编号>.<小写英文 slug>"）、归属道具编号、显示名、数据模型
（Pydantic BaseModel 子类）、范围（单例/多实例/群内唯一）与到期回调。
状态在道具模块（或 core/state_defs.py 的共享状态）导入期经
`register_state` 注册；发现开发错误时抛出 ValueError，由 items 加载器
记录 warning 并忽略该道具/模块，不影响其它道具与插件包加载。

状态显示名由 `state_label` 从 `spec.label` 派生（为 None 时回退道具名称，
道具未注册再回退状态 ID）；状态数据的变更序号 `state_version` 供道具模块
缓存由状态派生的数据（见 core/naming.py）。
"""

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from nonebot import logger
from pydantic import BaseModel, ConfigDict

if TYPE_CHECKING:
    from src.plugins.item.core.context import StateExpireContext

# 状态键形状：三位道具编号 + 点 + 小写英文/数字/下划线 slug
_STATE_KEY_PATTERN = re.compile(r"^\d{3}\.[a-z][a-z0-9_]*$")

# 道具编号的位数（三位数字字符串）
_ITEM_ID_LENGTH = 3


class StateData(BaseModel):
    """状态附加数据的基类：禁止额外字段，统一经 Pydantic 校验与编解码。"""

    model_config = ConfigDict(extra="forbid")


class StateScope(StrEnum):
    """状态范围：决定主键中槽位的语义与写入方式。"""

    MEMBER = "member"
    """每成员单例（默认，slot 恒为空串）。"""

    MEMBER_MULTI = "member_multi"
    """每成员多实例（每实例一行，slot 由框架分配或调用方给出自然键）。"""

    GROUP_UNIQUE = "group_unique"
    """群内唯一持有者（如 000 的归零/新生，写入经 transfer_state 顶替旧持有者）。"""


class SlotMode(StrEnum):
    """多实例状态的槽位模式（仅 StateScope.MEMBER_MULTI 使用）。"""

    NONE = "none"
    """单例状态，slot 恒为空串。"""

    AUTO = "auto"
    """框架分配/回收最小可用正整数槽位（如纸箱、护盾、无懈可击）。"""

    KEYED = "keyed"
    """调用方提供自然键槽位（如存档点分数）。"""


StateExpireHandler = Callable[["StateExpireContext[Any]"], Awaitable[None]]
"""状态到期回调：过期状态被清理时调用，拿到携带强类型状态值的到期上下文。"""


@dataclass(frozen=True)
class StateSpec[M: StateData]:
    """一个道具状态的声明（注册后不可变）。"""

    key: str
    """状态 ID："<三位道具编号>.<slug>"，全局唯一。"""

    item_id: str
    """归属道具编号（必须等于 key 的前缀）。"""

    label: str | None
    """显示名；None 表示回退归属道具的名称（再回退状态 ID）。"""

    data_model: type[M]
    """附加数据的 Pydantic 模型类（StateData 子类）。"""

    scope: StateScope = StateScope.MEMBER
    """状态范围（单例/多实例/群内唯一）。"""

    slot_mode: SlotMode = SlotMode.NONE
    """多实例槽位模式；非 MEMBER_MULTI 必须为 NONE。"""

    expire: StateExpireHandler | None = None
    """到期回调；None 表示过期状态被静默删除。"""


@dataclass(frozen=True)
class ItemState[M: StateData]:
    """一个成员身上的一条有效状态（道具模块经状态 API 读写）。"""

    spec: StateSpec[M]
    """状态声明。"""

    slot: str
    """多实例槽位（单例状态为空字符串）。"""

    expires_at: float | None
    """过期时间（Unix 时间戳）；None 表示永久。"""

    data: M
    """强类型附加数据。"""

    @property
    def key(self) -> str:
        """状态 ID（即 StateSpec.key 的快捷访问）。"""
        return self.spec.key

    @property
    def item_id(self) -> str:
        """归属道具编号（即 StateSpec.item_id 的快捷访问）。"""
        return self.spec.item_id


# 已注册的状态：状态 ID -> 状态声明
_STATE_SPECS: dict[str, StateSpec[Any]] = {}

# 状态数据的变更序号（单元素列表以便在函数内递增）：每次状态集合
# 变化时递增，供道具模块缓存由状态派生的数据（见 state_version）
_states_version = [0]


def _is_item_id(value: str) -> bool:
    """判断是否为合法的三位数字道具编号。"""
    return len(value) == _ITEM_ID_LENGTH and value.isascii() and value.isdigit()


def register_state(spec: StateSpec[Any]) -> StateSpec[Any]:
    """注册一个状态声明并返回注册后的声明。

    在道具模块（或 core/state_defs.py）导入期调用；发现开发错误时抛出
    ValueError。校验规则：

    - key 必须匹配 "<三位数字道具编号>.<小写英文/数字/下划线 slug>"；
    - spec.item_id 必须为三位数字字符串且等于 key 的前缀；
    - key 不得与已注册状态重复；
    - data_model 必须是 StateData 子类；
    - MEMBER/GROUP_UNIQUE 必须搭配 slot_mode=NONE，MEMBER_MULTI 必须
      搭配 AUTO 或 KEYED。

    归属道具是否已注册不在注册时校验（core 先于道具模块加载，共享状态
    定义在 core/state_defs.py），由契约测试统一检查。
    """
    if not _STATE_KEY_PATTERN.fullmatch(spec.key):
        message = (
            f"状态键 {spec.key!r} 格式非法，应为 "
            '形如 "613.factor" 的三位道具编号 + 点 + 小写英文 slug'
        )
        raise ValueError(message)
    if not _is_item_id(spec.item_id):
        message = (
            f"状态 {spec.key} 的道具编号必须为三位数字字符串，收到：{spec.item_id!r}"
        )
        raise ValueError(message)
    if not spec.key.startswith(f"{spec.item_id}."):
        message = f"状态键 {spec.key} 的前缀与归属道具编号 {spec.item_id} 不一致"
        raise ValueError(message)
    if spec.key in _STATE_SPECS:
        message = f"状态键 {spec.key} 已被声明占用"
        raise ValueError(message)
    try:
        valid_model = issubclass(spec.data_model, StateData)
    except TypeError:
        valid_model = False
    if not valid_model:
        message = (
            f"状态 {spec.key} 的数据模型必须是 StateData 子类，"
            f"收到：{spec.data_model!r}"
        )
        raise ValueError(message)
    if spec.scope is StateScope.MEMBER_MULTI:
        if spec.slot_mode not in (SlotMode.AUTO, SlotMode.KEYED):
            message = (
                f"多实例状态 {spec.key} 的槽位模式必须为 AUTO 或 KEYED，"
                f"收到：{spec.slot_mode.value}"
            )
            raise ValueError(message)
    elif spec.slot_mode is not SlotMode.NONE:
        message = (
            f"单例/群内唯一状态 {spec.key} 的槽位模式必须为 NONE，"
            f"收到：{spec.slot_mode.value}"
        )
        raise ValueError(message)
    _STATE_SPECS[spec.key] = spec
    logger.debug(f"状态已注册：{spec.key}（{spec.label or '回退道具名'}）")
    return spec


def get_state_spec(key: str) -> StateSpec[Any] | None:
    """按状态 ID 查询状态声明，未注册时返回 None。"""
    return _STATE_SPECS.get(key)


def iter_state_specs() -> list[StateSpec[Any]]:
    """返回全部已注册状态声明（按状态 ID 升序）。"""
    return [_STATE_SPECS[key] for key in sorted(_STATE_SPECS)]


def state_label(state: ItemState[Any]) -> str:
    """返回状态在文案中的显示名。

    优先使用 StateSpec.label；未声明时回退归属道具的名称；道具未注册时
    回退状态 ID。
    """
    if state.spec.label is not None:
        return state.spec.label
    # 函数内导入 registry 以避免模块级循环导入（registry 负责道具注册）
    from src.plugins.item.core.registry import get_item

    definition = get_item(state.spec.item_id)
    if definition is not None:
        return definition.name
    return state.spec.key


def state_version() -> int:
    """返回状态数据的变更序号（状态新增、更新、移除或过期清理后递增）。

    道具模块缓存由状态派生的数据时可记录构建时的序号，序号未变且
    缓存内容仍在有效期内即可复用（见 core/naming.py）。
    """
    return _states_version[0]


def bump_state_version() -> None:
    """标记状态数据已变更（由 core/states.py 的状态 API 调用）。"""
    _states_version[0] += 1
