"""现场清单（沿岸名册）共享条件、冻结快照与 CSV 渲染。

重构前列表接口与导出接口各自把 ``request.query_params`` 挑一遍、strip 一遍，
两套处理容易漂移；界桩标识(marker)与岸线变化(bankline)也需要同一套河段条件
含义。本模块把这些处理收拢为一处：

* :func:`parse_condition` —— 列表/导出共用的查询条件解析；
* :func:`filter_rows` —— 与历史口径完全一致的字段/关键字/状态过滤，
  外加 marker 与 bankline 共用的“河段/堤段”语义；
* :class:`RosterRegistry` —— 一次查询提交对应一份冻结名册快照，
  后续分页与导出凭 ``roster_id`` 读取同一份完整条件和可见范围，
  办理期间的撤回/核认不会让同一次办理的列表与文件出现两套数据；
* :func:`render_module_csv` —— 导出 CSV 的唯一渲染出口，
  列顺序、BOM、换行、公式前缀转义与下载文件名口径保持不变。
"""
from __future__ import annotations

import copy
import csv
import io
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

# ── 共享条件参数名 ────────────────────────────────────────────────────────
# 主参数名是业务口径里的“河段”；同时接受常见英文/别名，方便不同入口调用。
SECTION_PARAMS: tuple[str, ...] = ("河段", "堤段", "section", "reach", "dike", "river_section")
# 名册快照令牌的多种别名（同一值在响应里也会全部回传）。
ROSTER_TOKEN_PARAMS: tuple[str, ...] = ("roster_id", "roster", "snapshot_id", "query_id", "batch_id", "ticket")

EAST_SCOPE = "east"
WEST_SCOPE = "west"

_EAST_WORDS = ("东段", "东堤", "东河段")
_WEST_WORDS = ("西段", "西堤", "西河段")


def normalize_section(raw: str | None) -> tuple[str | None, str | None]:
    """把河段原始值归一为 ``(scope, label)``。

    scope 为 ``"east"``/``"west"``/``None``；无法识别为东西段时返回
    ``(None, 原始去空白值)``，交由通用文本匹配处理（留空则不过滤）。
    """
    if raw is None:
        return None, None
    text = str(raw).strip()
    if not text:
        return None, None
    folded = text.casefold()
    if any(word in text for word in _EAST_WORDS) or "east" in folded:
        label = "东堤" if "堤" in text else "东段"
        return EAST_SCOPE, label
    if any(word in text for word in _WEST_WORDS) or "west" in folded:
        label = "西堤" if "堤" in text else "西段"
        return WEST_SCOPE, label
    return None, text


def row_section_scope(row: Mapping[str, Any]) -> str | None:
    """读取行上的名册范围元数据（河段/堤段），判定东西段。"""
    blob = f"{row.get('河段', '')} {row.get('堤段', '')}"
    folded = blob.casefold()
    if any(word in blob for word in _EAST_WORDS) or "east" in folded:
        return EAST_SCOPE
    if any(word in blob for word in _WEST_WORDS) or "west" in folded:
        return WEST_SCOPE
    return None


def section_matches(row: Mapping[str, Any], scope: str | None, raw: str | None) -> bool:
    """共享河段条件的匹配语义，marker 与 bankline 完全一致。

    * 归一化出 east/west 时，以行上的 ``河段``/``堤段`` 元数据为准——
      同名点位即使观测点位文字相同，也能按名册范围区分；
    * 无法归一化的自定义河段词，先匹配范围元数据，再回退到全行文本，
      保留“按位置文字检索”的原有直觉；
    * 条件留空时恒真（留空河段仍按原口径出具全表）。
    """
    if scope == EAST_SCOPE:
        return row_section_scope(row) == EAST_SCOPE
    if scope == WEST_SCOPE:
        return row_section_scope(row) == WEST_SCOPE
    if not raw:
        return True
    needle = raw.casefold()
    for key in ("河段", "堤段"):
        if needle in str(row.get(key, "")).casefold():
            return True
    return any(
        isinstance(value, str) and needle in value.casefold()
        for value in row.values()
    )


@dataclass
class RosterCondition:
    """一次清单查询提交的完整条件（列表与导出共用同一份）。"""

    module: str
    filters: dict[str, str] = field(default_factory=dict)
    keyword: str | None = None
    keyword_field: str | None = None
    status: str | None = None
    section_raw: str | None = None
    section_scope: str | None = None
    page: int = 1
    size: int = 20
    roster_id: str | None = None

    def signature(self) -> dict[str, Any]:
        """可回显、可作为名册身份的条件快照。"""
        return {
            "module": self.module,
            "filters": dict(sorted(self.filters.items())),
            "keyword": self.keyword,
            "keyword_field": self.keyword_field,
            "status": self.status,
            "河段": self.section_raw,
            "scope": self.section_scope,
            "page": self.page,
            "size": self.size,
        }

    def matches(self, row: Mapping[str, Any]) -> bool:
        # 1) LIST_FIELDS 上的字段过滤：保持重构前的大小写不敏感包含语义。
        for field_name, expected in self.filters.items():
            if expected.casefold() not in str(row.get(field_name, "")).casefold():
                return False
        # 2) keyword 仍只作用于第一个 LIST_FIELD（原口径）。
        if self.keyword and self.keyword_field:
            if self.keyword.casefold() not in str(row.get(self.keyword_field, "")).casefold():
                return False
        # 3) status 精确匹配（原口径）。
        if self.status and row.get("status") != self.status:
            return False
        # 4) 共享河段/堤段语义（marker 与 bankline 同一套）。
        if not section_matches(row, self.section_scope, self.section_raw):
            return False
        return True


def parse_condition(
    query_params: Mapping[str, str],
    *,
    module: str,
    list_fields: Sequence[str],
    keyword: str | None = None,
    status: str | None = None,
    page: int = 1,
    size: int = 20,
) -> RosterCondition:
    """从请求查询参数构造 :class:`RosterCondition`。

    列表路由与导出路由都走这里，杜绝两边各写一遍参数挑选。
    显式声明的 ``keyword/status/page/size``（已经过 FastAPI 校验）优先；
    其余位于 ``LIST_FIELDS`` 的参数按原规则 strip 后做包含过滤。
    """

    def first_present(*names: str) -> str | None:
        for name in names:
            value = query_params.get(name)
            if value is not None and str(value).strip():
                return str(value).strip()
        return None

    roster_id = first_present(*ROSTER_TOKEN_PARAMS)
    section_raw = first_present(*SECTION_PARAMS)
    section_scope, canonical_label = normalize_section(section_raw)
    if section_raw is None and canonical_label is not None:
        section_raw = canonical_label

    filters: dict[str, str] = {}
    for key, value in query_params.items():
        if key in list_fields and value is not None and str(value).strip():
            filters[key] = str(value).strip()

    return RosterCondition(
        module=module,
        filters=filters,
        keyword=keyword,
        keyword_field=list_fields[0] if list_fields else None,
        status=status,
        section_raw=section_raw,
        section_scope=section_scope,
        page=max(1, page),
        size=max(1, size),
        roster_id=roster_id,
    )


def filter_rows(rows: Sequence[dict[str, Any]], condition: RosterCondition) -> list[dict[str, Any]]:
    """按条件过滤行，返回新列表（不修改入参）。"""
    return [row for row in rows if condition.matches(row)]


def paginate(rows: Sequence[dict[str, Any]], page: int, size: int) -> list[dict[str, Any]]:
    start = (max(1, page) - 1) * max(1, size)
    return list(rows[start:start + max(1, size)])


@dataclass
class RosterSnapshot:
    """一次查询提交冻结下来的完整名册：条件 + 全部可见行。"""

    roster_id: str
    module: str
    condition: dict[str, Any]
    scope_label: str | None
    rows: list[dict[str, Any]]
    total: int
    created_at: float
    seq: int

    def page(self, page: int, size: int) -> list[dict[str, Any]]:
        return paginate(self.rows, page, size)


class RosterRegistry:
    """进程内名册快照登记处（线程安全）。

    同一 ``(module, roster_id)`` 只钉住第一份读取到的快照：前端为一次提交
    生成的令牌会同时带给列表分页与导出，即使两个请求并发到达，也共用同一份
    冻结结果；令牌由服务端生成时则在首次列表查询时创建。
    """

    def __init__(self, max_snapshots: int = 256, ttl_seconds: float = 1800.0) -> None:
        self._lock = threading.RLock()
        self._items: dict[tuple[str, str], RosterSnapshot] = {}
        self._order: list[tuple[str, str]] = []
        self._seq = 0
        self.max_snapshots = max_snapshots
        self.ttl_seconds = ttl_seconds

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._order.clear()

    def _prune_locked(self, now: float) -> None:
        expired = [
            key for key, snap in self._items.items()
            if now - snap.created_at > self.ttl_seconds
        ]
        for key in expired:
            self._items.pop(key, None)
            if key in self._order:
                self._order.remove(key)
        while len(self._order) > self.max_snapshots:
            oldest = self._order.pop(0)
            self._items.pop(oldest, None)

    def get(self, roster_id: str | None, module: str) -> RosterSnapshot | None:
        if not roster_id:
            return None
        with self._lock:
            self._prune_locked(time.time())
            return self._items.get((module, roster_id))

    def get_or_create(
        self,
        module: str,
        condition: RosterCondition,
        rows: Sequence[dict[str, Any]],
        *,
        roster_id: str | None = None,
        scope_label: str | None = None,
    ) -> RosterSnapshot:
        """取已有快照；不存在则用本次读取的完整结果创建并钉住。"""
        token = roster_id or condition.roster_id or f"ros_{uuid.uuid4().hex[:12]}"
        key = (module, token)
        with self._lock:
            existing = self._items.get(key)
            if existing is not None:
                return existing
            self._prune_locked(time.time())
            self._seq += 1
            scope = scope_label
            if scope is None:
                _, scope = normalize_section(condition.section_raw)
            snapshot = RosterSnapshot(
                roster_id=token,
                module=module,
                condition=condition.signature(),
                scope_label=scope,
                rows=copy.deepcopy(list(rows)),
                total=len(rows),
                created_at=time.time(),
                seq=self._seq,
            )
            self._items[key] = snapshot
            self._order.append(key)
            while len(self._order) > self.max_snapshots:
                oldest = self._order.pop(0)
                self._items.pop(oldest, None)
            return snapshot


# 全局登记处：路由与领域服务共用一个进程内实例。
roster_registry = RosterRegistry()


def render_module_csv(service: Any, items: Sequence[dict[str, Any]]) -> str:
    """按既有口径渲染模块 CSV（唯一出口）。

    保留：UTF-8 BOM、表头 ``id,<LIST_FIELDS...>,status``、``\\n`` 行结束、
    以 ``= + - @`` 开头单元格前置 ``'`` 的防注入处理。下载文件名仍由路由/
    前端固定为 ``<module>.csv``，不在此函数内改变。
    """
    output = io.StringIO()
    output.write("\ufeff")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(["id", *service.LIST_FIELDS, "status"])
    for item in items:
        values = [
            item.get("id"),
            *(item.get(field, "") for field in service.LIST_FIELDS),
            item.get("status", ""),
        ]
        writer.writerow(
            [
                "'" + str(value)
                if str(value or "").startswith(("=", "+", "-", "@"))
                else value
                for value in values
            ]
        )
    return output.getvalue()
