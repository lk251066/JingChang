"""只使用临时项目、真实 SQLite 事务和模拟服务商。"""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import httpx
from fastapi.testclient import TestClient

from server import app as api, budget, jobs, logbook, store


class BudgetTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.multiple(store, BASE=root, DATA=root, DB=root / "budget.sqlite",
                                         CACHE=root / "cache", SOURCE=root / "synthetic"))
        network = self.enterContext(patch.object(httpx.HTTPTransport, "handle_request",
                                                 side_effect=AssertionError("禁止联网")))
        self.addCleanup(network.assert_not_called)
        self.enterContext(patch.object(jobs.auth, "key", return_value="test-only"))
        self.workers = self.enterContext(patch.object(jobs, "workers"))
        self.assertIn("openai_image", jobs.providers)
        self.price = 2.80
        self.cloud = self.adapter("mxb_video", "video")
        self.cloud.quote = Mock(return_value=self.price)
        self.openai = self.adapter("openai_image", "openai-image", source_label="测试接口")
        self.static = self.adapter("grsai", "still")
        self.static.catalog()[0]["prices"]["1K"] = self.price
        self.enterContext(patch.object(jobs, "providers", {
            "mxb_video": self.cloud, "grsai": self.static, "openai_image": self.openai,
            "codex_local": self.adapter("codex_local", "codex-image"),
            "comfyui": self.adapter("comfyui", "local"),
        }))
        store.init()
        logbook.init()
        self.pid = "test"
        with store.db() as db:
            db.executemany("insert into projects values(?,?,0)", [("test", "短片"), ("other", "另一个项目")])

    @staticmethod
    def adapter(provider, model, **extra):
        models = [dict(id=model, name=model, provider=provider, prices={}, **extra)]
        return SimpleNamespace(catalog=lambda: models, validate=Mock(), available=lambda: True,
                               prepare=Mock(return_value={"token": "private"}),
                               submit=Mock(return_value={"status": "failed"}),
                               recover=Mock(return_value={"status": "failed"}))

    @staticmethod
    def spec(prompt="镜头", model="video"):
        return dict(prompt=prompt, model=model, inputs=[], duration=0, ratio="1:1", resolution="1K")

    def preview(self, prompt="镜头", model="video", pid=None):
        return jobs.preview(pid or self.pid, self.spec(prompt, model))

    def confirm(self, prompt="镜头", model="video"):
        return jobs.confirm(self.preview(prompt, model)["id"])["id"]

    def set_limit(self, cents, block=False):
        return budget.set_limit(self.pid, cents, block, "测试")

    def snapshot(self):
        return budget.read(self.pid)

    def test_local_budget_routes_require_strict_settings_and_report_preview_conflict(self):
        # TestClient 直接调用 ASGI，网络传输已在 setUp 禁用。
        with patch.object(api, "PORT", 8741), TestClient(
            api.app, base_url="http://localhost:8741", headers={"X-Studio": "1"}
        ) as client:
            path = "/api/p/test/budget"
            self.assertEqual(client.get(path, headers={"X-Studio": ""}).status_code, 403)
            self.assertEqual(client.get(path).json(), self.snapshot())
            for body in [dict(limit_cents=True, block_unpriced=False), dict(limit_cents=0, block_unpriced=1),
                         dict(limit_cents=1.2, block_unpriced=False), dict(limit_cents=0),
                         dict(limit_cents=None, block_unpriced=False, used_cents=0)]:
                self.assertEqual(client.post(path, json=body).status_code, 422)
            res = client.post(path, json=dict(limit_cents=300, block_unpriced=True), headers={"X-Operator": "codex"})
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json(), self.snapshot())
            self.assertEqual(logbook.list_events(self.pid)[0]["actor"], "Codex")
            preflight = "/api/p/test/preview"
            blocked = client.post(preflight, json=self.spec(model="openai-image"))
            self.assertEqual(blocked.status_code, 400)
            self.assertIn("未报价", blocked.json()["detail"])
            item = client.post(preflight, json=self.spec()).json()
            self.assertIn("¥0.20", item["budget_hint"])
            self.assertEqual(client.get(path).json()["used_cents"], 0)
            client.post(path, json=dict(limit_cents=0, block_unpriced=True))
            confirm = client.post("/api/jobs/" + item["id"] + "/confirm", json={"approved": True})
            self.assertEqual(confirm.status_code, 400)
            self.assertIn("超出", confirm.json()["detail"])
            self.workers.submit.assert_not_called()
            cleared = client.post(path, json=dict(limit_cents=None, block_unpriced=False))
            self.assertIsNone(cleared.json()["remaining_cents"])

    def test_default_settings_audit_and_project_scope(self):
        baseline = dict(limit_cents=None, block_unpriced=False, used_cents=0,
                        remaining_cents=None, quoted_count=0, unpriced_count=0)
        self.assertEqual(self.snapshot(), baseline)
        self.assertEqual(self.set_limit(0, True)["remaining_cents"], 0)
        self.assertEqual(self.snapshot()["limit_cents"], 0)
        with self.assertRaisesRegex(ValueError, "超出"):
            self.preview()
        other = self.preview(pid="other")
        self.assertNotIn("budget_hint", other)
        jobs.confirm(other["id"])
        self.assertEqual(budget.read("other")["used_cents"], 280)
        self.assertEqual(self.set_limit(None), baseline)
        self.assertEqual([e["actor"] for e in logbook.list_events(self.pid)], ["测试", "测试"])
        with self.assertRaises(ValueError):
            budget.set_limit("missing", 5, True, "测试")
        self.assertFalse(store.all_rows("select 1 from prefs where key='budget:missing'"))

    def test_invalid_settings_and_quotes_fail_closed(self):
        self.set_limit(100, True)
        for amount in [-1, 1.0, 1.25, "5", True, 10_000_000_001]:
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                self.set_limit(amount)
        with self.assertRaises(ValueError):
            self.set_limit(None, 0)
        self.assertEqual(self.snapshot()["limit_cents"], 100)
        for price in [-1, float("nan"), float("inf"), "1", False]:
            self.cloud.quote.return_value = price
            with self.subTest(price=price), self.assertRaisesRegex(ValueError, "报价无效"):
                self.preview()
        with self.assertRaises(ValueError):
            jobs.preview(self.pid, dict(self.spec(), _unsent=1))
        self.assertFalse(store.all_rows("select 1 from jobs"))

    def test_fractional_cents_rounded_up_per_order(self):
        self.set_limit(4)
        self.cloud.quote.return_value = 0.0101
        self.confirm("a")
        self.confirm("b")
        self.assertEqual(self.snapshot()["used_cents"], 4)
        with self.assertRaisesRegex(ValueError, "超出"):
            self.preview("c")

    def test_unpriced_cloud_policy_is_independent_of_limit_and_exemptions(self):
        self.set_limit(0)
        item = self.preview(model="openai-image")
        self.assertEqual(item["source_label"], "测试接口")
        self.assertIn("没有报价", item["budget_hint"])
        jobs.confirm(item["id"])
        self.assertEqual(self.snapshot()["unpriced_count"], 1)
        old = self.preview("第二张", "openai-image")
        self.set_limit(None, True)
        with self.assertRaisesRegex(ValueError, "拦截"):
            jobs.confirm(old["id"])
        with self.assertRaisesRegex(ValueError, "拦截"):
            self.preview(model="openai-image")
        self.set_limit(0, True)
        for model in ["codex-image", "local"]:
            item = self.preview(model=model)
            self.assertNotIn("budget_hint", item)
            jobs.confirm(item["id"])
        self.assertEqual(self.snapshot()["used_cents"], 0)
        self.assertEqual(self.snapshot()["unpriced_count"], 1)
        self.assertEqual(self.snapshot()["quoted_count"], 0)

    def test_confirm_rechecks_after_limit_changed(self):
        item = self.preview()
        self.set_limit(279)
        with self.assertRaisesRegex(ValueError, "超出"):
            jobs.confirm(item["id"])
        self.workers.submit.assert_not_called()
        self.assertEqual(jobs._get(item["id"])["status"], "preview")
        self.set_limit(280)
        jobs.confirm(item["id"])
        jobs.confirm(item["id"])
        self.workers.submit.assert_called_once()
        self.assertEqual(self.snapshot()["remaining_cents"], 0)

    def test_competing_confirmations_cannot_overbook(self):
        self.set_limit(400)
        items = [self.preview("镜头 A"), self.preview("镜头 B")]
        self.assertIn("¥1.20", items[0]["budget_hint"])
        self.assertEqual(self.snapshot()["used_cents"], 0)
        start = Barrier(2, timeout=10)

        def run(item):
            start.wait()
            try:
                return jobs.confirm(item["id"])["status"]
            except ValueError as exc:
                self.assertIn("超出", str(exc))
                return "blocked"

        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(run, items), ["queued", "blocked"])
        self.workers.submit.assert_called_once()
        self.assertEqual(self.snapshot()["remaining_cents"], 120)
        self.assertEqual(len(jobs.history(self.pid)), 1)
        with self.assertRaisesRegex(ValueError, "超出"):
            self.preview("镜头 C")

    def test_only_one_worker_can_submit_and_sent_failure_stays_reserved(self):
        jid = self.confirm()
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(jobs.work, [jid, jid]))
        self.cloud.submit.assert_called_once()
        self.assertEqual(jobs._get(jid)["status"], "failed")
        self.assertEqual(self.set_limit(100)["remaining_cents"], -180)
        self.assertEqual(self.snapshot()["used_cents"], 280)

    def test_timeout_keeps_budget_and_query_never_resubmits(self):
        self.cloud.submit.side_effect = TimeoutError
        jid = self.confirm()
        jobs.work(jid)
        self.assertEqual(jobs.confirm(jid)["status"], "unknown")
        self.assertEqual(self.snapshot()["used_cents"], 280)
        with self.assertRaisesRegex(ValueError, "原单"):
            jobs.confirm(self.preview()["id"])
        self.set_limit(0, True)
        jobs.recover(jid)
        self.workers.submit.assert_called_with(jobs.work, jid, True)
        jobs.work(jid, True)
        self.cloud.recover.assert_called_once()
        self.cloud.submit.assert_called_once()
        self.assertEqual(self.snapshot()["used_cents"], 280)

    def test_private_provider_fields_cannot_bypass_duplicate_check(self):
        values = iter(["first", "second"])

        def quote(_, spec):
            if "_openai_check" not in spec:
                spec["_openai_check"] = next(values)

        self.openai.quote = quote
        self.openai.submit.side_effect = TimeoutError
        spec = self.spec(model="openai-image")
        first = jobs.preview(self.pid, spec)
        self.assertNotIn("_openai_check", spec)
        jid = jobs.confirm(first["id"])["id"]
        jobs.work(jid)
        self.assertEqual(jobs.history(self.pid)[0]["spec"], spec)
        with self.assertRaisesRegex(ValueError, "原单"):
            jobs.confirm(jobs.preview(self.pid, spec)["id"])
        self.openai.submit.assert_called_once()
        self.assertEqual(self.snapshot()["unpriced_count"], 1)

    def test_budget_lowered_in_queue_or_during_preparation_releases_unsent(self):
        jid = self.confirm()
        self.set_limit(0)
        jobs.work(jid)
        self.cloud.prepare.assert_not_called()
        self.assertEqual(self.snapshot()["used_cents"], 0)
        self.set_limit(280)
        self.cloud.prepare.side_effect = lambda *_: self.set_limit(279)
        jid = self.confirm()
        jobs.work(jid)
        self.cloud.prepare.assert_called_once()
        self.cloud.submit.assert_not_called()
        self.assertEqual(self.snapshot()["used_cents"], 0)
        row = jobs.public_job(jobs._get(jid))
        self.assertEqual(row["status"], "failed")
        self.assertNotIn("_unsent", row["spec"])
        self.assertEqual(row["spec"], self.spec())

    def test_blocking_unpriced_after_confirm_prevents_submit(self):
        jid = self.confirm(model="openai-image")
        self.assertEqual(self.snapshot()["unpriced_count"], 1)
        self.set_limit(None, True)
        jobs.work(jid)
        self.openai.submit.assert_not_called()
        self.assertEqual(self.snapshot()["unpriced_count"], 0)

    def test_changed_dynamic_and_static_prices_stop_before_upload(self):
        dynamic = self.confirm()
        static = self.confirm(model="still")
        self.assertEqual(self.snapshot()["used_cents"], 560)
        self.cloud.quote.return_value = 2.99
        self.static.catalog()[0]["prices"]["1K"] = None
        for jid, adapter in [(dynamic, self.cloud), (static, self.static)]:
            jobs.work(jid)
            self.assertIn("报价已变更", jobs._get(jid)["message"])
            adapter.prepare.assert_not_called()
            adapter.submit.assert_not_called()
        self.assertEqual(self.snapshot()["used_cents"], 0)

    def test_restart_releases_only_tasks_known_to_be_unsent(self):
        states = ["queued", "checking", "submitting", "running", "downloading", "completed", "failed", "unknown"]
        for state in states:
            jid = self.confirm(state)
            with store.db() as db:
                db.execute("update jobs set status=? where id=?", (state, jid))
        jobs.startup()
        jobs.startup()
        self.assertEqual(self.snapshot()["quoted_count"], 6)
        self.assertEqual(self.snapshot()["used_cents"], 6 * 280)
        self.cloud.submit.assert_not_called()

    def test_worker_losing_claim_during_prepare_cannot_submit(self):
        def interrupt(*_):
            jobs.startup()
            return {}

        self.cloud.prepare.side_effect = interrupt
        jid = self.confirm()
        jobs.work(jid)
        self.cloud.submit.assert_not_called()
        self.assertEqual(jobs._get(jid)["status"], "failed")
        self.assertEqual(self.snapshot()["used_cents"], 0)
