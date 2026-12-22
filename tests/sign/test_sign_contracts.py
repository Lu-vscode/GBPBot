"""签到插件重构后的结构与行为契约测试。

检查内容：

1. 结构契约：包入口规模与 __all__、config/texts/models/storage 不依赖上层
   模块、rewards 不依赖 flow 及上层、flow 不依赖服务与指令层、旧单文件
   sign.py 已删除且源码中无残留引用。
2. 配置与文案：默认值常量、无效值与未配置的回退、内置文案与展示参数。
3. 奖励与展示：SignResult 字段与不可变、reward_parts 的片段拼接（分数、
   道具、抽取失败、credits 与缺失依赖省略）、记录行文本与合并转发分页
   节点、道具抽取运气的评分与档位展示、显示名不截断、签到日期的本地
   自然日格式。
4. 数据库行为：临时 SQLite 库中的唯一约束判定、累计次数、最近记录排序
   与条数限制、道具编号回填与获得道具记录过滤、补签服务（has_record/
   make_up）、无外部服务时的签到流程与临时注入桩服务后的奖励发放链
   （结束后恢复注册表）。
5. 其它：指令注册与跨插件补签服务注册结果。

用法（项目根目录或任意目录下均可运行）：

    .venv/Scripts/python.exe tests/sign/test_sign_contracts.py

退出码：0 表示全部断言通过；1 表示存在失败断言。
"""

import asyncio
import re
import shutil
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tests._contract_support import (
    Recorder,
    init_nonebot,
    load_plugins,
    module_imports,
    plugin_commands,
    prepare_environment,
    relative,
    source_files,
)

SIGN_PACKAGE = "src.plugins.sign"
SIGN_ROOT = PROJECT_ROOT / "src" / "plugins" / "sign"

# 装配点规模上限：防止子模块逻辑重回包入口
MAX_ENTRY_LINES = 120

# 上层模块（底层模块不得导入）
UPPER_MODULES = ("rewards", "flow", "services", "commands")

# 运气评分契约的期望值（单次灰色/白色与确定性分布）
EXPECTED_GRAY_SCORE = 33.0
EXPECTED_WHITE_SCORE = 73.0
EXPECTED_DETERMINISTIC_SCORE = 50.0
# 两种算法结果比较的概率容差（对应 0.01 分评分精度）
PROBABILITY_TOLERANCE = 1e-4


def _module(name: str) -> Any:
    """按包内相对名取已加载的模块（插件加载阶段已完成导入）。"""
    return cast("Any", sys.modules[f"{SIGN_PACKAGE}.{name}"])


def _shared() -> Any:
    """取共享服务包（契约类型与 get_service）。"""
    return cast("Any", sys.modules["src.plugins._shared.services"])


def _imports_any(modules: set[str], bases: tuple[str, ...]) -> list[str]:
    """返回 modules 中属于 bases（含子模块）的模块名。"""
    return sorted(
        module
        for module in modules
        if any(module == base or module.startswith(f"{base}.") for base in bases)
    )


def _check_layout(rec: Recorder) -> None:
    """检查包结构与依赖方向（静态扫描源码，不导入模块）。"""
    low_level = tuple(f"{SIGN_PACKAGE}.{name}" for name in UPPER_MODULES)
    low_paths = [
        *source_files(SIGN_ROOT / "config"),
        SIGN_ROOT / "texts.py",
        SIGN_ROOT / "models.py",
        SIGN_ROOT / "storage.py",
        SIGN_ROOT / "luck.py",
    ]
    violations = [
        f"{relative(path)} -> {module}"
        for path in low_paths
        for module in _imports_any(module_imports(path), low_level)
    ]
    rec.truthy(
        "config/ 与 texts、models、storage 不依赖上层模块",
        not violations,
        "反向依赖：" + "；".join(violations),
    )

    reward_upper = tuple(
        f"{SIGN_PACKAGE}.{name}" for name in ("flow", "services", "commands")
    )
    reward_violations = [
        f"{relative(path)} -> {module}"
        for path in [SIGN_ROOT / "rewards.py"]
        for module in _imports_any(module_imports(path), reward_upper)
    ]
    rec.truthy(
        "rewards 不依赖流程、服务与指令层",
        not reward_violations,
        "反向依赖：" + "；".join(reward_violations),
    )

    flow_upper = tuple(f"{SIGN_PACKAGE}.{name}" for name in ("services", "commands"))
    flow_violations = [
        f"{relative(path)} -> {module}"
        for path in [SIGN_ROOT / "flow.py"]
        for module in _imports_any(module_imports(path), flow_upper)
    ]
    rec.truthy(
        "flow 不依赖服务与指令层",
        not flow_violations,
        "反向依赖：" + "；".join(flow_violations),
    )

    legacy = SIGN_ROOT.with_suffix(".py")
    rec.truthy(
        "旧的单文件模块 sign.py 已删除",
        not legacy.exists(),
        f"仍存在 {relative(legacy)}",
    )
    leftovers = [
        f"{relative(path)} 含 {token}"
        for path in source_files(PROJECT_ROOT / "src", PROJECT_ROOT / "scripts")
        for token in ("src/plugins/sign.py", "src.plugins.sign.py")
        if token in path.read_text(encoding="utf-8")
    ]
    rec.truthy("源码与脚本中无旧单文件路径引用", not leftovers, "；".join(leftovers))


def _check_exports(rec: Recorder) -> None:
    """检查包入口装配导出、config 导出与默认值。"""
    rec.equal(
        "包入口 __all__ 仅包含装配的子模块",
        _package().__all__,
        ["commands", "models", "services"],
    )
    rec.truthy("包入口不直接暴露签到流程", not hasattr(_package(), "try_sign"))

    config_pkg = _module("config")
    rec.equal(
        "config 包入口 __all__ 完整",
        config_pkg.__all__,
        ["CREDITS_GAIN", "SCORE_GAIN", "plugin_config"],
    )

    values = _module("config.values")
    rec.equal("基础决斗分数默认值", values._DEFAULT_SCORE_GAIN, 1)
    rec.equal("图片编辑 credits 默认值", values._DEFAULT_CREDITS_GAIN, 30)
    rec.truthy(
        "解析后的配置为正整数",
        values.SCORE_GAIN >= 1 and values.CREDITS_GAIN >= 1,
        f"实际 {values.SCORE_GAIN} / {values.CREDITS_GAIN}",
    )
    positive = values._positive_or_default
    rec.equal("未配置时使用默认值", positive(None, 7, "X"), 7)
    rec.equal("零值使用默认值", positive(0, 7, "X"), 7)
    rec.equal("负数使用默认值", positive(-3, 7, "X"), 7)
    rec.equal("正值原样返回", positive(5, 7, "X"), 5)

    init_lines = len(
        (SIGN_ROOT / "__init__.py").read_text(encoding="utf-8").splitlines()
    )
    rec.truthy(
        f"sign/__init__.py 保持装配点规模（≤{MAX_ENTRY_LINES} 行）",
        init_lines <= MAX_ENTRY_LINES,
        f"实际 {init_lines} 行",
    )


def _check_texts(rec: Recorder, texts: Any) -> None:
    """检查内置文案与签到记录的展示参数。"""
    rec.equal("重复签到文案", texts.DUPLICATE, "今天已经签到过了，明天再来吧。")
    rec.equal("签到成功前缀", texts.SIGN_SUCCESS_PREFIX, "签到成功！")
    rec.equal("签到记录节点名", texts.RECORD_NODE_NAME, "签到记录")
    rec.equal("记录分页大小", texts.RECORD_PAGE_SIZE, 20)
    rec.equal("记录展示上限", texts.RECORD_DISPLAY_LIMIT, 200)
    rec.equal(
        "无记录提示按成员名格式化",
        texts.RECORD_EMPTY.format(name="甲"),
        "甲 在本群还没有签到记录，发送 /sign 即可签到。",
    )


def _check_rewards(rec: Recorder, rewards: Any, shared: Any) -> None:
    """检查签到结果对象与奖励文案片段拼接。"""
    result_cls = rewards.SignResult
    rec.truthy(
        "签到结果为不可变 dataclass",
        result_cls.__dataclass_params__.frozen,
    )

    empty = result_cls(
        signed=False,
        granted=None,
        score_gain=0,
        credits_gain=0,
        item_available=False,
    )
    rec.equal("未签到时无奖励片段", rewards.reward_parts(empty), [])

    granted = shared.GrantedItem(item_id="111", item_name="+1")
    full = result_cls(
        signed=True,
        granted=granted,
        score_gain=3,
        credits_gain=30,
        item_available=True,
    )
    rec.equal(
        "完整奖励按分数/道具/credits顺序拼接",
        rewards.reward_parts(full),
        ["决斗分数+3", "获得道具 111 +1", "credits+30"],
    )

    failed = result_cls(
        signed=True,
        granted=None,
        score_gain=0,
        credits_gain=0,
        item_available=True,
    )
    rec.equal(
        "道具服务可用但抽取失败时显示提示",
        rewards.reward_parts(failed),
        ["道具抽取失败"],
    )

    missing = result_cls(
        signed=True,
        granted=None,
        score_gain=2,
        credits_gain=0,
        item_available=False,
    )
    rec.equal(
        "缺失依赖的奖励片段直接省略",
        rewards.reward_parts(missing),
        ["决斗分数+2"],
    )


def _check_naming(rec: Recorder, args: Any) -> None:
    """检查发送者显示名（群昵称优先且不截断）。"""

    def event(card: str, nickname: str, user_id: int = 10001) -> Any:
        return SimpleNamespace(
            sender=SimpleNamespace(card=card, nickname=nickname),
            user_id=user_id,
        )

    rec.equal("群昵称优先", args.sender_name(event(" 群名片 ", "QQ昵称")), "群名片")
    rec.equal("无群昵称时用 QQ 昵称", args.sender_name(event("", " QQ昵称 ")), "QQ昵称")
    rec.equal(
        "都为空时退回 QQ 号",
        args.sender_name(event("", "", 10001)),
        "QQ 10001",
    )
    long_name = "一二三四五六七八九十十一十二十三"
    rec.equal("显示名不按长度截断", args.sender_name(event(long_name, "")), long_name)


def _check_luck(rec: Recorder, luck: Any) -> None:
    """检查道具抽取运气的价值口径、评分公式、档位与两种算法一致性。"""
    rec.equal(
        "道具价值使用 1/243 整数单位",
        luck.QUALITY_UNITS,
        {
            -1: -243,
            0: 243,
            1: 567,
            2: 1323,
            3: 3087,
            4: 7203,
            5: 16807,
        },
    )
    weights = {
        -1: 0.055,
        0: 0.55,
        1: 0.25,
        2: 0.1,
        3: 0.03,
        4: 0.01,
        5: 0.005,
    }
    single_gray = luck.compute_luck(1, 243, weights)
    rec.truthy(
        "单次抽到灰色垃圾的运气评分",
        single_gray is not None
        and single_gray.score == EXPECTED_GRAY_SCORE
        and single_gray.tier == "小非",
        f"实际 {single_gray!r}",
    )
    single_white = luck.compute_luck(1, 567, weights)
    rec.truthy(
        "单次抽到白色普通的运气评分",
        single_white is not None and single_white.score == EXPECTED_WHITE_SCORE,
        f"实际 {single_white!r}",
    )
    deterministic = luck.compute_luck(220, 220 * 243, {0: 1.0})
    rec.truthy(
        "确定性分布落在期望值时为 50 分",
        deterministic is not None
        and deterministic.score == EXPECTED_DETERMINISTIC_SCORE,
        f"实际 {deterministic!r}",
    )
    rec.equal("零次抽取无运气评分", luck.compute_luck(0, 0, weights), None)
    rec.equal("无有效概率配置无运气评分", luck.compute_luck(1, 0, {0: 0.0}), None)
    tiers = {
        luck.luck_tier(score) for score in (0, 0.5, 2, 8, 25, 50, 75, 92, 98, 99.5)
    }
    rec.equal(
        "九档运气档位齐全且边界对应",
        (
            len(tiers),
            luck.luck_tier(0),
            luck.luck_tier(9.99),
            luck.luck_tier(10),
            luck.luck_tier(34.99),
            luck.luck_tier(35),
            luck.luck_tier(65),
            luck.luck_tier(89.99),
            luck.luck_tier(90),
            luck.luck_tier(99.5),
        ),
        (
            9,
            "天谴",
            "非酋",
            "小非",
            "小非",
            "普通",
            "小欧",
            "小欧",
            "欧皇",
            "阳寿",
        ),
    )
    total_units = 220 * 600
    normalized = luck._normalized_weights(weights)
    exact = luck._triple_probability(220, total_units, normalized)
    approximate = luck._quadrature_probability(220, total_units, normalized)
    rec.truthy(
        "n=220 时精确卷积与特征函数积分结果一致",
        abs(exact - approximate) < PROBABILITY_TOLERANCE,
        f"精确 {exact:.8f}，积分 {approximate:.8f}",
    )


def _check_record_display(rec: Recorder, record_module: Any, texts: Any) -> None:
    """检查签到记录的行文本与合并转发节点。"""
    no_item = SimpleNamespace(date="2026-12-21", item_id="")
    with_item = SimpleNamespace(date="2026-12-20", item_id="111")
    rec.equal(
        "无道具的记录行", record_module.record_line(no_item), "2026-12-21 未获得道具"
    )
    rec.equal(
        "有道具的记录行",
        record_module.record_line(with_item),
        "2026-12-20 获得道具 111",
    )

    rec.equal(
        "无记录时只有汇总首节点",
        record_module.record_nodes("甲", 0, []),
        ["甲 在本群的签到记录：累计签到 0 次。"],
    )

    records = [
        SimpleNamespace(date=f"2026-12-{day:02d}", item_id="111" if day % 2 else "")
        for day in range(45, 0, -1)
    ]
    nodes = record_module.record_nodes("甲", len(records), records)
    page_size = texts.RECORD_PAGE_SIZE
    rec.equal(
        "节点数 = 汇总首条 + 按页分条",
        len(nodes),
        1 + (len(records) + page_size - 1) // page_size,
    )
    rec.equal(
        "首节点为累计次数与最近签到日期",
        nodes[0],
        "甲 在本群的签到记录：累计签到 45 次。\n最近签到 2026-12-45。",
    )
    rec.equal("首个分页节点满页", len(nodes[1].splitlines()), page_size)
    rec.equal("末个分页节点为余数条", len(nodes[-1].splitlines()), 45 % page_size)
    rec.truthy(
        "记录行按日期与道具格式输出",
        "2026-12-45 获得道具 111" in nodes[1].splitlines(),
        nodes[1],
    )

    truncated = record_module.record_nodes("甲", 250, [with_item])
    rec.equal(
        "超过展示条数时提示仅显示最近记录",
        truncated[0],
        "甲 在本群的签到记录：累计签到 250 次。\n最近签到 2026-12-20。\n"
        "记录较多，以下仅显示最近 1 次。",
    )

    luck = _module("luck")
    with_luck = record_module.record_nodes(
        "甲", 1, [with_item], luck.LuckResult(score=92.34, tier="欧皇")
    )
    rec.equal(
        "首节点展示道具抽取运气档位与评分",
        with_luck[0],
        "甲 在本群的签到记录：累计签到 1 次。\n最近签到 2026-12-20。\n"
        "道具抽取运气：欧皇（92.34 分）。",
    )


def _check_date(rec: Recorder, flow: Any) -> None:
    """检查签到日期为本地自然日（YYYY-MM-DD）。"""
    value = flow.current_date()
    rec.truthy(
        "签到日期为 YYYY-MM-DD 格式",
        bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)),
        f"实际 {value!r}",
    )
    try:
        date.fromisoformat(value)
        parsed = True
    except ValueError:
        parsed = False
    rec.truthy("签到日期可解析为有效日期", parsed, f"实际 {value!r}")


def _check_commands(rec: Recorder) -> None:
    """检查签到指令的注册情况。"""
    commands = plugin_commands("sign")
    expected = {"sign", "sign.record"}
    missing = sorted(expected - commands)
    rec.truthy("签到指令全部注册", not missing, "缺失：" + "、".join(missing))
    extra = sorted(commands - expected)
    rec.truthy("签到指令无多余名称", not extra, "多余：" + "、".join(extra))


def _check_services(rec: Recorder, shared: Any, services: Any) -> None:
    """检查补签服务的注册结果与导出实例一致。"""
    service = shared.get_service(shared.SignMakeUpService)
    rec.truthy("补签服务已注册", service is not None)
    rec.truthy(
        "补签服务实例与模块导出一致",
        service is services.sign_make_up_service,
    )
    rec.truthy(
        "补签服务满足契约",
        isinstance(service, shared.SignMakeUpService),
    )


async def _init_database(orm: Any) -> Any:
    """初始化 ORM 并在临时 SQLite 库中建表，返回默认引擎。"""
    orm._init_orm()
    engine = orm._engines[""]
    async with engine.begin() as conn:
        await conn.run_sync(orm._metadatas[""].create_all)
    return engine


async def _check_storage(rec: Recorder, storage: Any) -> None:
    """检查签到记录的数据库读写原语。"""
    group, user = 20001, 30001
    rec.truthy("首次写入成功", await storage.insert_record(group, user, "2026-12-19"))
    rec.truthy(
        "同日重复写入失败（唯一约束）",
        not await storage.insert_record(group, user, "2026-12-19"),
    )
    rec.truthy(
        "写入后可按日期查到记录",
        await storage.has_record(group, user, "2026-12-19"),
    )
    rec.truthy(
        "未签到日期查不到记录",
        not await storage.has_record(group, user, "2026-12-18"),
    )

    rec.truthy("跨日可再次写入", await storage.insert_record(group, user, "2026-12-20"))
    rec.equal("累计签到次数", await storage.count_records(group, user), 2)
    rec.equal("其它群计数隔离", await storage.count_records(group + 1, user), 0)
    rec.equal("其它成员计数隔离", await storage.count_records(group, user + 1), 0)

    await storage.set_record_item(group, user, "2026-12-19", "111")
    recent = await storage.recent_records(group, user, 10)
    rec.equal(
        "最近记录按日期由近到远",
        [record.date for record in recent],
        ["2026-12-20", "2026-12-19"],
    )
    rec.equal(
        "最近记录带道具编号回填结果",
        [record.item_id for record in recent],
        ["", "111"],
    )
    limited = await storage.recent_records(group, user, 1)
    rec.equal("最近记录可限制条数", len(limited), 1)
    item_records = await storage.recent_item_records(group, user, 10)
    rec.equal(
        "最近获得道具的记录过滤空编号",
        [(record.date, record.item_id) for record in item_records],
        [("2026-12-19", "111")],
    )


async def _check_try_sign(rec: Recorder, flow: Any, storage: Any) -> None:
    """检查缺失外部服务时的签到流程（只跳过奖励，不影响记录）。"""
    group, user = 20002, 30002
    result = await flow.try_sign(group, user, "甲", "2026-12-21")
    rec.truthy("无依赖时签到成功", result.signed)
    rec.equal(
        "无依赖时奖励与道具可用标记",
        (
            result.score_gain,
            result.granted,
            result.credits_gain,
            result.item_available,
        ),
        (0, None, 0, False),
    )
    rows = await storage.recent_records(group, user, 5)
    rec.equal("签到记录写入数据库", [row.date for row in rows], ["2026-12-21"])

    again = await flow.try_sign(group, user, "甲", "2026-12-21")
    rec.truthy("同日重复签到返回未签到", not again.signed)
    rec.equal(
        "重复签到不发放奖励",
        (again.score_gain, again.granted, again.credits_gain),
        (0, None, 0),
    )
    rec.equal("重复签到不增加记录数", await storage.count_records(group, user), 1)


@contextmanager
def _patched_services(stubs: dict[Any, Any]) -> Iterator[None]:
    """临时替换服务注册表中的提供方，退出时恢复。"""
    registry = sys.modules["src.plugins._shared.services.registry"]
    providers = registry._service_providers
    original = {proto: providers.get(proto) for proto in stubs}
    providers.update(stubs)
    try:
        yield
    finally:
        for proto, provider in original.items():
            if provider is None:
                providers.pop(proto, None)
            else:
                providers[proto] = provider


async def _check_reward_success(rec: Recorder, flow: Any, storage: Any) -> None:
    """注入桩服务检查奖励发放链（分数加成、道具回填、credits）。"""
    shared = _shared()
    rewards = _module("rewards")
    values = _module("config.values")
    score_calls: list[tuple[int, int, str, int]] = []
    credit_calls: list[tuple[int, int, int]] = []

    async def extra_score(_group_id: int, _user_id: int) -> int:
        return 2

    async def add_score(group_id: int, user_id: int, name: str, delta: int) -> None:
        score_calls.append((group_id, user_id, name, delta))

    async def grant_sign_reward(_group_id: int, _user_id: int, _name: str) -> Any:
        return shared.GrantedItem(item_id="111", item_name="+1")

    async def add_credits(group_id: int, user_id: int, amount: int) -> None:
        credit_calls.append((group_id, user_id, amount))

    stubs = {
        shared.SignScoreBonusService: SimpleNamespace(extra_score=extra_score),
        shared.DuelScoreService: SimpleNamespace(add_score=add_score),
        shared.ItemService: SimpleNamespace(grant_sign_reward=grant_sign_reward),
        shared.ImageCreditsService: SimpleNamespace(add_credits=add_credits),
    }
    group, user = 20003, 30003
    with _patched_services(stubs):
        result = await flow.try_sign(group, user, "甲", "2026-12-21")
        rec.truthy("有服务时签到成功", result.signed)
        rec.equal(
            "分数为基础分数与道具加成之和",
            result.score_gain,
            values.SCORE_GAIN + 2,
        )
        rec.equal(
            "写入分数时传入加成后的总分",
            score_calls,
            [(group, user, "甲", values.SCORE_GAIN + 2)],
        )
        rec.truthy(
            "获得随机道具",
            result.granted is not None and result.granted.item_id == "111",
        )
        rec.truthy("道具服务可用标记", result.item_available)
        rows = await storage.recent_records(group, user, 1)
        rec.equal("签到记录回填获得的道具编号", [row.item_id for row in rows], ["111"])
        rec.equal("发放 credits 数量为配置值", result.credits_gain, values.CREDITS_GAIN)
        rec.equal(
            "credits 服务收到配置数量",
            credit_calls,
            [(group, user, values.CREDITS_GAIN)],
        )
        rec.equal(
            "奖励文案片段按实际发放拼接",
            rewards.reward_parts(result),
            [
                f"决斗分数+{values.SCORE_GAIN + 2}",
                "获得道具 111 +1",
                f"credits+{values.CREDITS_GAIN}",
            ],
        )


async def _check_reward_failure(rec: Recorder, flow: Any) -> None:
    """检查单项奖励失败或异常时其它奖励与记录不受影响。"""
    shared = _shared()
    rewards = _module("rewards")
    values = _module("config.values")
    score_calls: list[tuple[int, int, str, int]] = []
    credit_calls: list[tuple[int, int, int]] = []

    async def broken_extra_score(_group_id: int, _user_id: int) -> int:
        message = "测试加成异常"
        raise RuntimeError(message)

    async def add_score(group_id: int, user_id: int, name: str, delta: int) -> None:
        score_calls.append((group_id, user_id, name, delta))

    async def broken_grant_sign_reward(
        _group_id: int, _user_id: int, _name: str
    ) -> Any:
        message = "测试道具服务异常"
        raise RuntimeError(message)

    async def add_credits(group_id: int, user_id: int, amount: int) -> None:
        credit_calls.append((group_id, user_id, amount))

    stubs = {
        shared.SignScoreBonusService: SimpleNamespace(extra_score=broken_extra_score),
        shared.DuelScoreService: SimpleNamespace(add_score=add_score),
        shared.ItemService: SimpleNamespace(grant_sign_reward=broken_grant_sign_reward),
        shared.ImageCreditsService: SimpleNamespace(add_credits=add_credits),
    }
    group, user = 20005, 30005
    with _patched_services(stubs):
        failed = await flow.try_sign(group, user, "乙", "2026-12-21")
        rec.truthy("单项奖励失败仍签到成功", failed.signed)
        rec.equal(
            "加成服务异常时按基础分数发放",
            failed.score_gain,
            values.SCORE_GAIN,
        )
        rec.equal(
            "写入分数时只含基础分数",
            score_calls,
            [(group, user, "乙", values.SCORE_GAIN)],
        )
        rec.truthy(
            "道具发放异常时无道具且标记服务可用",
            failed.granted is None and failed.item_available,
        )
        rec.equal(
            "其它奖励不受道具异常影响",
            failed.credits_gain,
            values.CREDITS_GAIN,
        )
        rec.equal(
            "credits 服务不受其它奖励异常影响",
            credit_calls,
            [(group, user, values.CREDITS_GAIN)],
        )
        rec.equal(
            "道具异常时文案片段给出抽取失败",
            rewards.reward_parts(failed),
            [
                f"决斗分数+{values.SCORE_GAIN}",
                "道具抽取失败",
                f"credits+{values.CREDITS_GAIN}",
            ],
        )


async def _check_make_up(rec: Recorder, storage: Any) -> None:
    """检查补签服务：复用签到流程，重复补签被拒绝。"""
    shared = _shared()
    service = shared.get_service(shared.SignMakeUpService)
    available = rec.truthy("补签服务可用（前置检查）", service is not None, "未注册")
    if not available:
        return
    group, user, target = 20004, 30004, "2026-12-01"
    rec.truthy(
        "补签前无指定日期记录",
        not await service.has_record(group, user, target),
    )
    result = await service.make_up(group, user, "甲", target)
    rec.truthy("补签成功写入记录", result.signed)
    rec.truthy(
        "补签后可按日期查到记录",
        await service.has_record(group, user, target),
    )
    rows = await storage.recent_records(group, user, 1)
    rec.equal("补签记录写入指定日期", [row.date for row in rows], [target])
    rec.equal("无服务时补签不发分数", result.score_gain, 0)
    rec.truthy("无服务时补签无道具", result.granted is None)
    rec.equal("无服务时补签不发 credits", result.credits_gain, 0)

    again = await service.make_up(group, user, "甲", target)
    rec.truthy("同一日期重复补签被拒绝", not again.signed)
    rec.equal(
        "重复补签不发放奖励",
        (again.score_gain, again.granted, again.credits_gain),
        (0, None, 0),
    )


async def _run() -> int:
    """初始化临时数据库并执行全部契约检查。"""
    rec = Recorder("签到结构契约与行为契约")
    texts = _module("texts")
    _check_layout(rec)
    _check_exports(rec)
    _check_texts(rec, texts)
    _check_rewards(rec, _module("rewards"), _shared())
    _check_naming(rec, _module("commands.args"))
    _check_luck(rec, _module("luck"))
    _check_record_display(rec, _module("commands.record"), texts)
    flow = _module("flow")
    _check_date(rec, flow)
    _check_commands(rec)
    _check_services(rec, _shared(), _module("services"))

    orm = cast("Any", sys.modules["nonebot_plugin_orm"])
    engine = await _init_database(orm)
    try:
        storage = _module("storage")
        await _check_storage(rec, storage)
        await _check_try_sign(rec, flow, storage)
        await _check_reward_success(rec, flow, storage)
        await _check_reward_failure(rec, flow)
        await _check_make_up(rec, storage)
    finally:
        await engine.dispose()
    return rec.report()


def _package() -> Any:
    """取签到插件包本身。"""
    return cast("Any", sys.modules[SIGN_PACKAGE])


def main() -> int:
    """准备隔离环境、加载插件、执行检查并清理临时数据。"""
    tmp_dir = prepare_environment()
    try:
        init_nonebot()
        if not load_plugins(["nonebot_plugin_orm", "src.plugins.sign"]):
            return 1
        return asyncio.run(_run())
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
