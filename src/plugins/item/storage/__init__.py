"""道具存储层（包入口）：数据库模型与读写原语。

- models.py：`gbp_item_inventory` / `gbp_item_state` 两张表的模型；
- lock.py：按群号串行化的群锁 group_lock；
- inventory.py：库存读写原语（读取、增加、扣减、互换）；
- states.py：状态原始读写原语（原始行 StoredState，不含 Pydantic 编解码）。

本层只负责数据库读写，不包含校验与业务语义；状态值对象 ItemState 与
强类型状态 API 见 core/state_spec.py 与 core/states.py。
"""

from src.plugins.item.storage.inventory import (
    add_to_inventory,
    load_group_inventory,
    load_item_counts,
    replace_group_inventory,
    set_item_count,
    swap_items,
    take_from_inventory,
)
from src.plugins.item.storage.lock import group_lock
from src.plugins.item.storage.models import ItemInventory, ItemStateRow
from src.plugins.item.storage.states import (
    RowWrite,
    StoredState,
    UniqueTransfer,
    delete_rows,
    fetch_row,
    insert_auto_slot,
    load_rows,
    mutate_row,
    replace_group_unique,
    select_holders,
    take_expired_rows,
    write_row,
)

__all__ = [
    "ItemInventory",
    "ItemStateRow",
    "RowWrite",
    "StoredState",
    "UniqueTransfer",
    "add_to_inventory",
    "delete_rows",
    "fetch_row",
    "group_lock",
    "insert_auto_slot",
    "load_group_inventory",
    "load_item_counts",
    "load_rows",
    "mutate_row",
    "replace_group_inventory",
    "replace_group_unique",
    "select_holders",
    "set_item_count",
    "swap_items",
    "take_expired_rows",
    "take_from_inventory",
    "write_row",
]
