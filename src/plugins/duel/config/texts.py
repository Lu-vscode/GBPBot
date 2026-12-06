"""猜拳决斗插件的文案目录。

决斗的用户可见文案（发起、接受/拒绝、胜负、平局与超时提示）全部以常量
形式内置在本模块，不通过环境变量配置；用法与边界情况提示（同样不支持
配置）也在此集中定义。全部文案统一经 text() 取出。
"""

from typing import Any

from src.plugins.duel.config.values import MAX_MULTIPLIER

# 决斗过程文案：键 -> 文案。占位符 {multiplier} 为点数，双方昵称分别为
# {challenger}、{accepter}、{rejecter}、{opponent}、{winner}、{loser}、
# {player_a}、{player_b}
_TEXTS = {
    "self": "不能向自己发起决斗。",
    "bot": "不能向BOT发起决斗。",
    "accepted": (
        "{accepter} 已接受 {challenger} 的决斗邀请（×{multiplier}）。"
        "\n请双方发送猜拳表情。"
    ),
    "challenged": "{challenger} 向 {opponent} 发起决斗（×{multiplier}）。",
    "rejected": "{rejecter} 已拒绝 {challenger} 的决斗邀请（×{multiplier}）。",
    "not_challenged": "{challenger} 未向你发起决斗。",
    "win": (
        "{winner} 在与 {loser} 的决斗（×{multiplier}）中获胜。"
        "\n{winner} 的分数+{multiplier}，{loser} 的分数-{multiplier}。"
        "\n决斗结束。"
    ),
    "draw": (
        "{player_a} 与 {player_b} 的决斗（×{multiplier}）平局。"
        "\n双方分数不变。决斗结束。"
    ),
    "timeout": "{player_a} 与 {player_b} 的决斗（×{multiplier}）超时结束。",
}

# /duel 的用法提示（点数上限可配置，需在解析配置后构建）
USAGE_DUEL = (
    "请 @ 要发起决斗的群成员，用法：/duel @群成员 [数值]（如 /duel 2 @群成员），"
    f"数值需为不超过 {MAX_MULTIPLIER} 的正整数，默认为 1"
)

# 文档未定义的边界情况文案（用法与错误提示），不支持配置
USAGE_ACCEPT = "请 @ 发起决斗的群成员，用法：/duel.accept @群成员"
USAGE_REJECT = "请 @ 发起决斗的群成员，用法：/duel.reject @群成员"
USAGE_RANK = (
    "参数无法识别，用法：/duel.rank (high|h (<条数>)) (low|l (<条数>))，"
    "条数需为正整数且默认为 10"
)
USAGE_SCORE = "参数无法识别，用法：/duel.score"
USAGE_STATUS = "参数无法识别，用法：/duel.status"
STATUS_ALL_DENIED = "查看本群全部决斗状态仅超级用户可用。"
SCORE_SUM_DENIED = "查看本群决斗分数总和仅超级用户可用。"
PAIR_ACTIVE = "你们之间已有一场进行中的决斗，请等待该决斗结束或超时后再发起。"
PROVOKED_ALREADY_STARTED = "你与 {challenger} 的决斗已经开始了，无需再接受。"
PROVOKED_CANNOT_REJECT = "你与 {challenger} 的决斗已经开始了，无法再拒绝。"
RANK_TITLE_HIGH = "决斗高分榜"
RANK_TITLE_LOW = "决斗低分榜"
RANK_EMPTY = "（暂无）"
# 排行榜合并转发中节点显示的发送者名称
RANK_NODE_NAME = "决斗分数排行榜"
# 决斗发起次数达到每小时上限时的提示文案，
# 占位符 {limit} 每小时上限次数、{minutes} 预计等待分钟数
LIMIT_REACHED = (
    "本小时的决斗发起次数已达上限（全部群聊合计每小时最多 {limit} 次），"
    "请约 {minutes} 分钟后重试。"
)


def text(key: str, **kwargs: Any) -> str:
    """取出内置文案并填充占位符。"""
    return _TEXTS[key].format(**kwargs)
