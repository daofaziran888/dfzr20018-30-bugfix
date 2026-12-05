"""撤批发运核验领域服务。

业务背景：
  仓储批次撤批隔离后，库管在仓储页面凭「撤批发运核验单」核清车边和货架的实物：
  - 车边：承运人隔离前实际签领的箱数与箱号（签领纸在车队，只承认原签领）；
  - 货架：剩余退回原库位的箱数与箱号（其余实物逐箱可查退架记录）。
  车队凭旧手续再次报装时，只承认原签领，实交不再多记；
  库管按原车实际领用的仓批核证，不能把别批同名箱写成该批实交。

勾稽规则：签领箱数 + 退架箱数 = 原装车箱数；签领箱号与退架箱号不得重叠。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


def split_boxes(raw: Any) -> list[str]:
    """把箱号字段拆成去空白、去空项的箱号列表，支持逗号/顿号/分号/空白分隔。"""
    if raw is None:
        return []
    if isinstance(raw, list):
        tokens = raw
    else:
        tokens = str(raw).replace("，", ",").replace("、", ",").replace(";", ",").replace("；", ",")
        tokens = tokens.replace("\n", ",").replace("\t", ",").split(",")
    return [str(token).strip() for token in tokens if str(token).strip()]


class WithdrawCheckService(BaseModuleService):
    MODULE = "withdraw_check"
    ENTITY = "撤批发运核验单"
    OPERATION_TERM = "登记核验"
    LIST_FIELDS = [
        "核验编号", "关联仓储批次", "关联发运单", "原装车箱数",
        "签领箱数", "签领箱号", "退架箱数", "退架箱号", "退架库位",
        "核验日期", "登记编号", "负责人", "生效版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["核验编号", "关联仓储批次", "关联发运单", "原装车箱数", "签领箱数", "退架箱数"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"登记核验": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
    ACTION_HOLD = None
    # 核验单专门处理已撤批仓批，通用级联（要求上游已确认）不适用；
    # 改由 _validate_entry 精确要求关联仓批为已撤回、发运单与仓批一致。
    CASCADE_VALIDATE = False

    @staticmethod
    def _to_int(raw: Any) -> int | None:
        try:
            return int(str(raw).strip())
        except (TypeError, ValueError):
            return None

    def _validate_entry(self, values: dict[str, Any]) -> list[str]:
        errors: list[str] = []
        warehouse_id = values.get("关联仓储批次")
        shipment_id = values.get("关联发运单")

        wh = None
        if warehouse_id:
            wh = store.find_by_field("warehouse", "登记编号", str(warehouse_id))
            if wh is None:
                errors.append(f"仓储批次 {warehouse_id} 不存在")
            elif wh.get("status") != "已撤回":
                errors.append(
                    f"仓储批次 {warehouse_id} 状态为 {wh.get('status')}，"
                    f"撤批发运核验单只针对已撤批隔离的仓批"
                )

        shipment = None
        if shipment_id:
            shipment = store.find_by_field("shipment", "登记编号", str(shipment_id))
            if shipment is None:
                errors.append(f"发运单 {shipment_id} 不存在")
            elif warehouse_id and shipment.get("关联仓储批次") and \
                    str(shipment.get("关联仓储批次")) != str(warehouse_id):
                errors.append(
                    f"发运单 {shipment_id} 关联的仓储批次为 {shipment.get('关联仓储批次')}，"
                    f"与本次核验批次 {warehouse_id} 不一致，不能把别批货物写成该批实交"
                )

        original = self._to_int(values.get("原装车箱数"))
        signed = self._to_int(values.get("签领箱数"))
        returned = self._to_int(values.get("退架箱数"))
        if original is None or original < 0:
            errors.append("原装车箱数需为非负整数")
        if signed is None or signed < 0:
            errors.append("签领箱数需为非负整数")
        if returned is None or returned < 0:
            errors.append("退架箱数需为非负整数")

        signed_boxes = split_boxes(values.get("签领箱号"))
        returned_boxes = split_boxes(values.get("退架箱号"))
        if signed is not None and signed_boxes and len(signed_boxes) != signed:
            errors.append(f"签领箱号登记 {len(signed_boxes)} 箱，与签领箱数 {signed} 不一致")
        if returned is not None and returned_boxes and len(returned_boxes) != returned:
            errors.append(f"退架箱号登记 {len(returned_boxes)} 箱，与退架箱数 {returned} 不一致")

        overlap = set(signed_boxes) & set(returned_boxes)
        if overlap:
            errors.append(f"箱号 {sorted(overlap)} 同时出现在签领与退架中，同一箱不能既签领又退架")

        if original is not None and signed is not None and returned is not None:
            if signed + returned != original:
                errors.append(
                    f"勾稽不符：签领 {signed} 箱 + 退架 {returned} 箱 = {signed + returned} 箱，"
                    f"不等于原装车 {original} 箱；车边签领与货架退架必须核清全部实物"
                )

        # 同一张旧装车单只允许有一份未结案（草稿/待确认）的核验单，避免两边各记一套实交
        if shipment_id and not errors:
            for row in store.rows(self.MODULE):
                if row.get("id") == values.get("id"):
                    continue
                if str(row.get("关联发运单")) == str(shipment_id) \
                        and row.get("status") in ("草稿", "待确认"):
                    errors.append(
                        f"发运单 {shipment_id} 已有未结案核验单 {row.get('登记编号')}，"
                        f"请先核证或撤回后再登记，不得重复记实交"
                    )
                    break
        return errors

    def _validate_action(self, entry: dict[str, Any], action: str) -> str | None:
        if action in ("登记核验", "提交确认"):
            warehouse_id = entry.get("关联仓储批次")
            if warehouse_id:
                wh = store.find_by_field("warehouse", "登记编号", str(warehouse_id))
                if wh is None:
                    return f"仓储批次 {warehouse_id} 不存在，无法{action}"
                if wh.get("status") != "已撤回":
                    return (
                        f"仓储批次 {warehouse_id} 当前状态为 {wh.get('status')}，"
                        f"撤批依据不成立，无法{action}"
                    )
            # 核证前再次勾稽，防止草稿被改出账实不符
            errors = self._validate_entry({
                "id": entry.get("id"),
                **{
                    field: entry.get(field)
                    for field in ("关联仓储批次", "关联发运单", "原装车箱数",
                                  "签领箱数", "签领箱号", "退架箱数", "退架箱号")
                },
            })
            if errors:
                return f"无法{action}：{'；'.join(errors)}"
        return None


def _latest_log_time(entry: dict[str, Any] | None) -> str | None:
    """取一条记录最近一次状态流转的留痕时间。"""
    if not entry:
        return None
    logs = entry.get("操作日志") or []
    times = [log.get("time") for log in logs if log.get("time")]
    return max(times) if times else None


def resolve_shipment_conflict(shipment_id: str) -> dict[str, Any]:
    """车队从原草稿继续报装时的冲突判定。

    签领纸在车队、撤批依据在库房，两边操作并行且互相冲突：
    - 原车先补记（发运草稿先完成提交确认/登记发运，或库房尚无未结案核验单）：
      承认原车先补记的原签领三箱，库房须按原签领补做核证，实交不再多记；
    - 库房先核证（存在未结案或已确认的撤批发运核验单，且时间不晚于发运动作）：
      从原单按核验单办理，签领以核验单登记的原签领箱号为准，七箱按退架记录各查各箱。
    """
    shipment = store.find_by_field("shipment", "登记编号", str(shipment_id))
    if shipment is None:
        return {"error": f"发运单 {shipment_id} 不存在"}

    warehouse_id = shipment.get("关联仓储批次")
    warehouse = None
    if warehouse_id:
        warehouse = store.find_by_field("warehouse", "登记编号", str(warehouse_id))

    checks = [
        row for row in store.rows("withdraw_check")
        if str(row.get("关联发运单")) == str(shipment_id)
    ]
    open_checks = [row for row in checks if row.get("status") in ("草稿", "待确认")]
    confirmed_checks = [row for row in checks if row.get("status") == "已确认"]

    shipment_time = _latest_log_time(shipment)
    check_time = None
    active_check = confirmed_checks[0] if confirmed_checks else (open_checks[0] if open_checks else None)
    if active_check is not None:
        check_time = _latest_log_time(active_check)

    warehouse_withdrawn = warehouse is not None and warehouse.get("status") == "已撤回"

    if not warehouse_withdrawn:
        resolution = "无冲突：关联仓储批次未撤批，按正常发运流程办理"
        route = "正常发运"
    elif active_check is None:
        resolution = (
            "库房尚未出具撤批发运核验单：承认原车先补记的原签领（以签领纸箱号为准），"
            "库房须随后按原签领补做核证，实交不再多记，其余箱数按退架处理"
        )
        route = "原车先补记三箱"
    elif shipment_time and (not check_time or shipment_time < check_time):
        resolution = (
            f"原车已于 {shipment_time} 先补记，库房核证时间 {check_time or '尚未流转'} 在后："
            "以原车原签领为准，库房核证只能照原签领箱号登记，不得改记或多记实交"
        )
        route = "原车先补记三箱"
    else:
        resolution = (
            f"库房已于 {check_time or '此前'} 建立撤批发运核验单 "
            f"{active_check.get('登记编号')}：从原单按核验单办理，签领只认核验单登记的原签领箱号，"
            "退架各箱按退架箱号逐箱回查原库位"
        )
        route = "库房核证后从原单办"

    returned_boxes = split_boxes(active_check.get("退架箱号")) if active_check else []
    signed_boxes = split_boxes(active_check.get("签领箱号")) if active_check else []

    return {
        "发运单": shipment,
        "仓储批次": warehouse,
        "批次已撤批": warehouse_withdrawn,
        "核验单": active_check,
        "在途核验单数": len(open_checks),
        "已确认核验单数": len(confirmed_checks),
        "发运最近动作时间": shipment_time,
        "核验最近动作时间": check_time,
        "处置路径": route,
        "判定结论": resolution,
        "原签领箱号": signed_boxes,
        "退架箱号": returned_boxes,
        "退架逐箱可查": [
            {"箱号": box, "退架库位": (active_check or {}).get("退架库位"),
             "所属仓批": warehouse_id, "处置": "隔离撤销后退回原库位，禁止随已确认订单转走"}
            for box in returned_boxes
        ],
    }
