"""道具核心（包入口）：道具模块与插件内其它模块的统一导入点。

道具模块（items/ 下）只需从本包导入：注册与查询（register_item、get_item、
iter_items、has_tag 等）、状态声明与强类型状态 API、库存 API、使用流程与
钩子、抽取与合成、耐久行为块，以及品质与展示分类。各关注点的实现分别在：

- definition.py：品质（Quality）、展示分类（ItemKind）、功能标签（ItemTag）、
  行为钩子（ItemBehavior）与道具定义（ItemDefinition）；
- state_spec.py：状态数据基类（StateData）、状态声明（StateSpec）、范围与
  槽位模式、ItemState 值对象、状态注册表（register_state/get_state_spec/
  iter_state_specs/state_label）与 state_version；
- state_defs.py：跨模块共享的数据模型（LayersData/NameOverrideData/
  TimeZoneData/DurabilityData）与共享状态（FACTOR_STATE/TIME_ZONE_STATE）；
- context.py：使用上下文（ItemUseContext）与状态到期上下文（StateExpireContext）；
- use.py：使用流程（run_item_use）、使用后钩子、诅咒拦截器、详情文本与
  黑色诅咒获得流程；
- registry.py：道具注册表、定义校验与查询；
- inventory.py / states.py：库存 API（含道具失去钩子 add_item_loss_hook）与强类型
  状态 API（组合 storage/ 的读写原语）；
- naming.py：状态驱动的群消息显示名改写（称呼类道具登记规则）；
- scores.py / sign_bonus.py：决斗分数服务的桥接与签到分数加成；
- draw.py / craft.py / durability.py：随机抽取与签到道具改写钩子、合成与
  合成结果/概率改写钩子、耐久型行为；
- actions.py：成员行动与使用对象的拦截钩子（使用对象、交换发起与
  交换发起通知）。

群锁（group_lock）经本包转出：道具子指令需要在同一段互斥区内完成
多步写操作时使用（如「二阶堂希罗」回溯时的整群库存、状态替换与分数恢复）。

本包不做跨插件交互：签到发放道具与诅咒自动处理经 _shared/services/ 的
ItemService（实现见 item/services.py）。
"""

from src.plugins.item.core.actions import (
    add_exchange_guard,
    add_exchange_hook,
    add_use_target_guard,
    exchange_target_error,
    run_exchange_hooks,
    use_target_error,
)
from src.plugins.item.core.context import ItemUseContext, StateExpireContext
from src.plugins.item.core.craft import (
    FAILED_PREFIX,
    GREAT_FAILED_PREFIX,
    GREAT_SUCCESS_PREFIX,
    SUCCESS_PREFIX,
    CraftOutcome,
    add_craft_odds_hook,
    add_craft_override_hook,
    craft_error,
    draw_craft_results,
    resolve_craft_results,
    set_craft_odds,
    shift_quality,
)
from src.plugins.item.core.definition import (
    ItemBehavior,
    ItemDefinition,
    ItemKind,
    ItemTag,
    Quality,
    quality_label,
)
from src.plugins.item.core.draw import (
    SignItemOverride,
    add_sign_item_hook,
    draw_item_of_quality,
    draw_random_item,
    resolve_sign_item,
    set_draw_weights,
)
from src.plugins.item.core.durability import (
    durable_behavior,
    exhaust_damaged_instance,
    move_damaged_instance,
    remaining_durabilities,
)
from src.plugins.item.core.inventory import (
    add_item,
    add_item_loss_hook,
    add_items,
    exchange_items,
    get_item_count,
    list_user_items,
    remove_item,
    remove_items,
    restore_group_inventory,
    snapshot_group_inventory,
    transferable_count,
)
from src.plugins.item.core.naming import add_name_rule, name_variants
from src.plugins.item.core.registry import (
    get_item,
    has_tag,
    is_item_id,
    items_with_tag,
    iter_items,
    register_item,
    register_items,
)
from src.plugins.item.core.scores import (
    add_user_score,
    add_user_scores,
    get_highest_score_user,
    get_lowest_score_user,
    get_rank_entries,
    get_user_score,
)
from src.plugins.item.core.sign_bonus import set_sign_bonus_provider, sign_bonus
from src.plugins.item.core.state_defs import (
    FACTOR_LAYER_LIMIT,
    FACTOR_STATE,
    REMAINS_STATE,
    TIME_ZONE_STATE,
    DurabilityData,
    LayersData,
    NameOverrideData,
    TimeZoneData,
)
from src.plugins.item.core.state_spec import (
    ItemState,
    SlotMode,
    StateData,
    StateScope,
    StateSpec,
    get_state_spec,
    iter_state_specs,
    register_state,
    state_label,
    state_version,
)
from src.plugins.item.core.states import (
    KEEP_EXPIRY,
    StateSnapshotRecord,
    add_instance,
    dispatch_expired_states,
    get_state,
    list_holders,
    list_instances,
    list_states,
    purge_expired_states,
    remove_instance,
    remove_state,
    remove_states,
    restore_group_states,
    set_state,
    snapshot_group_states,
    transfer_state,
    update_state,
)
from src.plugins.item.core.use import (
    acquire_curse,
    add_curse_interceptor,
    add_item_use_hook,
    detail_text,
    run_item_use,
)
from src.plugins.item.storage import group_lock

__all__ = [
    "FACTOR_LAYER_LIMIT",
    "FACTOR_STATE",
    "FAILED_PREFIX",
    "GREAT_FAILED_PREFIX",
    "GREAT_SUCCESS_PREFIX",
    "KEEP_EXPIRY",
    "REMAINS_STATE",
    "SUCCESS_PREFIX",
    "TIME_ZONE_STATE",
    "CraftOutcome",
    "DurabilityData",
    "ItemBehavior",
    "ItemDefinition",
    "ItemKind",
    "ItemState",
    "ItemTag",
    "ItemUseContext",
    "LayersData",
    "NameOverrideData",
    "Quality",
    "SignItemOverride",
    "SlotMode",
    "StateData",
    "StateExpireContext",
    "StateScope",
    "StateSnapshotRecord",
    "StateSpec",
    "TimeZoneData",
    "acquire_curse",
    "add_craft_odds_hook",
    "add_craft_override_hook",
    "add_curse_interceptor",
    "add_exchange_guard",
    "add_exchange_hook",
    "add_instance",
    "add_item",
    "add_item_loss_hook",
    "add_item_use_hook",
    "add_items",
    "add_name_rule",
    "add_sign_item_hook",
    "add_use_target_guard",
    "add_user_score",
    "add_user_scores",
    "craft_error",
    "detail_text",
    "dispatch_expired_states",
    "draw_craft_results",
    "draw_item_of_quality",
    "draw_random_item",
    "durable_behavior",
    "exchange_items",
    "exchange_target_error",
    "exhaust_damaged_instance",
    "get_highest_score_user",
    "get_item",
    "get_item_count",
    "get_lowest_score_user",
    "get_rank_entries",
    "get_state",
    "get_state_spec",
    "get_user_score",
    "group_lock",
    "has_tag",
    "is_item_id",
    "items_with_tag",
    "iter_items",
    "iter_state_specs",
    "list_holders",
    "list_instances",
    "list_states",
    "list_user_items",
    "move_damaged_instance",
    "name_variants",
    "purge_expired_states",
    "quality_label",
    "register_item",
    "register_items",
    "register_state",
    "remaining_durabilities",
    "remove_instance",
    "remove_item",
    "remove_items",
    "remove_state",
    "remove_states",
    "resolve_craft_results",
    "resolve_sign_item",
    "restore_group_inventory",
    "restore_group_states",
    "run_exchange_hooks",
    "run_item_use",
    "set_craft_odds",
    "set_draw_weights",
    "set_sign_bonus_provider",
    "set_state",
    "shift_quality",
    "sign_bonus",
    "snapshot_group_inventory",
    "snapshot_group_states",
    "state_label",
    "state_version",
    "transfer_state",
    "transferable_count",
    "update_state",
    "use_target_error",
]
