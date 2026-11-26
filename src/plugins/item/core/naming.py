"""状态驱动的群昵称改写：让 Bot 群消息中的成员称呼按状态替换。

道具模块在导入期声明“哪个状态键让持有者的显示名换成什么”（见
add_name_rule），本模块经 Bot.on_calling_api 钩子改写发往群聊的文本
（send_msg / send_group_msg / send_group_forward_msg）。候选显示名在
登记状态时快照保存于状态附加数据的 names 字段（见 name_variants），
状态持续期间成员修改群昵称属于未覆盖的边界情况。

多个规则同时命中时按优先级决定称呼：高优先级的替换覆盖低优先级的同一条
文案，同优先级按注册顺序（与诅咒拦截器一致，道具模块一般传入自身品质）。
每条消息只做一次替换扫描（候选名长名在前），替换结果不会再被其它候选名
匹配。
"""

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from nonebot.adapters import Bot as BaseBot
from nonebot.adapters.onebot.v11 import Bot, Message, MessageSegment

from src.plugins._shared.onebot import truncate_name
from src.plugins.item.core.definition import Quality
from src.plugins.item.core.registry import state_version
from src.plugins.item.core.states import list_state_holders
from src.plugins.item.storage.states import ItemState

NAMES_KEY = "names"
"""状态附加数据中保存候选显示名列表的键（由 name_variants 生成）。"""

# 需要按状态改写文本的发送接口：群消息与群合并转发；
# 私聊消息不涉及群昵称，无需处理
_REWRITE_APIS = frozenset({"send_msg", "send_group_msg", "send_group_forward_msg"})

# 缓存条目上限：群数很多时整体清空重建，避免无限增长
_GROUP_CACHE_LIMIT = 256

NameResolver = Callable[[ItemState], str | None]
"""由一条状态得出替换文案；返回 None 或空字符串表示不改写称呼。"""


def name_variants(name: str) -> list[str]:
    """返回成员显示名的替换候选：原名与常规截断形式（去重）。

    Bot 消息中既可能出现截断后的显示名（大多数插件），也可能出现
    完整原名（如签到消息），两种形式都作为候选保存。
    """
    stripped = name.strip()
    if not stripped:
        return []
    return list(dict.fromkeys((stripped, truncate_name(stripped))))


@dataclass(frozen=True)
class _NameRule:
    """一条称呼改写规则：状态键、替换文案（固定或按状态计算）与优先级。"""

    state_key: str
    replacement: str | NameResolver
    priority: int


# 已注册的规则（按优先级升序；同一显示名由后出现的高优先级规则覆盖）
_name_rules: list[_NameRule] = []


def add_name_rule(
    state_key: str, replacement: str | NameResolver, *, priority: int = Quality.GRAY
) -> None:
    """注册一条称呼改写规则（同一状态键以最后一次注册为准）。

    replacement 为固定文案或由状态计算文案的函数（如从附加数据取新
    名称）；priority 数值越大越优先（同优先级按注册顺序），与诅咒拦截器
    的语义一致，道具模块一般传入自身道具的品质。同一状态键只应由产生
    该状态的道具声明；重复注册（如测试中重导道具模块）覆盖旧规则，
    保证导入结果确定。
    """
    rule = _NameRule(state_key, replacement, priority)
    replaced = False
    for index, existing in enumerate(_name_rules):
        if existing.state_key == state_key:
            _name_rules[index] = rule
            replaced = True
            break
    if not replaced:
        _name_rules.append(rule)
    # sort 稳定：同优先级保持注册顺序；收集时后出现的高优先级规则覆盖前者
    _name_rules.sort(key=lambda rule: rule.priority)


def _resolve(rule: _NameRule, state: ItemState) -> str | None:
    """返回规则对一条状态的替换文案（固定文案或按其计算）。"""
    if isinstance(rule.replacement, str):
        return rule.replacement
    return rule.replacement(state)


@dataclass(frozen=True)
class _GroupRewriter:
    """一次群内显示名改写的快照：候选名正则与各自的替换文案。"""

    pattern: re.Pattern[str]
    """候选显示名的替换正则（长名在前，一次扫描完成）。"""

    replacements: dict[str, str]
    """候选显示名 -> 替换文案。"""

    def rewrite(self, text: str) -> str:
        """返回替换后的文本（替换结果不会再被其它候选名匹配）。"""
        return self.pattern.sub(lambda match: self.replacements[match.group(0)], text)


# 群昵称改写快照的缓存：群号 -> (状态变更序号, 缓存到期时刻, 改写快照)；
# 无持有者时改写快照为 None（发送热路径直接返回）。状态未变化也没有状态
# 到期时直接复用，无需遍历群内全部成员状态
_group_rewriters: dict[int, tuple[int, float, _GroupRewriter | None]] = {}


def _as_group_id(value: Any) -> int | None:
    """把发送参数中的群号转换为 int，缺失或无效时返回 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


async def _collect_group_names(group_id: int) -> tuple[dict[str, str], float]:
    """返回群内状态持有者的显示名 -> 替换文案映射与最早过期时刻。

    按规则优先级从低到高收集，同一显示名被高优先级的规则覆盖；没有
    到期状态时最早过期时刻为无穷大。
    """
    replacements: dict[str, str] = {}
    deadline = float("inf")
    for rule in _name_rules:
        for _, state in await list_state_holders(group_id, rule.state_key):
            if state.expires_at is not None:
                deadline = min(deadline, state.expires_at)
            replacement = _resolve(rule, state)
            if not replacement:
                continue
            raw = state.data.get(NAMES_KEY)
            if not isinstance(raw, list):
                continue
            for name in raw:
                if isinstance(name, str) and name:
                    replacements[name] = replacement
    return replacements, deadline


async def _group_rewriter(group_id: int) -> _GroupRewriter | None:
    """返回群内显示名的改写快照，没有状态持有者时返回 None。

    结果按状态变更序号与最早过期时刻缓存：状态未变化且没有状态过期
    时直接复用上次的快照，发送热路径不再遍历群内全部成员状态。
    状态新增/移除/清理后序号变化（见 core/registry.py 的 state_version），
    缓存自动失效重建。
    """
    now = time.time()
    version = state_version()
    cached = _group_rewriters.get(group_id)
    if cached is not None and cached[0] == version and now < cached[1]:
        return cached[2]
    replacements, deadline = await _collect_group_names(group_id)
    rewriter = None
    if replacements:
        names = sorted(replacements, key=len, reverse=True)
        rewriter = _GroupRewriter(
            pattern=re.compile("|".join(re.escape(name) for name in names)),
            replacements=replacements,
        )
    if len(_group_rewriters) >= _GROUP_CACHE_LIMIT:
        _group_rewriters.clear()
    _group_rewriters[group_id] = (version, deadline, rewriter)
    return rewriter


def _rewrite_text(text: str, rewriter: _GroupRewriter | None) -> str:
    """把文本中出现的状态持有者显示名替换为对应文案。

    rewriter 为 None 时原样返回。
    """
    if rewriter is None:
        return text
    return rewriter.rewrite(text)


def _rewritten_message(
    message: Message, rewriter: _GroupRewriter | None
) -> Message | None:
    """返回文本段替换后的新消息；没有发生替换时返回 None。"""
    segments: list[MessageSegment] = []
    changed = False
    for segment in message:
        text = segment.data.get("text")
        if segment.type == "text" and isinstance(text, str):
            replaced = _rewrite_text(text, rewriter)
            if replaced != text:
                segments.append(MessageSegment.text(replaced))
                changed = True
                continue
        segments.append(segment)
    if not changed:
        return None
    return Message(segments)


async def _rewrite_send_data(data: dict[str, Any]) -> None:
    """改写一次群发送调用参数中的文本（send_msg / send_group_msg）。

    message 参数为 Message 时以替换后的新消息覆盖、为纯文本字符串
    时直接覆盖；参数缺失、私聊调用或未发生替换时不改动。
    """
    group_id = _as_group_id(data.get("group_id"))
    if group_id is None:
        return
    rewriter = await _group_rewriter(group_id)
    if rewriter is None:
        return
    message = data.get("message")
    if isinstance(message, Message):
        rewritten = _rewritten_message(message, rewriter)
        if rewritten is not None:
            data["message"] = rewritten
    elif isinstance(message, str):
        replaced = _rewrite_text(message, rewriter)
        if replaced != message:
            data["message"] = replaced


def _rewrite_content_segments(
    content: list[Any], rewriter: _GroupRewriter | None
) -> None:
    """就地改写合并转发节点内容（消息段列表）中的文本段。"""
    for segment in content:
        if not isinstance(segment, dict) or segment.get("type") != "text":
            continue
        segment_data = segment.get("data")
        if not isinstance(segment_data, dict):
            continue
        text = segment_data.get("text")
        if isinstance(text, str):
            segment_data["text"] = _rewrite_text(text, rewriter)


async def _rewrite_forward_data(data: dict[str, Any]) -> None:
    """改写一次群合并转发调用参数中各节点的文本段。

    节点结构为本次调用新构造（见 _shared/onebot/ 的
    send_group_forward 与帮助插件），就地改写不会有副作用；
    结构异常时跳过对应节点。
    """
    group_id = _as_group_id(data.get("group_id"))
    if group_id is None:
        return
    rewriter = await _group_rewriter(group_id)
    if rewriter is None:
        return
    messages = data.get("messages")
    if not isinstance(messages, list):
        return
    for node in messages:
        if not isinstance(node, dict):
            continue
        node_data = node.get("data")
        if not isinstance(node_data, dict):
            continue
        content = node_data.get("content")
        if isinstance(content, str):
            node_data["content"] = _rewrite_text(content, rewriter)
        elif isinstance(content, list):
            _rewrite_content_segments(content, rewriter)


@Bot.on_calling_api
async def _rewrite_outgoing(_bot: BaseBot, api: str, data: dict[str, Any]) -> None:
    """发送群消息前把文本中状态持有者的显示名替换为对应称呼。

    钩子为异步签名，实际只做同步的文本替换：拦截全部群发送接口的
    参数字典并就地改写，对其它接口与调用无影响。
    """
    if api not in _REWRITE_APIS:
        return
    if api == "send_group_forward_msg":
        await _rewrite_forward_data(data)
    else:
        await _rewrite_send_data(data)
