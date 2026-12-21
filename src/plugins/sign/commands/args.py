"""签到指令的公共辅助：发送者的群内显示名。

签到沿用自己的显示名实现：群昵称优先，不按共享配置 NICKNAME_MAX_LENGTH
截断（决斗分数表写入时由分数服务自行截断，签到文案与奖励服务使用原始
显示名）。
"""

from nonebot.adapters.onebot.v11 import GroupMessageEvent


def sender_name(event: GroupMessageEvent) -> str:
    """返回发送者在群内的显示名（群昵称优先，否则 QQ 昵称，不截断）。"""
    card = (event.sender.card or "").strip()
    nickname = (event.sender.nickname or "").strip()
    return card or nickname or f"QQ {event.user_id}"
