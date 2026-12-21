"""道具跨插件服务契约（由道具插件提供）。

- ItemService：道具发放与获得后处理（签到插件与测试获取指令调用）；
- ItemDrawInfoService：道具抽取概率与品质查询（签到插件计算道具抽取
  运气时调用）。
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from nonebot.adapters.onebot.v11 import Bot


@dataclass(frozen=True)
class GrantedItem:
    """一次道具发放的结果（由 ItemService 的发放方法返回）。"""

    item_id: str
    """道具编号（三位数字字符串）。"""

    item_name: str
    """道具名称。"""

    note: str = ""
    """附加提示文案（如道具效果强制获得诅咒时的提示）；可为空字符串。"""


@runtime_checkable
class ItemService(Protocol):
    """道具发放服务（由道具插件提供）。"""

    async def grant_random(
        self, group_id: int, user_id: int, name: str
    ) -> GrantedItem | None:
        """为成员随机发放并登记一件道具，返回发放结果；抽取失败时返回 None。

        普通道具写入库存；黑色诅咒不写入库存，由调用方在其后调用
        handle_acquisition 完成信息播报与自动使用。

        参数:
            group_id: 群号。
            user_id: 成员 QQ 号。
            name: 成员在群内的显示名（提供方按自身显示规范处理）。
        """
        ...

    async def grant_sign_reward(
        self, group_id: int, user_id: int, name: str
    ) -> GrantedItem | None:
        """为成员的一次签到（含补签）发放并登记道具，返回发放结果。

        无道具效果影响时与 grant_random 相同（按配置权重随机抽取）；
        签到相关的道具效果可改写本次发放的道具（如「灾难预言-签到」
        强制获得黑色诅咒道具），附加提示文案随结果返回。普通道具写入
        库存；黑色诅咒不写入库存，由调用方在其后调用 handle_acquisition
        完成信息播报与自动使用。抽取失败时返回 None。

        参数:
            group_id: 群号。
            user_id: 成员 QQ 号。
            name: 成员在群内的显示名（提供方按自身显示规范处理）。
        """
        ...

    async def handle_acquisition(
        self,
        bot: "Bot",
        group_id: int,
        user_id: int,
        name: str,
        item: GrantedItem,
    ) -> None:
        """处理道具获得后的自动流程，应在调用方自己的提示消息之后调用。

        结果携带附加提示文案（note）时先发送该文案；黑色诅咒随后先发送
        完整信息再自动使用；其它道具为空操作。

        参数:
            bot: 发送道具消息的机器人实例。
            group_id: 群号。
            user_id: 成员 QQ 号。
            name: 成员在群内的显示名。
            item: 发放方法返回的道具发放结果。
        """
        ...


@runtime_checkable
class ItemDrawInfoService(Protocol):
    """道具抽取信息查询服务（由道具插件提供）。"""

    def draw_weights(self) -> dict[int, float]:
        """返回当前抽取品质的概率：品质等级 -> 概率。

        品质等级与道具插件的 Quality 整数值一致：-1 黑色诅咒、0 灰色
        垃圾、1 白色普通、2 绿色精良、3 蓝色稀有、4 紫色史诗、5 金色
        传说。概率为按环境配置解析并归一化后的结果，只读不得修改。
        """
        ...

    def item_quality(self, item_id: str) -> int | None:
        """返回道具编号对应的品质等级；未注册或非法编号返回 None。"""
        ...
