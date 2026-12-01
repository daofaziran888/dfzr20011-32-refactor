"""统一资源接口：查询、导出、登记和动作按模块 key 分派到领域服务。
新增跨模块查询和离线同步接口。

列表与导出共用 ``app.services.roster`` 的条件解析、过滤与冻结快照：
同一次查询提交的分页和导出携带同一个 ``roster_id``，读取同一份完整
条件与可见范围，办理期间的数据撤回不会让列表与文件出现两套内容。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import StreamingResponse

from app.schemas import ActionPayload, ActionResult, EntryPayload, RosterPageResult
from app.services import service_for
from app.services.roster import parse_condition, render_module_csv, roster_registry
from app.store import store
from app.services.offline_sync import OfflineSyncService
from app.services.patrol_route import PatrolRouteService
from app.services.pollution import PollutionService
from app.services.water_sample import WaterSampleService
from app.services.photo import PhotoService
from app.services.species import SpeciesService
from app.services.marker import MarkerService
from app.services.bankline import BanklineService
from app.services.report import ReportService

router = APIRouter(prefix="/api", tags=["业务资源"])


def require_service(module: str):
    service = service_for(module)
    if service is None:
        raise HTTPException(status_code=404, detail=f"未知业务模块：{module}")
    return service


def _condition_for(service, request: Request, *, keyword, status, page: int, size: int):
    """列表与导出唯一的条件构造入口，避免两边各解析一遍查询参数。"""
    return parse_condition(
        request.query_params,
        module=service.MODULE,
        list_fields=service.LIST_FIELDS,
        keyword=keyword,
        status=status,
        page=page,
        size=size,
    )


def _roster_envelope(*, items, total, page, size, snapshot) -> RosterPageResult[dict]:
    return RosterPageResult(
        items=items,
        total=total,
        page=page,
        size=size,
        roster_id=snapshot.roster_id,
        roster_scope=snapshot.scope_label,
        roster_total=snapshot.total,
        snapshot_at=snapshot.created_at,
        condition=snapshot.condition,
    )


@router.get("/{module}", response_model=RosterPageResult[dict])
def list_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    size: int = Query(default=20, ge=1, le=200),
) -> RosterPageResult[dict]:
    service = require_service(module)
    condition = _condition_for(
        service, request, keyword=keyword, status=status, page=page, size=size
    )
    # 同一办理令牌（前端提交时生成或首屏响应回传）：分页直接读冻结快照，
    # 保证翻页期间其他端的撤回/状态变更不改变本次名册。
    if condition.roster_id:
        pinned = service.list_snapshot_page(
            roster_id=condition.roster_id, page=page, size=size
        )
        if pinned is not None:
            items, total, snapshot = pinned
            return _roster_envelope(
                items=items, total=total, page=page, size=size, snapshot=snapshot
            )
    items, total, snapshot = service.query_condition(condition)
    return _roster_envelope(
        items=items, total=total, page=page, size=size, snapshot=snapshot
    )


@router.get("/{module}/export")
def export_entries(
    module: str,
    request: Request,
    keyword: str | None = Query(default=None),
    status: str | None = Query(default=None),
) -> StreamingResponse:
    service = require_service(module)
    condition = _condition_for(
        service, request, keyword=keyword, status=status, page=1, size=1_000_000
    )
    # 导出优先复用本次列表提交的冻结名册；令牌缺失/失效时按同一条件做一次
    # 一致性读取并立即冻结，保证文件是一份完整、内部一致的全表。
    snapshot = None
    if condition.roster_id:
        snapshot = roster_registry.get(condition.roster_id, module)
    if snapshot is not None:
        items = snapshot.rows
    else:
        items, _total, snapshot = service.query_condition(condition)
    csv_text = render_module_csv(service, items)
    return StreamingResponse(
        iter([csv_text]), media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{module}.csv"',
            "X-Roster-Id": snapshot.roster_id,
            # HTTP 头只能用 latin-1：回传 east/west 范围码，中文范围在 JSON 体里。
            "X-Roster-Scope": str(snapshot.condition.get("scope") or ""),
        },
    )


@router.get("/{module}/{entry_id}", response_model=dict)
def get_entry(module: str, entry_id: int) -> dict[str, Any]:
    service = require_service(module)
    entry = service.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"{service.ENTITY} {entry_id} 不存在或已归档")
    return entry


@router.post("/{module}", response_model=ActionResult)
def create_entry(module: str, payload: EntryPayload) -> ActionResult:
    service = require_service(module)
    entry, missing = service.create_entry(payload.values)
    if missing:
        return ActionResult(ok=False, message=f"缺少必填字段：{'、'.join(missing)}")
    return ActionResult(ok=True, message=f"{service.ENTITY}已登记", entry=entry)


@router.post("/{module}/{entry_id}/actions", response_model=ActionResult)
def run_action(module: str, entry_id: int, payload: ActionPayload) -> ActionResult:
    service = require_service(module)
    entry, message = service.run_action(
        entry_id, payload.action.strip(), operator=payload.operator
    )
    return ActionResult(ok=entry is not None, message=message, entry=entry)


# ═══════════════════════════════════════════════════════
# 跨模块关联查询 API
# ═══════════════════════════════════════════════════════

@router.get("/cross/route/{route_id}/detail")
def route_detail(route_id: int) -> dict[str, Any]:
    """获取巡护路线详情，含关联的水样、物种、界桩途经点。"""
    patrol = PatrolRouteService()
    result = patrol.get_route_detail(route_id)
    if result is None:
        raise HTTPException(status_code=404, detail=f"路线 {route_id} 不存在")
    return result


@router.get("/cross/pollution/{pollution_id}/rectifications")
def pollution_rectifications(pollution_id: int) -> list[dict[str, Any]]:
    """获取污染事件关联的整改督办单。"""
    pollution = PollutionService()
    return pollution.get_rectifications(pollution_id)


@router.get("/cross/sample/{sample_id}/photos")
def sample_photos(sample_id: int) -> list[dict[str, Any]]:
    """获取水质采样绑定的现场影像。"""
    sample = WaterSampleService()
    return sample.get_sample_photos(sample_id)


@router.post("/cross/photo/{photo_id}/link-sample")
def link_photo_to_sample(photo_id: int, sample_id: int = Query(...)) -> ActionResult:
    """将现场影像绑定到水质采样记录。"""
    photo_svc = PhotoService()
    success = photo_svc.link_to_sample(photo_id, sample_id)
    if not success:
        return ActionResult(ok=False, message="影像或采样记录不存在")
    return ActionResult(ok=True, message="影像已绑定到采样记录")


@router.post("/cross/photo/{photo_id}/link-bankline")
def link_photo_to_bankline(photo_id: int, bankline_id: int = Query(...)) -> ActionResult:
    """将现场影像绑定到岸线变化记录。"""
    photo_svc = PhotoService()
    success = photo_svc.link_to_bankline(photo_id, bankline_id)
    if not success:
        return ActionResult(ok=False, message="影像或岸线记录不存在")
    return ActionResult(ok=True, message="影像已绑定到岸线记录")


# ═════════════════════════════════════════════════════════════════════
# 沿岸名册：岸线观测的影像绑定、另一名复测员核认与复测收口
# ═════════════════════════════════════════════════════════════════════

@router.get("/cross/roster/{module}/{roster_id}")
def get_roster_snapshot(module: str, roster_id: str) -> dict[str, Any]:
    """查看某次查询提交冻结的名册快照（条件回显 + 完整可见行）。"""
    require_service(module)
    snapshot = roster_registry.get(roster_id, module)
    if snapshot is None:
        raise HTTPException(status_code=404, detail="名册快照不存在或已过期，请重新查询")
    return {
        "roster_id": snapshot.roster_id,
        "module": snapshot.module,
        "scope_label": snapshot.scope_label,
        "condition": snapshot.condition,
        "total": snapshot.total,
        "created_at": snapshot.created_at,
        "items": snapshot.rows,
    }


@router.get("/cross/bankline/{bankline_id}/photos")
def bankline_photos(bankline_id: int) -> list[dict[str, Any]]:
    """获取岸线观测已绑定的影像及其核认状态。"""
    view = BanklineService().binding_view(bankline_id)
    if view is None:
        raise HTTPException(status_code=404, detail=f"岸线记录 {bankline_id} 不存在或已归档")
    return [
        {"photo": item["photo"], "state": item["state"], "verified": item["verified"]}
        for item in view["bound"]
    ]


@router.get("/cross/bankline/{bankline_id}/binding-view")
def bankline_binding_view(
    bankline_id: int,
    roster_id: str | None = Query(default=None),
) -> dict[str, Any]:
    """打开名册选中点的既有影像绑定；候选只含当前可办且属于该名册范围的挂图。"""
    view = BanklineService().binding_view(bankline_id, roster_id)
    if view is None:
        raise HTTPException(status_code=404, detail=f"岸线记录 {bankline_id} 不存在或已归档")
    return view


@router.post("/cross/bankline/{bankline_id}/bind-photo", response_model=ActionResult)
def bind_bankline_photo(
    bankline_id: int,
    photo_id: int = Query(...),
    operator: str = Query(default=""),
    roster_id: str | None = Query(default=None),
) -> ActionResult:
    """从一份沿岸名册把候选观测挂图挂到选中的岸线点；挂接后仍需他人核认。"""
    entry, message = BanklineService().bind_photo(
        bankline_id, photo_id, operator=operator, roster_id=roster_id
    )
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/cross/photo/{photo_id}/verify-bankline", response_model=ActionResult)
def verify_bankline_photo(
    photo_id: int,
    bankline_id: int = Query(...),
    verifier: str = Query(default=""),
) -> ActionResult:
    """由另一名复测员按对应观测核认已挂接的照片。"""
    entry, message = BanklineService().verify_photo(photo_id, bankline_id, verifier)
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/cross/bankline/{bankline_id}/complete-retest", response_model=ActionResult)
def complete_bankline_retest(
    bankline_id: int,
    operator: str = Query(default=""),
) -> ActionResult:
    """全部挂图核认后完成待复测点的复测收口。"""
    entry, message = BanklineService().complete_retest(bankline_id, operator)
    return ActionResult(ok=entry is not None, message=message, entry=entry)


@router.post("/cross/marker/{marker_id}/add-to-route")
def add_marker_to_route(marker_id: int, route_id: int = Query(...)) -> ActionResult:
    """将界桩添加为巡护路线途经点。"""
    marker_svc = MarkerService()
    success = marker_svc.add_to_route(marker_id, route_id)
    if not success:
        return ActionResult(ok=False, message="界桩或路线不存在")
    return ActionResult(ok=True, message="界桩已添加为途经点")


@router.post("/cross/sample/{sample_id}/link-route")
def link_sample_to_route(sample_id: int, route_id: int = Query(...)) -> ActionResult:
    """将水质采样关联到巡护路线。"""
    sample = store.find("water_sample", sample_id)
    route = store.find("patrol_route", route_id)
    if sample is None or route is None:
        return ActionResult(ok=False, message="采样记录或路线不存在")
    store.link_sample_to_route(sample_id, route_id)
    return ActionResult(ok=True, message="采样记录已关联到巡护路线")


@router.post("/cross/species/{species_id}/link-route")
def link_species_to_route(species_id: int, route_id: int = Query(...)) -> ActionResult:
    """将物种观察关联到巡护路线。"""
    species = store.find("species", species_id)
    route = store.find("patrol_route", route_id)
    if species is None or route is None:
        return ActionResult(ok=False, message="物种记录或路线不存在")
    store.link_species_to_route(species_id, route_id)
    return ActionResult(ok=True, message="物种记录已关联到巡护路线")


# ═══════════════════════════════════════════════════════
# 离线同步 API
# ═══════════════════════════════════════════════════════

@router.post("/offline/sync")
def offline_sync_batch(payload: dict[str, Any]) -> dict[str, Any]:
    """接收离线批量数据：客户端断网时暂存的数据通过此接口回传。"""
    batch = payload.get("batch", payload.get("data", []))
    if not isinstance(batch, list):
        return {"received": 0, "synced": 0, "failed": 0, "errors": ["数据格式错误：batch 应为数组"]}
    svc = OfflineSyncService()
    return svc.receive_offline_batch(batch)


@router.get("/offline/status")
def offline_sync_status() -> dict[str, Any]:
    """获取离线同步状态：待同步队列和最近同步记录。"""
    svc = OfflineSyncService()
    return {
        "pending": svc.get_pending_syncs(),
        "latest": svc.get_latest_syncs(limit=10),
    }


@router.post("/report/generate")
def generate_report(period: str = Query(...), river_section: str = Query(...), issuer: str = Query(...)) -> ActionResult:
    """从污染事件和整改督办汇总生成月度简报。"""
    report_svc = ReportService()
    entry, missing = report_svc.generate_from_pollutions(period, river_section, issuer)
    if missing:
        return ActionResult(ok=False, message=f"缺少必填字段：{'、'.join(missing)}")
    return ActionResult(ok=True, message="简报已生成", entry=entry)