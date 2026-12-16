"""refactor item states

迁移 ID: 7f3c1a9d2b6e
父迁移: 2a06b8313192
创建时间: 2026-12-16

道具状态系统重构：重建 `gbp_item_state` 表并按旧键/旧字段映射迁移存量
数据（主键改为 (group_id, user_id, state_id, slot)，删除 item_id 列，
新增 data_version / created_at / updated_at）：

- 状态键按新旧映射表重命名（curse.250 → 250.quiz、curse.678 → 678.worm）；
- 多实例旧键（060.carton.<N>、723.shield.<N>、406.invulnerable.<N>、
  131.checkpoint.<score>）拆分为 state_id + slot；
- data 字段重命名/补齐/删除冗余字段并做严格校验（不 import 插件模型，
  迁移文件自包含）；
- 无法解析、未知状态键、校验失败的条目丢弃并在迁移日志逐条 warning、
  结尾汇总（群号、成员、旧键、原因）。

downgrade 尽力恢复旧结构与旧键/旧字段（已丢弃的旧行无法恢复）。
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import TYPE_CHECKING, Any

import sqlalchemy as sa
from alembic import op

if TYPE_CHECKING:
    from collections.abc import Sequence

revision: str = "7f3c1a9d2b6e"
down_revision: str | Sequence[str] | None = "2a06b8313192"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

# 已注册耐久状态声明的道具编号（<item_id>.durability）
_DURABLE_ITEM_IDS = frozenset(
    {"095", "130", "132", "133", "134", "135", "136", "251", "664", "886"}
)

# 多实例状态旧键前缀 -> 新状态 ID
_MULTI_PREFIXES: dict[str, str] = {
    "060.carton.": "060.carton",
    "406.invulnerable.": "406.invulnerable",
    "723.shield.": "723.shield",
}

# 历史旧键别名 -> 新状态 ID
_KEY_ALIASES: dict[str, str] = {
    "curse.250": "250.quiz",
    "curse.678": "678.worm",
}

# 空数据状态（新数据恒为 {}）
_EMPTY_STATES = frozenset(
    {
        "613.remains",
        "669.clairvoyance",
        "569.hide",
        "121.gesture",
        "122.gesture",
        "123.gesture",
        "124.gesture",
        "404.not_found",
        "314.ouroboros",
        "680.true_dragon",
        "128.cowardice",
        "712.luck",
    }
)

# 数据保持不变的旧键（键与数据均不变）
_UNCHANGED_STATES = frozenset(
    {
        "613.factor",
        "411.plus_one",
        "666.ignite",
        "184.save",
    }
)

# 需要转换的已知状态 ID 全集（用于拒绝未知旧键）
_KNOWN_STATE_IDS = (
    _EMPTY_STATES
    | _UNCHANGED_STATES
    | frozenset(
        {
            "924.bubble",
            "925.hot_potato",
            "131.checkpoint",
            "659.die",
            "712.luck",
            "664.mimic",
            "250.quiz",
            "711.partition",
            "325.regain",
            "130.rename",
            "722.time_zone",
            "678.worm",
            "680.dragon",
            "000.zero",
            "000.rebirth",
            "060.carton",
            "723.shield",
            "406.invulnerable",
        }
    )
)

_INTEGER_PATTERN = re.compile(r"^-?\d+$")
_DAYS_LIMIT = 2**31 - 1
_OFFSET_MIN = -12 * 60
_OFFSET_MAX = 14 * 60
_ITEM_ID_LENGTH = 3


class _MigrationError(Exception):
    """旧状态行无法映射/校验失败（丢弃并记录原因）。"""


def _is_int(value: object) -> bool:
    """是否为整数（排除布尔值）。"""
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: object) -> bool:
    """是否为数字（int/float，排除布尔值）。"""
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_fields(
    data: dict[str, Any],
    required: set[str],
    optional: set[str] | None = None,
) -> None:
    """校验对象字段集合：必需字段齐全且无未声明的多余字段。"""
    missing = required - set(data)
    if missing:
        message = f"缺少字段：{'、'.join(sorted(missing))}"
        raise _MigrationError(message)
    allowed = required | (optional or set())
    unexpected = set(data) - allowed
    if unexpected:
        message = f"多余字段：{'、'.join(sorted(unexpected))}"
        raise _MigrationError(message)


def _check_int(value: object, label: str, *, minimum: int | None = None) -> int:
    """校验整数字段，可选下界。"""
    if not isinstance(value, int) or isinstance(value, bool):
        message = f"{label} 不是整数"
        raise _MigrationError(message)
    if minimum is not None and value < minimum:
        message = f"{label} 小于 {minimum}"
        raise _MigrationError(message)
    return value


def _check_str(value: object, label: str) -> str:
    """校验字符串字段。"""
    if not isinstance(value, str):
        message = f"{label} 不是字符串"
        raise _MigrationError(message)
    return value


def _check_str_list(value: object, label: str) -> list[str]:
    """校验字符串列表字段。"""
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        message = f"{label} 不是字符串列表"
        raise _MigrationError(message)
    return list(value)


def _parse_data(raw: object) -> dict[str, Any]:
    """解析旧表 data 列（JSON 文本或对象），非法时拒绝。"""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            value = json.loads(raw)
        except ValueError as exc:
            message = f"data 不是合法 JSON：{exc}"
            raise _MigrationError(message) from exc
        if isinstance(value, dict):
            return value
    message = "data 不是 JSON 对象"
    raise _MigrationError(message)


def _transform_single(  # noqa: C901, PLR0911, PLR0912
    state_id: str, data: dict[str, Any]
) -> dict[str, Any]:
    """转换单例状态的旧 data 为新数据模型对应的 JSON 对象。"""
    if state_id in _EMPTY_STATES:
        _check_fields(data, set())
        return {}
    if state_id in _UNCHANGED_STATES:
        if state_id in {"613.factor", "411.plus_one"}:
            _check_fields(data, {"layers"})
            return {"layers": _check_int(data["layers"], "layers", minimum=1)}
        if state_id == "666.ignite":
            _check_fields(data, {"layers", "curse_id"})
            return {
                "layers": _check_int(data["layers"], "layers", minimum=1),
                "curse_id": _check_str(data["curse_id"], "curse_id"),
            }
        _check_fields(data, {"score"})
        return {"score": _check_int(data["score"], "score", minimum=0)}
    if state_id in {"924.bubble", "925.hot_potato"}:
        _check_fields(data, {"layers", "user_name"})
        return {
            "layers": _check_int(data["layers"], "layers", minimum=1),
            "name": _check_str(data["user_name"], "user_name"),
        }
    if state_id in {"664.mimic", "130.rename"}:
        old_field = "mimic" if state_id == "664.mimic" else "rename"
        _check_fields(data, {"names", old_field})
        return {
            "names": _check_str_list(data["names"], "names"),
            "replacement": _check_str(data[old_field], old_field),
        }
    if state_id == "678.worm":
        _check_fields(data, {"names"})
        return {
            "names": _check_str_list(data["names"], "names"),
            "replacement": "区宝宝",
        }
    if state_id == "680.dragon":
        _check_fields(data, {"names"})
        return {
            "names": _check_str_list(data["names"], "names"),
            "replacement": "龙",
        }
    if state_id == "250.quiz":
        _check_fields(data, {"answer", "user_name", "bot_self_id"})
        return {
            "answer": _check_int(data["answer"], "answer"),
            "name": _check_str(data["user_name"], "user_name"),
            "bot_id": _check_str(data["bot_self_id"], "bot_self_id"),
        }
    if state_id == "711.partition":
        _check_fields(data, {"target", "target_name"})
        return {
            "target_id": _check_int(data["target"], "target"),
            "target_name": _check_str(data["target_name"], "target_name"),
        }
    if state_id == "325.regain":
        _check_fields(data, {"days"}, {"day", "uses"})
        days = _check_int(data["days"], "days", minimum=1)
        if days > _DAYS_LIMIT:
            message = f"days 超过上限 {_DAYS_LIMIT}"
            raise _MigrationError(message)
        day = data.get("day")
        if day is not None:
            _check_str(day, "day")
        uses = data.get("uses", 0)
        return {
            "days": days,
            "day": day,
            "uses": _check_int(uses, "uses"),
        }
    if state_id == "722.time_zone":
        _check_fields(data, {"offset_minutes"}, {"label"})
        offset = _check_int(data["offset_minutes"], "offset_minutes")
        if not _OFFSET_MIN <= offset <= _OFFSET_MAX:
            message = f"offset_minutes 超出范围：{offset}"
            raise _MigrationError(message)
        if "label" in data and data["label"] is not None:
            _check_str(data["label"], "label")
        return {"offset_minutes": offset}
    if state_id in {"000.zero", "000.rebirth"}:
        _check_fields(data, {"user_name"}, {"ready_at"})
        name = _check_str(data["user_name"], "user_name")
        ready_at = data.get("ready_at")
        if ready_at is not None and not _is_number(ready_at):
            message = "ready_at 不是数字"
            raise _MigrationError(message)
        return {
            "name": name,
            "ready_at": None if ready_at is None else float(ready_at),
        }
    if state_id == "659.die":
        return _transform_die(data)
    message = f"未知状态键：{state_id}"
    raise _MigrationError(message)


def _transform_die(data: dict[str, Any]) -> dict[str, Any]:  # noqa: C901
    """转换 659.die 快照数据：分数三元列表转为对象列表。"""
    _check_fields(data, {"scores", "items"})
    raw_scores = data["scores"]
    if not isinstance(raw_scores, list):
        message = "scores 不是列表"
        raise _MigrationError(message)
    scores: list[dict[str, Any]] = []
    for entry in raw_scores:
        if not isinstance(entry, list) or len(entry) != _ITEM_ID_LENGTH:
            message = "scores 条目不是三元列表"
            raise _MigrationError(message)
        user_id, name, score = entry
        scores.append(
            {
                "user_id": _check_int(user_id, "scores.user_id"),
                "name": _check_str(name, "scores.name"),
                "score": _check_int(score, "scores.score"),
            }
        )
    raw_items = data["items"]
    if not isinstance(raw_items, dict):
        message = "items 不是对象"
        raise _MigrationError(message)
    items: dict[str, dict[str, int]] = {}
    for user_key, counts in raw_items.items():
        if not (isinstance(user_key, str) and user_key.isdigit()):
            message = "items 的 QQ 号键不是数字字符串"
            raise _MigrationError(message)
        if not isinstance(counts, dict):
            message = "items 的成员道具表不是对象"
            raise _MigrationError(message)
        clean: dict[str, int] = {}
        for item_id, count in counts.items():
            if not isinstance(item_id, str):
                message = "items 的道具编号不是字符串"
                raise _MigrationError(message)
            clean[item_id] = _check_int(count, "items 道具数量", minimum=1)
        if clean:
            items[str(int(user_key))] = clean
    return {"scores": scores, "items": items}


def _transform_key_and_data(  # noqa: C901, PLR0912
    old_key: str, raw_data: object
) -> tuple[str, str, dict[str, Any]]:
    """把一条旧状态行映射为 (新 state_id, slot, 新 data)，失败抛 _MigrationError。"""
    data = _parse_data(raw_data)
    for prefix, state_id in _MULTI_PREFIXES.items():
        if old_key.startswith(prefix):
            suffix = old_key[len(prefix) :]
            if not (suffix.isascii() and suffix.isdigit() and int(suffix) >= 1):
                message = "多实例槽位后缀无效"
                raise _MigrationError(message)
            if state_id == "060.carton":
                _check_fields(data, {"item_id"})
                raw_item = data["item_id"]
                if raw_item == "":
                    stored: str | None = None
                else:
                    stored = _check_str(raw_item, "item_id")
                    if not (
                        len(stored) == _ITEM_ID_LENGTH
                        and stored.isascii()
                        and stored.isdigit()
                    ):
                        message = f"item_id 不是三位道具编号：{stored!r}"
                        raise _MigrationError(message)
                return state_id, suffix, {"item_id": stored}
            _check_fields(data, set())
            return state_id, suffix, {}
    if old_key.startswith("131.checkpoint."):
        suffix = old_key[len("131.checkpoint.") :]
        if not _INTEGER_PATTERN.fullmatch(suffix):
            message = "存档点槽位不是整数"
            raise _MigrationError(message)
        score = int(suffix)
        if suffix != str(score):
            message = f"存档点槽位非规范写法：{suffix}"
            raise _MigrationError(message)
        _check_fields(data, {"score", "count"})
        old_score = _check_int(data["score"], "score")
        if old_score != score:
            message = f"旧数据 score {old_score} 与槽位 {score} 不一致"
            raise _MigrationError(message)
        count = _check_int(data["count"], "count", minimum=1)
        return "131.checkpoint", suffix, {"count": count}
    if old_key.endswith(".durability"):
        item_id = old_key[: -len(".durability")]
        if item_id not in _DURABLE_ITEM_IDS:
            message = f"耐久状态的道具编号不在白名单：{item_id!r}"
            raise _MigrationError(message)
        _check_fields(data, {"remaining"})
        remaining = data["remaining"]
        if not isinstance(remaining, list) or not remaining:
            message = "remaining 不是非空列表"
            raise _MigrationError(message)
        clean_remaining = [
            _check_int(value, "remaining 元素", minimum=1) for value in remaining
        ]
        return old_key, "", {"remaining": clean_remaining}
    state_id = _KEY_ALIASES.get(old_key, old_key)
    if state_id not in _KNOWN_STATE_IDS:
        message = f"未知状态键：{old_key}"
        raise _MigrationError(message)
    return state_id, "", _transform_single(state_id, data)


def _old_key_for(state_id: str, slot: str) -> str:
    """downgrade 用：把新 (state_id, slot) 还原为旧状态键。"""
    if state_id in {"060.carton", "406.invulnerable", "723.shield"}:
        return f"{state_id}.{slot}"
    if state_id == "131.checkpoint":
        return f"{state_id}.{slot}"
    for old_key, new_id in _KEY_ALIASES.items():
        if new_id == state_id:
            return old_key
    return state_id


def _reverse_data(  # noqa: C901, PLR0911, PLR0912
    state_id: str, slot: str, data: dict[str, Any]
) -> dict[str, Any]:
    """downgrade 用：把新 data 字段还原为旧 data 结构（尽力恢复）。"""
    if state_id in _EMPTY_STATES or state_id in {
        "723.shield",
        "406.invulnerable",
        "613.factor",
        "411.plus_one",
        "666.ignite",
        "184.save",
        "712.luck",
    }:
        return dict(data)
    if state_id in {"924.bubble", "925.hot_potato"}:
        return {"layers": data["layers"], "user_name": data["name"]}
    if state_id == "060.carton":
        return {"item_id": data.get("item_id") or ""}
    if state_id == "131.checkpoint":
        return {"score": int(slot), "count": data["count"]}
    if state_id == "664.mimic":
        return {"names": data["names"], "mimic": data["replacement"]}
    if state_id == "130.rename":
        return {"names": data["names"], "rename": data["replacement"]}
    if state_id in {"678.worm", "680.dragon"}:
        return {"names": data["names"]}
    if state_id == "250.quiz":
        return {
            "answer": data["answer"],
            "user_name": data["name"],
            "bot_self_id": data["bot_id"],
        }
    if state_id == "711.partition":
        return {"target": data["target_id"], "target_name": data["target_name"]}
    if state_id == "325.regain":
        return {
            "days": data["days"],
            "day": data.get("day"),
            "uses": data.get("uses", 0),
        }
    if state_id == "722.time_zone":
        offset = int(data["offset_minutes"])
        sign = "-" if offset < 0 else "+"
        hours, minutes = divmod(abs(offset), 60)
        label = f"UTC{sign}{hours}:{minutes:02d}" if minutes else f"UTC{sign}{hours}"
        return {"offset_minutes": offset, "label": label}
    if state_id in {"000.zero", "000.rebirth"}:
        old: dict[str, Any] = {"user_name": data["name"]}
        if data.get("ready_at") is not None:
            old["ready_at"] = data["ready_at"]
        return old
    if state_id == "659.die":
        return {
            "scores": [
                [line["user_id"], line["name"], line["score"]]
                for line in data["scores"]
            ],
            "items": data["items"],
        }
    return dict(data)


def upgrade(name: str = "") -> None:
    if name:
        return
    moment = time.time()
    op.create_table(
        "gbp_item_state_v2",
        sa.Column("group_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("state_id", sa.String(length=64), nullable=False),
        sa.Column("slot", sa.String(length=32), server_default="", nullable=False),
        sa.Column("expires_at", sa.Float(), nullable=True),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("data_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("created_at", sa.Float(), nullable=False),
        sa.Column("updated_at", sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint(
            "group_id",
            "user_id",
            "state_id",
            "slot",
            name=op.f("pk_gbp_item_state"),
        ),
        info={"bind_key": "item"},
    )
    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            "SELECT group_id, user_id, state_key, expires_at, data"
            " FROM gbp_item_state ORDER BY group_id, user_id, state_key"
        )
    ).fetchall()
    migrated: list[dict[str, Any]] = []
    discarded = 0
    for group_id, user_id, old_key, expires_at, raw_data in rows:
        try:
            state_id, slot, new_data = _transform_key_and_data(old_key, raw_data)
        except _MigrationError as exc:
            discarded += 1
            logger.warning(
                "道具状态迁移丢弃：群 %s 成员 %s 旧键 %s（原因：%s）",
                group_id,
                user_id,
                old_key,
                exc,
            )
            continue
        migrated.append(
            {
                "group_id": group_id,
                "user_id": user_id,
                "state_id": state_id,
                "slot": slot,
                "expires_at": expires_at,
                "data": json.dumps(new_data, ensure_ascii=False),
                "data_version": 1,
                "created_at": moment,
                "updated_at": moment,
            }
        )
    if migrated:
        conn.execute(
            sa.text(
                "INSERT INTO gbp_item_state_v2"
                " (group_id, user_id, state_id, slot, expires_at, data,"
                " data_version, created_at, updated_at)"
                " VALUES (:group_id, :user_id, :state_id, :slot, :expires_at,"
                " :data, :data_version, :created_at, :updated_at)"
            ),
            migrated,
        )
    op.drop_table("gbp_item_state")
    op.rename_table("gbp_item_state_v2", "gbp_item_state")
    op.create_index(
        "ix_gbp_item_state_expires", "gbp_item_state", ["expires_at"], unique=False
    )
    op.create_index(
        "ix_gbp_item_state_group_state",
        "gbp_item_state",
        ["group_id", "state_id"],
        unique=False,
    )
    logger.info(
        "道具状态迁移完成：旧行 %d 条，迁移 %d 条，丢弃 %d 条",
        len(rows),
        len(migrated),
        discarded,
    )


def downgrade(name: str = "") -> None:
    if name:
        return
    moment = time.time()
    op.create_table(
        "gbp_item_state_v2",
        sa.Column("group_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("state_key", sa.String(length=64), nullable=False),
        sa.Column("item_id", sa.String(length=3), nullable=False),
        sa.Column("expires_at", sa.Float(), nullable=True),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint(
            "group_id",
            "user_id",
            "state_key",
            name=op.f("pk_gbp_item_state"),
        ),
        info={"bind_key": "item"},
    )
    conn = op.get_bind()
    rows = conn.execute(
        sa.text(
            "SELECT group_id, user_id, state_id, slot, expires_at, data"
            " FROM gbp_item_state ORDER BY group_id, user_id, state_id, slot"
        )
    ).fetchall()
    migrated: list[dict[str, Any]] = []
    skipped = 0
    for group_id, user_id, state_id, slot, expires_at, raw_data in rows:
        try:
            data = _parse_data(raw_data)
            old_key = _old_key_for(state_id, slot)
            old_data = _reverse_data(state_id, slot, data)
        except (_MigrationError, KeyError, TypeError, ValueError) as exc:
            skipped += 1
            logger.warning(
                "道具状态降级跳过：群 %s 成员 %s 状态 %s（槽位 %r，原因：%s）",
                group_id,
                user_id,
                state_id,
                slot,
                exc,
            )
            continue
        migrated.append(
            {
                "group_id": group_id,
                "user_id": user_id,
                "state_key": old_key,
                "item_id": state_id.split(".", 1)[0],
                "expires_at": expires_at,
                "data": json.dumps(old_data, ensure_ascii=False),
            }
        )
    if migrated:
        conn.execute(
            sa.text(
                "INSERT INTO gbp_item_state_v2"
                " (group_id, user_id, state_key, item_id, expires_at, data)"
                " VALUES (:group_id, :user_id, :state_key, :item_id,"
                " :expires_at, :data)"
            ),
            migrated,
        )
    op.drop_table("gbp_item_state")
    op.rename_table("gbp_item_state_v2", "gbp_item_state")
    op.create_index(
        "ix_gbp_item_state_expires", "gbp_item_state", ["expires_at"], unique=False
    )
    logger.info(
        "道具状态降级完成（迁移时刻 %s）：新行 %d 条，恢复 %d 条，跳过 %d 条",
        int(moment),
        len(rows),
        len(migrated),
        skipped,
    )
