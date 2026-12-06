"""图片编辑 credits 服务的实现与注册（契约见 _shared/services/image.py）。"""

from src.plugins._shared.services import ImageCreditsService, register_service
from src.plugins.image.storage import (
    add_credits as storage_add_credits,
)
from src.plugins.image.storage import (
    get_credits as storage_get_credits,
)
from src.plugins.image.storage import (
    spend_credits as storage_spend_credits,
)


class _ImageCreditsService(ImageCreditsService):
    """图片编辑 credits 服务的实现。"""

    async def get_balance(self, group_id: int, user_id: int) -> int:
        """返回成员在本群持有的 credits；无记录时返回 0。"""
        return await storage_get_credits(group_id, user_id)

    async def add_credits(self, group_id: int, user_id: int, amount: int) -> int:
        """增加 credits 并返回增加后的余额。"""
        if amount <= 0:
            message = "增加的 credits 必须为正整数"
            raise ValueError(message)
        return await storage_add_credits(group_id, user_id, amount)

    async def spend_credits(self, group_id: int, user_id: int, amount: int) -> bool:
        """原子扣除 credits；余额不足时返回 False。"""
        if amount <= 0:
            message = "扣除的 credits 必须为正整数"
            raise ValueError(message)
        return await storage_spend_credits(group_id, user_id, amount)


register_service(ImageCreditsService, _ImageCreditsService())
