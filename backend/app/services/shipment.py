"""出库发运领域服务：校验订单和仓储批次已确认后才允许发运。

撤批防护：关联仓储批次被撤回（隔离撤销）后，即使采购订单仍具合法交货资格，
旧装车草稿也不得再登记发运/提交确认，避免隔离后仍在库位的实物被转走。
只拦截被撤批的具体批次，同库位上的其他正常仓批不受影响。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class ShipmentService(BaseModuleService):
    MODULE = "shipment"
    ENTITY = "发运单"
    OPERATION_TERM = "登记发运"
    LIST_FIELDS = ["发运批次", "承运单位", "发运日期", "收货地址", "登记编号", "负责人",
                   "生效版本", "实交箱数", "实交箱号", "备注说明"]
    REQUIRED_FIELDS = ["发运批次", "承运单位", "发运日期"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"登记发运": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
    ACTION_HOLD = None

    def _check_warehouse_batch(self, warehouse_id: Any) -> str | None:
        """核验关联仓储批次的当前状态：撤批（已撤回）的批次一律拦截发运。"""
        if not warehouse_id:
            return None
        wh = store.find_by_field("warehouse", "登记编号", str(warehouse_id))
        if wh is None:
            return f"仓储批次 {warehouse_id} 不存在"
        if wh.get("status") == "已撤回":
            return (
                f"仓储批次 {warehouse_id} 已撤批隔离，装车授权失效，禁止登记发运；"
                f"请先由库房出具撤批发运核验单，按原签领数量办理，其余实物以退架记录为准"
            )
        if wh.get("status") != "已确认":
            return f"仓储批次 {warehouse_id} 状态为 {wh.get('status')}，需先确认入库"
        return None

    def _validate_entry(self, values: dict[str, Any]) -> list[str]:
        errors = []
        purchase_id = values.get("关联订单")
        if purchase_id:
            po = store.find_by_field("purchase", "登记编号", str(purchase_id))
            if po is None:
                errors.append(f"采购订单 {purchase_id} 不存在")
            elif po.get("status") != "已确认":
                errors.append(f"采购订单 {purchase_id} 状态为 {po.get('status')}，需先确认订单")
        warehouse_id = values.get("关联仓储批次")
        if warehouse_id:
            wh_error = self._check_warehouse_batch(warehouse_id)
            if wh_error:
                errors.append(wh_error)
        return errors

    def _validate_action(self, entry: dict[str, Any], action: str) -> str | None:
        if action in ("登记发运", "提交确认"):
            purchase_id = entry.get("关联订单")
            if purchase_id:
                po = store.find_by_field("purchase", "登记编号", str(purchase_id))
                if po and po.get("status") != "已确认":
                    return f"采购订单 {purchase_id} 未确认，无法{action}"
            # 关键修复：动作执行时重新读取仓储批次的当前状态。
            # 旧草稿创建时批次可能仍为已确认，批次撤批后授权随之失效，
            # 不能再凭草稿里残留的装车授权把隔离货物错误确认为已发运。
            warehouse_id = entry.get("关联仓储批次")
            if warehouse_id:
                wh_error = self._check_warehouse_batch(warehouse_id)
                if wh_error:
                    return f"无法{action}：{wh_error}"
        return None
