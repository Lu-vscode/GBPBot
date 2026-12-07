"""共享配置 TEST_GROUPS：测试群群号列表。

仅测试群中的超级用户可使用测试指令（如 /item.get、/image.credits.add）；
配置缺失、为空或格式无效时视为空集合，测试指令全部禁用。各插件通过
`from src.plugins._shared.config import TEST_GROUPS` 使用同一份集合。
"""

from nonebot import get_plugin_config, logger

from src.plugins._shared.config.model import Config
from src.plugins._shared.config.parse import parse_group_list


def _resolve_test_groups() -> frozenset[int]:
    """读取并校验测试群群号列表；格式无效时告警并视为空。"""
    groups = parse_group_list(get_plugin_config(Config).test_groups)
    if groups is None:
        logger.warning("共享配置 TEST_GROUPS 格式无效（应为群号列表），已视为空")
        return frozenset()
    return groups


TEST_GROUPS: frozenset[int] = _resolve_test_groups()
