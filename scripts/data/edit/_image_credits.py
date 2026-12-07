"""图片编辑 credits 数据（表 gbp_image_credit）的读取、校验与修改命令。

数据由图片编辑插件写入（对应 src/plugins/image/storage/models.py 的
ImageCredit）：主键为 (群号, 成员 QQ 号)，credits 为非负整数。本模块
直接读写数据库，不导入插件代码；插件侧表结构变更时必须同步维护表名、
列名与 docstring。

`add` 按成员逐个增减；`add-batch` 以群内有签到记录的成员为增减范围
（成员由 _signs 的签到表筛出），支持签到天数、签到日期区间与排除名单
等额外筛选条件，扣减时跳过 credits 不足的成员。
"""

import argparse
import sqlite3
from collections.abc import Callable
from typing import Any

from . import _pipeline, _signs

TABLE = "gbp_image_credit"
LABEL = "图片 credits 数据"

# 批量增减预览时最多逐行展示的成员数（其余用汇总行收尾）
_BATCH_PREVIEW_LIMIT = 50


def _credits_map(conn: sqlite3.Connection, group_id: int) -> dict[int, int]:
    """读取群内成员的 credits（没有记录的成员不在字典中）。"""
    rows = conn.execute(
        f"SELECT user_id, credits FROM {TABLE} WHERE group_id = ?", (group_id,)
    ).fetchall()
    return {int(row["user_id"]): int(row["credits"]) for row in rows}


def _batch_targets(
    rows: list[sqlite3.Row], current: dict[int, int], delta: int
) -> tuple[list[tuple[int, int, int]], list[int]]:
    """把候选成员换算为（成员, 现值, 目标值），返回（可执行目标, 跳过名单）。

    扣减后结果为负的成员不参与本次修改（跳过并报告）。
    """
    targets: list[tuple[int, int, int]] = []
    skipped: list[int] = []
    for row in rows:
        user_id = int(row["user_id"])
        old = current.get(user_id, 0)
        new = old + delta
        if new < 0:
            skipped.append(user_id)
            continue
        targets.append((user_id, old, new))
    return targets, skipped


def _skipped_text(skipped: list[int], amount: int) -> str:
    """被跳过成员（扣减后为负）的说明行。"""
    shown = "、".join(str(user_id) for user_id in skipped[:_BATCH_PREVIEW_LIMIT])
    suffix = " 等" if len(skipped) > _BATCH_PREVIEW_LIMIT else ""
    return f"其中 {len(skipped)} 名成员 credits 不足 {amount}，已跳过：{shown}{suffix}"


def validate(conn: sqlite3.Connection) -> list[str]:
    """校验表内记录，返回问题列表（均为需要人工修正的异常数据）。"""
    issues: list[str] = []
    rows = conn.execute(f"SELECT group_id, user_id, credits FROM {TABLE}").fetchall()
    for row in rows:
        group_id, user_id = row["group_id"], row["user_id"]
        if not isinstance(group_id, int) or not isinstance(user_id, int):
            issues.append(f"群号/QQ 号不是整数：{group_id!r} / {user_id!r}")
            continue
        if group_id <= 0 or user_id <= 0:
            issues.append(f"群号/QQ 号无效：{group_id} / {user_id}")
            continue
        value = row["credits"]
        if isinstance(value, bool) or not isinstance(value, int):
            issues.append(
                f"群 {group_id} 成员 {user_id} 的 credits 不是整数：{value!r}"
            )
        elif value < 0:
            issues.append(f"群 {group_id} 成员 {user_id} 的 credits 为负数：{value}")
    return issues


def summary(conn: sqlite3.Connection) -> str:
    """verify 命令的摘要文本。"""
    row = conn.execute(
        f"SELECT COUNT(DISTINCT group_id), COUNT(*), COALESCE(SUM(credits), 0)"
        f" FROM {TABLE}"
    ).fetchone()
    return f"{int(row[0])} 个群、{int(row[1])} 名成员、共 {int(row[2])} credits"


def _as_int(text: str, label: str) -> int:
    """把命令行给出的群号/QQ 号转为正整数（无效时报错拒绝）。"""
    value = text.strip()
    if not value.isdigit() or int(value) <= 0:
        message = f"{label}必须为正整数：{text!r}"
        raise _pipeline.SafetyError(message)
    return int(value)


def _connect(ctx: _pipeline.Context) -> sqlite3.Connection:
    """打开数据库（只确认 credits 表存在）。"""
    return _pipeline.connect_db(ctx, [TABLE])


def _fetch(ctx: _pipeline.Context, group_id: int, user_id: int) -> sqlite3.Row | None:
    """读取某成员的 credits 记录（不存在时返回 None）。"""
    conn = _connect(ctx)
    try:
        return conn.execute(
            f"SELECT credits FROM {TABLE} WHERE group_id = ? AND user_id = ?",
            (group_id, user_id),
        ).fetchone()
    finally:
        conn.close()


def _record_text(row: sqlite3.Row) -> str:
    """成员记录的展示文本。"""
    return f"credits {int(row['credits'])}"


def _execute(
    ctx: _pipeline.Context,
    changes: list[str],
    apply: Callable[[sqlite3.Connection], None],
) -> None:
    """把 credits 表的修改交给公共管线（门禁、备份、单事务）。"""
    _pipeline.execute_change(
        ctx,
        _pipeline.DbChangePlan(label=LABEL, changes=changes, apply=apply),
        tables=[TABLE],
    )


def run_get(ctx: _pipeline.Context, args: argparse.Namespace) -> int:
    """查看某成员的 credits。"""
    group_id = _as_int(args.group, "群号")
    user_id = _as_int(args.user, "QQ 号")
    row = _fetch(ctx, group_id, user_id)
    if row is None:
        print(f"群 {args.group} 成员 {args.user} 没有 credits 记录（视为 0）。")
        return 0
    print(f"群 {args.group} 成员 {args.user}：{_record_text(row)}")
    return 0


def _list_group(ctx: _pipeline.Context, group_text: str) -> int:
    """按 credits 降序列出某群成员。"""
    group_id = _as_int(group_text, "群号")
    conn = _connect(ctx)
    try:
        rows = conn.execute(
            f"SELECT user_id, credits FROM {TABLE}"
            " WHERE group_id = ? ORDER BY credits DESC, user_id ASC",
            (group_id,),
        ).fetchall()
    finally:
        conn.close()
    if not rows:
        print(f"群 {group_text} 没有 credits 记录。")
        return 0
    print(f"群 {group_text} 共 {len(rows)} 名成员记录（按 credits 降序）：")
    for rank, row in enumerate(rows, start=1):
        print(f"  {rank:>3}. {row['user_id']}  {int(row['credits']):>7}")
    return 0


def run_list(ctx: _pipeline.Context, args: argparse.Namespace) -> int:
    """列出 credits：-g 指定群时按 credits 降序，否则列出全部群及汇总。"""
    if args.group:
        return _list_group(ctx, args.group)
    conn = _connect(ctx)
    try:
        rows = conn.execute(
            f"SELECT group_id, COUNT(*), COALESCE(SUM(credits), 0) FROM {TABLE}"
            " GROUP BY group_id ORDER BY group_id"
        ).fetchall()
    finally:
        conn.close()
    if not rows:
        print("没有 credits 记录。")
        return 0
    print(f"共 {len(rows)} 个群：")
    for row in rows:
        print(f"  {row['group_id']}：{int(row[1])} 名成员，共 {int(row[2])} credits")
    return 0


def run_add(ctx: _pipeline.Context, args: argparse.Namespace) -> int:
    """增减 credits（结果不能为负；成员不存在时以增减量为初始值新建）。"""
    group_id = _as_int(args.group, "群号")
    user_id = _as_int(args.user, "QQ 号")
    row = _fetch(ctx, group_id, user_id)
    old = 0 if row is None else int(row["credits"])
    new = old + args.delta
    if new < 0:
        message = (
            f"成员 {args.user} 当前只有 {old} credits，"
            f"不能扣除 {-args.delta}（结果为负）"
        )
        raise _pipeline.SafetyError(message)
    if new == old:
        print("没有需要修改的内容（数据与目标值一致）。")
        return 0
    changes = [f"成员 {args.user} credits：{old} -> {new}（{args.delta:+d}）"]

    def apply(conn: sqlite3.Connection) -> None:
        conn.execute(
            f"INSERT INTO {TABLE} (group_id, user_id, credits) VALUES (?, ?, ?)"
            " ON CONFLICT (group_id, user_id) DO UPDATE SET"
            " credits = excluded.credits",
            (group_id, user_id, new),
        )

    _execute(ctx, changes, apply)
    return 0


def run_add_batch(ctx: _pipeline.Context, args: argparse.Namespace) -> int:
    """给群内有签到记录的成员批量增减 credits（可额外筛选成员）。"""
    group_id = _as_int(args.group, "群号")
    if args.delta == 0:
        message = "增减量不能为 0（正数增加、负数扣减）。"
        raise _pipeline.SafetyError(message)
    filters = _signs.filter_from_args(args)
    excluded = {_as_int(text, "排除的 QQ 号") for text in args.exclude}

    conn = _pipeline.connect_db(ctx, [TABLE, _signs.TABLE])
    try:
        rows = _signs.select_members(conn, group_id, filters)
        current = _credits_map(conn, group_id)
        signed_total = len(_signs.select_members(conn, group_id))
    finally:
        conn.close()
    if excluded:
        rows = [row for row in rows if int(row["user_id"]) not in excluded]

    if not rows:
        if not signed_total:
            print(f"群 {args.group} 没有签到记录，没有成员可增减。")
        else:
            print(
                f"群 {args.group} 有 {signed_total} 名成员有签到记录，"
                "但没有成员符合当前筛选条件。"
            )
        return 0

    targets, skipped = _batch_targets(rows, current, args.delta)
    if not targets:
        print(
            f"群 {args.group} 中符合筛选的 {len(rows)} 名成员 credits 都不足"
            f" {abs(args.delta)}，没有成员可扣减。"
        )
        return 0

    changes = [
        f"群 {args.group} 中符合筛选的 {len(targets)} 名成员"
        f"各增减 credits {args.delta:+d}"
    ]
    for user_id, old, new in targets[:_BATCH_PREVIEW_LIMIT]:
        changes.append(f"成员 {user_id} credits：{old} -> {new}（{args.delta:+d}）")
    if len(targets) > _BATCH_PREVIEW_LIMIT:
        rest = len(targets) - _BATCH_PREVIEW_LIMIT
        changes.append(f"……其余 {rest} 名成员同样各 {args.delta:+d}（略）")
    if skipped:
        changes.append(_skipped_text(skipped, abs(args.delta)))

    def apply(conn: sqlite3.Connection) -> None:
        conn.executemany(
            f"INSERT INTO {TABLE} (group_id, user_id, credits) VALUES (?, ?, ?)"
            " ON CONFLICT (group_id, user_id) DO UPDATE SET"
            " credits = excluded.credits",
            [(group_id, user_id, new) for user_id, _, new in targets],
        )

    _execute(ctx, changes, apply)
    return 0


def run_set(ctx: _pipeline.Context, args: argparse.Namespace) -> int:
    """直接设定 credits（成员不存在时新建）。"""
    group_id = _as_int(args.group, "群号")
    user_id = _as_int(args.user, "QQ 号")
    if args.credits < 0:
        message = f"credits 不能为负数：{args.credits}"
        raise _pipeline.SafetyError(message)
    row = _fetch(ctx, group_id, user_id)
    old = 0 if row is None else int(row["credits"])
    if old == args.credits:
        print("没有需要修改的内容（数据与目标值一致）。")
        return 0
    changes = [f"成员 {args.user} credits：{old} -> {args.credits}"]

    def apply(conn: sqlite3.Connection) -> None:
        conn.execute(
            f"INSERT INTO {TABLE} (group_id, user_id, credits) VALUES (?, ?, ?)"
            " ON CONFLICT (group_id, user_id) DO UPDATE SET"
            " credits = excluded.credits",
            (group_id, user_id, args.credits),
        )

    _execute(ctx, changes, apply)
    return 0


def run_del(ctx: _pipeline.Context, args: argparse.Namespace) -> int:
    """删除某成员的 credits 记录。"""
    group_id = _as_int(args.group, "群号")
    user_id = _as_int(args.user, "QQ 号")
    row = _fetch(ctx, group_id, user_id)
    if row is None:
        message = f"群 {args.group} 中找不到成员 {args.user} 的 credits 记录。"
        raise _pipeline.SafetyError(message)
    changes = [f"删除成员 {args.user} 的 credits 记录（原 {_record_text(row)}）"]

    def apply(conn: sqlite3.Connection) -> None:
        conn.execute(
            f"DELETE FROM {TABLE} WHERE group_id = ? AND user_id = ?",
            (group_id, user_id),
        )

    _execute(ctx, changes, apply)
    return 0


def register(subparsers: Any) -> None:
    """注册 credits 子命令。"""
    parser = subparsers.add_parser("credits", help=f"图片 credits（{TABLE}）")
    _pipeline.add_global_options(parser, suppressed=True)
    verbs = parser.add_subparsers(dest="verb", required=True, metavar="<子命令>")

    get_parser = verbs.add_parser("get", help="查看某成员 credits")
    _pipeline.add_global_options(get_parser, suppressed=True)
    _pipeline.add_group_user_args(get_parser)
    get_parser.set_defaults(handler=run_get)

    list_parser = verbs.add_parser(
        "list", help="列出 credits（-g 指定群时按 credits 降序）"
    )
    _pipeline.add_global_options(list_parser, suppressed=True)
    list_parser.add_argument(
        "-g", "--group", metavar="群号", help="群号（缺省列出全部群及汇总）"
    )
    list_parser.set_defaults(handler=run_list)

    add_parser = verbs.add_parser("add", help="增减 credits（可为负）")
    _pipeline.add_global_options(add_parser, suppressed=True)
    _pipeline.add_group_user_args(add_parser)
    add_parser.add_argument(
        "--delta",
        type=int,
        required=True,
        metavar="增减量",
        help="credits 增减量（可为负，结果不能为负）",
    )
    add_parser.set_defaults(handler=run_add)

    batch_parser = verbs.add_parser(
        "add-batch", help="给群内有签到记录的成员批量增减 credits（可额外筛选）"
    )
    _pipeline.add_global_options(batch_parser, suppressed=True)
    batch_parser.add_argument(
        "-g", "--group", required=True, metavar="群号", help="群号"
    )
    batch_parser.add_argument(
        "--delta",
        type=int,
        required=True,
        metavar="增减量",
        help="每人增减的 credits（可为负，扣减后为负的成员跳过）",
    )
    _signs.add_filter_args(batch_parser)
    batch_parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="QQ号",
        help="排除该成员（可重复使用）",
    )
    batch_parser.set_defaults(handler=run_add_batch)

    set_parser = verbs.add_parser("set", help="直接设定 credits")
    _pipeline.add_global_options(set_parser, suppressed=True)
    _pipeline.add_group_user_args(set_parser)
    set_parser.add_argument(
        "--credits",
        type=int,
        required=True,
        metavar="数量",
        help="设定后的 credits（不能为负）",
    )
    set_parser.set_defaults(handler=run_set)

    del_parser = verbs.add_parser("del", help="删除某成员的 credits 记录")
    _pipeline.add_global_options(del_parser, suppressed=True)
    _pipeline.add_group_user_args(del_parser)
    del_parser.set_defaults(handler=run_del)
