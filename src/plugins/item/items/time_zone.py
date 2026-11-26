"""道具「晨昏颠倒」（编号 722）：灰色垃圾、复合型（可选型与 Buff 型的复合）。

使用 /item.use 722 [时区] 获得持续 1 周的“晨昏颠倒”状态：时区以基于
UTC 的偏移量表示（如 UTC+8、UTC-5、UTC+5:30；省略 UTC 前缀的 +8 同样
接受，单独书写 UTC 表示 UTC+0），不指定时区时按 UTC-5 登记。持有该状态
时使用「華為手錶」（251）看到的是相应时区的时间（见 items/math.py）。

状态到期静默消失；再次使用会覆盖为新的时区并自当刻重新计时 1 周（本道具
耐久 1/1，每次使用消耗一件）。本模块登记的状态键与附加数据字段是手表读取
时区的约定，改动时须同步 items/math.py。
"""

import re

from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemState,
    ItemUseContext,
    Quality,
    add_state,
    register_item,
)

# 道具编号、状态键、状态显示名与状态持续时长（秒）：1 周
_ITEM_ID = "722"
_STATE_KEY = f"{_ITEM_ID}.time_zone"
_STATE_NAME = "晨昏颠倒"
_DURATION_SECONDS = 7 * 24 * 3600.0

# 一小时的分钟数
_MINUTES_PER_HOUR = 60

# 未指定时区时使用的偏移（分钟）：UTC-5
_DEFAULT_OFFSET = -5 * _MINUTES_PER_HOUR

# 小时偏移的允许范围（分钟，含边界）：UTC-12 至 UTC+14
_MIN_OFFSET = -12 * _MINUTES_PER_HOUR
_MAX_OFFSET = 14 * _MINUTES_PER_HOUR

# 时区参数去掉 UTC 前缀后的形状：符号 + 1~2 位小时 + 可选的 :MM（或 MM）
_OFFSET_PATTERN = re.compile(r"([+-])(\d{1,2})(?::?(\d{2}))?")

# UTC 前缀（大小写不敏感，允许省略）
_UTC_PREFIX = "UTC"

# 用法提示文案
_USAGE = (
    f"时区参数不合法。用法：/item.use {_ITEM_ID} [时区]，"
    "时区写成 UTC+8、UTC-5、UTC+5:30 这样的 UTC 偏移量（UTC-12 至 UTC+14），"
    "不填则为 UTC-5。"
)


def _parse_offset(token: str) -> int | None:
    """把时区参数解析为基于 UTC 的分钟偏移，格式不合法时返回 None。

    接受 UTC±H、UTC±H:MM、UTC±HMM 及其去掉 UTC 前缀的写法（大小写
    不敏感），单独书写 UTC 表示零偏移；小时数可带前导零。
    """
    text = token.strip().upper()
    if text == _UTC_PREFIX:
        return 0
    text = text.removeprefix(_UTC_PREFIX)
    match = _OFFSET_PATTERN.fullmatch(text)
    if match is None:
        return None
    sign, hours_text, minutes_text = match.groups()
    hours = int(hours_text)
    minutes = int(minutes_text or 0)
    if minutes >= _MINUTES_PER_HOUR:
        return None
    offset = hours * _MINUTES_PER_HOUR + minutes
    offset = -offset if sign == "-" else offset
    if not _MIN_OFFSET <= offset <= _MAX_OFFSET:
        return None
    return offset


def _offset_label(offset: int) -> str:
    """把分钟偏移格式化为 UTC±H / UTC±H:MM 形式的显示文本。"""
    sign = "-" if offset < 0 else "+"
    hours, minutes = divmod(abs(offset), _MINUTES_PER_HOUR)
    if minutes:
        return f"UTC{sign}{hours}:{minutes:02d}"
    return f"UTC{sign}{hours}"


async def _can_use(context: ItemUseContext) -> str | None:
    """使用前校验：时区参数至多一个且格式合法；返回错误文案时本次不消耗。"""
    if len(context.args) > 1:
        return _USAGE
    if context.args and _parse_offset(context.args[0]) is None:
        return _USAGE
    return None


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：登记持续 1 周的“晨昏颠倒”状态并发送提示。"""
    offset = _DEFAULT_OFFSET
    if context.args:
        # 不可达：check 已校验参数格式，解析失败时退回默认时区
        parsed = _parse_offset(context.args[0])
        if parsed is not None:
            offset = parsed
    label = _offset_label(offset)
    await add_state(
        context.group_id,
        context.user_id,
        state=ItemState(
            key=_STATE_KEY,
            item_id=_ITEM_ID,
            data={"offset_minutes": offset, "label": label},
        ),
        duration_seconds=_DURATION_SECONDS,
    )
    await context.send(
        f"{context.user_name} 使用了 {context.item.label}，"
        f"获得了持续1周的“{_STATE_NAME}”状态。\n\n"
        f"未来1周内使用 251 華為手錶，看到的时间为{label}时间。"
    )


register_item(
    ItemDefinition(
        item_id=_ITEM_ID,
        name=_STATE_NAME,
        quality=Quality.GRAY,
        kind=ItemKind.COMPOSITE,
        description="切换时区",
        effect=(
            f'使用"/item.use {_ITEM_ID} [时区]"获得持续1周的相应时区的'
            f"“{_STATE_NAME}”状态，不指定时区则获得时区为UTC-5的"
            f"“{_STATE_NAME}”状态。"
            f"“{_STATE_NAME}”状态：使用251 華為手錶时看到的是相应时区的时间。"
        ),
        note="熬夜不可取",
        labels=((_STATE_KEY, _STATE_NAME),),
        accepts_args=True,
        behavior=ItemBehavior(
            check=_can_use,
            use=_handle_use,
        ),
    )
)
