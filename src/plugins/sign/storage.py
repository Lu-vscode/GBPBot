"""签到记录的数据库读写原语。

只做读写、不含业务语义：日期为本地时区 YYYY-MM-DD；唯一约束（群号、
成员 QQ 号、日期）保证同日只有一条记录，并发签到由插入冲突判定，不依赖
进程内同步段；记录先以空道具编号写入，奖励发放后回填道具编号。
"""

from typing import TYPE_CHECKING, Any, cast

from nonebot_plugin_orm import get_session
from sqlalchemy import func, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from src.plugins.sign.models import SignRecord

if TYPE_CHECKING:
    from sqlalchemy.engine import CursorResult


async def insert_record(group_id: int, user_id: int, date: str) -> bool:
    """写入 date 对应的签到记录，返回是否写入成功（已签到时返回 False）。

    唯一约束（群号、成员 QQ 号、日期）保证同日只有一条记录，并发签到
    时只有一个事件能插入成功，其余按"今天已签到"处理。记录先以空道具
    编号写入，奖励发放后由 set_record_item 回填。
    """
    statement = (
        sqlite_insert(SignRecord)
        .values(group_id=group_id, user_id=user_id, date=date, item_id="")
        .on_conflict_do_nothing(
            index_elements=[SignRecord.group_id, SignRecord.user_id, SignRecord.date]
        )
    )
    async with get_session() as session, session.begin():
        result = await session.execute(statement)
    return bool(cast("CursorResult[Any]", result).rowcount)


async def set_record_item(group_id: int, user_id: int, date: str, item_id: str) -> None:
    """把 date 对应签到记录的道具编号回填为实际获得的道具编号。"""
    async with get_session() as session, session.begin():
        await session.execute(
            update(SignRecord)
            .where(
                SignRecord.group_id == group_id,
                SignRecord.user_id == user_id,
                SignRecord.date == date,
            )
            .values(item_id=item_id)
        )


async def has_record(group_id: int, user_id: int, date: str) -> bool:
    """判断成员是否已有指定日期的签到记录（供补签等场景查询）。"""
    statement = (
        select(SignRecord.id)
        .where(
            SignRecord.group_id == group_id,
            SignRecord.user_id == user_id,
            SignRecord.date == date,
        )
        .limit(1)
    )
    async with get_session() as session:
        return await session.scalar(statement) is not None


async def count_records(group_id: int, user_id: int) -> int:
    """返回成员在本群的累计签到次数。"""
    statement = (
        select(func.count())
        .select_from(SignRecord)
        .where(
            SignRecord.group_id == group_id,
            SignRecord.user_id == user_id,
        )
    )
    async with get_session() as session:
        return int(await session.scalar(statement) or 0)


async def recent_records(group_id: int, user_id: int, limit: int) -> list[SignRecord]:
    """返回成员在本群最近的 limit 条签到记录（日期由近到远）。"""
    statement = (
        select(SignRecord)
        .where(
            SignRecord.group_id == group_id,
            SignRecord.user_id == user_id,
        )
        .order_by(SignRecord.date.desc(), SignRecord.id.desc())
        .limit(limit)
    )
    async with get_session() as session:
        return list((await session.scalars(statement)).all())


async def recent_item_records(
    group_id: int, user_id: int, limit: int
) -> list[SignRecord]:
    """返回成员在本群最近的 limit 条获得道具的签到记录（日期由近到远）。

    未获得道具（道具编号为空）的记录不计入，供签到记录的道具抽取运气
    计算使用。
    """
    statement = (
        select(SignRecord)
        .where(
            SignRecord.group_id == group_id,
            SignRecord.user_id == user_id,
            SignRecord.item_id != "",
        )
        .order_by(SignRecord.date.desc(), SignRecord.id.desc())
        .limit(limit)
    )
    async with get_session() as session:
        return list((await session.scalars(statement)).all())
