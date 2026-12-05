"""Cross-module business chain: cascade validation, full trace, and integrity checks.

Extends store.py's cross-reference system with upstream status cascading,
recursive forward/backward tracing, and whole-chain integrity verification
across all three herb traceability chains.
"""
from __future__ import annotations

from typing import Any

from app.store import store, _CROSS_REFS  # noqa: F401
from app.seed import TRACE_CHAINS

# Upstream dependency chain: module -> list of upstream modules it depends on
_DEPENDENCY_CHAIN: dict[str, list[str]] = {
    "plot": ["seed_source"],
    "cultivation": ["plot"],
    "pesticide": ["plot"],
    "fertilizer": ["plot"],
    "irrigation": ["plot"],
    "growth": ["plot"],
    "harvest": ["plot", "seed_source"],
    "processing": ["harvest", "plot"],
    "quality_test": ["harvest", "processing", "plot"],
    "warehouse": ["quality_test", "harvest", "processing"],
    "trace_code": ["warehouse", "quality_test", "harvest", "processing"],
    "purchase": ["warehouse", "quality_test"],
    "shipment": ["purchase", "warehouse"],
    "return_order": ["shipment", "purchase", "warehouse"],
    "withdraw_check": ["shipment", "warehouse"],
    "annual_output": ["harvest", "plot"],
    "price_trend": [],
    "certification": [],
    "seed_source": [],
}


def validate_cascade(module: str, entry: dict[str, Any]) -> list[str]:
    """Cascade integrity check: ensure ALL upstream dependencies are in confirmed status.

    A trace_code entry requires warehouse, quality_test, harvest to be confirmed
    (since harvest depends on plot, and if plot is not confirmed, harvest can't be confirmed).
    This performs a recursive upstream status check.
    """
    errors = []
    checked = set()
    _check_upstream_module(module, entry, errors, checked)
    return errors


def _check_upstream_module(module: str, entry: dict[str, Any],
                           errors: list[str], checked: set[str]) -> None:
    """Recursively check upstream modules for confirmed status."""
    refs = _CROSS_REFS.get(module, {})
    for field, target_module in refs.items():
        ref_value = entry.get(field)
        if not ref_value or target_module in checked:
            continue
        checked.add(target_module)
        target = store.find_by_field(target_module, "登记编号", str(ref_value))
        if target and target.get("status") != "已确认":
            errors.append(
                f"上游模块 {target_module} 中 {ref_value} 状态为 {target.get('status')}，"
                f"需先确认该记录"
            )
        if target:
            _check_upstream_module(target_module, target, errors, checked)


def trace_full_chain(module: str, entry_id: int) -> dict[str, Any]:
    """Build a full forward-and-backward trace from any entry in the chain.

    Returns all upstream nodes (what this entry depends on) and downstream
    nodes (what depends on this entry), organized by module.
    """
    entry = store.find(module, entry_id)
    if entry is None:
        return {"error": f"{module} #{entry_id} not found"}

    upstream_nodes = _trace_upstream(module, entry, set())
    downstream_nodes = _trace_downstream(module, entry, set())

    return {
        "entry": {"module": module, "id": entry_id, "data": entry},
        "upstream": upstream_nodes,
        "downstream": downstream_nodes,
        "upstream_count": len(upstream_nodes),
        "downstream_count": len(downstream_nodes),
    }


def _trace_upstream(module: str, entry: dict[str, Any],
                    visited: set[str]) -> list[dict[str, Any]]:
    """Trace all upstream dependencies recursively."""
    result = []
    refs = _CROSS_REFS.get(module, {})
    for field, target_module in refs.items():
        ref_value = entry.get(field)
        if not ref_value:
            continue
        key = f"{target_module}:{ref_value}"
        if key in visited:
            continue
        visited.add(key)
        target = store.find_by_field(target_module, "登记编号", str(ref_value))
        if target:
            result.append({"module": target_module, "field": field,
                           "value": ref_value, "data": target})
            result.extend(_trace_upstream(target_module, target, visited))
    return result


def _trace_downstream(module: str, entry: dict[str, Any],
                      visited: set[str]) -> list[dict[str, Any]]:
    """Trace all downstream modules that reference this entry."""
    result = []
    entry_id = entry.get("登记编号", str(entry.get("id", "")))
    key = f"{module}:{entry_id}"
    if key in visited:
        return result
    visited.add(key)

    referencing = store.get_referencing_modules(module)
    for src_module, field in referencing:
        src_rows = store.rows(src_module)
        for src_row in src_rows:
            if str(src_row.get(field, "")) == str(entry_id):
                result.append({"module": src_module, "field": field,
                               "value": entry_id, "data": src_row})
                result.extend(_trace_downstream(src_module, src_row, visited))
    return result


def check_all_chains() -> dict[str, Any]:
    """Check all three trace chains for data integrity.

    Returns per-chain and overall integrity report.
    """
    report = {}
    total_errors = []
    for variety, chain_ids in TRACE_CHAINS.items():
        chain_errors = []
        entries_found = []
        for ref_id in chain_ids:
            found = False
            for module_name in store.module_names():
                entry = store.find_by_field(module_name, "登记编号", ref_id)
                if entry:
                    entries_found.append((module_name, entry))
                    found = True
                    break
            if not found:
                chain_errors.append(f"登记编号 {ref_id} 未在任何模块中找到")
        for i in range(len(entries_found) - 1):
            curr_mod, curr_entry = entries_found[i]
            refs_out = _CROSS_REFS.get(curr_mod, {})
            for ref_field, tgt_mod in refs_out.items():
                ref_val = curr_entry.get(ref_field)
                if ref_val:
                    tgt = store.find_by_field(tgt_mod, "登记编号", str(ref_val))
                    if tgt is None:
                        chain_errors.append(
                            f"{curr_mod}:{curr_entry.get('登记编号')} "
                            f"引用的 {ref_field}={ref_val} 在 {tgt_mod} 中不存在")
        report[variety] = {
            "entries": len(entries_found),
            "errors": chain_errors,
            "status": "完整" if not chain_errors else f"存在{len(chain_errors)}项缺失",
        }
        total_errors.extend(chain_errors)
    report["_summary"] = {
        "total_chains": len(TRACE_CHAINS),
        "total_errors": len(total_errors),
        "all_valid": len(total_errors) == 0,
    }
    return report