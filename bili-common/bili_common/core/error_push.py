"""错误告警推送到 pushme（经 be-message-service 聚合）。

契约见 ``docs/response-code-design.md`` §8：

- **HTTP 状态码只留给「真正的报错」（5xx）**：4xx 语义（未登录 / 无权限 / 参数非法 /
  资源不存在 / 冲突 / 限流）一律对外 HTTP 200，业务结果由 ``body.code`` 表达；
- **是否推送与 HTTP 状态码解耦，由「最低推送错误等级」决定**：
  环境变量 ``ERROR_PUSH_MIN_STATUS``（默认 ``500``）。错误码先被归一成「等效 HTTP
  状态码」（``-101`` → 401、``400~599`` 同值、其余业务码不参与），
  只有 ``等级 >= ERROR_PUSH_MIN_STATUS`` 才推送。

  因此：

  | 配置 | 推送范围 |
  | --- | --- |
  | 默认（500） | 只有 5xx（真正的报错） |
  | 404 | 404 / 409 / 422 / 429 / 5xx（排查「接口不存在 / 冲突」时） |
  | 401 | 401 / 403 / … / 5xx（排查登录态问题时，注意未登录请求量很大） |
  | 400 | 400 / 401 / 403 / 404 / … / 5xx |

  自定义业务码（1000+ 等）属于业务结果而非错误等级，**不参与**该阈值。

推送链路：``publish_push_message()`` → ``message_exchange`` / ``message.push``
→ be-message-service 的 ``push_aggregator``（按 ``[f]`` 主题聚合并去重）→ pushme
（失败再降级 pushplus / telegram 等）。因此本模块：

- 只负责把消息投进 RabbitMQ，**不等待**实际发送结果（fire-and-forget），
  不会因为 pushme 变慢而拖住错误响应；
- 自身失败**只记日志**，绝不影响错误响应（错误处理路径里不能再抛错）。

开关：环境变量 ``ERROR_PUSH_ENABLED``（默认开启，置 ``0`` 关闭）。
"""

import asyncio
import os
import socket
import traceback
from typing import Any
from urllib.parse import quote

from loguru import logger

#: 失败主题标识（与 be-message-service 的 ``push_aggregator`` 聚合维度一致）
FAILURE_TOPIC = "[f]"

#: 推送总开关的环境变量名
ENV_PUSH_ENABLED = "ERROR_PUSH_ENABLED"

#: 「最低推送错误等级」的环境变量名（值 = 等效 HTTP 状态码，默认 500）
ENV_PUSH_MIN_STATUS = "ERROR_PUSH_MIN_STATUS"

#: 默认最低推送等级：500（只有真正的报错才推送）
DEFAULT_PUSH_MIN_STATUS = 500

#: 单条推送正文里堆栈的最大字符数（太长的堆栈在推送里毫无可读性）
MAX_TRACEBACK_CHARS = 2000

#: 服务名缺失时的兜底
UNKNOWN_SERVER_NAME = "unknown-service"

#: 合法等级范围（100 以下无意义，599 以上没有 HTTP 语义）
_MIN_LEVEL = 100
_MAX_LEVEL = 599

_TRUTHY_FALSY = {"0", "false", "off", "no", "n"}


def resolve_amqp_url() -> str | None:
    """解析 RabbitMQ 连接串（不依赖任何服务的 ``Settings``）。

    各服务的配置形态不一致：be-message-service / RPA-Browser 用单一
    ``RABBITMQ_URL``，be-bilibili-crawler 用 ``RABBITMQ_HOST/USER/PASSWORD``
    分量。这里按同样的优先级兜底，避免「推送静默连不上本地 localhost」。

    返回 ``None`` 表示没有任何配置线索（交给 ``publish_push_message`` 的默认值）。
    """
    url = (os.getenv("RABBITMQ_URL") or "").strip()
    if url:
        return url
    host = (os.getenv("RABBITMQ_HOST") or "").strip()
    if not host:
        return None
    port = (os.getenv("RABBITMQ_PORT") or "5672").strip() or "5672"
    user = quote((os.getenv("RABBITMQ_USER") or "guest").strip(), safe="")
    password = quote((os.getenv("RABBITMQ_PASSWORD") or "guest").strip(), safe="")
    return f"amqp://{user}:{password}@{host}:{port}/?heartbeat=180"


def is_push_enabled() -> bool:
    """是否允许推送。

    默认开启；显式设置 ``ERROR_PUSH_ENABLED=0/false/off/no`` 可关闭
    （本地开发 / 压测时避免告警刷屏）。
    """
    raw = os.getenv(ENV_PUSH_ENABLED, "1").strip().lower()
    return raw not in _TRUTHY_FALSY


def push_min_status() -> int:
    """当前「最低推送错误等级」（等效 HTTP 状态码，默认 500）。

    非法值 / 越界值回退默认值，避免一个笔误把告警全部关掉或全量打开。
    """
    raw = (os.getenv(ENV_PUSH_MIN_STATUS) or "").strip()
    if not raw:
        return DEFAULT_PUSH_MIN_STATUS
    try:
        value = int(raw)
    except ValueError:
        logger.warning(
            f"{ENV_PUSH_MIN_STATUS}={raw!r} 不是合法整数，回退默认 {DEFAULT_PUSH_MIN_STATUS}"
        )
        return DEFAULT_PUSH_MIN_STATUS
    if not _MIN_LEVEL <= value <= _MAX_LEVEL:
        logger.warning(
            f"{ENV_PUSH_MIN_STATUS}={value} 超出 [{_MIN_LEVEL}, {_MAX_LEVEL}]，"
            f"回退默认 {DEFAULT_PUSH_MIN_STATUS}"
        )
        return DEFAULT_PUSH_MIN_STATUS
    return value


def severity_of_code(code: Any) -> int:
    """把业务码归一成「错误等级」（等效 HTTP 状态码，0 表示不参与告警）。

    - ``-101``（未登录，B 站约定）→ ``401``，这样调低阈值时未登录也能被纳入；
    - ``400~599`` → 同值（HTTP 语义码本身即等级）；
    - 其余（``0`` 成功、``1000+`` 自定义业务码）→ ``0``：它们只是业务结果，
      没有 HTTP 错误语义，**不参与**「最低推送等级」判定。
    """
    try:
        code_int = int(code)
    except (TypeError, ValueError):
        return 0
    if code_int == -101:
        return 401
    if 400 <= code_int <= 599:
        return code_int
    return 0


def should_push_code(code: Any) -> bool:
    """该业务码是否需要推送告警（等级 >= ``ERROR_PUSH_MIN_STATUS``）。

    默认阈值 500 时只有 5xx 返回 True；把 ``ERROR_PUSH_MIN_STATUS`` 调到 400
    后，401 / 403 / 404 / 409 / 422 / 429 也会推送（对外 HTTP 状态码仍是 200）。
    """
    severity = severity_of_code(code)
    if severity <= 0:
        return False
    return severity >= push_min_status()


def build_server_label() -> str:
    """推送标题里的服务标识，例如 ``[be-message-service@10.0.0.5]``。

    不依赖各服务的 ``Settings``，直接读环境变量（``SERVER_NAME`` /
    ``SERVER_ADDRESS``），保证在异常处理器这种「拿不到 settings 注入点」的
    位置也能用。
    """
    name = os.getenv("SERVER_NAME", "").strip() or UNKNOWN_SERVER_NAME
    addr = os.getenv("SERVER_ADDRESS", "").strip() or socket.gethostname()
    return f"[{name}@{addr}]"


def _truncate(text: str, limit: int = MAX_TRACEBACK_CHARS) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n...(堆栈已截断，完整内容见服务日志)"


def build_error_content(
    *,
    status: int,
    method: str,
    path: str,
    detail: str,
    traceback_text: str = "",
) -> str:
    """构造报错推送正文。

    ``status`` 是**错误等级（等效 HTTP 状态码）**，与阈值 ``ERROR_PUSH_MIN_STATUS``
    同一口径：4xx 等级告警时对外 HTTP 状态码其实是 200。
    正文只用稳定字段（等级 / 方法 / 路径 / 错误摘要），便于 message-service
    按内容去重聚合成一条摘要；堆栈做长度截断。
    """
    lines = [
        f"错误等级: HTTP {status}",
        f"请求: {method} {path}",
        f"错误摘要: {detail}",
    ]
    if traceback_text:
        lines.append(f"错误堆栈:\n{_truncate(traceback_text)}")
    return "\n".join(lines)


async def push_server_error(
    *,
    status: int,
    method: str,
    path: str,
    detail: str,
    traceback_text: str = "",
    amqp_url: str | None = None,
) -> None:
    """投递一条「真报错」告警到 message 队列（不等待 pushme 实际发送）。

    任何异常都被吞掉并记日志：本函数只在错误处理路径里被调用，
    再抛错会把原始错误覆盖成推送错误。
    """
    if not is_push_enabled():
        return
    # 延迟导入：避免 `bili_common.exceptions` 在导入期强依赖 faststream，
    # 也让 broker 只在真正需要推送时才被创建。
    from bili_common.core.message_pub import publish_push_message

    title = f"{FAILURE_TOPIC}{build_server_label()} HTTP {status} 报错"
    content = build_error_content(
        status=status,
        method=method,
        path=path,
        detail=detail,
        traceback_text=traceback_text,
    )
    try:
        await publish_push_message(
            title=title, content=content, amqp_url=amqp_url or resolve_amqp_url()
        )
    except Exception as e:  # noqa: BLE001 - 推送失败绝不能影响错误响应
        logger.warning(f"报错推送发布失败（已忽略）：{type(e).__name__}: {e}")


def _on_push_task_done(task: "asyncio.Task[None]") -> None:
    """异步任务的兜底日志，避免出现「Task exception was never retrieved」。"""
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.warning(f"报错推送任务异常（已忽略）：{type(exc).__name__}: {exc}")


def schedule_server_error_push(
    *,
    status: int,
    method: str,
    path: str,
    detail: str,
    traceback_text: str = "",
    amqp_url: str | None = None,
) -> None:
    """在事件循环里 fire-and-forget 地排一条报错推送。

    用于同步的异常处理器（FastAPI 的 handler 可以是同步函数）：没有运行中的
    事件循环时静默跳过（例如单元测试直接调 handler），不影响错误响应。
    """
    if not is_push_enabled():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        logger.debug("无运行中的事件循环，跳过报错推送")
        return

    task = loop.create_task(
        push_server_error(
            status=status,
            method=method,
            path=path,
            detail=detail,
            traceback_text=traceback_text,
            amqp_url=amqp_url,
        )
    )
    task.add_done_callback(_on_push_task_done)


def format_exception_text(exc: BaseException) -> str:
    """基于异常对象自身构造完整堆栈文本。

    **不要**用 ``traceback.format_exc()``：异常跨 await 边界传播到处理器时
    ``sys.exc_info()`` 已为空，会打印出 ``NoneType: None`` 丢堆栈。
    """
    return "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))


__all__ = [
    "DEFAULT_PUSH_MIN_STATUS",
    "ENV_PUSH_ENABLED",
    "ENV_PUSH_MIN_STATUS",
    "FAILURE_TOPIC",
    "build_error_content",
    "build_server_label",
    "format_exception_text",
    "is_push_enabled",
    "push_min_status",
    "push_server_error",
    "resolve_amqp_url",
    "schedule_server_error_push",
    "severity_of_code",
    "should_push_code",
]
