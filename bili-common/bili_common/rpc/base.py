"""RPC 方法契约基础（公共库）。

集中定义 RPC 方法名枚举、各系统路由键前缀、路由键生成函数与白名单，
供 be-bilibili-crawler（RPC 服务端）、RPA-Browser（RPC 客户端）、
be-message-service（RPC 服务端）与 be-gateway（RPC 客户端）统一复用，
确保两端调用契约完全一致。

路由键前缀约定：
- `FastapiApp.rpc.*`      —— 抽奖 RPC（be-bilibili-crawler 服务端 ↔ RPA-Browser 客户端）
- `message.pptr.rpc.*`    —— pptr 用户 RPC（be-message 服务端 ↔ be-gateway 客户端）
- `message.push.rpc.*`    —— 站外推送 RPC（be-message 服务端 ↔ 其它系统客户端）
- `message.rpa.rpc.*`     —— RPA 资源 RPC（RPA-Browser 服务端 ↔ be-message 客户端，2.18.0）

源定义（两端逐字重复，已合并到此处）：
- be-bilibili-crawler/Models/rpc_models.py
- RPA-Browser/app/models/execution/system_services.py
"""

from bili_common.core.enums import StrEnumAutoDoc

from pydantic import BaseModel, Field

# RPC 路由键前缀（两端必须保持一致）
ROUTING_KEY_PREFIX = "FastapiApp.rpc"

# pptr 用户相关 RPC 路由键前缀（be-message 为服务端，be-gateway 为客户端）。
# 与 FastapiApp.rpc.* 隔离，避免与 be-bilibili-crawler 的抽奖 RPC 冲突。
PPTR_RPC_ROUTING_KEY_PREFIX = "message.pptr.rpc"

# 站外推送 RPC 路由键前缀（be-message 为服务端，其它系统为客户端）。
# 与 message.pptr.rpc / FastapiApp.rpc 隔离，互不冲突。
PUSH_RPC_ROUTING_KEY_PREFIX = "message.push.rpc"

# RPA 资源 RPC 路由键前缀（RPA-Browser 为服务端，be-message 为客户端，2.18.0）。
# 与 message.pptr.rpc / message.push.rpc / FastapiApp.rpc 隔离，互不冲突。
RPA_RPC_ROUTING_KEY_PREFIX = "message.rpa.rpc"

# 系统通知 RPC 路由键前缀（be-message 为服务端，其它系统为客户端，2.48.0）。
# 与 message.pptr.rpc / message.push.rpc / message.rpa.rpc 隔离，互不冲突。
NOTIFY_RPC_ROUTING_KEY_PREFIX = "message.notify.rpc"

# GeoIP 属地 RPC 路由键前缀（be-message 为服务端，RPA-Browser 等为客户端）。
# be-message 是 GeoLite2 mmdb 的唯一持有方（含下载 / 更新流程），其它服务按需查属地，
# 避免各服务各存一份库、各推一次更新；契约见 `bili_common.rpc.geoip`。
GEOIP_RPC_ROUTING_KEY_PREFIX = "message.geoip.rpc"


class RpcMethodName(StrEnumAutoDoc):
    """RPC 业务方法名枚举

    枚举值即 method_name（snake_case），routing_key 自动生成为
    `FastapiApp.rpc.<method_name>`。必须与 controller/v1/mq/lottery_data.py
    中 @rpc_subscriber 装饰的方法名一一对应。

    NONE 表示"不使用 RPC"（走 HTTP 模式），供前端下拉框作为空值选项。
    """

    NONE = ""
    GET_RESERVE_LOTTERY = "get_reserve_lottery"
    GET_OFFICIAL_LOTTERY = "get_official_lottery"
    GET_CHARGE_LOTTERY = "get_charge_lottery"
    GET_TOPIC_LOTTERY = "get_topic_lottery"
    GET_ALL_LOTTERY = "get_all_lottery"
    GET_OTHERS_LOT_DYN_LIST = "get_others_lot_dyn_list"
    # 内部校验（be-message 客户端调用，不进入 ALLOWED_RPC_METHODS 前端白名单）
    CHECK_LOTTERY_EXIST = "check_lottery_exist"
    # 第三方抽奖动态存在性校验（2.61.0，be-message 客户端调用；查 t_lotdyninfo.dynId）
    CHECK_OTHERS_LOT_DYN_EXIST = "check_others_lot_dyn_exist"
    # 数据报告存在性校验（2.73.0，be-message 客户端调用；查 bilidb.data_report.reportId）
    CHECK_DATA_REPORT_EXIST = "check_data_report_exist"

    # pptr 用户相关（be-message 服务端 / be-gateway 客户端）
    GET_USER_INFO = "get_user_info"
    GET_USER_CARD = "get_user_card"
    CREATE_USER = "create_user"
    UPDATE_USER_INFO = "update_user_info"
    GET_USER_LEVEL = "get_user_level"
    SET_USER_LEVEL = "set_user_level"
    SET_USER_DETAIL = "set_user_detail"
    SET_USER_ROLE = "set_user_role"
    SEARCH_USERS = "search_users"
    ADD_EXP = "add_exp"
    ADD_DAILY_LOGIN_EXP = "add_daily_login_exp"
    ADD_USERNAME_RECORD = "add_username_record"
    GET_USER_NAV = "get_user_nav"

    # RPA 资源相关（RPA-Browser 服务端 / be-message 客户端，2.18.0）
    GET_RESOURCE_DETAIL = "get_resource_detail"
    # 2.39.0：举报处置（归属服务按 bizType 内部路由）
    HIDE_RESOURCE = "hide_resource"


def routing_key_for(method_name: str) -> str:
    """根据方法名生成抽奖 RPC 的 routing_key

    Args:
        method_name: 方法名（snake_case，如 get_reserve_lottery）

    Returns:
        routing_key（如 FastapiApp.rpc.get_reserve_lottery）
    """
    return f"{ROUTING_KEY_PREFIX}.{method_name}"


def pptr_routing_key_for(method_name: str) -> str:
    """根据 pptr 用户方法名生成 routing_key（前缀 message.pptr.rpc）"""
    return f"{PPTR_RPC_ROUTING_KEY_PREFIX}.{method_name}"


def push_rpc_routing_key_for(method_name: str) -> str:
    """根据推送 RPC 方法名生成 routing_key（前缀 message.push.rpc）"""
    return f"{PUSH_RPC_ROUTING_KEY_PREFIX}.{method_name}"


def rpa_rpc_routing_key_for(method_name: str) -> str:
    """根据 RPA 资源 RPC 方法名生成 routing_key（前缀 message.rpa.rpc，2.18.0）"""
    return f"{RPA_RPC_ROUTING_KEY_PREFIX}.{method_name}"


def notify_rpc_routing_key_for(method_name: str) -> str:
    """根据系统通知 RPC 方法名生成 routing_key（前缀 message.notify.rpc，2.48.0）"""
    return f"{NOTIFY_RPC_ROUTING_KEY_PREFIX}.{method_name}"


def geoip_rpc_routing_key_for(method_name: str) -> str:
    """根据 GeoIP 属地 RPC 方法名生成 routing_key（前缀 message.geoip.rpc）"""
    return f"{GEOIP_RPC_ROUTING_KEY_PREFIX}.{method_name}"


class RpcMethodInfo(BaseModel):
    """RPC 业务方法描述"""

    method_name: str = Field(description="方法名（snake_case，用于生成 routing_key）")
    display_name: str = Field(description="前端显示名称")
    description: str = Field(default="", description="方法用途说明")


class RpcMethodInfoResponse(RpcMethodInfo):
    """RPC 业务方法响应（供前端展示）"""

    routing_key: str = Field(description="routing_key（供前端调试/展示用）")


# 预设的 RPC 业务方法白名单（写死，不允许前端随意调用其他方法）
# method_name 必须与 controller/v1/mq/rpc_read_lottery_data.py 的 @rpc_subscriber 保持一致。
#
# 只读原则（2.70.0）：`FastapiApp.rpc.*` 全部是「只读取数」，服务端只由 query 角色
# （`query_main.py`，可指向只读账号 / 只读副本）提供。**写库不走 RPC**，
# 走 `bili_data` 的普通 MQ 消息（`BiliLotDataPublisher` 发布 → crawler 角色的订阅者落库）。
ALLOWED_RPC_METHODS: list[RpcMethodInfo] = [
    RpcMethodInfo(
        method_name=RpcMethodName.GET_RESERVE_LOTTERY,
        display_name="获取预约抽奖数据",
        description="获取必抽的预约抽奖数据，支持高级筛选",
    ),
    RpcMethodInfo(
        method_name=RpcMethodName.GET_OFFICIAL_LOTTERY,
        display_name="获取官方抽奖数据",
        description="获取必抽的官方抽奖数据，支持高级筛选",
    ),
    RpcMethodInfo(
        method_name=RpcMethodName.GET_CHARGE_LOTTERY,
        display_name="获取充电抽奖数据",
        description="获取必充的充电抽奖数据，支持高级筛选",
    ),
    RpcMethodInfo(
        method_name=RpcMethodName.GET_TOPIC_LOTTERY,
        display_name="获取话题抽奖数据",
        description="获取所有话题抽奖数据（分页+筛选）",
    ),
    RpcMethodInfo(
        method_name=RpcMethodName.GET_ALL_LOTTERY,
        display_name="获取一轮全部抽奖",
        description="获取指定轮次的所有抽奖信息",
    ),
    RpcMethodInfo(
        method_name=RpcMethodName.GET_OTHERS_LOT_DYN_LIST,
        display_name="获取第三方抽奖动态列表",
        description="获取第三方抽奖动态列表（分页+排序+时间筛选）",
    ),
]

# FastapiApp.rpc.* 的内部校验方法：不在白名单（有身份校验语义，仅 be-message 内部调用），
# 但与白名单里的 6 个一样是「只读取数」，走同一个服务端（query 角色）。
_INTERNAL_RPC_METHODS: tuple[str, ...] = (
    str(RpcMethodName.CHECK_LOTTERY_EXIST),
    str(RpcMethodName.CHECK_OTHERS_LOT_DYN_EXIST),
    str(RpcMethodName.CHECK_DATA_REPORT_EXIST),
)


def get_allowed_method_names() -> list[str]:
    """获取所有允许的方法名列表（前端可选的白名单）"""
    return [m.method_name for m in ALLOWED_RPC_METHODS]


def all_rpc_method_names() -> list[str]:
    """FastapiApp.rpc.* 的全部方法名 = 白名单 + 内部校验方法（注册期校验用）"""
    return get_allowed_method_names() + list(_INTERNAL_RPC_METHODS)


def build_method_responses() -> list[RpcMethodInfoResponse]:
    """构建供前端展示的方法响应列表"""
    return [
        RpcMethodInfoResponse(
            method_name=m.method_name,
            display_name=m.display_name,
            description=m.description,
            routing_key=routing_key_for(m.method_name),
        )
        for m in ALLOWED_RPC_METHODS
    ]


def validate_rpc_method(method_name: str) -> tuple[bool, str]:
    """校验方法名是否属于允许的 RPC 业务方法

    Args:
        method_name: 方法名（如 get_reserve_lottery）

    Returns:
        (是否通过, 失败原因)
    """
    if not method_name:
        return False, "方法名不能为空"

    allowed = get_allowed_method_names()
    if method_name in allowed:
        return True, ""

    return False, (
        f"仅允许调用预设的 RPC 业务方法，"
        f"当前方法名 '{method_name}' 不在允许列表中。"
        f"允许的方法: {', '.join(allowed)}"
    )


__all__ = [
    "RpcMethodName",
    "ROUTING_KEY_PREFIX",
    "PPTR_RPC_ROUTING_KEY_PREFIX",
    "PUSH_RPC_ROUTING_KEY_PREFIX",
    "RPA_RPC_ROUTING_KEY_PREFIX",
    "NOTIFY_RPC_ROUTING_KEY_PREFIX",
    "GEOIP_RPC_ROUTING_KEY_PREFIX",
    "routing_key_for",
    "pptr_routing_key_for",
    "push_rpc_routing_key_for",
    "rpa_rpc_routing_key_for",
    "notify_rpc_routing_key_for",
    "geoip_rpc_routing_key_for",
    "RpcMethodInfo",
    "RpcMethodInfoResponse",
    "ALLOWED_RPC_METHODS",
    "get_allowed_method_names",
    "all_rpc_method_names",
    "build_method_responses",
    "validate_rpc_method",
]
