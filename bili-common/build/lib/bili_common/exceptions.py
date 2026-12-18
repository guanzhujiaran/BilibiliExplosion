"""
公共认证/业务异常（单一来源，供各后端统一使用）

设计约定（HTTP 状态码契约，完整设计见 docs/response-code-design.md）：

- **一切业务结果（成功 / 失败）都由响应体的 `code` 表达，由 HTTP 200 承载**：
  前端 hey-api SDK 使用 `responseStyle: 'data'`，HTTP 非 2xx 时响应体会被整包丢弃
  （见 `wrapErrorReturn`），业务 `code` / `msg` 将无法被消费；
- **HTTP 非 200 只留给「真正的报错」**：5xx（服务端故障 / 依赖不可用 / 未捕获异常）。
  未登录（`-101`）、无权限（403）、参数非法（400/422）、资源不存在（404）、
  限流（429）等 4xx 语义**一律收敛为 HTTP 200**，由 `body.code` 区分；
- HTTP 状态码由 `http_status_for_code()` 推导：`0`、`-101`、`400~499` 及自定义业务码
  （1000+）→ **200**；`500~599` → **同值**；
- 查询类接口的「无数据 / 未就绪 / 不存在」是**正常状态**，必须用 `code=0` +
  data 状态字段表达，禁止用错误码；
- **只有 5xx 才推报告警**（pushme），4xx 是调用方可自行修正的预期结果，不推送。

本模块同时提供：
- `BaseException`：统一业务异常基类（默认 200 + {code, msg, data}）。
- 一批预置业务异常（如 `NotLoggedInException`）。
- `register_exception_handlers(app)`：一键注册统一异常处理器，
  让各后端以同一套契约对外返回（含全局兜底 Exception 处理器）。
"""

import uuid
from typing import Any

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError, StarletteHTTPException
from fastapi.responses import JSONResponse
from loguru import logger

from bili_common.core.error_push import (
    format_exception_text,
    schedule_server_error_push,
    severity_of_code,
    should_push_code,
)
from bili_common.i18n import _
from bili_common.models.response_code import ResponseCode


# ==========================================================================
# 业务码 → HTTP 状态码映射（契约见 docs/response-code-design.md）
# ==========================================================================
#: 业务失败（含一切 4xx 语义与自定义业务码）的 HTTP 状态。
#: 业务结果只由 `body.code` 表达，故统一用 200 承载 —— 一旦返回非 2xx，
#: 前端 SDK（responseStyle='data'）会丢弃整个响应体，前端拿不到 `code` / `msg`。
BUSINESS_CODE_HTTP_STATUS = 200
#: 无法解析业务码时的兜底（程序员错误：code 不是 int）。仍是业务语义，用 200。
DEFAULT_ERROR_HTTP_STATUS = 200
#: 真正「报错」的下界：只有 >= 该值才保留 HTTP 状态码并推送告警
SERVER_ERROR_HTTP_STATUS = 500


def http_status_for_code(code: Any, default: int = BUSINESS_CODE_HTTP_STATUS) -> int:
    """由业务码推导对外 HTTP 状态码（4xx 与业务码 → 200，5xx → 同值）。

    规则（详见 docs/response-code-design.md §8）：
    - `0`（成功）→ 200（含查询类「无数据 / 未就绪」的正常状态）；
    - `-101`（未登录）→ **200**，由 `body.code` 表达（前端仍按 `code == -101` 跳登录）；
    - `400~499`（参数非法 / 未授权 / 无权限 / 不存在 / 冲突 / 限流）→ **200**：
      它们是「调用方可自行修正」的业务失败，不是报错；
    - `500~599` → **同值**：真正的服务端报错，保留 HTTP 语义并触发 pushme 告警；
    - 其余自定义业务码（1000+ 等）与未知码 → 200。
    """
    try:
        code_int = int(code)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    if code_int == ResponseCode.SUCCESS:
        return 200
    if SERVER_ERROR_HTTP_STATUS <= code_int <= 599:
        return code_int
    return 200


# ==========================================================================
# 业务异常基类（统一以「{code, msg, data} + 见下」返回）
# ==========================================================================
class BaseException(Exception):
    """统一业务异常基类。

    约定：对外 HTTP 状态码由 `http_status` 指定（缺省按 `http_status_for_code(code)`
    推导），业务状态由 body 的 `code` 表达。注意**业务失败不等于 HTTP 失败**：
    自定义业务码（1000+ 等）推导结果就是 HTTP 200，以便前端能读到 `code` / `msg`。
    子类通过覆盖 `code` / `msg` / `data` / `http_status` 描述具体异常。
    """

    code: int = ResponseCode.SUCCESS
    msg: str = "ok"
    data: Any = None
    #: 对外 HTTP 状态码；None 表示按 code 推导（见 `http_status_for_code`）
    http_status: int | None = None

    def __init__(
        self,
        msg: str | None = None,
        data: Any = None,
        code: int | None = None,
        http_status: int | None = None,
    ) -> None:
        if msg is not None:
            self.msg = msg
        if data is not None:
            self.data = data
        if code is not None:
            self.code = code
        if http_status is not None:
            self.http_status = http_status
        super().__init__(self.msg)

    @property
    def status_code(self) -> int:
        """对外 HTTP 状态码（兼容旧引用）。

        业务异常默认以 HTTP 200 返回 —— 业务失败由 `body.code` 表达，而不是靠
        HTTP 状态码（非 2xx 会让前端 SDK 丢弃响应体，见模块 docstring）。
        只有显式声明为 5xx（真正的报错）时才返回非 200；`http_status` 里写的
        4xx 也会被收敛为 200。
        """
        if self.http_status is not None:
            return (
                self.http_status
                if self.http_status >= SERVER_ERROR_HTTP_STATUS
                else BUSINESS_CODE_HTTP_STATUS
            )
        return http_status_for_code(self.code)

    def to_response(self) -> dict:
        # 延迟翻译：在请求上下文执行期才调用 _()，按当前语言翻译 msg
        return {"code": self.code, "msg": _(self.msg), "data": self.data}


class NotLoggedInException(BaseException):
    """用户未登录（缺少 / 非法 x-bili-mid 请求头）。

    业务码 -101（B 站官方「未登录」约定），**HTTP 状态码 200**（未登录是业务结果，
    不是报错，详见 docs/response-code-design.md §8）。全局异常处理器据此生成：
    HTTP 200 {"code": -101, "msg": "未登录，请提供有效的x-bili-mid请求头", "data": null}

    前端仍按 `code == -101` 识别并跳登录（`src/api/user/utils.ts`）。
    """

    code = ResponseCode.NOT_LOGGED_IN  # -101
    msg = "未登录，请提供有效的x-bili-mid请求头"
    http_status = BUSINESS_CODE_HTTP_STATUS  # 200


# ==========================================================================
# HTTP 异常辅助类（用于需要携带 HTTP 状态码语义、但仍归一化为 {code,msg,data} 的场景）
# ==========================================================================
class BiliException(HTTPException):
    """基础 HTTP 异常，附带业务码 `code` 供异常处理器读取。"""

    code: int = ResponseCode.INTERNAL_ERROR

    def __init__(self, status_code: int, detail: str, code: int | None = None) -> None:
        super().__init__(status_code=status_code, detail=detail)
        self.code = code if code is not None else status_code


class InvalidUIDException(BiliException):
    """无效的用户ID"""

    def __init__(self, uid: str | None = None):
        msg = _("uid 格式非法: {uid}") if uid else _("uid 格式非法")
        if uid:
            msg = msg.format(uid=uid)
        super().__init__(status_code=400, detail=msg, code=ResponseCode.INVALID_PARAM)


class InvalidMidFormatException(BiliException):
    """无效的 MID 格式"""

    def __init__(self, mid: str | None = None):
        msg = _("mid 格式非法: {mid}") if mid else _("mid 格式非法")
        if mid:
            msg = msg.format(mid=mid)
        super().__init__(status_code=400, detail=msg, code=ResponseCode.INVALID_PARAM)


class ResourceConflictException(BiliException):
    """资源冲突（HTTP 409）。

    用于业务上需要返回 409 的场景（如昵称已被占用）。自带 `code` 属性，
    供 RPC 边界（rpc_safe）与 HTTP 全局异常处理器还原为统一响应体的业务码。
    """

    def __init__(self, detail: str = "资源冲突"):
        super().__init__(status_code=409, detail=_(detail), code=409)


# ==========================================================================
# 统一异常处理器（HTTP 状态码契约，全项目唯一标准，见 docs/response-code-design.md）
# ==========================================================================
# 约定（各后端统一遵循；「业务失败」由 body.code 表达，不靠 HTTP 状态码表达）：
# - 业务类异常（BaseException）：HTTP 200（仅 5xx 保留非 200），body 为 {code, msg, data}；
# - HTTP 请求类异常（StarletteHTTPException）：< 500 一律 HTTP 200（未登录 / 无权限 /
#   不存在 / 参数非法都是业务失败），>= 500 保留原状态码；
# - 参数校验失败（RequestValidationError）：HTTP 200 + code=INVALID_PARAM(400)；
# - 其他未捕获异常（Exception，全局兜底）：HTTP 500 + error_id。
# 是否推送**与 HTTP 状态码解耦**：统一由 `should_push_code()` 按环境变量
# `ERROR_PUSH_MIN_STATUS`（默认 500）判定，见 docs/response-code-design.md §8。
# ==========================================================================
def _business_exception_handler(_req: object, exc: BaseException) -> JSONResponse:
    # 业务类异常：`status_code` 已收敛（4xx → 200，5xx 保留）；
    # 是否推送只看业务码等级（阈值默认 500，调低后 4xx 业务码也会推送）。
    request = _req if isinstance(_req, Request) else None
    if should_push_code(exc.code):
        schedule_server_error_push(
            status=severity_of_code(exc.code),
            method=getattr(request, "method", "-") or "-",
            path=str(getattr(getattr(request, "url", None), "path", "-")),
            detail=f"{type(exc).__name__} (code={exc.code}): {exc.msg}",
        )
    return JSONResponse(status_code=exc.status_code, content=exc.to_response())


def _http_exception_handler(_req: Request, exc: StarletteHTTPException) -> JSONResponse:
    # HTTP 请求类异常：4xx（未登录 / 无权限 / 路由不存在 / 方法不允许 / 限流…）
    # 统一收敛为 HTTP 200，业务结果由 body 的 `code` 表达；仅 5xx 保留状态码
    # （详见 docs/response-code-design.md §8）。
    code = getattr(exc, "code", None) or exc.status_code
    is_server_error = exc.status_code >= SERVER_ERROR_HTTP_STATUS
    http_status = exc.status_code if is_server_error else BUSINESS_CODE_HTTP_STATUS
    # 日志分级：5xx 打 error + 堆栈（需排查），4xx 属客户端可修正错误只打一行 warning，
    # 避免探测请求/未登录场景刷屏。
    # 注意：loguru 的 sink 默认 format 不含 {exception}，传 exc_info 也不会打印堆栈，
    # 因此这里手动 format_exception 拼进 message（对所有服务生效，不依赖日志配置）。
    tb_text = format_exception_text(exc) if is_server_error else ""
    if is_server_error:
        logger.error(
            f"HTTP {exc.status_code} error: {exc.detail} "
            f"[{_req.method} {_req.url.path}]\n{tb_text}"
        )
    else:
        logger.warning(
            f"HTTP {exc.status_code} error: {exc.detail} "
            f"[{_req.method} {_req.url.path}]"
        )
    # 推送与否由「最低推送错误等级」决定：默认 500 → 4xx 不推；
    # 调低到 400/401 后，未登录 / 无权限 / 不存在 / 冲突 / 限流也会告警。
    if should_push_code(exc.status_code):
        schedule_server_error_push(
            status=severity_of_code(exc.status_code),
            method=_req.method,
            path=_req.url.path,
            detail=f"HTTP {exc.status_code}: {exc.detail}",
            traceback_text=tb_text,
        )
    return JSONResponse(
        status_code=http_status,
        content={"code": code, "msg": _(str(exc.detail)), "data": None},
    )


def _validation_exception_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    # 参数校验失败：HTTP 200 + code=INVALID_PARAM(400)。
    # 参数传错属「调用方可自行修正」的业务失败，不占用 HTTP 状态码；
    # 是否推送由阈值决定（默认 500 不推，调低到 400 才会推）。
    path = getattr(request, "url", None)
    method = getattr(request, "method", None)
    route_info = f" [{method} {path}]" if (path and method) else ""
    logger.warning(f"Validation error{route_info}: {exc.errors()}")
    if should_push_code(ResponseCode.INVALID_PARAM):
        schedule_server_error_push(
            status=severity_of_code(ResponseCode.INVALID_PARAM),
            method=str(method or "-"),
            path=str(getattr(path, "path", "-")),
            detail=f"请求参数校验失败: {exc.errors()}",
        )
    return JSONResponse(
        status_code=BUSINESS_CODE_HTTP_STATUS,
        content={
            "code": ResponseCode.INVALID_PARAM,
            "msg": _("请求参数校验失败"),
            "data": exc.errors(),
        },
    )


def _unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """全局兜底：处理所有未捕获异常（非 BaseException / HTTPException / 参数校验）。

    统一契约（HTTP 500 + {code: 500, msg, data}）：
    - 生成 `error_id` 便于日志与响应关联追踪；
    - 完整 traceback 记录到服务端日志；
    - **推送 pushme 告警**（500 等级，除非把 `ERROR_PUSH_MIN_STATUS` 调到 500 以上）；
    - DEV 环境把错误详情放入 `data` 便于本地排查，生产仅返回 error_id。
    """
    error_id = str(uuid.uuid4())
    # 注意：不能用 traceback.format_exc()（依赖 sys.exc_info()）——在 Starlette/FastAPI 中
    # 异常跨 await 边界传播到处理器时 sys.exc_info() 已为空，会打印出 "NoneType: None" 丢堆栈；
    # 必须基于异常对象自身的 __traceback__ 显式构造。
    tb = format_exception_text(exc)
    logger.error(
        f"Unhandled error (ID: {error_id}) {type(exc).__name__}: {exc} "
        f"route={getattr(request, 'method', '')} {getattr(request, 'url', '')}\n{tb}"
    )

    # 尽力带上路由信息（异常上下文拿不到时可缺省）
    path = getattr(request, "url", None)
    method = getattr(request, "method", None)
    route_info = f" [{method} {path}]" if (path and method) else ""

    # 真正的报错：推送 pushme 告警（fire-and-forget，推送失败不影响响应）
    internal_error = int(ResponseCode.INTERNAL_ERROR)
    if should_push_code(internal_error):
        schedule_server_error_push(
            status=severity_of_code(internal_error),
            method=str(method or "-"),
            path=str(getattr(path, "path", "-")),
            detail=f"{type(exc).__name__}: {exc} (error_id={error_id})",
            traceback_text=tb,
        )

    # DEV 判定：优先 FastAPI 实例 debug 标志（app.debug），其次 app.state.debug
    is_dev = bool(
        getattr(request.app, "debug", False)
        or getattr(getattr(request.app, "state", None), "debug", False)
    )
    data: Any = None
    if is_dev:
        data = {
            "error_id": error_id,
            "error_type": type(exc).__name__,
            "error_message": str(exc),
            "traceback": tb,
            "route": route_info.strip() or None,
        }

    return JSONResponse(
        status_code=int(ResponseCode.INTERNAL_ERROR),
        content={
            "code": int(ResponseCode.INTERNAL_ERROR),
            "msg": _("服务器内部错误 (错误ID: {error_id})").format(error_id=error_id),
            "data": data,
        },
    )


def register_exception_handlers(app) -> None:
    """在 FastAPI 应用上注册 bili_common 统一异常处理（全项目统一标准）。

    统一契约（详见 docs/response-code-design.md §8）：
    - 业务异常（BaseException）→ HTTP 200（仅 5xx 保留）+ {code, msg, data}；
    - HTTP 异常（StarletteHTTPException）→ **< 500 收敛为 200**；>= 500 保留原状态码；
    - 参数校验失败（RequestValidationError）→ HTTP 200 + {code: 400, msg, data}；
    - 未捕获异常（Exception，全局兜底）→ HTTP 500 + {code: 500, msg, data}
      （含 error_id，DEV 带 traceback）。

    **推送与 HTTP 状态码解耦**：上述每个处理器都按 `should_push_code()` 判定，
    即「错误等级（等效 HTTP 状态码）>= `ERROR_PUSH_MIN_STATUS`」才推送。
    默认 `ERROR_PUSH_MIN_STATUS=500` → 只有 5xx 推；调到 `400` 后
    401/403/404/409/422/429 等 4xx 也会推送（对外 HTTP 状态码仍是 200）。

    各后端（be-message-service / be-bilibili-crawler / RPA-Browser 等）统一调用本函数即可，
    避免各项目各自实现一套错误处理中间件导致契约不一致。
    """
    app.add_exception_handler(BaseException, _business_exception_handler)
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_exception_handler)
    app.add_exception_handler(Exception, _unhandled_exception_handler)


def register_http_exception_handlers(app) -> None:
    """仅注册 HTTP 请求类异常的处理器（StarletteHTTPException / 参数校验 / 业务异常）。

    用于后端已有自己的 `Exception` 兜底处理器（如 be-bilibili-crawler 带告警推送），
    只希望把 4xx 语义的 HTTP 异常与参数校验失败收敛为 HTTP 200、5xx 保留，
    body 统一为 {code, msg, data} 的场景。是否推送按 `ERROR_PUSH_MIN_STATUS` 判定。
    """
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_exception_handler)
    app.add_exception_handler(BaseException, _business_exception_handler)


def register_business_exception_handlers(app) -> None:
    """仅注册 bili_common 业务异常处理器（BaseException）。

    用于后端已自行处理 StarletteHTTPException / RequestValidationError，
    但仍希望 bili_common 业务异常（如 NotLoggedInException → HTTP 200 +
    code -101）以统一契约 {code, msg, data} 返回的场景（例如 RPA-Browser）。
    """
    app.add_exception_handler(BaseException, _business_exception_handler)


__all__ = [
    "BaseException",
    "NotLoggedInException",
    "BiliException",
    "InvalidUIDException",
    "InvalidMidFormatException",
    "ResourceConflictException",
    "http_status_for_code",
    "BUSINESS_CODE_HTTP_STATUS",
    "DEFAULT_ERROR_HTTP_STATUS",
    "SERVER_ERROR_HTTP_STATUS",
    "register_exception_handlers",
    "register_http_exception_handlers",
    "register_business_exception_handlers",
]
