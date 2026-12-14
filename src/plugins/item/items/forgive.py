"""道具「原谅」（编号 566）：灰色垃圾、可选型。

在决斗发起后、结算前使用 /item.use 566 @决斗对象 原谅对方，登记一份本场
决斗的“原谅”意向。决斗结算完成（settled 事件）时，若使用者落败且决斗
对象持有 666 紫藤亚里沙，则决斗对象经黑色诅咒的正常获得流程（发送详情、
询问拦截器、未被拦截时自动使用）获得 613 魔女化。

登记只保存在内存中（与决斗本身一样不落库），按“群 + 使用者 + 对象”记录，
同一场决斗每人只能原谅一次。决斗结算、超时、被拒绝、被取消或被重新发起
（created）时清理登记；按设计，决斗被取消时道具不返还（道具在使用时即
已消耗）。结算被其它道具接管（如「魂迁」）时仍会发布 settled 事件，原谅
照常生效。

文案参考《魔法少女的魔女审判》的设定：紫藤亚里沙的原罪是“自罚中毒”——
她从小被父母溺爱，从未被责骂；即使放火烧家、害死客人也没有人责怪她，
于是“没有被责罚”被她理解为“不被爱”，最终只渴望有人来惩罚自己。对她
而言，无条件的原谅不是救赎，而是最残忍的惩罚：这份赦免会落在她身上，
让魔女因子在自责与自我厌恶中躁动。
"""

from nonebot import get_bots, logger
from nonebot.adapters.onebot.v11 import Bot

from src.plugins._shared.onebot import send_group_text
from src.plugins._shared.services import (
    DuelEvent,
    DuelEventKind,
    DuelEventService,
    DuelSnapshot,
    DuelStateService,
    require_service,
)
from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemUseContext,
    Quality,
    acquire_curse,
    get_item,
    get_item_count,
    register_item,
)

# 道具编号、被原谅的目标道具与原谅唤来的诅咒
_ITEM_ID = "566"
_ARISA_ITEM_ID = "666"
_WITCH_CURSE_ID = "613"

# 用法与错误提示文案
_USAGE = f"请 @ 一位正在与你决斗的群成员，用法：/item.use {_ITEM_ID} @决斗对象"
_NO_DUEL = "你与该成员没有进行中的决斗。"
_ALREADY_USED = "本场决斗中你已经原谅过 {name} 了。"
_DUEL_OVER = "这场决斗已经结束了，你的原谅没能送出去。"

# 决斗状态与事件服务（由决斗插件提供；core/scores.py 已 require("duel")
# 保证服务已注册；服务缺失时本道具模块加载失败并被加载器忽略）
_state_service = require_service(DuelStateService)
_event_service = require_service(DuelEventService)

# 等待决斗结算的原谅登记：(群号, 使用者 QQ 号, 决斗对象 QQ 号)
_forgiveness: set[tuple[int, int, int]] = set()


async def _find_duel(
    group_id: int, user_id: int, target_id: int
) -> DuelSnapshot | None:
    """查找使用者与目标成员进行中的决斗快照（不限发起方向与是否已接受）。"""
    for snapshot in await _state_service.list_duels(group_id):
        if {snapshot.challenger_id, snapshot.opponent_id} == {user_id, target_id}:
            return snapshot
    return None


def _opponent_name(snapshot: DuelSnapshot, user_id: int) -> str:
    """从决斗快照中取使用者的对手（对方成员）的群昵称。"""
    if snapshot.challenger_id == user_id:
        return snapshot.opponent_name
    return snapshot.challenger_name


async def _can_use(context: ItemUseContext) -> str | None:
    """使用前校验：@ 一位决斗对象、双方决斗进行中且本场未原谅过；
    返回错误文案时本次不消耗。"""
    target_id = context.target_id
    if context.args or target_id is None:
        return _USAGE
    if target_id == context.user_id:
        return f"不能对自己使用 {context.item.label}。"
    snapshot = await _find_duel(context.group_id, context.user_id, target_id)
    if snapshot is None:
        return _NO_DUEL
    if (context.group_id, context.user_id, target_id) in _forgiveness:
        return _ALREADY_USED.format(name=_opponent_name(snapshot, context.user_id))
    return None


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：登记本场决斗的原谅（结算时按胜负与目标道具结算）。"""
    target_id = context.target_id
    if target_id is None:
        # 不可达：check 已校验参数与目标存在
        return
    snapshot = await _find_duel(context.group_id, context.user_id, target_id)
    if snapshot is None:
        # 决斗在消耗后结束：按设计不返还道具，只提示原谅没有送出
        logger.error(
            f"原谅：消耗后未找到进行中的决斗，道具不返还"
            f"（群 {context.group_id}，成员 {context.user_id}）"
        )
        await context.send(_DUEL_OVER)
        return
    # 登记在群锁内完成，防止并发指令在同一场决斗中重复使用
    _forgiveness.add((context.group_id, context.user_id, target_id))
    target_name = _opponent_name(snapshot, context.user_id)
    await context.send(f"{context.user_name} 预先原谅了 {target_name}。")


def _take_forgiveness(group_id: int, user_id: int, target_id: int) -> bool:
    """取出指定方向的登记（存在时移除并返回 True）。"""
    entry = (group_id, user_id, target_id)
    if entry not in _forgiveness:
        return False
    _forgiveness.discard(entry)
    return True


def _drop_forgiveness(group_id: int, player_a: int, player_b: int) -> None:
    """清理一对成员之间的全部登记（双向；决斗结束或换场时调用）。"""
    _forgiveness.difference_update(
        {(group_id, player_a, player_b), (group_id, player_b, player_a)}
    )


async def _settle_forgiveness(event: DuelEvent) -> None:
    """决斗结算后：落败的使用者原谅了胜者时，让胜者获得 613 魔女化。"""
    if event.draw or event.winner_id is None or event.loser_id is None:
        return
    winner_id = event.winner_id
    loser_id = event.loser_id
    # 只认“落败者原谅胜者”这一方向；胜者登记的原谅不生效
    if not _take_forgiveness(event.group_id, loser_id, winner_id):
        return
    if await get_item_count(event.group_id, winner_id, _ARISA_ITEM_ID) < 1:
        logger.info(
            f"群 {event.group_id} 中 {loser_id} 的原谅未生效："
            f"{winner_id} 未持有道具 {_ARISA_ITEM_ID}"
        )
        return
    definition = get_item(_WITCH_CURSE_ID)
    if definition is None:
        # 不可达：613 由 items/witch.py 注册
        logger.error(f"原谅结算失败：道具 {_WITCH_CURSE_ID} 未注册")
        return
    bot = get_bots().get(str(event.bot_self_id))
    if not isinstance(bot, Bot):
        logger.warning(
            f"原谅结算消息未发送：机器人 {event.bot_self_id} 不在线"
            f"（群 {event.group_id}）"
        )
        return
    winner_name = event.winner_name or f"QQ {winner_id}"
    loser_name = event.loser_name or f"QQ {loser_id}"
    logger.info(
        f"群 {event.group_id} 中 {loser_id} 的原谅应验："
        f"{winner_id} 持有的 {_ARISA_ITEM_ID} 招来了 {_WITCH_CURSE_ID}"
    )
    await send_group_text(
        bot,
        event.group_id,
        f"{loser_name} 无条件的赦免落在了 {winner_name} 的 666 紫藤亚里沙 身上，"
        f"又一次没有被责怪，魔女因子在自责与自我厌恶里躁动起来。",
        label="道具消息",
    )
    await acquire_curse(bot, event.group_id, winner_id, winner_name, definition)


async def _on_duel_event(event: DuelEvent) -> None:
    """决斗事件处理：结算后结算原谅，其余结束场景清理登记。

    结算被其它道具接管时仍会发布 settled 事件，原谅照常结算；超时、被
    拒绝与被取消的决斗不会结算，登记直接清理（道具不返还）；新决斗登记
    （created）时清理同对成员可能残留的登记，避免影响下一场决斗。
    """
    if event.kind is DuelEventKind.SETTLED:
        await _settle_forgiveness(event)
        _drop_forgiveness(event.group_id, event.challenger_id, event.opponent_id)
        return
    if event.kind in (
        DuelEventKind.CREATED,
        DuelEventKind.TIMEOUT,
        DuelEventKind.REJECTED,
        DuelEventKind.CANCELED,
    ):
        _drop_forgiveness(event.group_id, event.challenger_id, event.opponent_id)


_event_service.subscribe(_on_duel_event)

register_item(
    ItemDefinition(
        item_id=_ITEM_ID,
        name="原谅",
        quality=Quality.GRAY,
        kind=ItemKind.OPTIONAL,
        description="原谅伤害自己的人",
        effect=(
            f"在决斗中使用“/item.use {_ITEM_ID} @决斗对象”原谅决斗对象，"
            f"若使用者在决斗中落败且决斗对象持有 666 紫藤亚里沙，"
            f"则决斗结束后决斗对象获得 613 魔女化。"
        ),
        timing="决斗发起后结算前",
        note="这是无条件的原谅",
        accepts_args=True,
        behavior=ItemBehavior(
            check=_can_use,
            use=_handle_use,
        ),
    )
)
