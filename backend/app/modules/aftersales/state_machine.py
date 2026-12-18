"""M-05 任务状态机派生逻辑：中文标签、终态判断与 allowed_actions。

本模块为纯常量与纯函数，不访问数据库、网络或 ORM；`TaskService` 在
组装 `TaskView` 与确认卡时复用这里的标签和动作规则，保证前后端口径一致。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from app.core.types import ItemAfterSalesStatus, OrderStatus, TaskStatus, TaskType

ORDER_STATUS_LABELS: dict[str, str] = {
    OrderStatus.PENDING_PAYMENT.value: "待支付",  # 待支付：订单已创建但尚未付款
    OrderStatus.UNSHIPPED.value: "未发货",  # 未发货：已付款、商家尚未发货
    OrderStatus.IN_TRANSIT.value: "在途",  # 在途：已发货、尚未签收
    OrderStatus.SIGNED.value: "已签收",  # 已签收：顾客已签收、可判断 7 天窗口
    OrderStatus.COMPLETED.value: "已完成",  # 已完成：订单流程结束、仍在退货窗口判断
    OrderStatus.CANCELLED.value: "已取消",  # 已取消：订单关闭、不支持售后
    OrderStatus.REFUNDED.value: "已退款",  # 已退款：订单已整单退款
}

ITEM_AFTER_SALES_STATUS_LABELS: dict[str, str] = {
    ItemAfterSalesStatus.NONE.value: "无",  # 无：商品未进入任何售后流程
    ItemAfterSalesStatus.IN_SERVICE.value: "售后中",  # 售后中：商品已绑定未完成售后任务
    ItemAfterSalesStatus.REFUNDED.value: "已退款",  # 已退款：商品退款已完成
}

TASK_TYPE_LABELS: dict[str, str] = {
    TaskType.RETURN.value: "退货",  # 退货：已签收商品寄回后退款
    TaskType.REFUND.value: "直接退款",  # 直接退款：整单退款、无需寄回商品
}

TASK_STATUS_LABELS: dict[str, str] = {
    TaskStatus.CONFIRM.value: "待确认",  # 待确认：已生成确认卡、等待顾客确认
    TaskStatus.PENDING_PICKUP.value: "待寄回",  # 待寄回：顾客已确认退货、等待寄回
    TaskStatus.MERCHANT.value: "待商家收货",  # 待商家收货：顾客已寄出、等待商家签收
    TaskStatus.DONE.value: "已退款",  # 已退款：退款完成、任务终态
    TaskStatus.CANCELLED.value: "已取消（确认超时）",  # 已取消：确认超时取消、任务终态
}

RETURN_REASON_LABELS: dict[str, str] = {
    "no_reason": "7天无理由",  # 7天无理由：签收后 7 天内无理由退货
    "quality_issue": "质量问题",  # 质量问题：商品存在质量缺陷
    "size_mismatch": "尺寸不合适",  # 尺寸不合适：尺码或规格不合预期
    "wrong_item": "发错货",  # 发错货：商家发错商品
    "other": "其他",  # 其他：未归类原因
}

RETURN_REASON_OPTIONS: tuple[tuple[str, str], ...] = (
    ("no_reason", "7天无理由"),
    ("quality_issue", "质量问题"),
    ("size_mismatch", "尺寸不合适"),
    ("wrong_item", "发错货"),
    ("other", "其他"),
)
"""确认退货卡展示的五个退货原因，顺序与 API 设计一致。"""

FINISHED_TASK_STATUSES: frozenset[str] = frozenset(
    {TaskStatus.DONE.value, TaskStatus.CANCELLED.value}
)
"""任务终态集合：done 与 cancelled 不再占用唯一约束，也不能恢复。"""

RETURN_PROGRESS_STEPS: tuple[tuple[str, str], ...] = (
    (TaskStatus.PENDING_PICKUP.value, TASK_STATUS_LABELS[TaskStatus.PENDING_PICKUP.value]),
    (TaskStatus.MERCHANT.value, TASK_STATUS_LABELS[TaskStatus.MERCHANT.value]),
    (TaskStatus.DONE.value, TASK_STATUS_LABELS[TaskStatus.DONE.value]),
)
"""退货进度卡时间线节点：待寄回 → 待商家收货 → 已退款；用于组装 timeline。"""

ACTION_CONFIRM_RETURN = "confirm_return"
"""确认退货动作：仅活动且状态为 confirm 的退货任务可用。"""
ACTION_CONFIRM_REFUND = "confirm_refund"
"""确认退款动作：仅活动且状态为 confirm 的直接退款任务可用。"""
ACTION_SHIP = "ship"
"""我已寄出动作：仅活动且状态为 pending_pickup 的退货任务可用。"""
ACTION_VIEW_WAYBILL = "view_waybill"
"""查看面单动作：只读，不受 is_active 影响。"""
ACTION_RESUME = "resume"
"""恢复任务动作：追加到未完成且已挂起的任务动作列表。"""


def is_finished(status: str) -> bool:
    """判断任务状态是否为终态（done / cancelled）。

    参数:
        status: 任务状态代码，见 `app.core.types.TaskStatus`。
    """
    return status in FINISHED_TASK_STATUSES


def allowed_actions(task_type: str, status: str, is_active: bool) -> list[str]:
    """按 §9.6.1 派生任务可用动作列表。

    主动作（确认 / 寄出）要求任务为当前活动任务；`view_waybill` 为只读动作，
    不受 `is_active` 影响；未完成且挂起的任务在列表末尾追加 `resume`。

    参数:
        task_type: 任务类型代码，return / refund。
        status: 任务状态代码，见 `app.core.types.TaskStatus`。
        is_active: 是否为当前会话的活动任务。
    """
    if status == TaskStatus.CANCELLED.value:
        return []

    actions: list[str] = []
    if status == TaskStatus.CONFIRM.value:
        if is_active:
            if task_type == TaskType.RETURN.value:
                actions.append(ACTION_CONFIRM_RETURN)
            else:
                actions.append(ACTION_CONFIRM_REFUND)
    elif status == TaskStatus.PENDING_PICKUP.value:
        if is_active:
            actions.append(ACTION_SHIP)
        actions.append(ACTION_VIEW_WAYBILL)
    elif status == TaskStatus.MERCHANT.value:
        actions.append(ACTION_VIEW_WAYBILL)
    elif status == TaskStatus.DONE.value:
        if task_type == TaskType.RETURN.value:
            actions.append(ACTION_VIEW_WAYBILL)

    if not is_active and not is_finished(status):
        actions.append(ACTION_RESUME)
    return actions


def check_confirm_ttl(applied_at: datetime, now: datetime, ttl_seconds: int) -> bool:
    """判断确认任务是否已超过 TTL；严格大于 TTL 才视为超时。

    参数:
        applied_at: 任务申请时间（UTC，带时区）。
        now: 当前时间（UTC，带时区）；由 TaskService 的 now_provider 提供。
        ttl_seconds: 确认任务有效期秒数，来自 `TASK_CONFIRM_TTL_SECONDS`。
    """
    return now - applied_at > timedelta(seconds=ttl_seconds)


def build_return_timeline(status: str) -> list[dict[str, str]]:
    """组装退货进度卡时间线节点状态，对应 04 §9.9.6。

    已完成节点为 `done`，当前节点为 `current`，后续节点为 `pending`；
    任务已退款（done）时全部节点均为 `done`。

    参数:
        status: 当前任务状态；进度卡只会出现在 pending_pickup 及之后。
    """
    codes = [code for code, _label in RETURN_PROGRESS_STEPS]
    if status == TaskStatus.DONE.value:
        current_index = len(RETURN_PROGRESS_STEPS)
    elif status in codes:
        current_index = codes.index(status)
    else:
        current_index = 0

    timeline: list[dict[str, str]] = []
    for index, (code, label) in enumerate(RETURN_PROGRESS_STEPS):
        if index < current_index:
            state = "done"
        elif index == current_index:
            state = "current"
        else:
            state = "pending"
        timeline.append({"code": code, "label": label, "state": state})
    return timeline
