"""内容审核插件的配置模型与解析结果。

可在 `.env.{environment}` 文件中通过 `MODERATION_*` 系列变量配置：模型
服务的地址与密钥为 `MODERATION_BASE_URL`、`MODERATION_API_KEY`（对应
OpenAI 兼容接口，二者缺一即文本与图片审核均不可用），其余项缺失或为空
时使用默认值。图片审核另有 `MODERATION_IMAGE_MODEL`（留空沿用
`MODERATION_MODEL`）、`MODERATION_IMAGE_TIMEOUT` 与
`MODERATION_IMAGE_MAX_BYTES`。plugin_config 在导入时读取一次，解析结果
集中在 SETTINGS。
"""

from dataclasses import dataclass
from typing import Any

from nonebot import get_plugin_config, logger
from pydantic import BaseModel

DEFAULT_MODEL = "qwen3.7-flash"
"""默认审核模型。"""

DEFAULT_TIMEOUT = 8
"""单次审核的默认超时秒数。"""

DEFAULT_MAX_CHARS = 1000
"""单次送审文本的默认最大字数，超出部分截断。"""

DEFAULT_IMAGE_TIMEOUT = 15
"""单次图片审核的默认超时秒数（图片编码与上传更慢）。"""

DEFAULT_IMAGE_MAX_BYTES = 10 * 1024 * 1024
"""单张送审图片的默认字节上限（10 MiB），超出直接报审核不可用。"""

DEFAULT_CACHE_TTL = 300
"""审核结果缓存的默认有效期秒数。"""

DEFAULT_CACHE_SIZE = 256
"""审核结果缓存的默认条目上限。"""

DEFAULT_CONCURRENCY = 4
"""同时进行的审核请求默认上限。"""

MAX_OUTPUT_TOKENS = 256
"""审核请求的最大输出 token 数（只输出一个短 JSON，无需更多）。"""

TEMPERATURE = 0.0
"""审核请求的采样温度：0 表示尽量按最高概率输出，减少同一文本判定漂移。"""

DEFAULT_DISABLE_THINKING = True
"""默认在请求中关闭模型的思考模式。"""


class Config(BaseModel):
    """内容审核插件配置。"""

    moderation_base_url: Any = None
    """模型服务的 OpenAI 兼容接口地址（如 .../compatible-mode/v1），空则不可用。"""

    moderation_api_key: Any = None
    """模型服务的接口密钥，为空时审核不可用。"""

    moderation_model: Any = None
    """审核使用的模型名，缺失或为空时默认 qwen3.7-flash。"""

    moderation_image_model: Any = None
    """图片审核使用的模型名，缺失或为空时沿用 MODERATION_MODEL。"""

    moderation_image_timeout: Any = None
    """单次图片审核的超时秒数（含排队等待时间，正整数），默认 15。"""

    moderation_image_max_bytes: Any = None
    """单张送审图片的字节上限（正整数），超出直接报审核不可用，默认 10MiB。"""

    moderation_timeout: Any = None
    """单次审核的超时秒数（含排队等待时间，正整数），默认 8。"""

    moderation_max_chars: Any = None
    """单次送审文本的最大字数（正整数），超出部分截断，默认 1000。"""

    moderation_cache_ttl: Any = None
    """相同文本审核结果的缓存秒数（非负整数），0 表示不缓存，默认 300。"""

    moderation_cache_size: Any = None
    """审核结果缓存的条目上限（正整数），默认 256。"""

    moderation_concurrency: Any = None
    """同时进行的审核请求上限（正整数），默认 4。"""

    moderation_disable_thinking: Any = None
    """是否关闭模型的思考模式（true/false），默认 true，详见 client.py。"""


plugin_config = get_plugin_config(Config)


@dataclass(frozen=True)
class Settings:
    """解析后的审核配置。"""

    base_url: str
    """模型服务的 OpenAI 兼容接口地址（为空表示未配置）。"""

    api_key: str
    """模型服务的接口密钥（为空表示未配置）。"""

    model: str
    """文本审核使用的模型名（图片未单独配置时也用于图片审核）。"""

    image_model: str
    """图片审核使用的模型名。"""

    timeout: int
    """单次文本审核的超时秒数。"""

    image_timeout: int
    """单次图片审核的超时秒数。"""

    max_chars: int
    """单次送审文本的最大字数。"""

    image_max_bytes: int
    """单张送审图片的字节上限。"""

    cache_ttl: int
    """审核结果缓存的秒数，0 表示不缓存。"""

    cache_size: int
    """审核结果缓存的条目上限。"""

    concurrency: int
    """同时进行的审核请求上限。"""

    disable_thinking: bool
    """请求时是否附带关闭思考模式的扩展参数。"""


def _as_count(value: Any, *, allow_zero: bool) -> int | None:
    """把配置项转换为计数（正整数，allow_zero 时允许 0），无效时返回 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text.isdigit():
            return None
        value = int(text)
    if not isinstance(value, int):
        return None
    if value == 0 and allow_zero:
        return 0
    return value if value > 0 else None


def _count_or_default(
    name: str, value: Any, default: int, *, allow_zero: bool = False
) -> int:
    """返回配置项对应的计数；无效时记录警告并使用默认值。"""
    number = _as_count(value, allow_zero=allow_zero)
    if number is not None:
        return number
    if value is not None and str(value).strip():
        range_text = "非负整数" if allow_zero else "正整数"
        logger.warning(
            f"内容审核配置 {name}={value!r} 无效（需为{range_text}），"
            f"已使用默认值 {default}"
        )
    return default


def _model_or_default(value: Any, default: str = DEFAULT_MODEL) -> str:
    """返回模型名；缺失或为空时使用 default。"""
    if isinstance(value, str) and value.strip():
        return value.strip()
    return default


def _text_of(value: Any) -> str:
    """返回去首尾空白的文本配置；缺失或非字符串时返回空字符串。"""
    if isinstance(value, str):
        return value.strip()
    return ""


_TRUE_WORDS = frozenset({"true", "1", "yes", "on"})
_FALSE_WORDS = frozenset({"false", "0", "no", "off"})


def _bool_or_default(name: str, value: Any, *, default: bool) -> bool:
    """返回布尔配置（接受 true/false、1/0 等写法）；无效时告警并使用默认值。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, int | str):
        text = str(value).strip().lower()
        if text in _TRUE_WORDS:
            return True
        if text in _FALSE_WORDS:
            return False
    if value is not None and str(value).strip():
        logger.warning(
            f"内容审核配置 {name}={value!r} 无效（需为 true/false），"
            f"已使用默认值 {default}"
        )
    return default


_MODEL = _model_or_default(plugin_config.moderation_model)

SETTINGS = Settings(
    base_url=_text_of(plugin_config.moderation_base_url),
    api_key=_text_of(plugin_config.moderation_api_key),
    model=_MODEL,
    image_model=_model_or_default(plugin_config.moderation_image_model, _MODEL),
    timeout=_count_or_default(
        "MODERATION_TIMEOUT", plugin_config.moderation_timeout, DEFAULT_TIMEOUT
    ),
    image_timeout=_count_or_default(
        "MODERATION_IMAGE_TIMEOUT",
        plugin_config.moderation_image_timeout,
        DEFAULT_IMAGE_TIMEOUT,
    ),
    max_chars=_count_or_default(
        "MODERATION_MAX_CHARS", plugin_config.moderation_max_chars, DEFAULT_MAX_CHARS
    ),
    image_max_bytes=_count_or_default(
        "MODERATION_IMAGE_MAX_BYTES",
        plugin_config.moderation_image_max_bytes,
        DEFAULT_IMAGE_MAX_BYTES,
    ),
    cache_ttl=_count_or_default(
        "MODERATION_CACHE_TTL",
        plugin_config.moderation_cache_ttl,
        DEFAULT_CACHE_TTL,
        allow_zero=True,
    ),
    cache_size=_count_or_default(
        "MODERATION_CACHE_SIZE", plugin_config.moderation_cache_size, DEFAULT_CACHE_SIZE
    ),
    concurrency=_count_or_default(
        "MODERATION_CONCURRENCY",
        plugin_config.moderation_concurrency,
        DEFAULT_CONCURRENCY,
    ),
    disable_thinking=_bool_or_default(
        "MODERATION_DISABLE_THINKING",
        plugin_config.moderation_disable_thinking,
        default=DEFAULT_DISABLE_THINKING,
    ),
)
