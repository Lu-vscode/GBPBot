"""签到插件。

在群聊中发送 `/sign` 进行每日签到：每人每天在本群可签到一次（以本地
时区的自然日为准，0 点后重置）。签到记录落在数据库表 `gbp_sign_record`，
以 `(群号, 成员 QQ 号, 签到日期)` 唯一约束保证当天只有一条记录（并发
签到由插入冲突判定，不依赖进程内同步段）。

决斗、道具与图片编辑都是可选依赖：签到成功时按各服务是否已注册决定
发放哪些奖励，缺失的服务只跳过对应奖励，不影响签到本身；签到文案由
代码按实际发放的奖励拼接，不再经环境变量配置。每次签到的基础决斗
分数由 SIGN_SCORE 配置（默认 1），图片编辑 credits 由 SIGN_CREDITS
配置（默认 30，图片编辑插件可用时生效）。

与决斗、道具、图片编辑插件的交互通过跨插件服务实现（见
_shared/services/）：签到时惰性 get_service 取用分数服务（基础分数与
道具加成之和）、道具服务（随机道具，签到时经 grant_sign_reward 可被
道具效果改写；黑色诅咒由道具服务在签到文案之后完成信息播报与自动使用）
与图片编辑 credits 服务。

本插件同时对外提供补签服务（SignMakeUpService）：供「补签卡」等道具
为成员补上指定日期的签到。补签写入与签到相同的记录，奖励复用签到
本身的流程，不复制判定逻辑，因此补签获得的奖励始终以签到当刻的判定
为准。

`/sign.record` 可按日期由近到远查看自己的签到记录（含每次获得的道具
编号），以合并转发的聊天记录形式发送：首条为累计次数与最近签到日期，
其余节点按页分条。
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, cast

from nonebot import get_plugin_config, logger, on_command
from nonebot.adapters.onebot.v11 import (
    Bot,
    GroupMessageEvent,
    Message,
    MessageSegment,
)
from nonebot.adapters.onebot.v11.exception import ActionFailed, NetworkError
from nonebot.plugin import PluginMetadata, require
from nonebot.rule import is_type
from pydantic import BaseModel, ValidationInfo, field_validator

require("nonebot_plugin_orm")

from nonebot_plugin_orm import Model, get_session
from sqlalchemy import Integer, String, UniqueConstraint, func, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Mapped, mapped_column

from src.plugins._shared.onebot import send_group_forward
from src.plugins._shared.services import (
    DuelScoreService,
    GrantedItem,
    ImageCreditsService,
    ItemService,
    MakeUpResult,
    SignMakeUpService,
    SignScoreBonusService,
    get_service,
    register_service,
)

if TYPE_CHECKING:
    from sqlalchemy.engine import CursorResult

__plugin_meta__ = PluginMetadata(
    name="签到",
    description=(
        "群聊每日签到，每人每天一次，按已加载的插件发放决斗分数、"
        "随机道具与图片编辑 credits"
    ),
    usage=(
        "/sign：在本群签到（每人每天一次），按已加载的插件发放决斗分数、"
        "随机道具与图片编辑 credits；"
        "/sign.record：以合并转发查看自己的签到记录"
    ),
    type="application",
    supported_adapters={"~onebot.v11"},
)


class SignRecord(Model):
    """成员在单个群内的一次签到记录（每人每天最多一条）。"""

    __tablename__ = "gbp_sign_record"
    __table_args__ = (
        UniqueConstraint("group_id", "user_id", "date", name="uq_gbp_sign_record_day"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    """自增主键。"""

    group_id: Mapped[int] = mapped_column(Integer)
    """群号。"""

    user_id: Mapped[int] = mapped_column(Integer)
    """成员 QQ 号。"""

    date: Mapped[str] = mapped_column(String(10))
    """签到日期（本地时区 YYYY-MM-DD）。"""

    item_id: Mapped[str] = mapped_column(String(3), default="", server_default="")
    """本次签到获得的道具编号（抽取失败为空字符串）。"""


# 每次签到获得的决斗分数默认值
_DEFAULT_SCORE_GAIN = 1

# 每次签到发放的图片编辑 credits 默认值
_DEFAULT_CREDITS_GAIN = 30

# 当天已签到时重复签到的提示文案（内置，不经 env 配置）
_TEXT_DUPLICATE = "今天已经签到过了，明天再来吧。"


class Config(BaseModel):
    """签到插件配置。

    可在 `.env.{environment}` 文件中通过 `SIGN_*` 系列变量配置，
    缺失或为空时使用默认行为（每次签到 1 分、30 credits；文案内置）。
    """

    sign_score: int | None = None
    """每次签到获得的决斗分数（正整数），默认 1。"""

    sign_credits: int | None = None
    """每次签到发放的图片编辑 credits（正整数），默认 30。"""

    @field_validator("sign_score", "sign_credits", mode="before")
    @classmethod
    def invalid_int_as_none(cls, value: Any, info: ValidationInfo) -> Any:
        """将空字符串或无法解析为整数的值视为未配置，避免插件加载失败。"""
        if isinstance(value, str):
            if not value.strip():
                return None
            try:
                return int(value)
            except ValueError:
                logger.warning(
                    f"签到配置 {info.field_name}={value!r} 无法解析为整数，"
                    f"已视为未配置并使用默认值"
                )
                return None
        return value


plugin_config = get_plugin_config(Config)


def _score_gain_or_default(value: int | None) -> int:
    """返回每次签到获得的决斗分数，未配置或非正数时使用默认值。"""
    if value is None:
        return _DEFAULT_SCORE_GAIN
    if value < 1:
        logger.warning(
            f"签到配置 SIGN_SCORE={value} 无效（需为正整数），"
            f"已使用默认值 {_DEFAULT_SCORE_GAIN}"
        )
        return _DEFAULT_SCORE_GAIN
    return value


# 每次签到获得的决斗分数
_score_gain = _score_gain_or_default(plugin_config.sign_score)


def _credits_gain_or_default(value: int | None) -> int:
    """返回每次签到发放的图片编辑 credits，未配置或非正数时使用默认值。"""
    if value is None:
        return _DEFAULT_CREDITS_GAIN
    if value < 1:
        logger.warning(
            f"签到配置 SIGN_CREDITS={value} 无效（需为正整数），"
            f"已使用默认值 {_DEFAULT_CREDITS_GAIN}"
        )
        return _DEFAULT_CREDITS_GAIN
    return value


# 每次签到发放的图片编辑 credits
_credits_gain = _credits_gain_or_default(plugin_config.sign_credits)


class _SignMakeUpService(SignMakeUpService):
    """补签服务的实现：其他插件（如「补签卡」）经服务注册中心调用。

    记录写入与奖励发放复用签到本身的流程（见 _try_sign），不复制
    分数判定与道具抽取，因此补签获得的奖励总是以签到当刻的判定为准。
    """

    async def has_record(self, group_id: int, user_id: int, date: str) -> bool:
        """返回成员是否已有指定日期的签到记录。"""
        return await _has_record(group_id, user_id, date)

    async def make_up(
        self, group_id: int, user_id: int, name: str, date: str
    ) -> MakeUpResult:
        """为成员补上指定日期的签到并发放签到奖励（已签到时不算补签）。"""
        result = await _try_sign(group_id, user_id, name, date, makeup=True)
        return MakeUpResult(
            signed=result.signed,
            score_gain=result.score_gain,
            granted=result.granted,
            credits_gain=result.credits_gain,
        )


# 将补签能力注册为跨插件服务，供「补签卡」等道具为成员补上历史签到
register_service(SignMakeUpService, _SignMakeUpService())


def _current_date() -> str:
    """返回当前日期（本地时区，YYYY-MM-DD），用于判断当天是否已签到。

    以本地时区的自然日为准，0 点后视为新的一天。
    """
    return datetime.now(UTC).astimezone().date().isoformat()


def _sender_display_name(event: GroupMessageEvent) -> str:
    """返回发送者在群内的显示名（群昵称优先，否则 QQ 昵称）。"""
    card = (event.sender.card or "").strip()
    nickname = (event.sender.nickname or "").strip()
    return card or nickname or f"QQ {event.user_id}"


# 奖励发放阶段的异常（单个步骤失败时只记日志，不回滚已写入的签到记录）
_REWARD_ERRORS = (Exception,)


@dataclass(frozen=True)
class SignResult:
    """一次签到的结果（用于拼接文案与补签服务返回）。"""

    signed: bool
    """是否签到成功（当天已签到时为 False）。"""

    granted: GrantedItem | None
    """获得的随机道具（道具服务缺失/抽取失败时为 None）。"""

    score_gain: int
    """实际发放的决斗分数（分数服务缺失/发放失败时为 0）。"""

    credits_gain: int
    """实际发放的图片编辑 credits（服务缺失/发放失败时为 0）。"""

    item_available: bool
    """道具服务是否可用（用于区分“未加载道具插件”与“抽取失败”）。"""


def _reward_parts(result: SignResult) -> list[str]:
    """按实际发放的奖励拼接文案片段（缺失的依赖直接省略）。"""
    parts: list[str] = []
    if result.score_gain > 0:
        parts.append(f"决斗分数+{result.score_gain}")
    if result.granted is not None:
        parts.append(f"获得道具 {result.granted.item_id} {result.granted.item_name}")
    elif result.item_available:
        parts.append("道具抽取失败")
    if result.credits_gain > 0:
        parts.append(f"credits+{result.credits_gain}")
    return parts


async def _insert_record(group_id: int, user_id: int, date: str) -> bool:
    """写入 date 对应的签到记录，返回是否写入成功（已签到时返回 False）。

    唯一约束（群号、成员 QQ 号、日期）保证同日只有一条记录，并发签到
    时只有一个事件能插入成功，其余按"今天已签到"处理，不依赖进程内
    同步段。记录先以空道具编号写入，奖励发放后回填。
    """
    statement = (
        sqlite_insert(SignRecord)
        .values(group_id=group_id, user_id=user_id, date=date, item_id="")
        .on_conflict_do_nothing(
            index_elements=[SignRecord.group_id, SignRecord.user_id, SignRecord.date]
        )
    )
    async with get_session() as session, session.begin():
        result = await session.execute(statement)
    return bool(cast("CursorResult[Any]", result).rowcount)


async def _set_record_item(
    group_id: int, user_id: int, date: str, item_id: str
) -> None:
    """把 date 对应签到记录的道具编号回填为实际获得的道具编号。"""
    async with get_session() as session, session.begin():
        await session.execute(
            update(SignRecord)
            .where(
                SignRecord.group_id == group_id,
                SignRecord.user_id == user_id,
                SignRecord.date == date,
            )
            .values(item_id=item_id)
        )


async def _has_record(group_id: int, user_id: int, date: str) -> bool:
    """判断成员是否已有指定日期的签到记录（供补签等场景查询）。"""
    statement = (
        select(SignRecord.id)
        .where(
            SignRecord.group_id == group_id,
            SignRecord.user_id == user_id,
            SignRecord.date == date,
        )
        .limit(1)
    )
    async with get_session() as session:
        return await session.scalar(statement) is not None


async def _count_records(group_id: int, user_id: int) -> int:
    """返回成员在本群的累计签到次数。"""
    statement = (
        select(func.count())
        .select_from(SignRecord)
        .where(
            SignRecord.group_id == group_id,
            SignRecord.user_id == user_id,
        )
    )
    async with get_session() as session:
        return int(await session.scalar(statement) or 0)


async def _recent_records(group_id: int, user_id: int, limit: int) -> list[SignRecord]:
    """返回成员在本群最近的 limit 条签到记录（日期由近到远）。"""
    statement = (
        select(SignRecord)
        .where(
            SignRecord.group_id == group_id,
            SignRecord.user_id == user_id,
        )
        .order_by(SignRecord.date.desc(), SignRecord.id.desc())
        .limit(limit)
    )
    async with get_session() as session:
        return list((await session.scalars(statement)).all())


async def _grant_score(group_id: int, user_id: int, name: str, action: str) -> int:
    """发放决斗分数（分数服务可用时），返回实际发放的分数。"""
    gain = _score_gain
    bonus_service = get_service(SignScoreBonusService)
    if bonus_service is not None:
        try:
            gain += await bonus_service.extra_score(group_id, user_id)
        except _REWARD_ERRORS as exc:
            logger.error(f"签到分数加成的服务调用出错，本次按基础分数发放：{exc!r}")
    score_service = get_service(DuelScoreService)
    if score_service is None:
        return 0
    try:
        await score_service.add_score(group_id, user_id, name, gain)
    except _REWARD_ERRORS as exc:
        logger.error(
            f"群 {group_id} 成员 {user_id}（{name}）的{action}决斗分数发放失败，"
            f"记录已写入且不补发：{exc!r}"
        )
        return 0
    return gain


async def _grant_item(
    group_id: int, user_id: int, name: str, date: str, action: str
) -> tuple[GrantedItem | None, bool]:
    """发放随机道具（道具服务可用时），返回 (道具, 道具服务是否可用)。"""
    item_service = get_service(ItemService)
    if item_service is None:
        return None, False
    try:
        granted = await item_service.grant_sign_reward(group_id, user_id, name)
    except _REWARD_ERRORS as exc:
        logger.error(
            f"群 {group_id} 成员 {user_id}（{name}）的{action}道具发放失败，"
            f"记录已写入且不补发：{exc!r}"
        )
        return None, True
    if granted is not None:
        try:
            await _set_record_item(group_id, user_id, date, granted.item_id)
        except _REWARD_ERRORS as exc:
            logger.error(
                f"回填签到道具编号失败（群 {group_id}，成员 {user_id}）：{exc!r}"
            )
    return granted, True


async def _grant_credits(group_id: int, user_id: int, name: str, action: str) -> int:
    """发放图片编辑 credits（服务可用且配置为正时），返回实际发放数量。"""
    credits_service = get_service(ImageCreditsService)
    if credits_service is None or _credits_gain <= 0:
        return 0
    try:
        await credits_service.add_credits(group_id, user_id, _credits_gain)
    except _REWARD_ERRORS as exc:
        logger.error(
            f"群 {group_id} 成员 {user_id}（{name}）的{action} credits "
            f"发放失败，记录已写入且不补发：{exc!r}"
        )
        return 0
    return _credits_gain


async def _try_sign(
    group_id: int,
    user_id: int,
    name: str,
    date: str,
    *,
    makeup: bool = False,
) -> SignResult:
    """尝试为成员签到，返回本次签到结果。

    先写入 date 对应的签到记录（唯一约束判定是否重复签到）；写入成功
    后按各跨插件服务是否已注册发放奖励：决斗分数（基础分数与道具加成
    之和）、随机道具、图片编辑 credits。缺失的服务只跳过对应奖励；
    单个奖励发放失败只记日志，不影响其它奖励与已写入的记录。该日期
    已签到时不做任何修改，返回 signed=False。

    makeup 为 True 表示本次是补签（写入的是 date 指定的历史日期）：
    流程与签到完全一致，只影响日志文案——补签的奖励因此总以签到当刻
    的判定为准（见 SignMakeUpService）。
    """
    if not await _insert_record(group_id, user_id, date):
        return SignResult(
            signed=False,
            granted=None,
            score_gain=0,
            credits_gain=0,
            item_available=False,
        )
    action = "补签" if makeup else "签到"
    awarded = await _grant_score(group_id, user_id, name, action)
    granted, item_available = await _grant_item(group_id, user_id, name, date, action)
    credits_gain = await _grant_credits(group_id, user_id, name, action)

    result = SignResult(
        signed=True,
        granted=granted,
        score_gain=awarded,
        credits_gain=credits_gain,
        item_available=item_available,
    )
    try:
        total = await _count_records(group_id, user_id)
    except _REWARD_ERRORS as exc:
        logger.error(f"读取累计签到次数失败（群 {group_id}，成员 {user_id}）：{exc!r}")
        total = 0
    reward_text = "，".join(_reward_parts(result))
    logger.info(
        f"群 {group_id} 成员 {user_id}（{name}）{action}成功"
        f"（累计 {total} 次）" + (f"，{reward_text}" if reward_text else "")
    )
    return result


async def _send_text(
    bot: Bot, group_id: int, text: str, reply_to: int | None = None
) -> None:
    """向群聊发送文本消息，作为纯文本段构造以避免文案被解析为 CQ 码。"""
    segments: list[MessageSegment] = []
    if reply_to is not None:
        segments.append(MessageSegment.reply(reply_to))
    segments.append(MessageSegment.text(text))
    try:
        await bot.call_api(
            "send_group_msg", group_id=group_id, message=Message(segments)
        )
    except (ActionFailed, NetworkError) as exc:
        logger.warning(f"发送签到消息失败（群 {group_id}）：{exc}")


# /sign 命令：仅限群聊使用
sign_cmd = on_command("sign", rule=is_type(GroupMessageEvent))


@sign_cmd.handle()
async def handle_sign(bot: Bot, event: GroupMessageEvent) -> None:
    """处理 /sign 命令：每日签到，按已加载的插件发放奖励。"""
    name = _sender_display_name(event)
    # 当天唯一性由记录的唯一约束保证：并发签到只有一个事件能写入记录
    result = await _try_sign(event.group_id, event.user_id, name, _current_date())
    if not result.signed:
        logger.debug(f"群 {event.group_id} 成员 {event.user_id} 今天已签到，跳过")
        await _send_text(
            bot, event.group_id, _TEXT_DUPLICATE, reply_to=event.message_id
        )
        return
    parts = _reward_parts(result)
    text = "签到成功！" + ("，".join(parts) + "。" if parts else "")
    await _send_text(bot, event.group_id, text, reply_to=event.message_id)
    if result.granted is not None:
        item_service = get_service(ItemService)
        if item_service is not None:
            # 先发送签到文案，再由道具服务处理黑色诅咒的信息播报与自动使用
            await item_service.handle_acquisition(
                bot, event.group_id, event.user_id, name, result.granted
            )


# 签到记录的合并转发节点名与超长记录的分页参数
_RECORD_NODE_NAME = "签到记录"

# 单个节点最多展示的记录条数（避免单条文本过长）
_RECORD_PAGE_SIZE = 20

# 最多展示的最近记录条数，更早的记录只计入累计次数
_RECORD_DISPLAY_LIMIT = 200

# 没有签到记录时的提示文案
_RECORD_EMPTY = "{name} 在本群还没有签到记录，发送 /sign 即可签到。"


def _record_line(record: SignRecord) -> str:
    """返回一条签到记录的展示文本：日期与本次获得的道具编号。"""
    if not record.item_id:
        return f"{record.date} 未获得道具"
    return f"{record.date} 获得道具 {record.item_id}"


def _record_nodes(name: str, total: int, records: list[SignRecord]) -> list[str]:
    """生成签到记录的合并转发节点文本：首条为汇总，其余按页分条。"""
    lines = [f"{name} 在本群的签到记录：累计签到 {total} 次。"]
    if records:
        lines.append(f"最近签到 {records[0].date}。")
    if total > len(records):
        lines.append(f"记录较多，以下仅显示最近 {len(records)} 次。")
    body = [_record_line(record) for record in records]
    return ["\n".join(lines)] + [
        "\n".join(body[index : index + _RECORD_PAGE_SIZE])
        for index in range(0, len(body), _RECORD_PAGE_SIZE)
    ]


# /sign.record 命令：仅限群聊使用
sign_record_cmd = on_command("sign.record", rule=is_type(GroupMessageEvent))


@sign_record_cmd.handle()
async def handle_sign_record(bot: Bot, event: GroupMessageEvent) -> None:
    """处理 /sign.record 命令：以合并转发发送自己的签到记录。"""
    name = _sender_display_name(event)
    total = await _count_records(event.group_id, event.user_id)
    if total < 1:
        await _send_text(
            bot,
            event.group_id,
            _RECORD_EMPTY.format(name=name),
            reply_to=event.message_id,
        )
        return
    records = await _recent_records(
        event.group_id, event.user_id, _RECORD_DISPLAY_LIMIT
    )
    await send_group_forward(
        bot,
        event.group_id,
        _record_nodes(name, total, records),
        node_name=_RECORD_NODE_NAME,
        label="签到记录",
    )


logger.info(
    f"签到已启用，基础决斗分数+{_score_gain}、图片编辑 credits+{_credits_gain}；"
    "决斗、道具、图片编辑奖励按对应插件是否加载发放"
)
