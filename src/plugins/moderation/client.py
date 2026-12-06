"""审核用的模型接口客户端（OpenAI 兼容协议）。

审核只需要一次「系统提示词 + 待审内容」的对话补全（文本或一张图片），
因此这里直接用 httpx 请求 `{MODERATION_BASE_URL}/chat/completions`，不依赖
任何大模型插件。缺地址或密钥时审核整体不可用（请求前即抛
ModerationUnavailableError），不会退回本地关键词等弱校验。

默认附带关闭思考模式的扩展字段（见下方 payload 注释），除非
MODERATION_DISABLE_THINKING 置为 false。

超时、网络异常、非 2xx 响应以及返回结构不符合预期，统一转换为
ModerationUnavailableError，保证调用方永远拿不到"疑似通过"的假结果；具体
原因写入日志或异常消息，便于排查是配置问题还是服务端问题。
"""

import httpx
from nonebot import logger

from src.plugins._shared.services import ModerationUnavailableError
from src.plugins.moderation.config import (
    MAX_OUTPUT_TOKENS,
    TEMPERATURE,
    Settings,
)
from src.plugins.moderation.prompt import SYSTEM_PROMPT

ERROR_BODY_PREVIEW = 200
"""接口报错时日志中保留的响应正文长度（超出部分截断）。"""


def _content_of(data: object) -> object:
    """按 OpenAI 返回结构取出 choices[0].message.content，结构不符返回 None。"""
    if not isinstance(data, dict):
        return None
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    choice = choices[0]
    if not isinstance(choice, dict):
        return None
    message = choice.get("message")
    if not isinstance(message, dict):
        return None
    return message.get("content")


def _extract_content(response: httpx.Response) -> str:
    """从响应中取出模型输出文本。

    异常:
        ModerationUnavailableError: 响应不是 JSON，或缺少可用的输出文本。
    """
    try:
        data = response.json()
    except ValueError as exc:
        logger.warning(
            f"内容审核接口返回的不是 JSON：{response.text[:ERROR_BODY_PREVIEW]}"
        )
        message = "内容审核接口返回的不是 JSON"
        raise ModerationUnavailableError(message) from exc
    content = _content_of(data)
    if not isinstance(content, str) or not content.strip():
        message = "内容审核接口返回为空"
        raise ModerationUnavailableError(message)
    return content


class ChatClient:
    """按 OpenAI 兼容协议请求对话补全的最小客户端。

    连接池在首次请求时创建（此时已处于事件循环中），进程退出前由 close
    关闭；同一实例内部并发由调用方的信号量控制。
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: httpx.AsyncClient | None = None
        self._url = f"{settings.base_url.rstrip('/')}/chat/completions"

    @property
    def configured(self) -> bool:
        """接口地址与密钥是否都已配置（否则审核不可用）。"""
        return bool(self._settings.base_url.strip() and self._settings.api_key.strip())

    async def complete(
        self,
        user_content: str | list[dict[str, object]],
        *,
        model: str,
    ) -> str:
        """请求一次对话补全，返回模型输出的原始文本。

        参数:
            user_content: user 消息内容：文本审核为字符串；图片审核为
                text 与 image_url 片段组成的多模态列表。
            model: 本次请求使用的模型名（文本与图片可分别配置）。

        异常:
            ModerationUnavailableError: 未配置接口、超时、网络异常、非 2xx
                响应或返回内容不可用。
        """
        if not self.configured:
            message = (
                "内容审核未配置模型接口（需要 MODERATION_BASE_URL 与 "
                "MODERATION_API_KEY）"
            )
            raise ModerationUnavailableError(message)
        payload: dict[str, object] = {
            "model": model,
            "temperature": TEMPERATURE,
            "max_tokens": MAX_OUTPUT_TOKENS,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
        }
        if self._settings.disable_thinking:
            # Qwen3 等思考模型在 OpenAI 兼容接口上用该扩展字段关闭思考：审核
            # 只输出一个短 JSON，思考过程会让单次请求从 1 秒级涨到 10 秒级并
            # 频繁超时（实测同一文本：思考模式约 1300 输出 token，关闭后 23）。
            # 换用不识别该字段的服务商时置 MODERATION_DISABLE_THINKING=false 即可去掉。
            payload["enable_thinking"] = False
        try:
            response = await self._request().post(self._url, json=payload)
        except httpx.TimeoutException as exc:
            message = f"内容审核请求模型接口超时（{self._settings.timeout} 秒）"
            raise ModerationUnavailableError(message) from exc
        except httpx.HTTPError as exc:
            logger.warning(f"内容审核请求模型接口失败：{exc!r}")
            message = f"内容审核接口调用失败：{exc.__class__.__name__}"
            raise ModerationUnavailableError(message) from exc
        if response.status_code != httpx.codes.OK:
            logger.warning(
                f"内容审核接口返回 HTTP {response.status_code}："
                f"{response.text[:ERROR_BODY_PREVIEW]}"
            )
            message = f"内容审核接口返回 HTTP {response.status_code}"
            raise ModerationUnavailableError(message)
        return _extract_content(response)

    async def close(self) -> None:
        """关闭底层连接池（进程退出时调用，未创建过则什么都不做）。"""
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def _request(self) -> httpx.AsyncClient:
        """返回共享的 AsyncClient，首次调用时创建。"""
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self._settings.timeout),
                headers=self._headers(),
            )
        return self._client

    def _headers(self) -> dict[str, str]:
        """审核请求的请求头（OpenAI 兼容接口用 Bearer 鉴权）。"""
        return {"Authorization": f"Bearer {self._settings.api_key}"}
