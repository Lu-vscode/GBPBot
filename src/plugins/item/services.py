"""道具插件对外提供的跨插件服务实现（契约见 _shared/services/）。

- ItemService：签到等插件发放道具后调用 grant_random（普通发放）或
  grant_sign_reward（签到发放，可被道具效果改写）抽取并登记，再调用
  handle_acquisition 完成提示文案与黑色诅咒的展示与自动使用；
- SignScoreBonusService：签到插件据此汇总道具带来的额外分数（如「+1」
  状态按层数加成）；
- ItemDrawInfoService：抽取概率与道具品质查询（签到记录计算道具抽取
  运气时使用）。
"""

from nonebot import logger
from nonebot.adapters.onebot.v11 import Bot

from src.plugins._shared.onebot import send_group_text
from src.plugins._shared.services import (
    GrantedItem,
    ItemDrawInfoService,
    ItemService,
    SignScoreBonusService,
    register_service,
)
from src.plugins.item.config import DRAW_WEIGHTS
from src.plugins.item.core import (
    ItemDefinition,
    Quality,
    acquire_curse,
    add_item,
    draw_random_item,
    get_item,
    quality_label,
    resolve_sign_item,
    sign_bonus,
)


class _ItemService(ItemService):
    """道具发放服务的实现：其它插件经服务注册中心调用它发放道具。"""

    async def _grant_definition(
        self,
        group_id: int,
        user_id: int,
        name: str,
        definition: ItemDefinition | None,
        note: str = "",
    ) -> GrantedItem | None:
        """登记一件要发放的道具并构造发放结果；抽取失败时返回 None。

        普通道具写入库存；黑色诅咒不写入库存，由调用方在其后调用
        handle_acquisition 完成信息播报与自动使用。
        """
        if definition is None:
            return None
        if definition.quality != Quality.BLACK_CURSE:
            await add_item(group_id, user_id, definition.item_id)
        logger.info(
            f"群 {group_id} 成员 {user_id}（{name}）获得道具 {definition.label}"
            f"（{quality_label(definition.quality)}）"
        )
        return GrantedItem(
            item_id=definition.item_id, item_name=definition.name, note=note
        )

    async def grant_random(
        self, group_id: int, user_id: int, name: str
    ) -> GrantedItem | None:
        """为成员随机发放并登记一件道具，返回发放结果；抽取失败时返回 None。

        普通道具写入库存；黑色诅咒不写入库存，由调用方在其后调用
        handle_acquisition 完成信息播报与自动使用。
        """
        return await self._grant_definition(group_id, user_id, name, draw_random_item())

    async def grant_sign_reward(
        self, group_id: int, user_id: int, name: str
    ) -> GrantedItem | None:
        """为成员的一次签到（含补签）发放并登记道具，返回发放结果。

        先询问签到道具改写钩子（如「灾难预言-签到」强制黑色诅咒），
        无改写时按配置权重随机抽取。
        """
        override = await resolve_sign_item(group_id, user_id)
        if override is not None:
            return await self._grant_definition(
                group_id, user_id, name, override.definition, override.note
            )
        return await self._grant_definition(group_id, user_id, name, draw_random_item())

    async def handle_acquisition(
        self,
        bot: Bot,
        group_id: int,
        user_id: int,
        name: str,
        item: GrantedItem,
    ) -> None:
        """处理道具获得后的自动流程：先发送附加提示，再处理黑色诅咒。"""
        if item.note:
            await send_group_text(bot, group_id, item.note, label="道具消息")
        definition = get_item(item.item_id)
        if definition is None or definition.quality != Quality.BLACK_CURSE:
            return
        await acquire_curse(bot, group_id, user_id, name, definition)


class _ItemDrawInfoService(ItemDrawInfoService):
    """道具抽取信息查询服务的实现：暴露抽取概率与道具品质。"""

    def draw_weights(self) -> dict[int, float]:
        """返回各品质的抽取概率（品质等级 -> 概率）。"""
        return {
            int(quality): float(probability)
            for quality, probability in DRAW_WEIGHTS.items()
        }

    def item_quality(self, item_id: str) -> int | None:
        """返回道具编号对应的品质等级；未注册时返回 None。"""
        definition = get_item(item_id)
        if definition is None:
            return None
        return int(definition.quality)


class _SignScoreBonusService(SignScoreBonusService):
    """签到分数加成服务的实现：汇总各道具登记的加成提供者。"""

    async def extra_score(self, group_id: int, user_id: int) -> int:
        """返回成员本次签到额外获得的决斗分数（无道具加成时为 0）。"""
        return await sign_bonus(group_id, user_id)


# 服务实例：/item.get 与签到等插件共用同一实例
item_service = _ItemService()

# 将道具发放与签到分数加成注册为跨插件服务供其它插件调用
register_service(ItemService, item_service)
register_service(SignScoreBonusService, _SignScoreBonusService())
register_service(ItemDrawInfoService, _ItemDrawInfoService())
