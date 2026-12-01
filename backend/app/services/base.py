"""模块服务基类：共享查询、登记、动作和统计骨架，业务差异留在各模块文件。"""
from __future__ import annotations

from typing import Any

from app.store import store
from app.services.roster import (
    RosterCondition,
    roster_registry,
    filter_rows,
    normalize_section,
    SECTION_PARAMS,
)


class BaseModuleService:
    MODULE = ""
    ENTITY = ""
    LIST_FIELDS: list[str] = []
    REQUIRED_FIELDS: list[str] = []
    STATUS_ORDER: list[str] = []
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []
    ACTION_HOLD = None

    def _build_condition(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
        roster_id: str | None = None,
    ) -> RosterCondition:
        """把旧式参数（含直接传入的“河段”条件）收拢为共享名册条件。"""
        merged_filters: dict[str, str] = {}
        section_raw: str | None = None
        for key, value in (filters or {}).items():
            if value is None or not str(value).strip():
                continue
            if key in SECTION_PARAMS:
                section_raw = str(value).strip()
            elif key in self.LIST_FIELDS:
                merged_filters[key] = str(value).strip()
        scope, label = normalize_section(section_raw)
        if section_raw is not None and label is not None and scope is not None:
            section_raw = label
        return RosterCondition(
            module=self.MODULE,
            filters=merged_filters,
            keyword=keyword,
            keyword_field=self.LIST_FIELDS[0] if self.LIST_FIELDS else None,
            status=status,
            section_raw=section_raw,
            section_scope=scope,
            page=page,
            size=size,
            roster_id=roster_id,
        )

    def query_condition(
        self, condition: RosterCondition
    ) -> tuple[list[dict[str, Any]], int, Any]:
        """按一份完整条件读取、过滤并冻结名册快照。

        整个过滤基于对该模块 JSON 记录的一次读取；快照保存完整可见行的
        深拷贝，分页与导出可凭快照令牌复用同一份办理结果。同一令牌一旦
        被某个并发请求钉住，后续请求（含同时到达的列表分页与导出）一律
        从冻结快照取页，避免“读到新旧两套数据”或半套内容。
        """
        if condition.roster_id:
            pinned = roster_registry.get(condition.roster_id, self.MODULE)
            if pinned is not None:
                return pinned.page(condition.page, condition.size), pinned.total, pinned
        rows = list(store.rows(self.MODULE))
        matched = filter_rows(rows, condition)
        snapshot = roster_registry.get_or_create(
            self.MODULE, condition, matched, roster_id=condition.roster_id
        )
        return snapshot.page(condition.page, condition.size), snapshot.total, snapshot

    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        """兼容旧调用方的列表查询；条件语义与列表/导出共享层一致。"""
        condition = self._build_condition(
            filters=filters, keyword=keyword, status=status, page=page, size=size
        )
        items, total, _snapshot = self.query_condition(condition)
        return items, total

    def list_snapshot_page(
        self,
        *,
        roster_id: str,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int, Any] | None:
        """读取某次提交冻结快照的一页；令牌不存在或模块不符时返回 None。"""
        snapshot = roster_registry.get(roster_id, self.MODULE)
        if snapshot is None:
            return None
        return snapshot.page(page, size), snapshot.total, snapshot

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        return store.find(self.MODULE, entry_id)

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with store.edit(self.MODULE):
            return self._create_entry(values)

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []

    def run_action(self, entry_id: int, action: str, operator: str | None = None) -> tuple[dict[str, Any] | None, str]:
        # operator 仅供需要操作人身份的子类（如岸线核认复测）在重写的
        # run_action 中使用；通用状态流转仍走 _run_action 的原签名。
        with store.edit(self.MODULE):
            return self._run_action(entry_id, action)

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        target = self.ACTION_RULES.get(action)
        if target is None:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        hold = self.ACTION_HOLD
        if hold and action == hold['action']:
            field = hold['match_field']
            if not entry.get(field):
                return None, f"缺少{field}，无法核验"
            if any(row.get(field) == entry[field] and row['status'] == hold['source_status']
                   for row in store.rows(hold['source'])):
                return None, hold['message']
        entry["status"] = target
        entry["pending"] = target not in ("已确认", self.STATUS_ORDER[-1])
        entry["abnormal"] = action in self.NEGATIVE_ACTIONS
        return entry, f"{self.ENTITY}已{action}"

    def domain_snapshot(self) -> dict[str, Any]:
        """返回本模块的状态统计与业务对象，供其他模块读取。"""
        rows = store.rows(self.MODULE)
        by_status = {
            status: sum(1 for row in rows if row.get("status") == status)
            for status in self.STATUS_ORDER
        }
        return {
            "module": self.MODULE,
            "entity": self.ENTITY,
            "artifact": f"{self.ENTITY}状态记录",
            "count": len(rows),
            "by_status": by_status,
            "abnormal": sum(1 for row in rows if row.get("abnormal")),
        }
