"""道具状态 API（道具模块使用，强类型）。

在 storage/states.py 的原始行读写原语之上组合出业务语义：覆盖写入并重算
期限、单事务原子读-改-写、多实例槽位（每实例一行）、群内唯一状态转移、
查询有效状态与持有者、批量移除与过期清理。状态数据统一经各状态声明的
Pydantic 模型编解码（解码失败的脏数据记录 warning 并按状态不存在处理）。

状态集合每次变化都会递增变更序号（见 core/state_spec.py 的 state_version），
供道具模块缓存由状态派生的数据。被覆盖或删除的已过期未清理状态会在写入
或删除后补发到期回调（StateSpec.expire），避免跳过定时清理的到期效果。
"""

import time
from collections.abc import Callable, Collection, Sequence
from typing import Any, Literal

from nonebot import logger
from pydantic import ValidationError

from src.plugins.item.core.context import StateExpireContext
from src.plugins.item.core.state_spec import (
    ItemState,
    SlotMode,
    StateData,
    StateScope,
    StateSpec,
    bump_state_version,
    get_state_spec,
)
from src.plugins.item.storage.states import (
    RowWrite,
    StateWrite,
    StoredState,
    delete_rows,
    fetch_row,
    insert_auto_slot,
    load_group_rows,
    load_rows,
    mutate_row,
    replace_group_states,
    replace_group_unique,
    select_holders,
    take_expired_rows,
    write_row,
)

# 到期回调分发时的异常集合（单条处理失败不影响其它条目）
_DISPATCH_ERRORS = (Exception,)


class _KeepExpiry:
    """KEEP_EXPIRY 哨兵类型：update_state 保留原过期时刻（仅单例存在）。"""

    def __repr__(self) -> str:
        return "KEEP_EXPIRY"


KEEP_EXPIRY = _KeepExpiry()
"""update_state 的 duration_seconds 哨兵：保留状态原有的过期时刻。"""


class StateSnapshotRecord(StateData):
    """群状态快照中的一条状态记录（到期时刻以剩余秒数保存）。

    供需要按群整体记录并回溯状态的道具使用（如「二阶堂希罗」的
    “死亡回溯”）：到期时间不存绝对时刻，回溯时用当前时间加剩余秒数
    得到新的到期时间（见 restore_group_states）。
    """

    state_id: str
    user_id: int
    slot: str = ""
    remaining_seconds: float | None = None
    data: dict[str, Any]


def _row_active(row: StoredState, now: float) -> bool:
    """判断原始状态行在指定时刻是否仍然有效。"""
    return row.expires_at is None or row.expires_at > now


def _check_singleton_slot(spec: StateSpec[Any], slot: str) -> None:
    """校验单例状态（MEMBER / GROUP_UNIQUE）未指定非空槽位。"""
    if spec.scope is StateScope.MEMBER_MULTI:
        message = f"状态 {spec.key} 为多实例状态，请使用实例 API 并指定 slot"
        raise ValueError(message)
    if slot:
        message = f"状态 {spec.key} 为单例状态，不能指定 slot"
        raise ValueError(message)


def _check_multi_slot(spec: StateSpec[Any], slot: str, *, required: bool) -> None:
    """校验多实例状态（MEMBER_MULTI）的槽位参数。"""
    if spec.scope is not StateScope.MEMBER_MULTI:
        message = f"状态 {spec.key} 不是多实例状态，不能使用实例 API"
        raise ValueError(message)
    if required and not slot:
        message = f"状态 {spec.key} 写入或查询实例时必须指定 slot"
        raise ValueError(message)


def _decode_state[M: StateData](
    spec: StateSpec[M], row: StoredState
) -> ItemState[M] | None:
    """把原始状态行解码为强类型状态对象；数据非法时记 warning 并返回 None。"""
    try:
        data = spec.data_model.model_validate(row.data)
    except ValidationError as exc:
        summary = exc.errors()[0].get("msg", str(exc)) if exc.errors() else str(exc)
        logger.warning(
            f"道具状态数据非法，按不存在处理（状态 {row.state_id}，"
            f"槽位 {row.slot!r}，群 {row.group_id}，成员 {row.user_id}）：{summary}"
        )
        return None
    return ItemState(
        spec=spec,
        slot=row.slot,
        expires_at=row.expires_at,
        data=data,
    )


def _decode_row(row: StoredState) -> ItemState[Any] | None:
    """按已注册的状态声明解码原始行（未注册的状态 ID 记 warning 并跳过）。"""
    spec = get_state_spec(row.state_id)
    if spec is None:
        logger.warning(
            f"发现未注册的道具状态，已忽略（状态 {row.state_id}，槽位 {row.slot!r}，"
            f"群 {row.group_id}，成员 {row.user_id}）"
        )
        return None
    return _decode_state(spec, row)


def _expire_context(row: StoredState) -> StateExpireContext[Any] | None:
    """把已过期状态行包装为到期上下文（解码失败时跳过）。"""
    state = _decode_row(row)
    if state is None:
        return None
    return StateExpireContext(
        group_id=row.group_id,
        user_id=row.user_id,
        slot=row.slot,
        state=state,
    )


async def dispatch_expired_states(
    entries: Sequence[StateExpireContext[Any]],
) -> None:
    """按状态声明分发过期状态的到期回调。

    供定时清理与状态写入/删除路径共用：未声明到期回调的状态静默跳过，
    单个回调抛出的异常只记录错误日志，不影响其它条目。
    """
    for entry in entries:
        handler = entry.state.spec.expire
        if handler is None:
            continue
        try:
            await handler(entry)
        except _DISPATCH_ERRORS as exc:
            logger.error(
                f"处理道具 {entry.state.item_id} 的状态到期时出错"
                f"（状态 {entry.state.key}，群 {entry.group_id}，"
                f"成员 {entry.user_id}）：{exc}"
            )


async def _dispatch_rows(rows: Sequence[StoredState]) -> None:
    """把已过期状态行解码为到期上下文并分发到期回调。"""
    contexts = [ctx for row in rows if (ctx := _expire_context(row)) is not None]
    if contexts:
        await dispatch_expired_states(contexts)


async def set_state[M: StateData](  # noqa: PLR0913
    group_id: int,
    user_id: int,
    spec: StateSpec[M],
    data: M,
    *,
    duration_seconds: float | None = None,
    slot: str = "",
) -> None:
    """覆盖写入一条状态（并按 duration_seconds 重算期限）。

    duration_seconds 为 None 时状态永久有效，否则自当前时刻起持续指定
    秒数。单例状态（MEMBER / GROUP_UNIQUE）slot 必须为空；多实例状态须
    提供非空 slot（AUTO 模式的自动分配请用 add_instance）。同键同槽位旧
    状态若已过期但尚未被定时清理，会在写入后补发其到期回调。

    群内唯一状态（GROUP_UNIQUE）若要顶替群内其它持有者，请用 transfer_state。
    """
    if spec.scope is not StateScope.MEMBER_MULTI:
        _check_singleton_slot(spec, slot)
    else:
        _check_multi_slot(spec, slot, required=True)
    moment = time.time()
    expires_at = None if duration_seconds is None else moment + duration_seconds
    payload = data.model_dump(mode="json")
    displaced_rows = await write_row(
        group_id, user_id, spec.key, slot, payload, expires_at, now=moment
    )
    bump_state_version()
    if displaced_rows:
        await _dispatch_rows(displaced_rows)


async def update_state[M: StateData](  # noqa: PLR0913
    group_id: int,
    user_id: int,
    spec: StateSpec[M],
    updater: Callable[[M], M | None],
    *,
    duration_seconds: _KeepExpiry | float | None = KEEP_EXPIRY,
    slot: str = "",
) -> ItemState[M] | None:
    """单事务原子读-改-写一条有效状态，返回更新后的状态。

    状态不存在或已过期时返回 None 且不调用 updater。updater 接收当前强类型
    数据并返回新数据（写回并刷新更新时间）或 None（在事务内删除该状态）。
    duration_seconds 为 KEEP_EXPIRY（默认）时保留原过期时刻，传数值按当前
    时刻重算期限，传 None 改为永久。数据非法时记录 warning 并视为不存在。
    """
    if spec.scope is not StateScope.MEMBER_MULTI:
        _check_singleton_slot(spec, slot)
    else:
        _check_multi_slot(spec, slot, required=True)
    moment = time.time()

    def mutate(row: StoredState | None) -> RowWrite | None:
        if row is None or not _row_active(row, moment):
            return None
        state = _decode_state(spec, row)
        if state is None:
            return None
        new_data = updater(state.data)
        if new_data is None:
            return RowWrite(data=None)
        if isinstance(duration_seconds, _KeepExpiry):
            new_expires = row.expires_at
        elif duration_seconds is None:
            new_expires = None
        else:
            new_expires = moment + duration_seconds
        return RowWrite(
            data=new_data.model_dump(mode="json"),
            expires_at=new_expires,
        )

    changed, result_row = await mutate_row(
        group_id, user_id, spec.key, slot, mutate, now=moment
    )
    if not changed:
        return None
    bump_state_version()
    if result_row is None:
        return None
    return _decode_state(spec, result_row)


async def get_state[M: StateData](
    group_id: int,
    user_id: int,
    spec: StateSpec[M],
    *,
    slot: str = "",
) -> ItemState[M] | None:
    """查询成员身上指定状态的有效实例，未找到或已过期时返回 None。

    已过期的状态不在此处删除：其到期效果由定时清理或同键写入/删除
    路径最终补发（见 purge_expired_states）。
    """
    if spec.scope is not StateScope.MEMBER_MULTI:
        _check_singleton_slot(spec, slot)
    else:
        _check_multi_slot(spec, slot, required=True)
    row = await fetch_row(group_id, user_id, spec.key, slot)
    if row is None or not _row_active(row, time.time()):
        return None
    return _decode_state(spec, row)


async def remove_state(
    group_id: int,
    user_id: int,
    spec: StateSpec[Any],
    *,
    slot: str = "",
    dispatch_expire: bool = True,
) -> bool:
    """移除成员身上指定状态（或实例），返回是否删除了该状态。

    条目若已过期但尚未清理，默认在删除后补发其到期回调（见
    remove_states）；dispatch_expire=False 时静默删除，不触发到期回调
    （供「冰上梅露露」等主动消除状态的效果使用）。
    """
    return (
        await remove_states(
            group_id, user_id, [(spec, slot)], dispatch_expire=dispatch_expire
        )
        > 0
    )


async def remove_states(
    group_id: int,
    user_id: int,
    targets: Sequence[tuple[StateSpec[Any], str]],
    *,
    dispatch_expire: bool = True,
) -> int:
    """批量移除指定 (状态声明, 槽位) 的状态，返回实际移除的状态数。

    整批在单个事务内删除（相同的状态与槽位自动去重）。默认对被移除
    的已过期未清理条目按状态声明补发到期回调（避免直接删除过期行
    跳过到期效果）；dispatch_expire=False 时静默删除，不触发任何
    到期回调。
    """
    pairs: list[tuple[str, str]] = []
    for spec, slot in targets:
        if spec.scope is not StateScope.MEMBER_MULTI:
            _check_singleton_slot(spec, slot)
        else:
            _check_multi_slot(spec, slot, required=True)
        pair = (spec.key, slot)
        if pair not in pairs:
            pairs.append(pair)
    if not pairs:
        return 0
    moment = time.time()
    rows = await delete_rows(group_id, user_id, pairs)
    if not rows:
        return 0
    bump_state_version()
    expired = [row for row in rows if not _row_active(row, moment)]
    if expired and dispatch_expire:
        await _dispatch_rows(expired)
    return len(rows)


async def list_states(
    group_id: int,
    user_id: int,
    *,
    spec: StateSpec[Any] | None = None,
) -> list[ItemState[Any]]:
    """返回成员身上的全部有效状态（可按状态声明过滤），按 (状态键, 槽位) 升序。

    不做清理，过期条目等待定时清理；数据非法或未注册的条目记 warning 并跳过。
    """
    rows = await load_rows(group_id, user_id, None if spec is None else spec.key)
    now = time.time()
    states: list[ItemState[Any]] = []
    for row in rows:
        if not _row_active(row, now):
            continue
        state = _decode_state(spec, row) if spec is not None else _decode_row(row)
        if state is not None:
            states.append(state)
    states.sort(key=lambda state: (state.key, state.slot))
    return states


async def list_holders[M: StateData](
    group_id: int,
    spec: StateSpec[M],
) -> list[tuple[int, ItemState[M]]]:
    """返回群内持有指定单例状态的有效成员 (QQ 号, 状态)，按 QQ 号升序。

    供道具模块在无使用上下文的场景查询状态持有者（如发送消息时按
    持有者显示名改写文本、统计状态人数）；已过期但未清理的状态不计入。
    多实例状态（MEMBER_MULTI）不支持全群持有者查询（会抛 ValueError）。
    """
    if spec.scope is StateScope.MEMBER_MULTI:
        message = f"状态 {spec.key} 为多实例状态，不能按全群持有者查询"
        raise ValueError(message)
    rows = await select_holders(group_id, spec.key)
    holders: list[tuple[int, ItemState[M]]] = []
    for user_id, row in rows:
        state = _decode_state(spec, row)
        if state is not None:
            holders.append((user_id, state))
    return holders


def _snapshot_record(row: StoredState, now: float) -> StateSnapshotRecord | None:
    """把一条有效状态行转换为快照记录；未注册或数据非法时返回 None。"""
    spec = get_state_spec(row.state_id)
    if spec is None:
        logger.warning(
            f"发现未注册的道具状态，快照时已忽略（状态 {row.state_id}，"
            f"槽位 {row.slot!r}，群 {row.group_id}，成员 {row.user_id}）"
        )
        return None
    try:
        data = spec.data_model.model_validate(row.data).model_dump(mode="json")
    except ValidationError as exc:
        summary = exc.errors()[0].get("msg", str(exc)) if exc.errors() else str(exc)
        logger.warning(
            f"道具状态数据非法，快照时已忽略（状态 {row.state_id}，"
            f"槽位 {row.slot!r}，群 {row.group_id}，成员 {row.user_id}）：{summary}"
        )
        return None
    remaining = None if row.expires_at is None else row.expires_at - now
    return StateSnapshotRecord(
        state_id=row.state_id,
        user_id=row.user_id,
        slot=row.slot,
        remaining_seconds=remaining,
        data=data,
    )


async def snapshot_group_states(
    group_id: int, *, exclude_state_ids: Collection[str] = ()
) -> list[StateSnapshotRecord]:
    """返回指定群全部成员的有效状态快照（按成员、状态 ID、槽位升序）。

    到期时刻换算为距离当前时刻的剩余秒数保存（永久状态记为 None）；
    已过期未清理的条目不计入，未注册或数据非法的条目记 warning 并跳过。
    exclude_state_ids 中的状态键不参与快照（如「死亡回溯」自身）。
    """
    now = time.time()
    records: list[StateSnapshotRecord] = []
    for row in await load_group_rows(group_id):
        if row.state_id in exclude_state_ids or not _row_active(row, now):
            continue
        record = _snapshot_record(row, now)
        if record is not None:
            records.append(record)
    return records


async def restore_group_states(
    group_id: int, records: Sequence[StateSnapshotRecord]
) -> None:
    """把指定群的全部状态整体恢复为快照（单个事务）。

    群内当前的全部状态行（含「死亡回溯」自身）被删除后按快照写入：
    到期时刻 = 当前时刻 + 快照记录的剩余秒数（剩余秒数为 None 时恢复为
    永久状态）。删除与恢复都不分发到期回调，过期状态静默消失。
    """
    now = time.time()
    writes = [
        StateWrite(
            user_id=record.user_id,
            state_id=record.state_id,
            slot=record.slot,
            expires_at=(
                None
                if record.remaining_seconds is None
                else now + record.remaining_seconds
            ),
            data=dict(record.data),
        )
        for record in records
    ]
    await replace_group_states(group_id, writes, now=now)
    bump_state_version()


async def add_instance[M: StateData](  # noqa: PLR0913
    group_id: int,
    user_id: int,
    spec: StateSpec[M],
    data: M,
    *,
    duration_seconds: float | None = None,
    slot: str | None = None,
) -> ItemState[M]:
    """为多实例状态新增一个实例并返回其状态。

    spec 必须为 MEMBER_MULTI；AUTO 模式且 slot 为 None 时由框架在现存有效
    实例中取最小可用正整数槽位（若该槽位存在已过期未清理旧行，先删除并
    补发其到期回调）；显式提供 slot 时按该槽位覆盖写入（KEYED 模式必须
    提供非空 slot）。duration_seconds 为 None 表示永久。
    """
    _check_multi_slot(spec, slot or "", required=False)
    if slot is not None and not slot:
        message = f"状态 {spec.key} 的实例槽位不能为空字符串"
        raise ValueError(message)
    if slot is None and spec.slot_mode is SlotMode.KEYED:
        message = f"状态 {spec.key} 为自然键槽位状态，必须指定 slot"
        raise ValueError(message)
    moment = time.time()
    expires_at = None if duration_seconds is None else moment + duration_seconds
    payload = data.model_dump(mode="json")
    if slot is not None:
        chosen = slot
        displaced_rows = await write_row(
            group_id, user_id, spec.key, chosen, payload, expires_at, now=moment
        )
    else:
        chosen, displaced_rows = await insert_auto_slot(
            group_id, user_id, spec.key, payload, expires_at, now=moment
        )
    bump_state_version()
    if displaced_rows:
        await _dispatch_rows(displaced_rows)
    return ItemState(spec=spec, slot=chosen, expires_at=expires_at, data=data)


def _slot_order_key(spec: StateSpec[Any], slot: str) -> tuple[int, int, str]:
    """返回槽位排序键：AUTO 模式按正整数升序（非法槽位排后），KEYED 按字符串。"""
    if spec.slot_mode is SlotMode.AUTO and slot.isascii() and slot.isdigit():
        return (0, int(slot), "")
    return (1, 0, slot)


async def list_instances[M: StateData](
    group_id: int,
    user_id: int,
    spec: StateSpec[M],
    *,
    order: Literal["slot", "expiry"] = "slot",
) -> list[ItemState[M]]:
    """返回成员身上指定多实例状态的全部有效实例。

    order="slot"（默认）按槽位排序（AUTO 按整数值升序，KEYED 按字符串）；
    order="expiry" 按到期时间升序、永久的实例如 expires_at 为 None 排在最前
    （对应“优先消耗最早到期的一份”）。
    """
    if spec.scope is not StateScope.MEMBER_MULTI:
        message = f"状态 {spec.key} 不是多实例状态，不能使用实例 API"
        raise ValueError(message)
    rows = await load_rows(group_id, user_id, spec.key)
    now = time.time()
    states: list[ItemState[M]] = []
    for row in rows:
        if not _row_active(row, now):
            continue
        state = _decode_state(spec, row)
        if state is not None:
            states.append(state)
    if order == "expiry":
        states.sort(
            key=lambda state: (
                0.0 if state.expires_at is None else state.expires_at,
                _slot_order_key(spec, state.slot),
            )
        )
    else:
        states.sort(key=lambda state: _slot_order_key(spec, state.slot))
    return states


async def remove_instance(
    group_id: int,
    user_id: int,
    spec: StateSpec[Any],
    slot: str,
) -> bool:
    """移除多实例状态的一个实例，返回是否删除了该实例。"""
    _check_multi_slot(spec, slot, required=True)
    return await remove_state(group_id, user_id, spec, slot=slot)


async def transfer_state[M: StateData](
    group_id: int,
    user_id: int,
    spec: StateSpec[M],
    data: M,
    *,
    duration_seconds: float | None = None,
) -> tuple[ItemState[M], list[tuple[int, ItemState[M]]]]:
    """群内唯一状态（GROUP_UNIQUE）转移：顶替群内旧持有者并写入新持有者。

    单事务内删除同群该状态的全部其它持有者（任意成员）并写入新持有者；
    返回 (新状态, 被顶替的旧持有者列表（按 QQ 号升序）)。旧持有者列表供
    调用方向其播报“失去”提示。spec 非 GROUP_UNIQUE 时抛 ValueError。
    """
    if spec.scope is not StateScope.GROUP_UNIQUE:
        message = f"状态 {spec.key} 不是群内唯一状态，不能使用 transfer_state"
        raise ValueError(message)
    moment = time.time()
    expires_at = None if duration_seconds is None else moment + duration_seconds
    payload = data.model_dump(mode="json")
    result = await replace_group_unique(
        group_id, user_id, spec.key, payload, expires_at, now=moment
    )
    bump_state_version()
    if result.displaced_expired:
        await _dispatch_rows(result.displaced_expired)
    new_state = _decode_state(spec, result.state)
    if new_state is None:
        # 不可达：写入的数据由强类型模型编码，解码必然成功
        new_state = ItemState(spec=spec, slot="", expires_at=expires_at, data=data)
    former: list[tuple[int, ItemState[M]]] = []
    for holder_id, row in result.former_holders:
        holder_state = _decode_state(spec, row)
        if holder_state is not None:
            former.append((holder_id, holder_state))
    return new_state, former


async def purge_expired_states() -> list[StateExpireContext[Any]]:
    """清理全部已过期的状态，返回到期条目列表（无清理时不写库）。

    返回的条目由调用方经 dispatch_expired_states 按状态声明分发到期回调
    （见 StateSpec.expire）；未声明回调或处理失败时状态仍已被删除。
    """
    rows = await take_expired_rows()
    if not rows:
        return []
    bump_state_version()
    contexts: list[StateExpireContext[Any]] = []
    for row in rows:
        ctx = _expire_context(row)
        if ctx is not None:
            contexts.append(ctx)
    return contexts
