"""签到插件的数据库模型。

签到记录保存在 `gbp_sign_record` 表中，以 (群号, 成员 QQ 号, 签到日期)
唯一约束保证每人每天最多一条记录。模型定义在插件包内，导入本模块即完成
注册（nonebot-plugin-orm 会扫描全部 Model 子类建表）。
"""

from nonebot import require

require("nonebot_plugin_orm")

from nonebot_plugin_orm import Model
from sqlalchemy import Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column


class SignRecord(Model):
    """成员在单个群内的一次签到记录（每人每天最多一条）。"""

    __tablename__ = "gbp_sign_record"
    __table_args__ = (
        UniqueConstraint("group_id", "user_id", "date", name="uq_gbp_sign_record_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    """自增主键。"""

    group_id: Mapped[int] = mapped_column(Integer)
    """群号。"""

    user_id: Mapped[int] = mapped_column(Integer)
    """成员 QQ 号。"""

    date: Mapped[str] = mapped_column(String(10))
    """签到日期（本地时区 YYYY-MM-DD）。"""

    item_id: Mapped[str] = mapped_column(String(3), default="", server_default="")
    """本次签到获得的道具编号（抽取失败为空字符串）。"""
