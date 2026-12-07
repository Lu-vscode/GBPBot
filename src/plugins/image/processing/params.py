"""解析 `/image.symmetry` 的参数（纯函数）。

语法：`[<credits预算>] [l|left [<占比>]] [r|right [<占比>]] [u|up [<占比>]]
[d|down [<占比>]]`。预算只允许写在最前，包含 6 credits 基础费用，取值范围
[7,100]；方向顺序不限；l/r 互斥、u/d 互斥；未指定方向时等价于 `l 0.5`。
解析失败抛 UsageError（异常文本可直接发送）。
"""

import math
import re
from dataclasses import dataclass

from src.plugins.image import texts
from src.plugins.image.config import MAX_BUDGET, MIN_CREDITS_COST
from src.plugins.image.errors import UsageError

# 数字写法（预算与占比共用；拒绝 nan/inf 等非十进制写法）
_NUMBER_PATTERN = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)$")

# 方向别名：别名 -> (轴, 规范方向)
_DIRECTIONS: dict[str, tuple[str, str]] = {
    "l": ("horizontal", "left"),
    "left": ("horizontal", "left"),
    "r": ("horizontal", "right"),
    "right": ("horizontal", "right"),
    "u": ("vertical", "up"),
    "up": ("vertical", "up"),
    "d": ("vertical", "down"),
    "down": ("vertical", "down"),
}


@dataclass(frozen=True)
class SymmetryRequest:
    """一次对称编辑的参数。"""

    budget: int
    """credits 预算（7~100，包含 6 credits 基础费用）。"""

    horizontal: str | None
    """横向源区域：left / right；未指定时为 None。"""

    vertical: str | None
    """纵向源区域：up / down；未指定时为 None。"""

    horizontal_ratio: float = 0.5
    """横向源区域占比（0,1]。"""

    vertical_ratio: float = 0.5
    """纵向源区域占比（0,1]。"""

    is_default: bool = False
    """是否未指定任何方向（等价于 l 0.5，源宽取 w//2）。"""

    @property
    def has_horizontal(self) -> bool:
        """是否指定了横向方向。"""
        return self.horizontal is not None

    @property
    def has_vertical(self) -> bool:
        """是否指定了纵向方向。"""
        return self.vertical is not None


@dataclass
class _Directions:
    """解析过程中的方向与占比累积状态。"""

    horizontal: str | None = None
    vertical: str | None = None
    horizontal_ratio: float = 0.5
    vertical_ratio: float = 0.5


def _is_number(token: str) -> bool:
    """判断 token 是否为十进制数字写法。"""
    return bool(_NUMBER_PATTERN.fullmatch(token))


def _parse_budget(token: str) -> int:
    """解析 credits 预算：必须是 7~100 的整数（含 6 credits 基础费用）。"""
    try:
        number = float(token)
    except ValueError as exc:
        raise UsageError(texts.BUDGET_INVALID) from exc
    if not math.isfinite(number) or not number.is_integer():
        raise UsageError(texts.BUDGET_INVALID)
    if number > MAX_BUDGET:
        raise UsageError(texts.BUDGET_TOO_LARGE)
    if number < MIN_CREDITS_COST:
        raise UsageError(texts.BUDGET_TOO_SMALL)
    return int(number)


def _parse_ratio(token: str) -> float:
    """解析占比：必须是 (0,1] 内的有限数字。"""
    try:
        number = float(token)
    except ValueError as exc:
        raise UsageError(texts.RATIO_INVALID) from exc
    if not math.isfinite(number) or not 0 < number <= 1:
        raise UsageError(texts.RATIO_INVALID)
    return number


def _apply_direction(
    state: _Directions, axis: str, direction: str, ratio: float
) -> None:
    """把一次方向解析结果写入状态；互斥方向冲突时抛 UsageError。"""
    if axis == "horizontal":
        if state.horizontal is not None:
            raise UsageError(texts.HORIZONTAL_CONFLICT)
        state.horizontal = direction
        state.horizontal_ratio = ratio
        return
    if state.vertical is not None:
        raise UsageError(texts.VERTICAL_CONFLICT)
    state.vertical = direction
    state.vertical_ratio = ratio


def _parse_directions(tokens: list[str], index: int) -> _Directions:
    """从 index 开始解析全部方向与占比。"""
    state = _Directions()
    seen: set[str] = set()
    while index < len(tokens):
        direction_info = _DIRECTIONS.get(tokens[index].lower())
        if direction_info is None:
            raise UsageError(texts.unknown_argument(tokens[index]))
        axis, direction = direction_info
        if direction in seen:
            raise UsageError(texts.duplicate_direction(direction))
        seen.add(direction)
        index += 1
        ratio = 0.5
        if index < len(tokens) and tokens[index].lower() not in _DIRECTIONS:
            ratio = _parse_ratio(tokens[index])
            index += 1
        _apply_direction(state, axis, direction, ratio)
    return state


def parse_request(text: str, *, default_budget: int) -> SymmetryRequest:
    """把指令参数解析为 SymmetryRequest；无法解析时抛 UsageError。"""
    tokens = text.split()
    if not tokens:
        return SymmetryRequest(
            budget=default_budget,
            horizontal="left",
            vertical=None,
            is_default=True,
        )

    budget = default_budget
    index = 0
    if _is_number(tokens[0]):
        budget = _parse_budget(tokens[0])
        index = 1

    state = _parse_directions(tokens, index)
    if state.horizontal is None and state.vertical is None:
        return SymmetryRequest(
            budget=budget,
            horizontal="left",
            vertical=None,
            is_default=True,
        )
    return SymmetryRequest(
        budget=budget,
        horizontal=state.horizontal,
        vertical=state.vertical,
        horizontal_ratio=state.horizontal_ratio,
        vertical_ratio=state.vertical_ratio,
    )
