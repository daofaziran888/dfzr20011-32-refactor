"""名册条件收拢、冻结快照一致性，以及东堤/西堤影像绑定核认场景测试。

全部使用标准库 + 直接领域服务调用（与 test_business.py 同一风格），
不依赖 pytest/httpx，可在 ``python -m unittest discover -s tests`` 下运行。
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def fresh_store(suffix: str):
    """创建独立测试 Store 实例并清空名册快照登记处。"""
    db_path = tempfile.mktemp(suffix=f"_{suffix}.sqlite3")
    Path(db_path).unlink(missing_ok=True)
    os.environ["WORKBENCH_DB"] = db_path

    import app.store as sm
    sm.store.path = Path(db_path)
    sm.store.__init__()

    from app.services.roster import roster_registry
    roster_registry.clear()
    return sm.store, Path(db_path)


from app.services.bankline import BanklineService
from app.services.marker import MarkerService
from app.services.roster import (
    filter_rows,
    parse_condition,
    render_module_csv,
    roster_registry,
)


class TestRosterSeedScenario(unittest.TestCase):
    """种子数据必须落齐任务叙事中的关键常量与同名点。"""

    @classmethod
    def setUpClass(cls):
        cls.store, cls.db_path = fresh_store("roster-seed")

    @classmethod
    def tearDownClass(cls):
        cls.db_path.unlink(missing_ok=True)

    def test_01_east_dike_has_exactly_31_pending_retest_points(self):
        east_pending = [
            row for row in self.store.rows("bankline")
            if row.get("河段") == "东段" and row.get("status") == "待复测"
        ]
        self.assertEqual(len(east_pending), 31)
        self.assertEqual([row["id"] for row in east_pending], list(range(5, 36)))

    def test_02_same_named_point_exists_in_west_with_distinct_id(self):
        same = [
            row for row in self.store.rows("bankline")
            if row.get("观测点位") == "K12+300岸线观测点"
        ]
        self.assertEqual({row["id"] for row in same}, {7, 36})
        east = next(row for row in same if row["id"] == 7)
        west = next(row for row in same if row["id"] == 36)
        self.assertEqual(east["河段"], "东段")
        self.assertEqual(east["堤段"], "东堤")
        self.assertEqual(west["河段"], "西段")
        self.assertEqual(west["堤段"], "西堤")
        self.assertNotEqual(east["登记编号"], west["登记编号"])

    def test_03_marker_shares_east_scope_with_six_dike_markers(self):
        east_markers = [
            row for row in self.store.rows("marker") if row.get("河段") == "东段"
        ]
        self.assertEqual(len(east_markers), 6)
        self.assertEqual([row["id"] for row in east_markers], [5, 6, 7, 8, 9, 10])
        west_markers = [
            row for row in self.store.rows("marker") if row.get("河段") == "西段"
        ]
        self.assertEqual(len(west_markers), 2)

    def test_04_thirty_one_seeded_links_are_attached_but_unverified(self):
        unverified = 0
        for bankline_id in range(5, 36):
            refs = self.store.get_refs_to("bankline", bankline_id, "photo_of_bankline")
            self.assertEqual(len(refs), 1, f"东堤点 {bankline_id} 应有1张已挂图")
            ref = refs[0]
            key = self.store.link_state_key(
                ref["source_module"], ref["source_id"],
                "bankline", bankline_id, ref["ref_type"],
            )
            state = self.store.get_link_state(key)
            self.assertIsNotNone(state)
            self.assertFalse(state["verified"])
            self.assertEqual(state["bound_by"], "周敏")
            unverified += 1
        self.assertEqual(unverified, 31)


class TestSharedConditionSemantics(unittest.TestCase):
    """列表与导出共用条件解析；marker 与 bankline 共用河段含义。"""

    @classmethod
    def setUpClass(cls):
        cls.store, cls.db_path = fresh_store("roster-condition")
        cls.bankline = BanklineService()
        cls.marker = MarkerService()

    @classmethod
    def tearDownClass(cls):
        cls.db_path.unlink(missing_ok=True)

    def _condition(self, module_service, params, **overrides):
        return parse_condition(
            params,
            module=module_service.MODULE,
            list_fields=module_service.LIST_FIELDS,
            **overrides,
        )

    def test_01_blank_section_returns_full_table_original_scope(self):
        cond = self._condition(self.bankline, {"河段": ""})
        self.assertIsNone(cond.section_scope)
        rows = filter_rows(self.store.rows("bankline"), cond)
        self.assertEqual(len(rows), 38)

    def test_02_east_section_means_same_for_bankline_and_marker(self):
        bl = self._condition(self.bankline, {"河段": "东段"})
        mk = self._condition(self.marker, {"河段": "东段"})
        self.assertEqual(bl.section_scope, "east")
        self.assertEqual(mk.section_scope, "east")
        bl_rows = filter_rows(self.store.rows("bankline"), bl)
        mk_rows = filter_rows(self.store.rows("marker"), mk)
        self.assertEqual(len(bl_rows), 31 + 0)  # 东段 bankline 只有31个场景点（均待复测）
        self.assertEqual(len(mk_rows), 6)
        # “东堤”别名归一到同一 scope。
        dike = self._condition(self.bankline, {"河段": "东堤"})
        self.assertEqual(dike.section_scope, "east")
        self.assertEqual(len(filter_rows(self.store.rows("bankline"), dike)), 31)

    def test_03_west_section_excludes_east_same_name(self):
        cond = self._condition(self.bankline, {"河段": "西段"})
        rows = filter_rows(self.store.rows("bankline"), cond)
        self.assertEqual({row["id"] for row in rows}, {36, 37, 38})

    def test_04_legacy_field_keyword_status_filters_still_work(self):
        cond = self._condition(self.bankline, {"变化类型": "侵蚀"}, status="待复测")
        rows = filter_rows(self.store.rows("bankline"), cond)
        self.assertTrue(rows)
        self.assertTrue(all(row["变化类型"] == "侵蚀" and row["status"] == "待复测" for row in rows))

        keyword_cond = self._condition(self.bankline, {}, keyword="淮河")
        rows = filter_rows(self.store.rows("bankline"), keyword_cond)
        self.assertEqual([row["id"] for row in rows], [2])

    def test_05_service_accepts_section_inside_filters_dict(self):
        items, total = self.bankline.list_entries(
            filters={"河段": "东段"}, status="待复测", page=1, size=200
        )
        self.assertEqual(total, 31)
        self.assertEqual(len(items), 31)


class TestSnapshotCoherence(unittest.TestCase):
    """同一次办理的列表分页与导出共享冻结快照；撤回不产生半套内容。"""

    @classmethod
    def setUpClass(cls):
        cls.store, cls.db_path = fresh_store("roster-snapshot")
        cls.service = BanklineService()

    @classmethod
    def tearDownClass(cls):
        cls.db_path.unlink(missing_ok=True)

    def test_01_snapshot_pins_ids_and_statuses_across_withdrawal(self):
        cond = parse_condition(
            {"河段": "东段", "status": "待复测", "roster_id": "submit-east-1"},
            module="bankline",
            list_fields=self.service.LIST_FIELDS,
            status="待复测",
            page=1,
            size=200,
        )
        items, total, snapshot = self.service.query_condition(cond)
        self.assertEqual(total, 31)
        self.assertEqual(snapshot.roster_id, "submit-east-1")
        frozen_id5 = next(row for row in snapshot.rows if row["id"] == 5)
        self.assertEqual(frozen_id5["status"], "待复测")

        # 另一个人在名册显示与出文件之间撤回 id=5。
        entry, message = self.service.run_action(5, "撤回记录")
        self.assertIsNotNone(entry)
        self.assertEqual(entry["status"], "已撤回")

        # 令牌分页仍是提交时的完整 31 行，id5 状态不变。
        paged = self.service.list_snapshot_page(
            roster_id="submit-east-1", page=1, size=200
        )
        self.assertIsNotNone(paged)
        page_items, page_total, _ = paged
        self.assertEqual(page_total, 31)
        self.assertEqual(len(page_items), 31)
        pinned5 = next(row for row in page_items if row["id"] == 5)
        self.assertEqual(pinned5["status"], "待复测")

        # 冻结快照渲染的 CSV 保持既有列与口径，且包含完整 31 行。
        csv_text = render_module_csv(self.service, snapshot.rows)
        self.assertTrue(csv_text.startswith("\ufeffid,"))
        lines = csv_text.splitlines()
        self.assertEqual(
            lines[0].removeprefix("\ufeff"),
            "id,观测点位,变化类型,变化幅度,记录日期,登记编号,负责人,生效版本,备注说明,status",
        )
        self.assertEqual(len(lines), 32)
        csv_id5 = next(line for line in lines[1:] if line.startswith("5,"))
        self.assertTrue(csv_id5.endswith(",待复测"))

        # 新查询反映撤回后的世界：东段待复测只剩 30。
        live, live_total = self.service.list_entries(
            filters={"河段": "东段"}, status="待复测", page=1, size=200
        )
        self.assertEqual(live_total, 30)
        self.assertFalse(any(row["id"] == 5 for row in live))

    def test_02_csv_injection_escaping_and_unchanged_columns(self):
        row = {field: "" for field in self.service.LIST_FIELDS}
        row["id"] = 999
        row["登记编号"] = "=HYPERLINK(\"x\")"
        row["status"] = "待复测"
        csv_text = render_module_csv(self.service, [row])
        self.assertIn("'=HYPERLINK", csv_text)
        header = csv_text.splitlines()[0]
        self.assertIn("登记编号", header)
        self.assertTrue(header.endswith(",status"))


class TestBanklineBindingWorkflow(unittest.TestCase):
    """从名册办理影像挂接；他人核认；未核认保持待复测；同名点互不串。"""

    @classmethod
    def setUpClass(cls):
        cls.store, cls.db_path = fresh_store("roster-binding")
        cls.svc = BanklineService()
        cond = parse_condition(
            {"河段": "东段", "status": "待复测", "roster_id": "bind-roster-east"},
            module="bankline",
            list_fields=cls.svc.LIST_FIELDS,
            status="待复测",
            page=1,
            size=200,
        )
        cls.svc.query_condition(cond)

    @classmethod
    def tearDownClass(cls):
        cls.db_path.unlink(missing_ok=True)

    def test_01_binding_view_only_shows_roster_scoped_actionable_charts(self):
        view = self.svc.binding_view(7, "bind-roster-east")
        self.assertIsNotNone(view)
        self.assertTrue(view["in_roster"])
        self.assertEqual(view["scope"], "east")
        self.assertEqual([b["photo"]["id"] for b in view["bound"]], [203])
        self.assertFalse(view["bound"][0]["verified"])
        self.assertEqual([c["id"] for c in view["candidates"]], [241, 242, 243, 244, 245, 246])

    def test_02_bind_keeps_pending_status_and_rejects_out_of_scope(self):
        entry, message = self.svc.bind_photo(7, 241, "周敏", "bind-roster-east")
        self.assertIsNotNone(entry)
        self.assertEqual(entry["status"], "待复测")
        self.assertIn("另一名复测员", message)
        # 挂接后东段待复测数量不因绑定变化。
        _, total = self.svc.list_entries(
            filters={"河段": "东段"}, status="待复测", page=1, size=200
        )
        self.assertEqual(total, 31)

        bad, msg = self.svc.bind_photo(7, 251, "周敏", "bind-roster-east")
        self.assertIsNone(bad)
        self.assertIn("河段范围", msg)

        bad2, msg2 = self.svc.bind_photo(36, 241, "周敏", "bind-roster-east")
        self.assertIsNone(bad2)
        self.assertIn("名册", msg2)

    def test_03_verification_requires_another_officer(self):
        entry, msg = self.svc.verify_photo(203, 7, "周敏")
        self.assertIsNone(entry)
        self.assertIn("另一名复测员", msg)

        entry, msg = self.svc.verify_photo(203, 7, "李核")
        self.assertIsNotNone(entry)
        self.assertEqual(entry["status"], "待复测")  # 核认照片本身不改状态
        entry2, _ = self.svc.verify_photo(241, 7, "李核")
        self.assertIsNotNone(entry2)

        view = self.svc.binding_view(7, "bind-roster-east")
        self.assertTrue(view["all_verified"])
        self.assertEqual(view["verified_total"], 2)

    def test_04_complete_retest_guard_and_success(self):
        # id=6 只有一张未核认的种子挂图。
        blocked, msg = self.svc.complete_retest(6, "李核")
        self.assertIsNone(blocked)
        self.assertIn("未核认", msg)

        done, msg = self.svc.complete_retest(7, "李核")
        self.assertIsNotNone(done)
        self.assertEqual(done["status"], "已确认")
        self.assertIn("复测核认完成", msg)

    def test_05_west_same_name_point_has_independent_binding_chain(self):
        view = self.svc.binding_view(36)
        self.assertIn(251, [c["id"] for c in view["candidates"]])
        entry, _ = self.svc.bind_photo(36, 251, "李监测")
        self.assertIsNotNone(entry)
        self.assertEqual(entry["id"], 36)
        self.assertEqual(entry["status"], "待复测")
        verified, _ = self.svc.verify_photo(251, 36, "王河长")
        self.assertIsNotNone(verified)
        done, _ = self.svc.complete_retest(36, "王河长")
        self.assertIsNotNone(done)
        self.assertEqual(done["status"], "已确认")
        # 东堤同名点 id=7 与西堤 id=36 仍是两条独立记录。
        self.assertEqual(self.store.find("bankline", 7)["登记编号"], "BANK-ED-003")
        self.assertEqual(self.store.find("bankline", 36)["登记编号"], "BANK-WD-001")


if __name__ == "__main__":
    unittest.main()
