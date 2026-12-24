"""魔女子包「紫藤亚里沙」：666 紫藤亚里沙与附属道具 566 原谅。

666 使用后以“魔女因子”层数获得永久“点火”状态，焚毁指定的黑色诅咒；
566 是围绕 666 设计的附属道具：决斗中落败者原谅持有 666 的胜者时，
令胜者经黑色诅咒获得流程获得 613 魔女化。两件道具分别实现于 arisa.py
与 forgive.py，本入口只做装配。
"""

from src.plugins.item.items.witch.arisa import arisa, forgive

__all__ = ["arisa", "forgive"]
