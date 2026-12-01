"""岸线变化领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。

在通用清单查询之上，本服务承载“沿岸名册”的影像挂接与核认流程：

* 列表/导出共用 ``app.services.roster`` 的河段条件与冻结快照语义；
* 从某份名册（roster_id）打开既有影像绑定，候选挂图只保留当前可办、
  且属于这份名册河段范围的观测挂图；
* 挂上照片不改变岸线点状态——挂上但尚未由另一名复测员核认的点
  仍留在“待复测”；核认按挂接关系逐张记录，核认人不能与挂接登记人相同；
* 全部挂图核认后，可由复测员办理“完成复测”，点才转为已确认。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.base import BaseModuleService
from app.services.roster import (
    roster_registry,
    row_section_scope,
    section_matches,
    normalize_section,
)
from app.store import store


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


class BanklineService(BaseModuleService):
    MODULE = "bankline"
    ENTITY = "岸线记录"
    OPERATION_TERM = "登记岸线"
    ACTION_HOLD = None
    LIST_FIELDS = ["观测点位", "变化类型", "变化幅度", "记录日期", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["观测点位", "变化类型", "变化幅度"]
    STATUS_ORDER = ["草稿", "待确认", "待复测", "已确认", "已撤回"]
    ACTION_RULES = {"登记岸线": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]
    # 核认复测是名册影像闭环动作，不走 ACTION_RULES 的直接状态映射。
    RETEST_ACTION = "核认复测"

    # ── 名册范围与候选挂图 ──────────────────────────────────────────────

    def _point_scope(self, point: dict[str, Any], roster_snapshot: Any = None) -> tuple[str | None, str | None]:
        scope = row_section_scope(point)
        label = None
        if roster_snapshot is not None:
            cond = roster_snapshot.condition or {}
            scope = scope or cond.get("scope")
            _, label = normalize_section(cond.get("河段"))
        if scope is None and point.get("河段"):
            _, label = normalize_section(str(point.get("河段")))
        return scope, label

    @staticmethod
    def _photo_in_scope(photo: dict[str, Any], scope: str | None, label: str | None) -> bool:
        if scope is None:
            return True
        # 结构化范围元数据为准；再允许位置/描述文字里的河段词兜底。
        if section_matches(photo, scope, None):
            return True
        if label and section_matches(photo, None, label):
            return True
        return False

    def _bound_links(self, bankline_id: int) -> list[dict[str, Any]]:
        refs = store.get_refs_to(self.MODULE, bankline_id, "photo_of_bankline")
        links: list[dict[str, Any]] = []
        for ref in refs:
            photo = store.find("photo", ref["source_id"])
            if photo is None:
                continue
            key = store.link_state_key(
                ref["source_module"], ref["source_id"],
                self.MODULE, bankline_id, ref["ref_type"],
            )
            state = store.get_link_state(key)
            links.append({"ref": ref, "photo": photo, "state": state or {}})
        return links

    def binding_view(self, bankline_id: int, roster_id: str | None = None) -> dict[str, Any] | None:
        """打开某个岸线点的既有绑定 + 可挂候选挂图。

        返回 ``point``、名册归属 ``in_roster``、已挂 ``bound``（含核认状态）
        与 ``candidates``（当前可办且属于这份名单范围的观测挂图）。
        """
        point = store.find(self.MODULE, bankline_id)
        if point is None:
            return None
        snapshot = roster_registry.get(roster_id, self.MODULE) if roster_id else None
        in_roster = bool(
            snapshot is not None and any(row.get("id") == bankline_id for row in snapshot.rows)
        )
        scope, label = self._point_scope(point, snapshot)

        bound_links = self._bound_links(bankline_id)
        bound_photo_ids = {item["photo"]["id"] for item in bound_links}
        bound = [
            {
                "photo": item["photo"],
                "state": item["state"],
                "verified": bool(item["state"].get("verified")),
            }
            for item in bound_links
        ]

        # 已经挂到任意岸线观测的挂图不再作为候选（一张挂图只挂一个观测点）。
        already_bound = store.get_source_ids_for_ref_type(
            "photo_of_bankline", source_module="photo"
        )

        candidates: list[dict[str, Any]] = []
        for photo in store.rows("photo"):
            if photo.get("id") in bound_photo_ids or photo.get("id") in already_bound:
                continue
            if "岸线" not in str(photo.get("分类标签", "")):
                continue
            # 当前可办：已撤回的挂图不能再挂接。
            if photo.get("status") == "已撤回":
                continue
            if not self._photo_in_scope(photo, scope, label):
                continue
            candidates.append(photo)
        candidates.sort(key=lambda row: int(row.get("id", 0)))

        verified_count = sum(1 for item in bound if item["verified"])
        return {
            "point": point,
            "roster_id": roster_id or (snapshot.roster_id if snapshot else None),
            "in_roster": in_roster,
            "scope": scope,
            "scope_label": label or point.get("堤段") or point.get("河段"),
            "bound": bound,
            "candidates": candidates,
            "bound_total": len(bound),
            "verified_total": verified_count,
            "all_verified": bool(bound) and verified_count == len(bound),
        }

    # ── 挂接 / 核认 / 完成复测 ─────────────────────────────────────────

    def bind_photo(
        self,
        bankline_id: int,
        photo_id: int,
        operator: str = "",
        roster_id: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """把一张观测挂图挂到名册选中的岸线点；挂接不改变待复测状态。

        成功返回 ``(更新后的岸线点, 提示)``；业务校验失败返回 ``(None, 原因)``。
        """
        point = store.find(self.MODULE, bankline_id)
        photo = store.find("photo", photo_id)
        if point is None:
            return None, f"{self.ENTITY} {bankline_id} 不存在或已归档"
        if photo is None:
            return None, f"影像 {photo_id} 不存在"
        if photo.get("status") == "已撤回":
            return None, f"观测挂图 {photo.get('登记编号', photo_id)} 已撤回，不能挂接"

        snapshot = roster_registry.get(roster_id, self.MODULE) if roster_id else None
        if roster_id and snapshot is None:
            return None, "名册会话已失效，请重新查询这份名单后再办理绑定"
        if snapshot is not None and not any(row.get("id") == bankline_id for row in snapshot.rows):
            return None, "该观测点不在本次名册的可见范围内，不能从这份名单办理岸线绑定"
        scope, label = self._point_scope(point, snapshot)
        if not self._photo_in_scope(photo, scope, label):
            return None, "该观测挂图不属于这份名册的河段范围，不能挂接"

        store.link_photo_to_bankline(photo_id, bankline_id)
        key = store.link_state_key(
            "photo", photo_id, self.MODULE, bankline_id, "photo_of_bankline"
        )
        state = store.get_link_state(key)
        if state is None:
            store.upsert_link_state(
                key,
                {
                    "ref_key": key,
                    "bound_by": operator.strip() or "登记人员",
                    "bound_at": _now_iso(),
                    "verified": False,
                    "verified_by": None,
                    "verified_at": None,
                    "note": "从沿岸名册办理挂接，待另一名复测员按对应观测核认",
                },
            )
        # 关键口径：挂上但尚未核认，岸线点仍留在“待复测”。
        return store.find(self.MODULE, bankline_id), (
            f"观测挂图 {photo.get('登记编号', photo_id)} 已挂接到 "
            f"{point.get('登记编号', bankline_id)}，须由另一名复测员核认"
        )

    def verify_photo(
        self,
        photo_id: int,
        bankline_id: int,
        verifier: str = "",
    ) -> tuple[dict[str, Any] | None, str]:
        """另一名复测员按对应观测核认照片；核认人不得与挂接登记人相同。"""
        point = store.find(self.MODULE, bankline_id)
        photo = store.find("photo", photo_id)
        if point is None:
            return None, f"{self.ENTITY} {bankline_id} 不存在或已归档"
        if photo is None:
            return None, f"影像 {photo_id} 不存在"

        refs = store.get_refs_to(self.MODULE, bankline_id, "photo_of_bankline")
        ref = next(
            (
                item
                for item in refs
                if item["source_module"] == "photo"
                and item["source_id"] == photo_id
                and item["ref_type"] == "photo_of_bankline"
            ),
            None,
        )
        if ref is None:
            return None, "该照片尚未挂接到此岸线观测，不能核认"

        key = store.link_state_key(
            "photo", photo_id, self.MODULE, bankline_id, "photo_of_bankline"
        )
        state = store.get_link_state(key) or {"ref_key": key, "verified": False}
        if state.get("verified"):
            return point, f"照片 {photo.get('登记编号', photo_id)} 已由 {state.get('verified_by')} 核认，无需重复核认"

        verifier_name = (verifier or "").strip()
        binder_name = str(state.get("bound_by") or "").strip()
        if not verifier_name:
            return None, "请填写核认复测员姓名"
        if binder_name and verifier_name == binder_name:
            return None, "核认须由另一名复测员办理，核认人不能与挂接登记人相同"

        state.update(
            {
                "verified": True,
                "verified_by": verifier_name,
                "verified_at": _now_iso(),
            }
        )
        store.upsert_link_state(key, state)
        self._refresh_verification_meta(bankline_id, verifier_name)
        updated = store.find(self.MODULE, bankline_id)
        return updated, (
            f"照片 {photo.get('登记编号', photo_id)} 已由复测员 {verifier_name} "
            "按对应观测核认"
        )

    def _refresh_verification_meta(self, bankline_id: int, verifier_name: str) -> None:
        """把核认进度写回岸线点的元数据（不改变 status，待复测由完成复测动作收口）。"""
        links = self._bound_links(bankline_id)
        verified = sum(1 for item in links if item["state"].get("verified"))
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, bankline_id)
            if entry is None:
                return
            entry["挂图总数"] = len(links)
            entry["已核认挂图数"] = verified
            entry["最近核认人"] = verifier_name
            entry["复测状态"] = "已核认" if links and verified == len(links) else "待复测"

    def complete_retest(
        self, bankline_id: int, operator: str = ""
    ) -> tuple[dict[str, Any] | None, str]:
        """全部挂图核认后完成复测：待复测 → 已确认。"""
        point = store.find(self.MODULE, bankline_id)
        if point is None:
            return None, f"{self.ENTITY} {bankline_id} 不存在或已归档"
        links = self._bound_links(bankline_id)
        if not links:
            return None, "该观测点还没有挂接观测挂图，不能完成复测"
        pending = [
            item["photo"].get("登记编号", item["photo"].get("id"))
            for item in links
            if not item["state"].get("verified")
        ]
        if pending:
            return None, f"尚有 {len(pending)} 张挂图未核认：{'、'.join(map(str, pending[:5]))}"
        officer = (operator or "").strip() or str(point.get("最近核认人") or "复测员")
        with store.edit(self.MODULE):
            entry = store.find(self.MODULE, bankline_id)
            if entry is None:
                return None, f"{self.ENTITY} {bankline_id} 不存在或已归档"
            entry["status"] = "已确认"
            entry["pending"] = False
            entry["abnormal"] = False
            entry["复测状态"] = "已核认"
            entry["核认人"] = officer
            entry["核认时间"] = _now_iso()
        return store.find(self.MODULE, bankline_id), f"岸线观测 {point.get('登记编号', bankline_id)} 复测核认完成"

    def run_action(self, entry_id: int, action: str, operator: str | None = None):
        """额外支持名册闭环动作“核认复测”，其余动作走基类状态规则。"""
        if action == self.RETEST_ACTION:
            return self.complete_retest(entry_id, operator or "")
        return super().run_action(entry_id, action, operator=operator)
