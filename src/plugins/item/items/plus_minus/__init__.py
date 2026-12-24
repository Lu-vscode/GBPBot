"""道具组「正负一」的子包入口（110 -1、111 +1、411 永久 +1）。

三件道具都是决斗分数的 ±1 简单数值改动，共用一个子包集中管理：

- 110 「-1」（黑色诅咒、诅咒型）：获得后自动使用，决斗分数 -1；
- 111 「+1」（灰色垃圾、消耗型）：使用后决斗分数 +1，作为道具框架的
  基础参考实现；
- 411 「+1」（蓝色稀有、永久型）：使用后获得永久状态「+1」，每层使每日
  签到获得的决斗分数额外 +1（经签到分数加成服务汇总）。

三件道具分别实现于 minus_one.py、plus_one.py 与 plus_one_permanent.py，
本入口只做装配。
"""

from src.plugins.item.items.plus_minus import minus_one, plus_one, plus_one_permanent

__all__ = ["minus_one", "plus_one", "plus_one_permanent"]
