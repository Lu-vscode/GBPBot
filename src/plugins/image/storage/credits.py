"""图片编辑 credits 的数据库读写原语。

每个函数自行开启事务，函数返回时事务已提交；spend_credits 用单条带余额
条件的 UPDATE 原子扣减，并发下也不会出现负余额。
"""

from typing import TYPE_CHECKING, Any, cast

from nonebot_plugin_orm import get_session
from sqlalchemy import select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from src.plugins.image.storage.models import ImageCredit

if TYPE_CHECKING:
    from sqlalchemy.engine import CursorResult


async def get_credits(group_id: int, user_id: int) -> int:
    """读取成员在本群的 credits；无记录时返回 0。"""
    statement = select(ImageCredit.credits).where(
        ImageCredit.group_id == group_id,
        ImageCredit.user_id == user_id,
    )
    async with get_session() as session:
        return int(await session.scalar(statement) or 0)


async def add_credits(group_id: int, user_id: int, amount: int) -> int:
    """增加 credits 并返回增加后的余额；amount 必须为正整数。"""
    if amount <= 0:
        message = "增加的 credits 必须为正整数"
        raise ValueError(message)
    statement = (
        sqlite_insert(ImageCredit)
        .values(group_id=group_id, user_id=user_id, credits=amount)
        .on_conflict_do_update(
            index_elements=[ImageCredit.group_id, ImageCredit.user_id],
            set_={"credits": ImageCredit.credits + amount},
        )
    )
    async with get_session() as session, session.begin():
        await session.execute(statement)
        balance = await session.scalar(
            select(ImageCredit.credits).where(
                ImageCredit.group_id == group_id,
                ImageCredit.user_id == user_id,
            )
        )
    return int(balance or 0)


async def spend_credits(group_id: int, user_id: int, amount: int) -> bool:
    """原子扣除 credits；余额不足（含无记录）时不扣除并返回 False。"""
    if amount <= 0:
        message = "扣除的 credits 必须为正整数"
        raise ValueError(message)
    statement = (
        update(ImageCredit)
        .where(
            ImageCredit.group_id == group_id,
            ImageCredit.user_id == user_id,
            ImageCredit.credits >= amount,
        )
        .values(credits=ImageCredit.credits - amount)
    )
    async with get_session() as session, session.begin():
        result = await session.execute(statement)
    return bool(cast("CursorResult[Any]", result).rowcount)
