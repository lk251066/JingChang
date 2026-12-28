"""批量制片接口的离线验收。真实 SQLite、模拟供应商，禁用外部 HTTP。"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import httpx
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from PIL import Image

from server import batches, budget, jobs, logbook, routing, store


class BatchFixture(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.multiple(store, BASE=self.root, DATA=self.root, CACHE=self.root / "cache",
                                         DB=self.root / "test.sqlite", SOURCE=self.root / "projects"))
        network = self.enterContext(patch.object(httpx.HTTPTransport, "handle_request",
                                                 side_effect=AssertionError("禁止外部网络请求")))
        self.addCleanup(network.assert_not_called)
        self.key = self.enterContext(patch.object(jobs.auth, "key", return_value="test-only"))
        self.workers = self.enterContext(patch.object(jobs, "workers"))
        self.cloud = self.provider("test", "movie", "video", 2.50)
        self.unknown = self.provider("openai_image", "image", "image", None)
        self.local = self.provider("comfyui", "local", "image", 0)
        self.codex = self.provider("codex_local", "cli", "image", None)
        self.enterContext(patch.object(jobs, "providers", {"test": self.cloud, "openai_image": self.unknown,
                                                        "comfyui": self.local, "codex_local": self.codex}))
        store.init()
        logbook.init()
        batches.init()
        with store.db() as db:
            db.executemany("insert into projects values(?,?,0)", [("p", "项目"), ("q", "其他")])
        self.frame("first", "red")
        self.frame("last", "green")
        self.frame("other", "blue", "q")
        self.cards = [
            dict(id="a", kind="shot", title="开场", seconds=5, text="晴空", scene="外景",
                 dialogue="早安", first="first", last="last", references=[dict(kind="character", assetId="other")]),
            dict(id="n", kind="note", text="便签", seconds=2, title="略过"),
            dict(id="b", kind="shot", title="结尾", seconds=6, text="月光"),
        ]
        self.board()
        app = FastAPI()
        app.include_router(batches.router)
        app.include_router(routing.router)

        @app.exception_handler(ValueError)
        async def error(_, exc):
            return JSONResponse({"detail": jobs.safe(exc)}, status_code=400)

        self.client = self.enterContext(TestClient(app, base_url="http://localhost:8741", headers={"X-Studio": "1"}))
        self.url = "/api/p/p/batches"
        self.selection = dict(rev=1, model="movie", ratio="16:9", resolution="1K", shots=[])
        self.approval = dict(approved=True, max_cents=500, allow_unpriced=False, codex_quota=0)

    @staticmethod
    def provider(name, model, kind, price):
        catalog = [dict(id=model, name=model, provider=name, kind=kind, ratios=["16:9"], resolutions=["1K"],
                        durations=[5, 6], min_inputs=0, max_inputs=2, allows_last=True, prices={"1K": price})]
        return SimpleNamespace(catalog=lambda: catalog, validate=Mock(), available=Mock(return_value=True),
                               quote=Mock(return_value=price), prepare=Mock(return_value={"secret": "private"}),
                               submit=Mock(return_value={"status": "failed", "message": "已拒绝"}))

    def frame(self, name, color, pid="p"):
        path = self.root / (name + ".png")
        Image.new("RGB", (64, 36), color).save(path)
        store.add_file(pid, path, name, "导入", aid=name)

    def board(self, rev=1):
        value = dict(graph=dict(cards=self.cards, links=[]))
        with store.db() as db:
            db.execute("insert or replace into docs values('p','board',?,?)", (store.js(value), rev))

    def post(self, path, body=None, status=200):
        res = self.client.post(self.url + path, json=self.selection if body is None else body)
        self.assertEqual(res.status_code, status, res.text)
        self.assertNotIn(self.root.name, res.text)
        self.assertNotIn("_hashes", res.text)
        self.assertNotIn("private", res.text)
        return res.json()

    def confirm(self, batch, status=200, **extra):
        return self.post("/" + batch["id"] + "/confirm", dict(self.approval, **extra), status)

    def assert_empty(self):
        self.assertFalse(store.all_rows("select * from jobs"))
        self.workers.submit.assert_not_called()
        self.cloud.submit.assert_not_called()
        self.cloud.prepare.assert_not_called()
        self.assertEqual(budget.read("p")["used_cents"], 0)


class BatchTests(BatchFixture):
    def test_plan_is_local_ordered_and_uses_only_selected_frames(self):
        plan = self.post("/plan", dict(self.selection, shots=["b", "a"]))
        self.assertEqual((plan["id"], plan["status"], plan["total_cents"]), ("", "plan", 500))
        first, last = plan["items"]
        self.assertEqual([first["number"], last["number"]], [1, 2])
        self.assertEqual(first["prompt"], "场次  外景\n晴空\n对白\n早安")
        self.assertEqual(first["inputs"], ["first", "last"])
        self.assertEqual(last["duration"], 6)
        one = self.post("/plan", dict(self.selection, model="image", shots=["b"]))
        self.assertEqual((one["items"][0]["number"], one["items"][0]["duration"]), (2, 0))
        self.assertEqual(one["unpriced"], 1)
        self.assertEqual(self.client.get(self.url).json()["batches"], [])
        self.key.assert_not_called()
        self.cloud.quote.assert_not_called()
        self.assert_empty()

    def test_offline_draft_is_visible_and_never_billable(self):
        self.cards[0]["seconds"] = 2
        self.board()
        draft = self.post("/draft")
        self.assertEqual(draft["status"], "draft")
        self.assertIn("时长", draft["items"][0]["error"])
        self.assertEqual(draft, self.client.get(self.url + "/" + draft["id"]).json())
        self.assertEqual([draft], self.client.get(self.url).json()["batches"])
        self.assertEqual(logbook.list_events("p")[0]["params"]["批次"], draft["id"])
        self.assertEqual(self.client.get("/api/p/q/batches/" + draft["id"]).status_code, 400)
        self.assertIn("离线计划", self.confirm(draft, 400)["detail"])
        self.cards[0]["seconds"] = 5
        self.board(2)
        self.post("/draft", status=400)
        valid = self.post("/draft", dict(self.selection, rev=2))
        self.assertFalse(valid["items"][0]["error"])
        self.confirm(valid, 400)
        self.key.assert_not_called()
        self.cloud.quote.assert_not_called()
        self.assert_empty()

    def test_plan_collects_errors_and_rejects_invalid_selections(self):
        self.cards[0].update(text="", dialogue="", seconds=5.5, first=None)
        self.cards[2].update(first="other")
        self.board()
        a, b = self.post("/plan")["items"]
        for problem in ("提示词", "时长", "首帧"):
            self.assertIn(problem, a["error"])
        self.assertIn("项目", b["error"])
        self.post("/preview", status=400)
        for shots in [["a", "a"], ["n"], ["missing"]]:
            self.post("/plan", dict(self.selection, shots=shots), 400)
        self.post("/plan", dict(self.selection, rev=0), 422)
        self.post("/plan", dict(self.selection, rev=2), 400)
        self.post("/preview", dict(self.selection, prompt="注入参数"), 422)
        self.cloud.quote.assert_not_called()
        self.assert_empty()

    def test_preview_cannot_be_submitted_as_individual_jobs(self):
        batch = self.post("/preview")
        self.assertEqual(batch["status"], "preview")
        self.assertEqual(batch["expires"] - batch["created"], 300)
        self.assertTrue(all(not i["job"] for i in batch["items"]))
        self.assertEqual(self.client.get(self.url).json()["batches"], [batch])
        self.assertEqual(self.client.get("/api/p/q/batches/" + batch["id"]).status_code, 400)
        with self.assertRaises(ValueError):
            jobs.confirm(batch["id"])
        self.confirm(batch, 400, max_cents=499)
        self.confirm(batch, 422, approved=False)
        self.confirm(batch, 422, approved=1)
        self.confirm(batch, 422, allow_unpriced="true")
        self.confirm(batch, 422, max_cents=500.0)
        self.assert_empty()

    def test_quote_failure_or_change_never_creates_half_batch(self):
        self.cloud.quote.side_effect = [2.50, ValueError("报价失败")]
        self.post("/preview", status=400)
        self.assertFalse(store.all_rows("select * from batches"))
        self.cloud.quote.side_effect = None
        batch = self.post("/preview")
        self.cloud.quote.side_effect = [2.50, 2.60]
        self.confirm(batch, 400)
        self.assert_empty()

    def test_stale_board_changed_frame_pause_and_expiry(self):
        batch = self.post("/preview")
        self.board(2)
        self.confirm(batch, 400)
        self.selection["rev"] = 2
        batch = self.post("/preview")
        with store.db() as db:
            db.execute("insert into prefs values('pause:p','1')")
        self.confirm(batch, 400)
        with store.db() as db:
            db.execute("delete from prefs where key='pause:p'")
        Image.new("RGB", (64, 36), "black").save(self.root / "first.png")
        self.confirm(batch, 400)
        with patch.object(batches, "time", SimpleNamespace(time=lambda: batch["expires"])):
            self.confirm(batch, 400)
            self.assertEqual(self.client.get(self.url + "/" + batch["id"]).json()["status"], "expired")
        self.assert_empty()

    def test_budget_checks_total_and_rechecks_before_commit(self):
        budget.set_limit("p", 499, False, "测试")
        self.post("/preview", status=400)
        budget.set_limit("p", 500, False, "测试")
        batch = self.post("/preview")
        budget.set_limit("p", 490, False, "测试")
        self.confirm(batch, 400)
        self.assert_empty()

    def test_unknown_codex_and_comfy_are_distinct(self):
        unknown = self.post("/preview", dict(self.selection, model="image"))
        self.assertEqual((unknown["unpriced"], unknown["total_cents"]), (2, 0))
        self.confirm(unknown, 400)
        budget.set_limit("p", 0, True, "测试")
        self.confirm(unknown, 400, allow_unpriced=True)
        self.post("/preview", dict(self.selection, model="image"), 400)
        cli = self.post("/preview", dict(self.selection, model="cli"))
        self.assertEqual((cli["unpriced"], cli["codex_quota"]), (0, 2))
        self.confirm(cli, 400)
        self.confirm(cli, codex_quota=2, max_cents=0)
        local = self.post("/preview", dict(self.selection, model="local"))
        self.confirm(local, max_cents=0)
        self.assertEqual(budget.read("p")["quoted_count"], 0)
        self.assertEqual(budget.read("p")["unpriced_count"], 0)
        budget.set_limit("p", None, False, "测试")
        self.confirm(unknown, allow_unpriced=True)
        self.assertEqual(budget.read("p")["unpriced_count"], 2)

    def test_second_duplicate_rolls_back_first_job_and_log(self):
        batch = self.post("/preview")
        existing = jobs.preview("p", dict(model="movie", prompt="月光", ratio="16:9", resolution="1K", duration=6, inputs=[]))
        jobs.confirm(existing["id"])
        before = logbook.list_events("p")
        self.confirm(batch, 400)
        self.assertEqual(logbook.list_events("p"), before)
        self.assertEqual(budget.read("p")["used_cents"], 250)
        self.assertEqual(len(jobs.history("p")), 1)
        self.workers.submit.assert_called_once()

    def test_overlapping_previews_do_not_reissue_fast_finishing_orders(self):
        first, second = self.post("/preview"), self.post("/preview")
        result = self.confirm(first)
        for item in result["items"]:
            jobs.work(item["job"])
        self.confirm(second, 400)
        self.assertEqual(self.cloud.submit.call_count, 2)
        self.assertEqual(self.workers.submit.call_count, 2)
        self.assertEqual(self.confirm(first)["status"], "failed")

    def test_parallel_distinct_batches_compete_for_one_budget(self):
        budget.set_limit("p", 250, False, "测试")
        batches_to_run = [self.post("/preview", dict(self.selection, shots=[shot])) for shot in ("a", "b")]
        start = Barrier(2, timeout=5)
        def commit(batch):
            start.wait()
            return self.client.post(self.url + "/" + batch["id"] + "/confirm", json=self.approval).status_code
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(commit, batches_to_run), [200, 400])
        self.assertEqual(budget.read("p")["used_cents"], 250)
        self.workers.submit.assert_called_once()

    def test_revision_change_during_recheck_aborts_whole_batch(self):
        batch = self.post("/preview")
        def changed(*_):
            self.board(2)
            return 2.50
        self.cloud.quote.side_effect = changed
        self.confirm(batch, 400)
        self.assert_empty()

    def test_concurrent_repeats_queue_only_once_and_history_is_live(self):
        batch = self.post("/preview")
        start = Barrier(2, timeout=5)
        def commit(_):
            start.wait()
            return self.confirm(batch)
        with ThreadPoolExecutor(2) as pool:
            a, b = pool.map(commit, range(2))
        self.assertEqual(a, b)
        self.assertEqual(a["status"], "running")
        self.assertEqual(self.workers.submit.call_count, 2)
        self.assertEqual(budget.read("p")["used_cents"], 500)
        one, two = (i["job"] for i in a["items"])
        jobs._set(one, "completed", 100, "已保存", results=["result"])
        jobs.work(two)
        self.cloud.submit.assert_called_once()
        finished = self.confirm(batch)
        self.assertEqual(finished["status"], "partial")
        self.assertEqual(finished["items"][0]["results"], ["result"])
        self.assertEqual(finished["items"][1]["status"], "failed")
        self.assertEqual(self.workers.submit.call_count, 2)
        self.assertEqual(self.client.get(self.url).json()["batches"][0], finished)
        self.assertEqual(self.client.get(self.url + "/" + batch["id"]).json(), finished)
