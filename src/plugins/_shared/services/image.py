"""图片编辑 credits 服务（由图片编辑插件提供）。

credits 按群聊-成员隔离保存在数据库中，无记录视为 0；任何读写都必须
携带群号，同一成员在不同群的数据完全独立。图片编辑插件内部直接使用
自己的存储层扣费，本契约供签到等其它插件发放/查询 credits。
"""

from typing import Protocol, runtime_checkable


@runtime_checkable
class ImageCreditsService(Protocol):
    """图片编辑 credits 服务（由图片编辑插件提供）。"""

    async def get_balance(self, group_id: int, user_id: int) -> int:
        """返回成员在本群持有的 credits；无记录时返回 0。

        只读，不创建记录；供查询余额或展示使用。

        参数:
            group_id: 群号。
            user_id: 成员 QQ 号。
        """
        ...

    async def add_credits(self, group_id: int, user_id: int, amount: int) -> int:
        """增加 credits 并返回增加后的余额。

        amount 必须为正整数；credits 不设上限、不清零。供签到奖励或
        其它插件发放 credits 使用，不得发送消息。

        参数:
            group_id: 群号。
            user_id: 成员 QQ 号。
            amount: 增加的 credits（正整数）。

        异常:
            ValueError: amount 不为正整数。
        """
        ...

    async def spend_credits(self, group_id: int, user_id: int, amount: int) -> bool:
        """原子扣除 credits，余额不足时不扣除并返回 False。

        amount 必须为正整数；扣减在单条带余额条件的 UPDATE 中完成，
        多进程并发也不会出现负余额。

        参数:
            group_id: 群号。
            user_id: 成员 QQ 号。
            amount: 扣除的 credits（正整数）。

        异常:
            ValueError: amount 不为正整数。
        """
        ...
