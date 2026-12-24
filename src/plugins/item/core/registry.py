"""道具注册表：定义校验、注册与查询。

道具模块在导入期调用 register_item 注册道具；新增道具模块（文件或以 __init__.py
为入口的子包）由 items/__init__.py 自动发现导入，无需修改本模块。发现开发错误时
抛出 ValueError，由加载器记录 warning 并忽略该道具，不影响其它道具与整个插件包
的加载。

状态的声明与注册见 core/state_spec.py（StateSpec 注册表）；道具的状态
显示名（state_label）与状态变更序号（state_version）也由该模块提供。
"""

from nonebot import logger

from src.plugins.item.core.definition import (
    ItemDefinition,
    ItemKind,
    ItemTag,
    Quality,
    quality_label,
)
from src.plugins.item.core.state_defs import DurabilityData
from src.plugins.item.core.state_spec import StateSpec, register_state

# 已注册的道具：编号 -> 定义（注册顺序即道具模块导入顺序）
_ITEMS: dict[str, ItemDefinition] = {}

# 道具编号的位数（三位数字字符串）
_ITEM_ID_LENGTH = 3


def is_item_id(value: str) -> bool:
    """判断是否为合法的道具编号（三位 ASCII 数字字符串）。"""
    return len(value) == _ITEM_ID_LENGTH and value.isascii() and value.isdigit()


def _register_durability_state(definition: ItemDefinition) -> None:
    """为耐久型道具自动注册耐久状态声明（<道具编号>.durability）。"""
    behavior = definition.behavior
    if behavior is None or not behavior.durable:
        return
    register_state(
        StateSpec(
            key=f"{definition.item_id}.durability",
            item_id=definition.item_id,
            label=None,
            data_model=DurabilityData,
        )
    )


def register_item(definition: ItemDefinition) -> ItemDefinition:
    """注册一件道具并返回注册后的定义。

    注册在道具模块导入期执行，发现开发错误时抛出 ValueError：由
    items 加载器记录 warning 并忽略该道具，不影响其它道具与整个
    插件包的加载。校验规则：

    - 编号必须为三位数字字符串（000~999）且不允许留空；编号由道具
      开发时指定（设计未指定时应从 100 起向上寻找可用编号并写入代码，
      000~099 保留给强大/特殊的道具）
    - 编号不得与已注册道具重复
    - 品质为黑色诅咒与分类为诅咒型必须同时成立（互为充要条件）；
      非黑色诅咒道具未声明 kind 时无法派生分类，同样视为开发错误

    行为块声明为耐久型（behavior.durable 为 True）时，同时自动注册该道具
    的耐久状态声明 `<道具编号>.durability`。
    """
    if not definition.item_id:
        message = "道具编号不能留空，请在道具开发时指定编号"
        raise ValueError(message)
    if not is_item_id(definition.item_id):
        message = (
            f"道具编号必须为三位数字字符串（000~999），收到：{definition.item_id!r}"
        )
        raise ValueError(message)
    if definition.item_id in _ITEMS:
        message = (
            f"道具编号 {definition.item_id} 已被道具"
            f"「{_ITEMS[definition.item_id].name}」占用"
        )
        raise ValueError(message)
    kind = definition.resolved_kind
    if (definition.quality is Quality.BLACK_CURSE) != (kind is ItemKind.CURSE):
        message = (
            f"道具 {definition.item_id} 的品质与分类不一致：黑色诅咒品质与诅咒型"
            "分类必须同时出现"
        )
        raise ValueError(message)
    _register_durability_state(definition)
    _ITEMS[definition.item_id] = definition
    logger.info(
        f"道具已注册：{definition.label}（{quality_label(definition.quality)}、"
        f"{kind.value}）"
    )
    return definition


def register_items(*definitions: ItemDefinition) -> None:
    """按顺序批量注册多件道具（等价于逐件调用 register_item）。

    供成组道具（同一模块内的多件相似道具）用一条语句注册；任一件
    注册失败时抛出 ValueError，由 items 加载器记 warning 并忽略整个
    模块（与逐件注册的失败语义一致）。
    """
    for definition in definitions:
        register_item(definition)


def get_item(item_id: str) -> ItemDefinition | None:
    """按编号查询道具定义，未注册时返回 None。"""
    return _ITEMS.get(item_id)


def iter_items() -> list[ItemDefinition]:
    """返回全部已注册道具（按编号升序）。"""
    return [_ITEMS[item_id] for item_id in sorted(_ITEMS)]


def has_tag(item_id: str, tag: ItemTag) -> bool:
    """判断道具是否带指定功能标签（未注册的编号返回 False）。"""
    definition = _ITEMS.get(item_id)
    return definition is not None and tag in definition.tags


def items_with_tag(tag: ItemTag) -> frozenset[str]:
    """返回带指定功能标签的全部道具编号（未声明该标签时为空集）。

    由注册表实时汇总，新增道具只需在定义中声明标签即可被其它道具看见；
    道具数量有限，查询开销可忽略。
    """
    return frozenset(
        item_id for item_id, definition in _ITEMS.items() if tag in definition.tags
    )
