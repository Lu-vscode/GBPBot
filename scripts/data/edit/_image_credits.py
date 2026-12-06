"""图片编辑 credits 数据（表 gbp_image_credit）的读取、校验与修改命令。

数据由图片编辑插件写入（对应 src/plugins/image/storage/models.py 的
ImageCredit）：主键为 (群号, 成员 QQ 号)，credits 为非负整数。本模块
直接读写数据库，不导入插件代码；插件侧表结构变更时必须同步维护表名、
列名与 docstring。
"""

import argparse
import sqlite3
from collections.abc import Callable
from typing import Any

from . import _pipeline

TABLE = "gbp_image_credit"
LABEL = "图片 credits 数据"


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
