"""图片编辑插件的数据库模型。"""

from nonebot import require

require("nonebot_plugin_orm")

from nonebot_plugin_orm import Model
from sqlalchemy import CheckConstraint, Integer, text
from sqlalchemy.orm import Mapped, mapped_column


class ImageCredit(Model):
    """成员在单个群内持有的图片编辑 credits。"""

    __tablename__ = "gbp_image_credit"
    __table_args__ = (
        CheckConstraint("credits >= 0", name="ck_gbp_image_credit_credits"),
    )

    group_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    """群号。"""

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    """成员 QQ 号。"""

    credits: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    """持有的 credits（非负整数）。"""
