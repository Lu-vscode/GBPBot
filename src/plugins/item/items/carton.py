"""道具「一次性纸箱」（编号 060）：白色普通、永久型。

使用后获得一个空的“纸箱”状态（永久有效，可同时拥有多个，各自独立）：
每个纸箱最多存放一件道具。

- /item.060.list：查看自己拥有的全部纸箱及其中的道具；
- /item.060.pack <道具编号>：把自己拥有的一件道具存入第一个空纸箱；
- /item.060.unpack <道具编号> [@使用对象]：让使用对象获得该纸箱中的道具
  并失去该纸箱状态（未 @ 时默认为自己）；纸箱中若为黑色诅咒，按黑色
  诅咒的正常获得流程处理（发送详情、询问拦截器、未被拦截时自动使用）。

空纸箱会自动收下成员获得的黑色诅咒（在诅咒生效前拦截：诅咒失去、效果
不执行，道具编号记入纸箱暂存）。黑色诅咒拦截器以道具的品质为优先级（高
品质优先），白色普通的纸箱高于灰色垃圾的「坚如磐石」，因此即使持有
“玉璋护盾”也会先进纸箱。

已损耗耐久的耐久型道具副本不能存入纸箱：入箱只从全新副本中取出（见
transferable_count），全部副本都在耗损中时拒绝入箱。
"""

from nonebot import logger, on_command
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message
from nonebot.params import CommandArg
from nonebot.rule import is_type

from src.plugins._shared.config import get_bot_list
from src.plugins._shared.onebot import (
    member_display_name,
    send_group_text,
    sender_display_name,
)
from src.plugins.item.core import (
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemState,
    ItemUseContext,
    Quality,
    acquire_curse,
    add_curse_interceptor,
    add_item,
    add_state,
    get_item,
    get_item_count,
    group_lock,
    is_item_id,
    list_states,
    register_item,
    remove_item,
    remove_state,
    set_state_data,
    transferable_count,
)

# 道具编号、品质、状态键（每个纸箱一个状态，键后缀为纸箱序号）与状态显示名
_ITEM_ID = "060"
_QUALITY = Quality.WHITE
_STATE_KEY_BASE = f"{_ITEM_ID}.carton"
_STATE_KEY_PREFIX = f"{_STATE_KEY_BASE}."
_CARTON_NAME = "纸箱"

# 状态附加数据中存放的道具编号（空字符串表示空纸箱）
_STORED_KEY = "item_id"

# 黑色诅咒拦截优先级：纸箱的存储优先于其它拦截（「坚如磐石」等用默认 0）
_CURSE_INTERCEPT_PRIORITY = 10

# 参数不合法的提示文案
_USAGE_PACK = f"用法：/item.{_ITEM_ID}.pack <道具编号>"
_USAGE_UNPACK = f"用法：/item.{_ITEM_ID}.unpack <道具编号> [@使用对象]"


def _carton_index(state: ItemState) -> int:
    """返回纸箱的序号（状态键后缀不是数字时视为 0，排在最前）。"""
    suffix = state.key[len(_STATE_KEY_PREFIX) :]
    return int(suffix) if suffix.isdigit() else 0


def _stored_item(state: ItemState) -> str | None:
    """返回纸箱中存放的道具编号（空纸箱或数据异常时返回 None）。"""
    stored = state.data.get(_STORED_KEY)
    if isinstance(stored, str) and is_item_id(stored):
        return stored
    return None


async def _cartons(group_id: int, user_id: int) -> list[ItemState]:
    """返回成员持有的全部纸箱状态（按纸箱序号升序）。"""
    states = [
        state
        for state in await list_states(group_id, user_id)
        if state.key.startswith(_STATE_KEY_PREFIX)
    ]
    states.sort(key=_carton_index)
    return states


def _empty_carton(cartons: list[ItemState]) -> ItemState | None:
    """返回第一个空纸箱（没有空纸箱时返回 None）。"""
    for state in cartons:
        if _stored_item(state) is None:
            return state
    return None


def _carton_with(cartons: list[ItemState], item_id: str) -> ItemState | None:
    """返回存放指定道具的第一个纸箱（没有时返回 None）。"""
    for state in cartons:
        if _stored_item(state) == item_id:
            return state
    return None


def _next_carton_key(cartons: list[ItemState]) -> str:
    """为新纸箱生成状态键（在现存纸箱的序号中取最小可用值）。

    拆箱后该序号被释放，再使用一件纸箱会复用它。
    """
    used = {_carton_index(state) for state in cartons}
    index = 1
    while index in used:
        index += 1
    return f"{_STATE_KEY_PREFIX}{index}"


def _item_label(item_id: str) -> str:
    """返回道具的显示名（"<编号> <名称>"）；编号未注册时回退为编号本身。"""
    definition = get_item(item_id)
    return item_id if definition is None else definition.label


def _parse_at_targets(args: Message) -> tuple[int, ...]:
    """从指令参数中取出全部被 @ 的成员 QQ 号（按出现顺序）。"""
    targets: list[int] = []
    for segment in args:
        if segment.type != "at":
            continue
        qq = str(segment.data.get("qq", ""))
        if qq.isdigit():
            targets.append(int(qq))
    return tuple(targets)


def _ends_with_at_self(message: Message, self_id: str) -> bool:
    """消息末尾（忽略其后的纯空白文本段）是否为 @机器人。"""
    for segment in reversed(message):
        if segment.type == "text" and not str(segment.data.get("text", "")).strip():
            continue
        return segment.type == "at" and str(segment.data.get("qq", "")) == self_id
    return False


def _parse_targets(args: Message, event: GroupMessageEvent) -> tuple[int, ...]:
    """解析指令中的全部 @ 使用对象，补回被适配器剥离的末尾 @机器人。

    OneBot v11 适配器会把消息末尾的 @机器人（其后可跟一个纯空白文本段）
    当作呼叫机器人处理并删除（见适配器 _check_at_me），此时该 @ 段已不在
    命令参数中。补回它才能按“不能交给机器人”拒绝，而不是静默改为默认
    的使用对象（自己）。
    """
    targets = _parse_at_targets(args)
    self_id = str(event.self_id)
    if not _ends_with_at_self(event.original_message, self_id):
        return targets
    if _ends_with_at_self(args, self_id):
        return targets
    return (*targets, int(event.self_id))


async def _handle_use(context: ItemUseContext) -> None:
    """使用效果：登记一个空的纸箱状态（永久）并发送提示。"""
    cartons = await _cartons(context.group_id, context.user_id)
    await add_state(
        context.group_id,
        context.user_id,
        state=ItemState(
            key=_next_carton_key(cartons),
            item_id=_ITEM_ID,
            data={_STORED_KEY: ""},
        ),
    )
    await context.send(
        f"{context.user_name} 使用了 {context.item.label}，箱子已经备好。\n"
        f"当前共有 {len(cartons) + 1} 个“{_CARTON_NAME}”。"
    )


async def _intercept_curse(context: ItemUseContext) -> bool:
    """黑色诅咒拦截：把诅咒存入第一个空纸箱，返回是否拦截。

    在诅咒的详细信息消息发送后、诅咒效果执行前调用：有空纸箱时把诅咒
    道具的编号记入纸箱（黑色诅咒本就不写入库存，因此只是暂存而不需要
    消耗），发送提示并返回 True；没有空纸箱时返回 False，诅咒按正常
    流程自动使用。
    """
    carton = _empty_carton(await _cartons(context.group_id, context.user_id))
    if carton is None:
        return False
    stored = await set_state_data(
        context.group_id,
        context.user_id,
        carton.key,
        {**carton.data, _STORED_KEY: context.item.item_id},
    )
    if not stored:
        # 不可达：纸箱状态永久有效，读到空纸箱后不会失效
        return False
    logger.info(
        f"群 {context.group_id} 成员 {context.user_id} 的“{_CARTON_NAME}”"
        f"（{carton.key}）收下了黑色诅咒 {context.item.label}"
    )
    await context.send(
        f"{context.user_name} 的“{_CARTON_NAME}”把黑色诅咒 {context.item.label} "
        f"收了起来！\n诅咒暂不生效。\n"
        f'使用"/item.{_ITEM_ID}.unpack {context.item.item_id} [@使用对象]"'
        "可以把纸箱里的诅咒交给别人。"
    )
    return True


add_curse_interceptor(_intercept_curse, priority=_QUALITY)


async def _reply(bot: Bot, event: GroupMessageEvent, text: str) -> None:
    """发送一条引用触发消息的道具提示（错误与查看结果）。"""
    await send_group_text(bot, event.group_id, text, event.message_id, label="道具消息")


pack_cmd = on_command(f"item.{_ITEM_ID}.pack", rule=is_type(GroupMessageEvent))


@pack_cmd.handle()
async def handle_pack(
    bot: Bot, event: GroupMessageEvent, args: Message = CommandArg()
) -> None:
    """处理 /item.060.pack：把自己的一件道具存入第一个空纸箱。"""
    tokens = args.extract_plain_text().split()
    if len(tokens) != 1 or not is_item_id(tokens[0]):
        await _reply(bot, event, _USAGE_PACK)
        return
    item_id = tokens[0]
    definition = get_item(item_id)
    if definition is None:
        await _reply(bot, event, f"道具 {item_id} 不存在。")
        return
    name = sender_display_name(event)
    # 群锁：空纸箱判定、库存校验与入箱在同一段内完成，避免并发指令重复
    # 存入同一件道具或同一个纸箱
    async with group_lock(event.group_id):
        carton = _empty_carton(await _cartons(event.group_id, event.user_id))
        if carton is None:
            await _reply(
                bot,
                event,
                f"你没有空的“{_CARTON_NAME}”。"
                f"使用 /item.use {_ITEM_ID} 可以获得一个空的“{_CARTON_NAME}”。",
            )
            return
        if await get_item_count(event.group_id, event.user_id, item_id) < 1:
            await _reply(bot, event, f"你未拥有道具 {definition.label}。")
            return
        if await transferable_count(event.group_id, event.user_id, item_id) < 1:
            await _reply(
                bot,
                event,
                f"道具 {definition.label} 的副本都已损耗耐久，不能存入"
                f"“{_CARTON_NAME}”。",
            )
            return
        if not await remove_item(event.group_id, event.user_id, item_id):
            # 不可达：持有数量已在群锁内校验
            logger.error(
                f"道具 {definition.label} 存入纸箱时移除失败"
                f"（群 {event.group_id}，成员 {event.user_id}）"
            )
            await _reply(bot, event, "存入失败：道具状态异常，本次未存入。")
            return
        await set_state_data(
            event.group_id,
            event.user_id,
            carton.key,
            {**carton.data, _STORED_KEY: item_id},
        )
    await send_group_text(
        bot,
        event.group_id,
        f"{name} 把 {definition.label} 装进了“{_CARTON_NAME}”。",
        label="道具消息",
    )


unpack_cmd = on_command(f"item.{_ITEM_ID}.unpack", rule=is_type(GroupMessageEvent))


@unpack_cmd.handle()
async def handle_unpack(
    bot: Bot, event: GroupMessageEvent, args: Message = CommandArg()
) -> None:
    """处理 /item.060.unpack：让使用对象获得纸箱中的道具并失去该纸箱。"""
    tokens = args.extract_plain_text().split()
    if len(tokens) != 1 or not is_item_id(tokens[0]):
        await _reply(bot, event, _USAGE_UNPACK)
        return
    item_id = tokens[0]
    definition = get_item(item_id)
    if definition is None:
        await _reply(bot, event, f"道具 {item_id} 不存在。")
        return
    targets = _parse_targets(args, event)
    if len(targets) > 1:
        await _reply(bot, event, _USAGE_UNPACK)
        return
    target_id = targets[0] if targets else event.user_id
    if target_id != event.user_id and (
        target_id in get_bot_list() or event.self_id == target_id
    ):
        await _reply(bot, event, f"不能把“{_CARTON_NAME}”里的道具交给机器人。")
        return
    name = sender_display_name(event)
    # 群锁：纸箱查找、状态移除与道具发放在同一段内完成
    async with group_lock(event.group_id):
        carton = _carton_with(await _cartons(event.group_id, event.user_id), item_id)
        if carton is None:
            await _reply(bot, event, f"你的“{_CARTON_NAME}”里没有 {definition.label}。")
            return
        if target_id == event.user_id:
            target_name = name
            gained_text = f"{name} 打开了“{_CARTON_NAME}”，获得了 {definition.label}。"
        else:
            target_name = await member_display_name(bot, event.group_id, target_id)
            gained_text = (
                f"{name} 打开了“{_CARTON_NAME}”，"
                f"{target_name} 获得了 {definition.label}。"
            )
        await remove_state(event.group_id, event.user_id, carton.key)
        if definition.quality is Quality.BLACK_CURSE:
            # 黑色诅咒：按正常获得流程处理（发送详情、询问拦截器、未被
            # 拦截时自动使用），可能被对方的空纸箱或护盾再次拦下
            await send_group_text(bot, event.group_id, gained_text, label="道具消息")
            await acquire_curse(bot, event.group_id, target_id, target_name, definition)
            return
        await add_item(event.group_id, target_id, item_id)
    await send_group_text(bot, event.group_id, gained_text, label="道具消息")


list_cmd = on_command(f"item.{_ITEM_ID}.list", rule=is_type(GroupMessageEvent))


@list_cmd.handle()
async def handle_list(bot: Bot, event: GroupMessageEvent) -> None:
    """处理 /item.060.list：查看自己拥有的全部纸箱。"""
    name = sender_display_name(event)
    cartons = await _cartons(event.group_id, event.user_id)
    if not cartons:
        await _reply(
            bot,
            event,
            f"{name} 没有“{_CARTON_NAME}”。"
            f"使用 /item.use {_ITEM_ID} 可以获得一个空的“{_CARTON_NAME}”。",
        )
        return
    lines = [f"{name} 的“{_CARTON_NAME}”（共 {len(cartons)} 个）："]
    for state in cartons:
        stored = _stored_item(state)
        content = _item_label(stored) if stored is not None else "空"
        lines.append(f"纸箱{_carton_index(state)}：{content}")
    await _reply(bot, event, "\n".join(lines))


register_item(
    ItemDefinition(
        item_id=_ITEM_ID,
        name="一次性纸箱",
        quality=_QUALITY,
        kind=ItemKind.PERMANENT,
        description="一键打包",
        effect=(
            "使用后获得一个空的“纸箱”状态。\n"
            "“纸箱”状态：最多可以存储一个道具，空的纸箱状态会自动存储"
            "自己获得的黑色诅咒道具（在其生效前）。\n"
            f'使用"/item.{_ITEM_ID}.list"查看自己拥有的全部纸箱状态，'
            f'使用"/item.{_ITEM_ID}.pack <道具编号>"将自己拥有的某个道具存入'
            "一个空的纸箱状态，"
            f'使用"/item.{_ITEM_ID}.unpack <道具编号> [@使用对象]"'
            "让使用对象获得纸箱中存储的指定道具并失去该纸箱状态"
            "（未指定使用对象则默认为自己）。"
        ),
        note="mc王朝了",
        labels=((_STATE_KEY_BASE, _CARTON_NAME),),
        behavior=ItemBehavior(
            use=_handle_use,
        ),
    )
)
