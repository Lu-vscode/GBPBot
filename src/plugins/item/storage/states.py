"""道具状态的数据库读写原语（原始行，不含 Pydantic 编解码）。

本模块只处理数据库事务与行读写：状态 ID 校验、数据模型编解码与业务语义
（到期回调分发、状态变更序号等）由 core/states.py 负责。每个函数自行开启
事务；整批写入、删除与过期清理都在单个事务内完成，并取回被覆盖或删除的
已过期未清理状态，避免跳过到期效果分发。
"""

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

from nonebot_plugin_orm import get_session
from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from src.plugins.item.storage.models import ItemStateRow


@dataclass(frozen=True)
class StoredState:
    """数据库中的一条原始状态行。"""

    group_id: int
    user_id: int
    state_id: str
    slot: str
    expires_at: float | None
    data: dict[str, Any]
    data_version: int
    created_at: float
    updated_at: float


@dataclass(frozen=True)
class RowWrite:
    """回调式原子更新（mutate_row）的写入指令。

    data 为 None 表示删除该行；否则写回 data 与 expires_at。
    """

    data: dict[str, Any] | None
    expires_at: float | None = None


@dataclass(frozen=True)
class StateWrite:
    """整群替换状态（replace_group_states）的一条写入值。"""

    user_id: int
    state_id: str
    slot: str
    expires_at: float | None
    data: dict[str, Any]


@dataclass(frozen=True)
class UniqueTransfer:
    """replace_group_unique 的结果：新状态、被顶替的旧持有者与被顶掉的过期行。"""

    state: StoredState
    former_holders: list[tuple[int, StoredState]]
    displaced_expired: list[StoredState]


def _as_stored(row: ItemStateRow) -> StoredState:
    """把数据库行转换为原始状态对象。"""
    return StoredState(
        group_id=int(row.group_id),
        user_id=int(row.user_id),
        state_id=row.state_id,
        slot=row.slot,
        expires_at=None if row.expires_at is None else float(row.expires_at),
        data=dict(row.data or {}),
        data_version=int(row.data_version),
        created_at=float(row.created_at),
        updated_at=float(row.updated_at),
    )


def _active(row: ItemStateRow, now: float) -> bool:
    """判断数据库行在指定时刻是否仍然有效。"""
    return row.expires_at is None or row.expires_at > now


def _new_stored(  # noqa: PLR0913
    *,
    group_id: int,
    user_id: int,
    state_id: str,
    slot: str,
    expires_at: float | None,
    data: dict[str, Any],
    moment: float,
) -> StoredState:
    """构造一条新写入的状态对象（与写入的列值保持一致）。"""
    return StoredState(
        group_id=group_id,
        user_id=user_id,
        state_id=state_id,
        slot=slot,
        expires_at=expires_at,
        data=dict(data),
        data_version=1,
        created_at=moment,
        updated_at=moment,
    )


async def load_rows(
    group_id: int, user_id: int, state_id: str | None = None
) -> list[StoredState]:
    """读取成员身上的状态行（含已过期但尚未清理的条目），按状态 ID、槽位排序。"""
    statement = select(ItemStateRow).where(
        ItemStateRow.group_id == group_id,
        ItemStateRow.user_id == user_id,
    )
    if state_id is not None:
        statement = statement.where(ItemStateRow.state_id == state_id)
    statement = statement.order_by(ItemStateRow.state_id, ItemStateRow.slot)
    async with get_session() as session:
        rows = (await session.execute(statement)).scalars().all()
    return [_as_stored(row) for row in rows]


async def fetch_row(
    group_id: int, user_id: int, state_id: str, slot: str
) -> StoredState | None:
    """读取成员身上指定状态与槽位的一行（含已过期未清理条目）。"""
    statement = select(ItemStateRow).where(
        ItemStateRow.group_id == group_id,
        ItemStateRow.user_id == user_id,
        ItemStateRow.state_id == state_id,
        ItemStateRow.slot == slot,
    )
    async with get_session() as session:
        row = (await session.execute(statement)).scalar_one_or_none()
    return None if row is None else _as_stored(row)


async def write_row(  # noqa: PLR0913, PLR0917
    group_id: int,
    user_id: int,
    state_id: str,
    slot: str,
    data: dict[str, Any],
    expires_at: float | None,
    *,
    now: float | None = None,
) -> list[StoredState]:
    """按 (群, 成员, 状态 ID, 槽位) 覆盖写入一条状态行。

    写入前返回该主键下已过期但尚未清理的旧行（供调用方补发到期回调，
    避免覆盖过期行跳过定时清理的到期效果）；仍有效的旧状态被直接覆盖，
    不视为到期；已有行的 created_at 保持不变。
    """
    moment = time.time() if now is None else now
    async with get_session() as session, session.begin():
        displaced_rows = (
            (
                await session.execute(
                    delete(ItemStateRow)
                    .where(
                        ItemStateRow.group_id == group_id,
                        ItemStateRow.user_id == user_id,
                        ItemStateRow.state_id == state_id,
                        ItemStateRow.slot == slot,
                        ItemStateRow.expires_at.is_not(None),
                        ItemStateRow.expires_at <= moment,
                    )
                    .returning(ItemStateRow)
                )
            )
            .scalars()
            .all()
        )
        displaced = [_as_stored(row) for row in displaced_rows]
        statement = sqlite_insert(ItemStateRow).values(
            group_id=group_id,
            user_id=user_id,
            state_id=state_id,
            slot=slot,
            expires_at=expires_at,
            data=dict(data),
            data_version=1,
            created_at=moment,
            updated_at=moment,
        )
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[
                    ItemStateRow.group_id,
                    ItemStateRow.user_id,
                    ItemStateRow.state_id,
                    ItemStateRow.slot,
                ],
                set_={
                    "expires_at": expires_at,
                    "data": dict(data),
                    "updated_at": moment,
                },
            )
        )
    return displaced


async def mutate_row(  # noqa: PLR0913
    group_id: int,
    user_id: int,
    state_id: str,
    slot: str,
    mutate: Callable[[StoredState | None], RowWrite | None],
    *,
    now: float | None = None,
) -> tuple[bool, StoredState | None]:
    """回调式原子读-改-写单条状态行。

    在单个事务内读取当前行并调用 mutate（回调内完成解码、业务更新与编码），
    按返回值写回或删除：返回 None 表示不修改（changed=False）；返回
    RowWrite(data=None) 表示删除该行；返回 RowWrite(data=新数据) 表示写回。
    返回 (是否发生修改, 修改后的行或 None)。
    """
    moment = time.time() if now is None else now
    keys = (
        ItemStateRow.group_id == group_id,
        ItemStateRow.user_id == user_id,
        ItemStateRow.state_id == state_id,
        ItemStateRow.slot == slot,
    )
    async with get_session() as session, session.begin():
        row = (
            await session.execute(select(ItemStateRow).where(*keys))
        ).scalar_one_or_none()
        current = None if row is None else _as_stored(row)
        write = mutate(current)
        if write is None:
            return False, None
        if write.data is None:
            if current is None:
                return False, None
            await session.execute(delete(ItemStateRow).where(*keys))
            return True, None
        payload = dict(write.data)
        if current is None:
            await session.execute(
                sqlite_insert(ItemStateRow).values(
                    group_id=group_id,
                    user_id=user_id,
                    state_id=state_id,
                    slot=slot,
                    expires_at=write.expires_at,
                    data=payload,
                    data_version=1,
                    created_at=moment,
                    updated_at=moment,
                )
            )
            return True, _new_stored(
                group_id=group_id,
                user_id=user_id,
                state_id=state_id,
                slot=slot,
                expires_at=write.expires_at,
                data=payload,
                moment=moment,
            )
        await session.execute(
            update(ItemStateRow)
            .where(*keys)
            .values(
                expires_at=write.expires_at,
                data=payload,
                updated_at=moment,
            )
        )
        updated = StoredState(
            group_id=current.group_id,
            user_id=current.user_id,
            state_id=current.state_id,
            slot=current.slot,
            expires_at=write.expires_at,
            data=payload,
            data_version=current.data_version,
            created_at=current.created_at,
            updated_at=moment,
        )
        return True, updated


async def insert_auto_slot(  # noqa: PLR0913
    group_id: int,
    user_id: int,
    state_id: str,
    data: dict[str, Any],
    expires_at: float | None,
    *,
    now: float | None = None,
) -> tuple[str, list[StoredState]]:
    """为多实例状态写入一个新实例：在现存有效实例中取最小可用正整数槽位。

    若选中槽位存在已过期未清理的旧行，先删除并返回（供调用方补发到期
    回调）。返回 (分配的槽位, 被顶掉的过期旧行列表)。
    """
    moment = time.time() if now is None else now
    async with get_session() as session, session.begin():
        rows = (
            (
                await session.execute(
                    select(ItemStateRow).where(
                        ItemStateRow.group_id == group_id,
                        ItemStateRow.user_id == user_id,
                        ItemStateRow.state_id == state_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        used = {
            int(row.slot)
            for row in rows
            if row.slot.isascii() and row.slot.isdigit() and _active(row, moment)
        }
        index = 1
        while index in used:
            index += 1
        slot = str(index)
        displaced_rows = (
            (
                await session.execute(
                    delete(ItemStateRow)
                    .where(
                        ItemStateRow.group_id == group_id,
                        ItemStateRow.user_id == user_id,
                        ItemStateRow.state_id == state_id,
                        ItemStateRow.slot == slot,
                        ItemStateRow.expires_at.is_not(None),
                        ItemStateRow.expires_at <= moment,
                    )
                    .returning(ItemStateRow)
                )
            )
            .scalars()
            .all()
        )
        await session.execute(
            sqlite_insert(ItemStateRow).values(
                group_id=group_id,
                user_id=user_id,
                state_id=state_id,
                slot=slot,
                expires_at=expires_at,
                data=dict(data),
                data_version=1,
                created_at=moment,
                updated_at=moment,
            )
        )
        displaced = [_as_stored(row) for row in displaced_rows]
    return slot, displaced


async def replace_group_unique(  # noqa: PLR0913
    group_id: int,
    user_id: int,
    state_id: str,
    data: dict[str, Any],
    expires_at: float | None,
    *,
    now: float | None = None,
) -> UniqueTransfer:
    """群内唯一状态转移：删除同群该状态的全部旧行并写入新持有者。

    返回新状态、被顶替的其它成员持有者列表（按 QQ 号升序）与该成员自己
    被顶掉的已过期未清理旧行。
    """
    moment = time.time() if now is None else now
    async with get_session() as session, session.begin():
        rows = (
            (
                await session.execute(
                    select(ItemStateRow)
                    .where(
                        ItemStateRow.group_id == group_id,
                        ItemStateRow.state_id == state_id,
                    )
                    .order_by(ItemStateRow.user_id, ItemStateRow.slot)
                )
            )
            .scalars()
            .all()
        )
        former: list[tuple[int, StoredState]] = []
        displaced_expired: list[StoredState] = []
        for row in rows:
            stored = _as_stored(row)
            if row.user_id != user_id:
                former.append((stored.user_id, stored))
            elif not _active(row, moment):
                displaced_expired.append(stored)
        await session.execute(
            delete(ItemStateRow).where(
                ItemStateRow.group_id == group_id,
                ItemStateRow.state_id == state_id,
            )
        )
        await session.execute(
            sqlite_insert(ItemStateRow).values(
                group_id=group_id,
                user_id=user_id,
                state_id=state_id,
                slot="",
                expires_at=expires_at,
                data=dict(data),
                data_version=1,
                created_at=moment,
                updated_at=moment,
            )
        )
    state = _new_stored(
        group_id=group_id,
        user_id=user_id,
        state_id=state_id,
        slot="",
        expires_at=expires_at,
        data=data,
        moment=moment,
    )
    return UniqueTransfer(
        state=state, former_holders=former, displaced_expired=displaced_expired
    )


async def delete_rows(
    group_id: int,
    user_id: int,
    targets: Sequence[tuple[str, str]],
) -> list[StoredState]:
    """删除成员身上指定 (状态 ID, 槽位) 的行并返回被删除的行。

    返回全部被删除的行（含有效行与已过期未清理行），由调用方区分是否
    补发已过期条目的到期回调。
    """
    if not targets:
        return []
    conditions = [
        and_(ItemStateRow.state_id == state_id, ItemStateRow.slot == slot)
        for state_id, slot in targets
    ]
    async with get_session() as session, session.begin():
        rows = (
            (
                await session.execute(
                    delete(ItemStateRow)
                    .where(
                        ItemStateRow.group_id == group_id,
                        ItemStateRow.user_id == user_id,
                        or_(*conditions),
                    )
                    .returning(ItemStateRow)
                )
            )
            .scalars()
            .all()
        )
        return [_as_stored(row) for row in rows]


async def load_group_rows(group_id: int) -> list[StoredState]:
    """读取指定群全部成员的状态行（含已过期未清理条目）。

    按 (成员 QQ 号, 状态 ID, 槽位) 升序返回；供需要按群整体快照状态的
    道具使用（如「二阶堂希罗」的“死亡回溯”）。
    """
    statement = (
        select(ItemStateRow)
        .where(ItemStateRow.group_id == group_id)
        .order_by(ItemStateRow.user_id, ItemStateRow.state_id, ItemStateRow.slot)
    )
    async with get_session() as session:
        rows = (await session.execute(statement)).scalars().all()
    return [_as_stored(row) for row in rows]


async def replace_group_states(
    group_id: int,
    writes: Sequence[StateWrite],
    *,
    now: float | None = None,
) -> None:
    """用给定状态整体替换指定群的全部状态行（单个事务）。

    先删除该群的全部状态行，再写入 writes 中的条目；替换期间出错时事务
    整体回滚。被删除行中已过期未清理的条目不在此分发到期回调。
    """
    moment = time.time() if now is None else now
    async with get_session() as session, session.begin():
        await session.execute(
            delete(ItemStateRow).where(ItemStateRow.group_id == group_id)
        )
        for write in writes:
            await session.execute(
                sqlite_insert(ItemStateRow).values(
                    group_id=group_id,
                    user_id=write.user_id,
                    state_id=write.state_id,
                    slot=write.slot,
                    expires_at=write.expires_at,
                    data=dict(write.data),
                    data_version=1,
                    created_at=moment,
                    updated_at=moment,
                )
            )


async def select_holders(
    group_id: int, state_id: str, *, now: float | None = None
) -> list[tuple[int, StoredState]]:
    """返回群内持有指定状态的有效成员 (QQ 号, 原始状态)，按 QQ 号升序。"""
    moment = time.time() if now is None else now
    statement = (
        select(ItemStateRow)
        .where(
            ItemStateRow.group_id == group_id,
            ItemStateRow.state_id == state_id,
        )
        .order_by(ItemStateRow.user_id, ItemStateRow.slot)
    )
    async with get_session() as session:
        rows = (await session.execute(statement)).scalars().all()
        return [
            (int(row.user_id), _as_stored(row)) for row in rows if _active(row, moment)
        ]


async def take_expired_rows(*, now: float | None = None) -> list[StoredState]:
    """删除全部已过期状态行并返回（按群号、成员、状态 ID、槽位排序）。

    删除与读取由单条 DELETE ... RETURNING 语句原子完成，避免并发清理
    或状态写入/删除重复分发到期效果。
    """
    moment = time.time() if now is None else now
    async with get_session() as session, session.begin():
        rows = (
            (
                await session.execute(
                    delete(ItemStateRow)
                    .where(
                        ItemStateRow.expires_at.is_not(None),
                        ItemStateRow.expires_at <= moment,
                    )
                    .returning(ItemStateRow)
                )
            )
            .scalars()
            .all()
        )
        stored = [_as_stored(row) for row in rows]
    stored.sort(key=lambda row: (row.group_id, row.user_id, row.state_id, row.slot))
    return stored
