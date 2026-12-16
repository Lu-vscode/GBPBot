# 道具状态系统重构 · 实现设计文档

> 依据：本次会话讨论确认的需求与决策（一次性彻底替换旧接口、可修改存量状态键与 data 字段、引入 Pydantic v2、校验后丢弃损坏存量数据、多实例每实例一行 + slot 列存储）。
> 本文档由 agent 编写，是本次实现（道具状态系统重构）的完整设计记录，供审核后执行；讨论中未明确、由本方案决定的细节均记录在此，供后续维护参考。

## 1. 背景与目标

当前道具状态系统（`gbp_item_state` 表 + `core/states.py` 字符串键 API）存在的问题：

- **状态声明分散**：状态键、data 字段名与结构散落在 24 个 `items/*.py` 中（`<item_id>.<slug>` 与历史特例 `curse.250`/`curse.678` 混用）；同一语义的解析容错函数大量重复（`_layers_of` 在 witch/bubble/plus_one_permanent/die/arisa/coco/margo 各有一份，`_state_name`、`_state_count`、`_state_key`、`_next_state_key` 等同理）；字段命名不统一（`user_name`/`names`/`mimic`/`rename`）。
- **跨模块读取靠字面量契约**：arisa/coco/die/margo 直读 `"613.factor"` 的 `layers`，math 直读 `"722.time_zone"` 的 `offset_minutes`/`label`，无类型约束。
- **多实例状态手写键逻辑**：carton（`060.carton.N`）、stone（`723.shield.N`）、invulnerable（`406.invulnerable.N`）各自重复“前缀过滤 + 最小可用序号分配 + 排序”，checkpoint 又是 `131.checkpoint.<分数>` 的自然键形态。
- **写入语义含混**：`ItemState` 同时充当写入模板与持久化值对象，`add_state` 忽略传入的 `expires_at`；更新 data 只能在 `set_state_data`（保留期限）与重新 `add_state`（重置期限）之间二选一；读-改-写（层数累加、冷却刷新、储蓄累加等）不原子。
- **元信息挂载错位**：状态显示名挂在 `ItemDefinition.labels`（靠前缀匹配兜底），到期回调挂在 `ItemBehavior.expire`（按 item_id 分发，同一道具多状态时回调内自行按 key/data 区分）。
- **表结构**：`gbp_item_state` 只有 `(group_id, user_id, state_key, item_id, expires_at, data)`，多实例槽位混在 `state_key` 文本里，`item_id` 与 key 可漂移，无创建/更新时间与数据版本。

目标：

1. **单一事实来源**：每个状态由一份 `StateSpec` 声明（键、归属道具、显示名、范围、数据模型、到期回调），经状态注册表统一管理。
2. **强类型数据**：每个状态绑定一个 Pydantic v2 数据模型，编解码、校验、容错统一由框架完成，删除各模块手写解析函数。
3. **统一生命周期语义**：显式的覆盖写入 / 原子读-改-写 / 多实例槽位 / 群内唯一转移 API；到期回调收归状态声明；跨模块读取经共享 spec 而非字面量。
4. **数据库规范化**：主键加入 `slot` 拆出多实例，删除冗余 `item_id` 列，增加数据版本与时间戳；可一次性迁移存量数据。

## 2. 已确认的关键决策

| # | 问题 | 决策 |
| --- | --- | --- |
| D1 | 旧接口处理 | **一次性彻底替换**：删除 `ItemDefinition.labels`、`ItemBehavior.expire`、按裸字符串状态键的 `add_state/add_states/get_state/set_state_data/remove_state/remove_states/list_state_holders` 等 API，不保留兼容层；全部道具模块同步迁移，契约测试同步更新 |
| D2 | 存量状态键与 data 字段 | **可以修改**：统一状态键规范 `<三位道具编号>.<小写英文 slug>`；历史特例 `curse.250` → `250.quiz`、`curse.678` → `678.worm`；data 字段名统一收敛（见 §9） |
| D3 | data 模型 | **引入 Pydantic v2**：每个状态声明 `BaseModel` 子类（`extra="forbid"`），`pyproject.toml` 显式加入 `pydantic>=2.5.0`（当前环境 2.13.5 已随 nonebot 安装） |
| D4 | 损坏/无法识别的存量数据 | **校验后丢弃并记日志**：迁移脚本按「旧键/旧字段 → 新模型」映射逐条转换与校验；无法解析、校验失败、未知状态键的条目丢弃，输出含（群号、成员、旧键、原因）的迁移清单日志；迁移后表内数据保证合法 |
| D5 | 多实例存储 | **每实例一行 + slot 列**：主键 `(group_id, user_id, state_id, slot)`；单例状态 slot 为空串；`AUTO` 槽位由框架分配/回收最小可用正整数，`KEYED` 槽位由调用方给出自然键（存档点分数） |
| D6 | 表列规范化 | 列 `state_key` → `state_id`；**删除冗余 `item_id` 列**（由 `state_id` 前缀与注册表确定）；新增 `data_version`（当前恒为 1）、`created_at`、`updated_at` |
| D7 | 元信息归属 | 显示名、到期回调、数据模型全部收归 `StateSpec`；`ItemDefinition.labels` 与 `ItemBehavior.expire` 删除；`ItemBehavior` 新增 `durable: bool = False` 标记（由 `durable_behavior` 置位，`register_item` 据此自动注册耐久状态 spec） |
| D8 | 跨模块读取 | 会被其它道具读取的状态（`613.factor`、`722.time_zone`）及公共数据模型集中定义在 `core/state_defs.py`，经 `core` 包导出；items 模块只从 `core` 包导入的契约不变 |
| D9 | 显示名 label 策略 | `StateSpec.label` 可为 `None`（回退道具名称）；`250.quiz` 与耐久状态保持 `None` 以维持原 `state_label` 输出；`000.zero`/`000.rebirth` 新增显式显示名“归零”“新生”（千里眼展示时由“归零者”变为这两个名字，为唯一可见文案变化） |
| D10 | 写入语义 | `set_state` 覆盖写入并按 `duration_seconds` 重算期限（`None`=永久）；`update_state` 单事务原子读-改-写（`KEEP_EXPIRY` 哨兵保留原期限，updater 返回 `None` 表示删除）；保留过期未清理状态在覆盖/删除路径补发到期回调、定时原子清理、`group_lock`、`state_version` |
| D11 | 验证方式 | 数据库行为用一次性 `tests/_tmp/state_probe.py` 验证后删除；更新现有契约测试并补纯内存状态检查；不更新不运行 `legacy/stress` |

## 3. 总体架构

```
src/plugins/item/
├── core/
│   ├── state_spec.py      # 新增：StateData 基类、StateScope/SlotMode、StateSpec、ItemState
│   │                      #   值对象、状态注册表（register_state/get_state_spec/iter_state_specs/
│   │                      #   state_label）、state_version 计数
│   ├── state_defs.py      # 新增：公共数据模型（LayersData/NameOverrideData/TimeZoneData/
│   │                      #   DurabilityData）与共享状态 FACTOR_STATE / TIME_ZONE_STATE
│   ├── states.py          # 重写：强类型状态 API（set_state/update_state/get_state/remove_state/
│   │                      #   remove_states/list_states/list_holders/add_instance/list_instances/
│   │                      #   remove_instance/transfer_state/purge_expired_states/
│   │                      #   dispatch_expired_states）
│   ├── context.py         # 修改：ItemStateExpireContext → StateExpireContext（携带强类型状态）
│   ├── definition.py      # 修改：删 labels 与 _StateExpireHandler；ItemBehavior 删 expire、增 durable
│   ├── registry.py        # 修改：移除 labels 汇总与 state_label（迁入 state_spec）；
│   │                      #   register_item 对 durable 行为自动注册耐久状态 spec
│   ├── naming.py          # 修改：add_name_rule(spec, priority) 读取 NameOverrideData
│   ├── durability.py      # 重写：基于新状态 API 与 DurabilityData
│   └── __init__.py        # 修改：导出调整（见 §11.3）
├── storage/
│   ├── models.py          # 修改：ItemStateRow 新列（见 §7）
│   ├── states.py          # 重写：新表结构的原始读写原语（原始行对象 StoredState，不含 Pydantic）
│   └── __init__.py        # 修改：不再导出 ItemState（值对象迁入 core/state_spec.py）
├── items/*.py            # 涉及状态的 24 个模块迁移（见 §11.1）；其余模块无需改动
├── cleanup.py            # 适配新清理返回值（保持 30 秒定时）
scripts/data/
├── edit/_states.py       # 适配新表结构与校验（见 §10.3）
├── migrate_orm.py        # 同步旧 JSON 迁移脚本的状态写入格式与映射（见 §10.4）
migrations/versions/7f3c1a9d2b6e_refactor_item_states.py  # 新增：表重建 + 数据迁移（见 §10.2）
tests/item/
├── test_item_contracts.py # 更新状态显示名/导出/新状态注册表检查
└── test_item_register.py  # 归因重导时同步清理/恢复状态注册表
docs/plan/
├── item-state.md         # 本文档
├── item.md / orm-storage.md # 同步旧描述（见 §12）
```

依赖方向不变：`config → core → commands/exchange/services/cleanup → __init__`；`storage` 与 `core` 内部子模块互相导入具体模块；`items/` 只从 `core` 包导入（共享 spec 也经 `core` 导出）。

## 4. 状态声明模型（core/state_spec.py）

### 4.1 声明与值对象

```python
class StateData(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StateScope(StrEnum):
    MEMBER = "member"              # 每成员单例（默认）
    MEMBER_MULTI = "member_multi"  # 每成员多实例（slot）
    GROUP_UNIQUE = "group_unique"  # 群内唯一持有者（000 的归零/新生）


class SlotMode(StrEnum):
    NONE = "none"    # 单例，slot 恒为空串
    AUTO = "auto"    # 框架分配/回收最小可用正整数槽位
    KEYED = "keyed"  # 调用方提供自然键槽位（如存档点分数）


# 到期回调：拿到强类型状态（StateExpireContext[M]）；字符串前向引用
StateExpireHandler = Callable[["StateExpireContext[Any]"], Awaitable[None]]


@dataclass(frozen=True)
class StateSpec(Generic[M]):
    key: str                       # 状态 ID："<三位道具编号>.<slug>"
    item_id: str                   # 归属道具编号（必须等于 key 的前缀）
    label: str | None              # 显示名；None 表示回退道具名称
    data_model: type[M]            # StateData 子类
    scope: StateScope = StateScope.MEMBER
    slot_mode: SlotMode = SlotMode.NONE
    expire: StateExpireHandler | None = None


@dataclass(frozen=True)
class ItemState(Generic[M]):
    spec: StateSpec[M]
    slot: str                      # 单例为空串
    expires_at: float | None       # Unix 时间戳；None 表示永久
    data: M

    @property
    def key(self) -> str: return self.spec.key
    @property
    def item_id(self) -> str: return self.spec.item_id
```

### 4.2 注册表与校验

- `register_state(spec)`：道具模块（或 `core/state_defs.py`）导入期调用，校验失败抛 `ValueError`（由 items 加载器记录 warning 并忽略该道具/模块，与 `register_item` 一致）：
  - `key` 必须匹配正则 `^\d{3}\.[a-z][a-z0-9_]*$`（三位数字道具编号 + 点 + 小写英文/数字/下划线 slug）；
  - `item_id` 为三位数字字符串且等于 `key` 前缀；
  - `key` 全局唯一（重复注册抛错）；
  - `data_model` 必须是 `StateData` 子类；
  - `MEMBER` / `GROUP_UNIQUE` 必须搭配 `slot_mode=NONE`；`MEMBER_MULTI` 必须搭配 `AUTO` 或 `KEYED`。
  - **不校验归属道具是否已注册**：`core` 先于道具模块加载，`core/state_defs.py` 的共享 spec 在 core 导入时即注册；归属关系由契约测试统一检查（`spec.item_id` 必须存在于已注册道具集合）。
- 注册表接口：`register_state`、`get_state_spec(key)`、`iter_state_specs()`（按 key 升序）；`state_label(state)`：`spec.label` 非空用 `spec.label`，否则已注册道具的名称，道具未注册回退 `spec.key`。
- `state_version()` / `bump_state_version()` 随状态注册表迁入本模块（`core` 统一导出，签名不变）。
- 状态定义位置：
  - **道具私有状态**：在产生它的 `items/*.py` 内定义数据模型与 `StateSpec` 并调用 `register_state`；
  - **跨模块共享状态**：集中定义在 `core/state_defs.py`（见 §5），随 core 导入自动注册，产生方与读取方都从 `core` 导入同一对象。

### 4.3 ItemDefinition / ItemBehavior 调整

- `ItemDefinition` 删除 `labels` 字段（显示名改由 `StateSpec.label` 提供）。
- `ItemBehavior` 删除 `expire` 字段，新增 `durable: bool = False` 字段（`durable_behavior()` 返回的行为块置 `durable=True`）。
- `register_item` 遇到 `behavior.durable` 为真时，自动注册该道具的耐久状态 spec：`StateSpec(key=f"{item_id}.durability", item_id=item_id, label=None, data_model=DurabilityData, scope=MEMBER)`（key 已被占用视为开发错误抛 `ValueError`）。10 件耐久道具（130、095、132~136、251、664、886）因此都有已注册的耐久状态。

## 5. Pydantic 数据模型与跨模块共享状态（core/state_defs.py）

### 5.1 公共数据模型

```python
class LayersData(StateData):
    layers: int = Field(ge=1)

class NameOverrideData(StateData):
    names: list[str]        # 候选原名（name_variants 生成，长名在前由 naming 内部排序）
    replacement: str        # 替换后的称呼

class TimeZoneData(StateData):
    offset_minutes: int = Field(ge=-720, le=840)  # UTC-12 ~ UTC+14

    @property
    def label(self) -> str: ...  # 由偏移量派生 "UTC±H" / "UTC±H:MM"

class DurabilityData(StateData):
    remaining: list[int]    # 各耗损副本剩余耐久，每项 >= 1（字段校验器）
```

- 编码：写库 `data.model_dump(mode="json")`；读取：`spec.data_model.model_validate(row.data)`。
- 容错：解码/校验失败时记录 warning（含群号、成员、state_id、slot、错误摘要）并视为该状态不存在（不自动删库；正常写入路径均经模型构造，运行期不会再产生非法数据，迁移阶段已按 D4 清理存量非法数据）。
- 写入 API 的记录参数类型为 `spec.data_model` 实例，`extra="forbid"` 等校验由 Pydantic 在构造期完成，不再需要各模块手写 `isinstance` 兜底解析。
- 字段命名统一（详见 §9 映射表）：`user_name`/`target_name` → `name`、`bot_self_id` → `bot_id`、`target` → `target_id`、`mimic`/`rename` → `replacement`；冗余字段删除（checkpoint 的 `score` 由 slot 表达、time_zone 的 `label` 改为计算属性、carton 空串改 `null`）。

### 5.2 跨模块共享状态（随 core 导入注册）

```python
FACTOR_STATE = StateSpec(
    key="613.factor", item_id="613", label="魔女因子", data_model=LayersData
)
TIME_ZONE_STATE = StateSpec(
    key="722.time_zone", item_id="722", label="晨昏颠倒", data_model=TimeZoneData
)
```

- `FACTOR_STATE`：产生方 `items/witch.py`；读取方 `items/arisa.py`、`items/coco.py`、`items/die.py`、`items/margo.py`（全部改为 `get_state(..., FACTOR_STATE)` 并读 `state.data.layers`）。
- `TIME_ZONE_STATE`：产生方 `items/time_zone.py`；读取方 `items/math.py`（读 `state.data.offset_minutes` 与 `.label` 计算属性）。
- `NameOverrideData` 被 4 个称呼类状态复用；`DurabilityData` 被 `core/durability.py` 与 `register_item` 使用；`LayersData` 作为 `666.ignite`/`924.bubble`/`925.hot_potato` 的数据模型基类（供 coco 的 `_format_states` 按 `isinstance(state.data, LayersData)` 统一附注层数）。

## 6. 状态 API（core/states.py 与 core/context.py）

### 6.1 到期上下文

```python
@dataclass
class StateExpireContext(Generic[M]):
    group_id: int
    user_id: int
    slot: str
    state: ItemState[M]
```

删除 `ItemStateExpireContext`；`dispatch_expired_states(entries)` 按 `entry.state.spec.expire` 分发，未声明回调静默跳过，单条异常只记错误日志（现状语义不变）。

### 6.2 单例状态 API

- `set_state(group_id, user_id, spec, data, *, duration_seconds=None) -> None`
  覆盖写入并重算期限（`duration_seconds=None` 为永久，否则自当前时刻起持续指定秒数）；同键旧状态若已过期未清理，在写入后补发其到期回调（沿用现语义）；`spec` 必须为 `MEMBER` / `GROUP_UNIQUE` 单例 scope（`MEMBER_MULTI` 请用 `*_instance` API）。
- `update_state(group_id, user_id, spec, updater: Callable[[M], M | None], *, duration_seconds: float | None | _Keep = KEEP_EXPIRY) -> ItemState[M] | None`
  **单事务原子读-改-写**：状态缺失或已过期时返回 `None` 且不调用 `updater`；`updater` 接收当前数据模型并返回新数据（写回、刷新 `updated_at`、递增 `state_version`）或 `None`（在事务内删除该状态）；`duration_seconds` 为 `KEEP_EXPIRY`（默认）保留原 `expires_at`，数值重算期限，`None` 改为永久。返回更新后的状态（删除时返回 `None`）。
  典型用途：泡沫/烫手山芋层数写入、点火/无懈可击扣层并可能删除、储蓄累加（保留期限）、复得当天次数刷新、零的冷却记录。
- `get_state(group_id, user_id, spec) -> ItemState[M] | None`：仅返回有效状态（已过期未清理视为不存在，不删库）。
- `remove_state(group_id, user_id, spec) -> bool`；`remove_states(group_id, user_id, targets: Sequence[tuple[StateSpec, str]]) -> int`（单事务批量删除，`slot` 省略时用 `""`；被删除的已过期未清理条目补发到期回调）。
- `list_states(group_id, user_id, *, spec=None) -> list[ItemState[Any]]`：返回全部有效状态（可按 spec 过滤），按 `(key, slot)` 升序。
- `list_holders(group_id, spec) -> list[tuple[int, ItemState]]`：返回群内持有指定单例状态的有效成员，按 QQ 号升序（供 naming、worm 计数、zero 旧持有者查询）。

### 6.3 多实例状态 API（MEMBER_MULTI）

- `add_instance(group_id, user_id, spec, data, *, duration_seconds=None, slot: str | None = None) -> ItemState[M]`
  新增一个实例并返回其状态：`AUTO` 模式下 `slot=None` 由框架在现存**有效**实例中取最小可用正整数（字符串形式，如 `"1"`）并在同一事务内写入；若该槽位存在已过期未清理的旧行，先删除并返回/补发其到期回调；`KEYED` 模式必须提供 `slot`。`spec` 非 `MEMBER_MULTI` 抛 `ValueError`（开发错误）。
- `list_instances(group_id, user_id, spec, *, order: Literal["slot", "expiry"] = "slot") -> list[ItemState[M]]`
  `slot` 排序：`AUTO` 按整数值升序（非法槽位排最后），`KEYED` 按字符串升序；`expiry` 排序：按 `expires_at` 升序、`None` 最前（对应护盾/无懈可击“优先消耗最早到期的一份”）。
- `remove_instance(group_id, user_id, spec, slot) -> bool`：等价 `remove_state(..., slot=slot)`。
- 覆盖语义：对 `MEMBER_MULTI` 显式指定 `slot` 写入时同样按 `(group, user, state_id, slot)` UPSERT（checkpoint 同分数份数刷新等）。

### 6.4 群内唯一状态（GROUP_UNIQUE）

- `transfer_state(group_id, user_id, spec, data, *, duration_seconds=None) -> tuple[ItemState[M], list[tuple[int, ItemState]]]`
  单事务完成：删除同群该状态的全部其它持有者（任意成员/槽位）、写入新持有者；返回（新状态, 被顶替的旧持有者列表）。供 `000.zero`/`000.rebirth` 使用，旧持有者列表用于“失去”播报。
- 普通 `set_state` 对 `GROUP_UNIQUE` spec 也允许写入（同成员覆盖），但不自动清除其它持有者；需要唯一性保证的场景一律使用 `transfer_state`。

### 6.5 清理与缓存失效

- `purge_expired_states() -> list[StateExpireContext]`：单条 `DELETE ... RETURNING` 原子取回全部过期行并返回（无清理时不写库、不递增版本）；`cleanup.py` 维持 30 秒定时：`purge_expired_states()` → `dispatch_expired_states(expired)`。
- `state_version()` 在 set/update/remove/transfer/instance 增删/清理后递增；`naming.py` 缓存失效逻辑不变。
- 所有写操作单事务完成；多步业务流程（校验 → 消耗 → 效果登记等）仍由 `group_lock(group_id)` 串行化。

## 7. 存储层（storage/models.py 与 storage/states.py）

### 7.1 表结构（`gbp_item_state`）

```sql
CREATE TABLE gbp_item_state (
    group_id     INTEGER NOT NULL,
    user_id      INTEGER NOT NULL,
    state_id     VARCHAR(64) NOT NULL,      -- 状态 ID："<道具编号>.<slug>"
    slot         VARCHAR(32) NOT NULL DEFAULT '',  -- 多实例槽位；单例为空串
    expires_at   FLOAT,                     -- NULL 表示永久
    data         JSON NOT NULL,             -- Pydantic 模型 model_dump(mode="json")
    data_version INTEGER NOT NULL DEFAULT 1,
    created_at   FLOAT NOT NULL,            -- Unix 时间戳（墙钟）
    updated_at   FLOAT NOT NULL,
    PRIMARY KEY (group_id, user_id, state_id, slot)
);
CREATE INDEX ix_gbp_item_state_expires ON gbp_item_state (expires_at);
CREATE INDEX ix_gbp_item_state_group_state ON gbp_item_state (group_id, state_id);
```

- 模型类名保持 `ItemStateRow`（不与值对象 `ItemState` 混淆）；删除 `item_id`、`state_key` 列。
- `ix_gbp_item_state_expires` 供定时清理；`ix_gbp_item_state_group_state` 供 `list_holders` / `transfer_state` 按群+状态查询。

### 7.2 原始读写原语（storage/states.py）

存储层只做数据库读写（参数/返回为原始 dict 与 `StoredState` 数据类：`state_id, slot, expires_at, data: dict, data_version, created_at, updated_at`），不做 Pydantic 编解码与业务校验；每个函数自开单事务 `async with get_session() as session, session.begin():`：

- `load_rows(group_id, user_id, state_id=None) -> list[StoredState]`
- `fetch_row(group_id, user_id, state_id, slot) -> StoredState | None`
- `write_row(group_id, user_id, state_id, slot, data, expires_at, *, now) -> list[StoredState]`：先 `DELETE ... RETURNING` 该主键下已过期未清理的旧行，再 `INSERT ... ON CONFLICT DO UPDATE`（更新 `data`、`expires_at`、`updated_at`，保留 `created_at`），返回被顶掉的过期旧行（供 core 补发到期回调）。
- `mutate_row(group_id, user_id, state_id, slot, mutate: Callable[[StoredState | None], _RowAction], *, now) -> ...`：**回调式原子更新原语**——事务内读取当前行，调用 core 传入的 `mutate`（在事务内完成解码、调用用户 updater、编码），按结果写回（保留/重置/清除 `expires_at`、递增 `updated_at`）或删除行；core 的 `update_state` 基于它实现单事务读-改-写。
- `insert_auto_slot(group_id, user_id, state_id, data, expires_at, *, now) -> tuple[str, list[StoredState]]`：事务内查询该成员该状态的有效槽位，取最小可用正整数，处理同槽位过期旧行后写入（供 `add_instance`）。
- `replace_group_unique(group_id, user_id, state_id, data, expires_at, *, now) -> tuple[StoredState, list[tuple[int, StoredState]]]`：事务内删除同群其它持有者并写入新行（供 `transfer_state`）。
- `delete_rows(group_id, user_id, targets, *, now) -> list[StoredState]`：`DELETE ... RETURNING` 批量删除并返回。
- `select_holders(group_id, state_id, *, now) -> list[tuple[int, StoredState]]`：按 `user_id` 升序返回有效持有者。
- `take_expired_rows(*, now) -> list[tuple[int, int, StoredState]]`：单条 `DELETE ... RETURNING` 原子取回过期行。

## 8. 命名改写（core/naming.py）

- 称呼类状态统一使用 `NameOverrideData(names, replacement)` 与 `add_name_rule(spec: StateSpec[NameOverrideData], *, priority: int = Quality.GRAY)`：
  - 规则保存 `StateSpec` 而非字符串状态键；不再接受自定义 resolver 回调（替换文案统一取 `state.data.replacement`，空字符串视为不改写）；
  - 候选原名取 `state.data.names`；`_collect_group_names` 经 `list_holders(group_id, spec)` 读取；
  - 同 spec 重复注册覆盖旧规则（沿用现状）；优先级大小语义不变（130 改名 蓝 > 664 模仿 绿 > 680 龙 灰 > 678 区 黑诅咒）。
- 4 个称呼类状态的写入方在登记状态时构造 `NameOverrideData(names=name_variants(原名), replacement=替换称呼)`：678 固定“区宝宝”、680.dragon 固定“龙”、130 新名称、664 模仿对象名称。
- `name_variants` 保留；删除 `NAMES_KEY` 常量（由数据模型字段取代）。
- 缓存（`_group_rewriters`）与 `state_version` 失效机制不变。

## 9. 全部状态清单与迁移映射

说明：所有状态的期限均由调用方在写入时直接传入 `duration_seconds`（支持动态时长，如按魔女因子层数计算），不写入 StateSpec；“旧 data → 新 data”中未特别标注的字段保持不变。`StateData` 表示空模型（无字段）。

| 新 state_id | 旧 state_key | 道具 | 显示名 label | 范围·槽位 | 期限（写入时传入） | 数据模型（新字段） | 旧 data → 新 data |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `613.factor` | `613.factor` | 613 魔女化 | 魔女因子 | MEMBER | 永久 | `LayersData(layers≥1)`（共享 spec） | 不变 |
| `613.remains` | `613.remains` | 613 魔女化 | 残骸 | MEMBER | 永久 | `StateData{}` | 不变 |
| `666.ignite` | `666.ignite` | 666 紫藤亚里沙 | 点火 | MEMBER | 永久 | `IgniteData(layers≥1, curse_id: str)` | 不变 |
| `924.bubble` | `924.bubble` | 924 击鼓传花 | 泡沫 | MEMBER | 1 小时（层数变化重置） | `BubbleData(layers≥1, name: str)` | `user_name` → `name` |
| `925.hot_potato` | `925.hot_potato` | 925 烫手山芋 | 烫手山芋 | MEMBER | 12 小时 | 同上 `BubbleData` | `user_name` → `name` |
| `060.carton` | `060.carton.<N>` | 060 一次性纸箱 | 纸箱 | MEMBER_MULTI · AUTO | 永久 | `CartonData(item_id: str \| None = None)` | 键拆为 slot=`<N>`；空箱 `""` → `null` |
| `131.checkpoint` | `131.checkpoint.<score>` | 131 存档 | 存档点 | MEMBER_MULTI · KEYED | 永久 | `CheckpointData(count≥1 = 1)`；slot=`<score>` | 键拆为 slot=`<score>`；删除 `score` 字段（校验与 slot 一致） |
| `669.clairvoyance` | `669.clairvoyance` | 669 泽渡可可 | 千里眼 | MEMBER | 魔女因子层数×1 天 | `StateData{}` | 不变 |
| `569.hide` | `569.hide` | 569 躲藏 | 躲藏 | MEMBER | 1 小时 | `StateData{}` | 不变 |
| `659.die` | `659.die` | 659 二阶堂希罗 | 死亡回溯 | MEMBER | (层数//3+1) 天 | `DieData(scores: list[DieScoreLine{user_id,name,score}], items: dict[str,dict[str,int]])` | `scores` 三元列表 → 对象列表（见下） |
| `121.gesture` | `121.gesture` | 121 原始力量 | 石头 | MEMBER | 1 小时 | `StateData{}` | 不变 |
| `122.gesture` | `122.gesture` | 122 剪刀手 | 剪刀 | MEMBER | 1 小时 | `StateData{}` | 不变 |
| `123.gesture` | `123.gesture` | 123 以柔克刚 | 布 | MEMBER | 1 小时 | `StateData{}` | 不变 |
| `124.gesture` | `124.gesture` | 124 平胜 | 破平 | MEMBER | 1 小时 | `StateData{}` | 不变 |
| `406.invulnerable` | `406.invulnerable.<N>` | 406 无懈可击 | 无懈可击 | MEMBER_MULTI · AUTO | 1 小时/实例 | `StateData{}` | 键拆为 slot=`<N>` |
| `712.luck` | `712.luck` | 712 强运 | 强运 | MEMBER | 3 小时 | `StateData{}` | 不变 |
| `664.mimic` | `664.mimic` | 664 宝生玛格 | 模仿 | MEMBER | 1 天 | `NameOverrideData(names, replacement)` | `mimic` → `replacement` |
| `250.quiz` | `curse.250` | 250 數學難題 | `None`（回退道具名） | MEMBER | 10 分钟 | `QuizData(answer: int, name: str, bot_id: str)` | 键改名；`user_name` → `name`、`bot_self_id` → `bot_id` |
| `404.not_found` | `404.not_found` | 404 | 404 | MEMBER | 12 小时 | `StateData{}` | 不变 |
| `314.ouroboros` | `314.ouroboros` | 314 衔尾蛇 | 衔尾蛇 | MEMBER | 1 天 | `StateData{}` | 不变 |
| `711.partition` | `711.partition` | 711 隔断 | 隔断 | MEMBER | 1 小时 | `PartitionData(target_id: int, target_name: str)` | `target` → `target_id` |
| `411.plus_one` | `411.plus_one` | 411 +1 | +1 | MEMBER | 永久 | `LayersData(layers≥1)` | 不变 |
| `325.regain` | `325.regain` | 325 复得之轮 | 复得 | MEMBER | n 天 | `RegainData(days≥1, day: str \| None = None, uses: int = 0)` | 缺省补齐 `day=null`、`uses=0` |
| `130.rename` | `130.rename` | 130 识之律者 | 改名 | MEMBER | 1 天 | `NameOverrideData(names, replacement)` | `rename` → `replacement` |
| `184.save` | `184.save` | 184 储蓄罐 | 储蓄 | MEMBER | 1 天 | `SaveData(score≥0 = 0)` | 不变 |
| `723.shield` | `723.shield.<N>` | 723 坚如磐石 | 玉璋护盾 | MEMBER_MULTI · AUTO | 1 小时/层 | `StateData{}` | 键拆为 slot=`<N>` |
| `128.cowardice` | `128.cowardice` | 128 投降 | 怯战 | MEMBER | 1 天 | `StateData{}` | 不变 |
| `722.time_zone` | `722.time_zone` | 722 晨昏颠倒 | 晨昏颠倒 | MEMBER | 7 天 | `TimeZoneData(offset_minutes)`（共享 spec，`.label` 计算属性） | 删除 `label` 字段（迁移时忽略） |
| `678.worm` | `curse.678` | 678 ！？区区？！ | 区 | MEMBER | 1 天 | `NameOverrideData(names, replacement)` | 键改名；补 `replacement="区宝宝"` |
| `680.true_dragon` | `680.true_dragon` | 680 化区成龙 | 真龙 | MEMBER | 永久 | `StateData{}` | 不变 |
| `680.dragon` | `680.dragon` | 680 化区成龙 | 龙 | MEMBER | 1 天 | `NameOverrideData(names, replacement)` | 补 `replacement="龙"` |
| `000.zero` | `000.zero` | 000 归零者 | 归零 | GROUP_UNIQUE | 永久 | `CooldownData(name: str, ready_at: float \| None = None)` | `user_name` → `name` |
| `000.rebirth` | `000.rebirth` | 000 归零者 | 新生 | GROUP_UNIQUE | 永久 | `CooldownData(name, ready_at)` | `user_name` → `name` |
| `<item_id>.durability` | 同左 | 130、095、132~136、251、664、886（10 件） | `None`（回退道具名） | MEMBER | 永久 | `DurabilityData(remaining: list[int])`（≥1） | 不变（spec 由 `register_item` 自动注册） |

补充说明：

- **到期回调**：仅 `924.bubble`、`925.hot_potato`、`250.quiz` 声明 `StateSpec.expire`（对应现 `_handle_state_expire`/`_handle_hot_potato_expire`/`_handle_state_expire`，迁入状态声明）；其余状态无到期回调。`StateExpireContext` 中强类型 `state.data` 直接提供 `layers`/`name`/`answer`/`bot_id`，不再需要 `_layers_of`/`_state_name`。
- **`659.die` 数据迁移**：`scores` 旧格式 `[[QQ号, 昵称, 分数], ...]` → `[{"user_id": QQ号, "name": 昵称, "score": 分数}, ...]`；`items` 格式不变（`{QQ号字符串: {道具编号: 数量}}`，数量为正整数，QQ 号键为数字字符串）；任一字段不符合校验则整条状态丢弃。
- **`131.checkpoint`**：旧 `data.score` 必须等于 slot 解析出的整数，否则丢弃；`count` 为正整数（缺失按 1，现有数据恒有该字段）。
- **`060.carton`**：`item_id` 为空字符串视为空箱（迁移为 `null`），否则必须为三位数字字符串。
- **`406.invulnerable`/`723.shield`/`060.carton`**：旧键后缀必须为 ASCII 正整数，否则丢弃。
- **`250.quiz` 与耐久状态** `label=None`：`state_label` 回退道具名称，与原输出一致（“挑戰數學有趣的難題”、各耐久道具名称）。
- **`000.zero`/`000.rebirth`**：旧实现无显式显示名（`state_label` 回退道具名“归零者”）；新显式显示名“归零”“新生”，仅影响千里眼查看持有者状态时的展示文本。

## 10. 数据库变更与迁移

### 10.1 生成方式

- 模型改完后用 `python -m scripts.data.orm revision -m "refactor item states"` 生成 revision 骨架（先确认当前库在 head `2a06b8313192`），再**手工改写**为表重建 + 数据迁移版本（autogenerate 只处理结构，无法完成键拆分与字段转换）。
- 沿用既有 revision 签名 `def upgrade(name: str = "")` / `def downgrade(name: str = "")` 并保留 `if name: return` 守卫。
- 迁移 revision **自包含**：不 import 插件代码与 Pydantic 模型（避免后续模型演进破坏历史迁移），在文件内实现与 §5/§9 一一对应的映射、转换与等价校验函数。

### 10.2 upgrade / downgrade 流程

`upgrade`（单个 revision 内顺序执行）：

1. 创建新表 `gbp_item_state_v2`（§7.1 的列与主键，暂不建索引）。
2. `SELECT group_id, user_id, state_key, item_id, expires_at, data FROM gbp_item_state ORDER BY group_id, user_id, state_key` 逐行处理：
   - **键解析**：按 §9 映射表匹配新 `state_id` 与 `slot`（精确键、`060.carton.<N>`/`723.shield.<N>`/`406.invulnerable.<N>`、`131.checkpoint.<score>`、`<item_id>.durability` 耐久白名单）；匹配不到 → 丢弃并记日志。
   - **data 转换**：按 §9“旧 data → 新 data”转换（字典键重命名、字段补齐/删除、`659.die` 分数条目结构转换等）；非法 JSON / 非对象 / 字段类型或范围不符 / 必需字段缺失 → 丢弃并记日志。
   - 合法条目写入 v2：`expires_at` 原样保留，`data_version=1`，`created_at=updated_at=当前时间`。
3. 丢弃日志：使用 `logging` 的 migration logger 逐条输出 warning（群号、成员、旧状态键、原因），结尾输出汇总（总行数 / 迁移数 / 丢弃数）；`python -m scripts.data.orm upgrade head` 时直接可见。
4. `DROP TABLE gbp_item_state`；`ALTER TABLE gbp_item_state_v2 RENAME TO gbp_item_state`；创建两个索引（`ix_gbp_item_state_expires`、`ix_gbp_item_state_group_state`）。

`downgrade`（尽力恢复，被丢弃的旧行无法恢复）：

1. 新建旧结构表 `gbp_item_state_v2`（原 6 列与主键）。
2. 逐行反向映射：`state_id`/`slot` → 旧 `state_key`（MULTI 拼接后缀）、旧 `item_id`（取 state_id 前缀）、data 反向字段改名（`name`→`user_name`、`bot_id`→`bot_self_id`、`target_id`→`target`、`replacement`→`mimic`/`rename`、678/680 删 `replacement`、`time_zone` 补派生 `label`、`checkpoint` 补 `score=int(slot)`、`carton` `null`→`""`、`659.die` 对象列表转三元列表等）、丢弃 `data_version/created_at/updated_at`。
3. 替换旧表并重建 `ix_gbp_item_state_expires`。

### 10.3 运维 CLI（scripts/data/edit/_states.py）

- 表名不变（`gbp_item_state`）；列改为新结构；`list` 展示 `state_id`（多实例附 `[slot]`）、到期时间、`data` 摘要（仍截断 120 字符），支持现有 `-g/-u` 过滤；`clear`（清除某成员全部状态）与 `purge`（清理已过期状态）语义与退出码不变。
- `validate` 更新：群号/QQ 号为正整数；`state_id` 匹配 `^\d{3}\.[a-z][a-z0-9_]*$`；`slot` 为字符串；`expires_at` 为 NULL 或数值；`data` 为合法 JSON 对象；`data_version` 为正整数；`created_at`/`updated_at` 为数值。
- 同步模块 docstring 与 `scripts/data/edit/__init__.py` 中的说明。

### 10.4 旧 JSON 迁移脚本同步（scripts/data/migrate_orm.py）

该脚本为一次性历史工具，但其 docstring 约定“表结构变更时必须同步维护”：

- `_KEY_COLUMNS[STATE_TABLE]` 改为 `group_id, user_id, state_id, slot`；`_write_states` 按新列写入（`data_version=1`、时间戳为当前时刻）。
- `_normalize_state_entry` 内嵌与 §10.2 相同的旧键/旧字段映射与校验（旧 JSON 条目仍为 `{key, item_id, expires_at, data}`），映射输出与 Alembic revision 保持一致。
- 处理策略沿用该脚本既有约定：校验失败记为 issues 并拒绝迁移（可修正后重跑），不静默丢弃。
- 用临时验证脚本交叉验证“同一旧条目经 Alembic 映射与经 migrate_orm 映射得到相同结果”。

### 10.5 生产迁移步骤（由用户执行）

停服 → 备份数据库（`gbpedit backup` 生成整库快照）→ `python -m scripts.data.orm upgrade head`（查看迁移/丢弃汇总日志，确认丢弃条数可接受）→ 启服。`.env.prod` 的 `ALEMBIC_STARTUP_CHECK=true` 保证未迁移时拒绝启动；回滚为 `downgrade -1` + 回退代码版本（丢弃的旧行不恢复，需用备份快照恢复）。

## 11. 代码改造清单

### 11.1 道具模块（按状态归属）

- **arisa.py（666）**：定义 `IgniteData(LayersData)`（+`curse_id: str`）与 `IGNITE_STATE` spec；读 `FACTOR_STATE`（`state.data.layers`）；点火扣层改为 `update_state`（返回 `None` 删除，替换现 `set_state_data`/`remove_state` 分支）；删 `_layers_of` 与 `labels`。
- **bubble.py（924/925）**：定义 `BubbleData(LayersData)`（+`name: str`）与两个带 `expire` 的 spec；登记状态写入 `BubbleData(layers=…, name=…)`；到期回调改读 `context.state.data.layers/name`；删 `_layers_of`/`_state_name`/`labels`/`ItemBehavior.expire`。
- **carton.py（060）**：`CartonData(item_id: str | None = None)` + `MEMBER_MULTI · AUTO` spec；`_cartons` 改 `list_instances`（slot 升序即序号升序）；新建用 `add_instance`；存入/拦截诅咒用 `update_state`（或 `set_state` 指定 slot）；拆箱用 `remove_instance`；序号展示取 `int(state.slot)`；删 `_next_carton_key`/`_STATE_KEY_PREFIX`/`labels`。
- **checkpoint.py（131）**：`CheckpointData(count≥1)` + `MEMBER_MULTI · KEYED` spec；`_state_key(score)` 改为 `slot=str(score)`；查/写改 `get_state(spec, slot=…)` / `set_state(spec, data, slot=…)` / `update_state`；`_checkpoints` 用 `list_instances` 取 `int(state.slot)` 为分数并按分数降序；删 `_state_score`/`_state_count`/前缀逻辑/`labels`。
- **coco.py（669/569）**：两个 `StateData` spec（空数据）；读 `FACTOR_STATE`；`_format_states` 用 `state_label(state)`，层数展示改 `isinstance(state.data, LayersData)` 后取 `data.layers`；删 `_layers_of`/`labels`。
- **die.py（659）**：定义 `DieScoreLine`、`DieData` 与 spec；读 `FACTOR_STATE`；登记时写入强类型快照；回溯指令直接读 `state.data.scores/items`；删 `_parse_scores`/`_parse_items`/`_factor_layers`/`_layers_of`/`labels`。
- **gesture.py（121~124）**：每个 meta 生成 `StateSpec(key=f"{item_id}.gesture", label=meta.state_label, data_model=StateData)`；`_held_gesture_meta` 仍按 `state.item_id in _META_BY_ID` 匹配；写入改 `set_state(spec, StateData(), duration_seconds=…)`；删 `_GestureItem.state_key` 字符串属性与 `labels`。
- **invulnerable.py（406）**：`StateData` + `MEMBER_MULTI · AUTO` spec；使用 `add_instance`；拦截消耗用 `list_instances(order="expiry")` 后 `remove_instance`；删 `_active_states`/`_next_state_key`。
- **luck.py / not_found.py / ouroboros.py / surrender.py**：`StateData` spec，`set_state`/`get_state`；删 `labels`（luck 原先未声明 label，新 spec 显式“强运”）。
- **margo.py（664）**：`NameOverrideData` spec；`add_name_rule(MIMIC_STATE, priority=Quality.GREEN)`；登记数据 `NameOverrideData(names=name_variants(user_name), replacement=target_name)`；读 `FACTOR_STATE`；删 `_layers_of`/`_mimic_of`/字段键常量/`labels`。
- **math.py（250/251）**：`QuizData(answer, name, bot_id)` + 带 `expire` 的 spec；到期回调直接读强类型字段；手表读 `TIME_ZONE_STATE` 的 `offset_minutes` 与 `.label`；删 `_state_name`/`labels`/`ItemBehavior.expire`。
- **partition.py（711）**：`PartitionData(target_id, target_name)` spec；写入双向状态；读状态直接用强类型字段；删 `_state_target*`。
- **plus_one_permanent.py（411）**：`LayersData` spec；签到加成读 `state.data.layers`；删 `_layers_of`/`labels`。
- **regain.py（325）**：`RegainData(days, day, uses)` spec；登记 `set_state`；触发时 `update_state(..., duration_seconds=KEEP_EXPIRY)` 原子更新当天次数；删 `_state_days`/`_used_today`/字段键常量。
- **rename.py（130）**：`NameOverrideData` spec；`add_name_rule(RENAME_STATE, priority=Quality.BLUE)`；删 `_rename_of`/`_NEW_NAME_KEY`/`labels`。
- **save.py（184）**：`SaveData(score≥0)` spec；使用 `set_state`（已有储蓄分数取自 `state.data.score`）；胜方累加减分改 `update_state(..., duration_seconds=KEEP_EXPIRY)` 原子读改写；删 `_savings_of`/`_SCORE_KEY`。
- **stone.py（723）**：`StateData` + `MEMBER_MULTI · AUTO` spec；`add_instance`/`list_instances(order="expiry")`/`remove_instance`；删 `_active_states`/`_next_state_key`/`labels`。
- **time_zone.py（722）**：使用共享 `TIME_ZONE_STATE` + `TimeZoneData(offset_minutes)`；只写 `offset_minutes`；删 `labels` 与 `_offset_label`（迁移到 `TimeZoneData.label`，模块文案使用 `state.data.label` 或共享格式化函数）。
- **witch.py（613）**：使用共享 `FACTOR_STATE`；定义 `REMAINS_STATE`（`StateData`）；因子层数读写改为强类型；删 `_layers_of`/`_has_state` 字符串键版本/`labels`。
- **worm.py（677~680）**：`WORM_STATE`（`NameOverrideData`，replacement 固定“区宝宝”）、`TRUE_DRAGON_STATE`（`StateData`）、`DRAGON_STATE`（`NameOverrideData`，replacement“龙”）；`add_name_rule(WORM_STATE, priority=Quality.BLACK_CURSE)`、`add_name_rule(DRAGON_STATE, priority=Quality.GRAY)`；`list_holders(group_id, WORM_STATE)` 计数；删 `labels` 与字段键常量。
- **zero.py（000）**：`CooldownData(name, ready_at)` + 两个 `GROUP_UNIQUE` spec；获得时用 `transfer_state`（返回旧持有者列表用于“失去”播报）；清空自己状态用 `list_states` + `remove_states`；冷却刷新用 `set_state`（永久）；删硬编码 `_OWN_STATE_KEYS` 字符串与 `_state_label` 包装。

### 11.2 框架模块

- `core/durability.py`：用 `durability_spec(item_id) = get_state_spec(f"{item_id}.durability")` 与 `DurabilityData` 重写 `remaining_durabilities`/`_store`/`_consume`/`_transferable_count`/`_durability_text`/`move_damaged_instance`/`exhaust_damaged_instance`；对外函数签名不变；`durable_behavior` 返回值设置 `durable=True`。
- `core/state_spec.py`、`core/state_defs.py`、`core/states.py`、`core/context.py`、`core/definition.py`、`core/registry.py`、`core/naming.py`、`core/__init__.py`：按 §4~§8 重写。
- `storage/models.py`、`storage/states.py`、`storage/__init__.py`：按 §7 重写。
- `cleanup.py`：改用新 `purge_expired_states`/`dispatch_expired_states` 返回类型（行为不变）。

### 11.3 core 导出调整（core/__init__.py）

- 删除：`add_state`、`add_states`、`set_state_data`、`list_state_holders`、`ItemStateExpireContext`（字符串键旧 API 与旧上下文）。
- 保留/改签：`ItemState`（改由 `core.state_spec` 定义）、`get_state`、`remove_state`、`remove_states`、`list_states`、`state_label`、`state_version`、`purge_expired_states`、`dispatch_expired_states`、`add_name_rule`、`name_variants`、`durable_behavior`、`remaining_durabilities`、`move_damaged_instance`、`exhaust_damaged_instance` 等。
- 新增：`StateData`、`StateSpec`、`StateScope`、`SlotMode`、`StateExpireContext`、`register_state`、`get_state_spec`、`iter_state_specs`、`set_state`、`update_state`、`KEEP_EXPIRY`、`add_instance`、`list_instances`、`remove_instance`、`transfer_state`、`list_holders`、`LayersData`、`NameOverrideData`、`TimeZoneData`、`DurabilityData`、`FACTOR_STATE`、`TIME_ZONE_STATE`。
- `MIN_CORE_EXPORTS` 常量按新 `core.__all__` 实际数量更新（不高于实际值）。

## 12. 文档同步

| 文件 | 更新内容 |
| --- | --- |
| `docs/plan/item-state.md` | 本文档（新增），作为本次实现与后续维护记录 |
| `docs/plan/item.md` | §4 表结构（`gbp_item_state` 新列与主键）、§5.2 `ItemDefinition`/`ItemBehavior` 字段（删 `labels`/`expire`、增 `durable`）、§5.5 状态 API（新接口）、§5.6 耐久状态自动注册、§5.7 称呼改写（`add_name_rule(spec, priority)` 与 `NameOverrideData`），并加注指向本文档 |
| `docs/plan/orm-storage.md` | §3.3 `gbp_item_state` DDL、§5.2/§7 相关列名描述同步为新表结构 |
| `docs/design/*` | 不修改（按项目约定设计草案不随实现同步） |
| `README.md` / `src/plugins/help_manual.txt` | 不涉及状态结构，无需修改 |

## 13. 测试与验证

### 13.1 契约测试更新

- `tests/item/test_item_contracts.py`：
  - 结构契约不变（items 只从 core 导入、core/storage 不反向依赖上层子包等）；
  - `_check_exports` 的 `MIN_CORE_EXPORTS` 按新导出数量更新；
  - 原 `_check_registry_labels` 重写为状态显示名检查：显式 label（如 `131.checkpoint`→“存档点”）、`label=None` 回退道具名称（如 `250.quiz`、`886.durability`）、道具未注册回退状态键；
  - 断言 `ItemDefinition` 无 `labels` 字段、`ItemBehavior` 无 `expire` 字段、具备 `durable` 字段；
  - 新增状态注册表检查：已注册 spec 数量 ≥43（33 个道具状态 + 10 条耐久状态）、key 格式、key 前缀与 `item_id` 一致、归属道具均已注册、key 无重复；注册校验拒绝非法 key/前缀不符/重复 key/非 `StateData` 模型/scope-slot 不匹配。
- `tests/item/test_item_register.py`：归因重导（清空注册表后重放）时同步快照/清空/恢复状态注册表（含 `core/state_defs.py` 的共享 spec），避免重复注册报错导致 WARN。

### 13.2 一次性临时验证脚本 `tests/_tmp/state_probe.py`

按开发规范独立编写、验证后删除脚本与临时数据；不更新不运行 `legacy/stress`：

1. **环境隔离**：`import nonebot` 前把 `LOCALSTORE_DATA_DIR` 与 `SQLALCHEMY_DATABASE_URL` 指向 `tempfile.mkdtemp()`；对工作区 `data/` 做前后快照确认未写入。
2. **数据模型**：各公共/模块模型编解码 round-trip、`extra="forbid"` 拒绝多余字段、范围校验（layers≥1、remaining 元素≥1、offset 范围等）。
3. **状态注册表**：注册校验（非法 key、前缀不符、重复、非 `StateData`、scope/slot 不匹配）与 `state_label` 三种回退。
4. **单例 API**：`set_state` 覆盖与期限重算（duration=永久/秒数）；`update_state` 原子读-改-写（KEEP 保留期限、数值重算、None 改永久、updater 返回 None 删除、缺失/过期返回 None 且不调用 updater）；读取跳过过期；覆盖/删除过期未清理条目补发到期回调；`purge_expired_states` 原子清理并分发；`state_version` 递增。
5. **多实例**：`AUTO` 槽位分配取最小可用正整数、删除后回收复用、同槽位过期未清理行被覆盖并补发到期回调；`list_instances` 的 `slot` 数值排序（`"10"` 在 `"2"` 之后）与 `expiry` 排序（None 最前）；`KEYED` 槽位（存档点分数含负分）。
6. **GROUP_UNIQUE**：`transfer_state` 单事务移除旧持有者并返回其列表、群内只剩新持有者；`list_holders` 结果正确。
7. **命名改写**：`NameOverrideData` 规则登记、优先级覆盖、缓存随 `state_version` 失效、空 replacement/空 names 跳过。
8. **耐久道具**：`durable_behavior` 自动注册 `<item_id>.durability` spec；`remaining_durabilities`、消耗扣减、`move_damaged_instance`、`exhaust_damaged_instance`、共享行为块（132~136）行为与现状一致。
9. **数据库迁移**：在临时库手工建旧表并插入覆盖 §9 全部映射（33 个状态键 + 耐久族 + 多实例后缀 + 负分存档点 + 已知损坏行/未知键）的样本；执行 `upgrade head`，断言迁移结果逐条正确、损坏行被丢弃且有日志、迁移后所有行可被真实 Pydantic 模型 `model_validate` 通过；`downgrade -1` 后再 `upgrade head` round-trip；同一批样本经 `migrate_orm` 映射与 Alembic 映射结果交叉一致。
10. **CLI 冒烟**：临时库上 `gbpedit states list/clear/purge` 与 `verify` 正常；`scripts/data/edit` 校验规则覆盖新列。
11. **代表性道具流程**：bubble/math 到期回调、zero 转移与清空、carton 存/拆箱与诅咒拦截、checkpoint 存档/读档、称呼类 4 状态优先级改写、613 层数累加与第 14 层转残骸、411 签到加成、184 胜负结算与取出、325 触发次数、711 隔断阻断、耐久转移等抽检。
12. **静态检查**：`ruff check`、`ruff format --check`、`pyright`。

### 13.3 生产验收（由用户执行）

停服 → 备份 → `python -m scripts.data.orm upgrade head`（确认丢弃汇总）→ 启服 → 抽查库存/状态/耐久/称呼改写。

## 14. 边界与风险

| 场景/风险 | 处理 |
| --- | --- |
| 存量数据键/字段异常或未知状态键 | 迁移时按 §9 映射与等价校验；无法解析/校验失败/未知键丢弃并逐条记日志（群号、成员、旧键、原因），结尾汇总数量；升级前先备份数据库快照 |
| 迁移 revision 依赖易变插件代码 | revision 自包含映射与校验函数；验证脚本用真实 Pydantic 模型对迁移结果全量复核 |
| 运行期读取到非法 JSON/data | `model_validate` 失败记 warning 并视为状态不存在（不自动删库）；正常写入路径均经强类型模型，不会产生非法数据 |
| 旧接口删除后遗漏调用 | pyright（类型错误）+ 契约测试结构检查（items 只导入 core）+ 临时 probe 兜底 |
| `ItemDefinition.labels` / `ItemBehavior.expire` 删除 | 全部 24 个状态道具模块同步迁移；`register_item` 不再汇总 `_STATE_LABELS` |
| `test_item_register.py` 归因重导 | 同步快照/清空/恢复状态注册表（含共享 spec），避免重复注册误报 WARN |
| 显示名文案变化 | 仅 `000.zero`/`000.rebirth` 在千里眼展示中由“归零者”变为“归零”/“新生”；`250.quiz` 与耐久状态复用道具名回退，输出不变 |
| 并发读写 | 单条写/更新/转移/自动槽位分配均为单事务；多步业务流程（校验→消耗→效果、整群回溯等）仍由 `group_lock` 串行化 |
| 000 转移两个状态分两次事务 | 沿用现状（逐状态 `transfer_state`），不引入跨状态事务需求 |
| 迁移脚本功能回归 | 验证脚本交叉比对 Alembic 与 `migrate_orm` 的映射结果；后者保持“校验失败拒绝迁移”的既有策略 |
| Pydantic 依赖 | `pyproject.toml` 显式声明 `pydantic>=2.5.0`（当前环境已装 2.13.5，Python 3.14 可用） |
| 老表结构在开发环境残留 | `.env.dev` 未设 `ALEMBIC_STARTUP_CHECK=true` 时会自动同步表结构，但无法替代数据迁移；开发/验证一律用临时库先 `upgrade head` |

## 15. 实施顺序

1. `pyproject.toml` 显式加入 `pydantic>=2.5.0` 依赖声明（已安装，不需重装）。
2. 重写 `core/state_spec.py`、`core/state_defs.py`、`core/context.py`、`core/definition.py`、`core/registry.py`、`core/naming.py`、`core/durability.py`、`core/states.py`、`core/__init__.py`。
3. 重写 `storage/models.py`、`storage/states.py`、`storage/__init__.py`。
4. 迁移 24 个道具模块（按 §11.1 清单逐模块改；删 `labels`/`expire`、换新 API、用共享 spec）。
5. `cleanup.py` 适配。
6. 编写 Alembic revision（结构 + 数据迁移 + downgrade）；同步 `scripts/data/edit/_states.py` 与 `scripts/data/migrate_orm.py`。
7. 更新 `tests/item/test_item_contracts.py`、`tests/item/test_item_register.py`；编写并运行 `tests/_tmp/state_probe.py` 全部用例，修复问题后删除脚本与临时数据。
8. `ruff check`、`ruff format --check`、`pyright` 全绿。
9. 同步 `docs/plan/item.md`、`docs/plan/orm-storage.md`。
10. 交付：报告改动清单、迁移/丢弃日志样例与生产升级步骤（停服 → 备份 → `upgrade head` → 启服），等待用户在服务器执行升级。
