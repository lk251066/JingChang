"""在临时项目里验证逐镜选择、离线约束、统一审批和任务衔接。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

from server import batches, budget, jobs, logbook, store

if __package__:
    from .test_batches import BatchFixture
else:
    from test_batches import BatchFixture


def candidate(model, ratio="16:9", resolution="1K"):
    return dict(model=model, ratio=ratio, resolution=resolution)


class RoutingTests(BatchFixture):
    def setUp(self):
        super().setUp()
        self.route_url = "/api/p/p/routing/"
        self.fast = self.provider("fast", "quick", "video", 1.25)
        self.fast.catalog()[0].update(durations=[5], ratios=["9:16"], resolutions=["480p"],
                                      prices={"480p": 1.25}, source_label="服务甲")
        self.photo = self.provider("photo", "still", "image", 0.50)
        jobs.providers.update(fast=self.fast, photo=self.photo)
        self.primary = candidate("movie")
        self.quick = candidate("quick", "9:16", "480p")
        self.route = dict(rev=1, shots=[], candidates=[self.primary, self.quick], strategy="priority",
                          max_cents=None, allow_unpriced=False, locks={})

    def call(self, action="plan", status=200, **extra):
        response = self.client.post(self.route_url + action, json=dict(self.route, **extra))
        self.assertEqual(response.status_code, status, response.text)
        for secret in ("_hashes", "_openai_check", "test-only", self.root.name, "private", "http://"):
            self.assertNotIn(secret, response.text)
        return response.json()

    def preview(self, status=200):
        plan = self.call()
        return self.call("preview", status, plan_token=plan["plan_token"])

    def test_offline_plan_and_draft_are_stable_and_auditable(self):
        self.route.update(shots=["b", "a"])
        plan = self.call()
        self.assertEqual((plan["model"], plan["provider"], plan["kind"]), ("mixed", "mixed", "video"))
        self.assertEqual(plan["total_cents"], 500)
        first, second = plan["items"]
        self.assertEqual((first["shot"], first["inputs"], first["duration"]), ("a", ["first", "last"], 5))
        self.assertEqual(first["model"], "movie")
        self.assertTrue(first["alternatives"][0]["eligible"])
        self.assertIn("时长", second["alternatives"][0]["reason"])
        self.assertFalse(second["alternatives"][0]["eligible"])
        self.assertFalse(store.all_rows("select 1 from batches"))
        draft = self.call("draft", shots=[])
        self.assertEqual(draft["plan_token"], plan["plan_token"])
        self.assertEqual(draft["status"], "draft")
        self.assertEqual(self.client.get(self.url).json()["batches"], [draft])
        self.assertEqual(self.client.get(self.url + "/" + draft["id"]).json(), draft)
        self.assertIn("1 镜 movie", logbook.list_events("p")[0]["params"]["逐镜型号"])
        self.confirm(draft, 400)
        self.key.assert_not_called()
        self.fast.quote.assert_not_called()
        self.cloud.quote.assert_not_called()
        self.assert_empty()

    def test_documented_video_example_uses_builtin_offline_constraints(self):
        # 只复用随源码提供的离线目录和规格校验。连接、报价和提交仍为模拟对象。
        self.local.catalog = jobs.comfyui.catalog
        self.local.validate = jobs.comfyui.validate
        self.local.validate_files = jobs.comfyui.validate_files
        self.cloud.catalog = jobs.mxb_video.catalog
        self.cloud.validate = jobs.mxb_video.validate
        jobs.providers.clear()
        jobs.providers.update(comfyui=self.local, mxb_video=self.cloud)
        self.cards[2].update(seconds=3, first="last")
        self.board()
        primary = "kling-v4.5-preview-line-b1080"
        self.route.update(candidates=[candidate(primary, resolution="1080p"),
                                      candidate("h3-preview", resolution="480p")])
        self.assertEqual(self.call()["total_cents"], 560)
        plan = self.call(max_cents=280)
        self.assertEqual(plan["total_cents"], 280)
        self.assertEqual([i["model"] for i in plan["items"]], ["h3-preview", primary])
        self.assertIn("时长", self.call(locks={"b": "h3-preview"})["items"][1]["error"])
        self.key.assert_not_called()
        self.local.quote.assert_not_called()
        self.cloud.quote.assert_not_called()
        self.assert_empty()

    def test_cost_strategy_and_locks_never_override_incompatibility(self):
        plan = self.call(strategy="cost")
        self.assertEqual([i["model"] for i in plan["items"]], ["quick", "movie"])
        self.assertEqual(plan["total_cents"], 375)
        pinned = self.call(strategy="cost", locks={"a": "movie", "b": "quick"})
        a, b = pinned["items"]
        self.assertTrue(a["locked"])
        self.assertEqual(a["model"], "movie")
        self.assertTrue(b["locked"])
        self.assertFalse(b["model"])
        self.assertIn("时长", b["error"])
        self.assertEqual(len(b["alternatives"]), 2)
        self.assertIn("锁定", b["alternatives"][0]["reason"])
        self.assertEqual(pinned["total_cents"], 250)
        self.route.update(strategy="cost", locks={"a": "movie", "b": "quick"})
        self.preview(400)
        self.key.assert_not_called()
        self.assert_empty()

    def test_actual_frame_role_and_file_compatibility(self):
        self.fast.catalog()[0].update(reference_mode=True, allows_last=False)
        item = self.call(strategy="cost")["items"][0]
        self.assertEqual(item["model"], "movie")
        self.assertIn("参考图", item["alternatives"][0]["reason"])
        self.fast.catalog()[0].update(reference_mode=False)
        self.assertIn("尾帧", self.call()["items"][0]["alternatives"][0]["reason"])
        self.cards[0].update(first="other")
        self.cards[2].update(seconds=4.5)
        self.board()
        a, b = self.call()["items"]
        self.assertTrue(a["error"] and b["error"])
        self.assertTrue(all("项目" in alt["reason"] for alt in a["alternatives"]))
        self.assertTrue(all("时长" in alt["reason"] for alt in b["alternatives"]))
        self.assert_empty()

    def test_reject_mixed_kinds_untrusted_overrides_and_invalid_locks(self):
        for invalid in [dict(candidates=[self.primary, candidate("image")]),
                        dict(candidates=[self.primary, self.primary]), dict(candidates=[candidate("missing")]),
                        dict(locks={"a": "image"}), dict(locks={"missing": "quick"}),
                        dict(shots=["a"], locks={"b": "movie"})]:
            self.call(status=400, **invalid)
        for invalid in [dict(candidates=[]), dict(candidates=[dict(self.primary, provider="comfyui")]),
                        dict(strategy="fallback"), dict(max_cents=True), dict(allow_unpriced="true"),
                        dict(max_cents=-1), dict(candidates=[self.primary] * 13), dict(prompt="改写提示词")]:
            self.call(status=422, **invalid)
        self.call("preview", 422)
        self.key.assert_not_called()
        self.assert_empty()

    def test_budget_reserves_later_shot_before_using_preferred_model(self):
        budget.set_limit("p", 375, True, "测试")
        result = self.call(max_cents=500)
        one, two = result["items"]
        self.assertEqual((one["model"], two["model"]), ("quick", "movie"))
        self.assertEqual(result["total_cents"], 375)
        self.assertEqual(result["routing"]["remaining_cents"], 375)
        self.assertIn("预留", one["alternatives"][0]["reason"])
        self.assertFalse(one["alternatives"][0]["eligible"])
        self.route["max_cents"] = 374
        diagnostic = self.call()
        self.assertTrue(any(i["error"] for i in diagnostic["items"]))
        self.assertLessEqual(diagnostic["total_cents"], 374)
        self.preview(400)
        self.key.assert_not_called()
        self.assert_empty()

    def test_plan_token_binds_scope_inputs_origin_policy_and_order(self):
        token = self.call()["plan_token"]
        for changed in [dict(locks={"a": "movie"}), dict(candidates=[self.quick, self.primary]),
                        dict(strategy="cost"), dict(shots=["a"]), dict(max_cents=999)]:
            self.call("preview", 400, plan_token=token, **changed)
        budget.set_limit("p", 300, False, "测试")
        self.call("preview", 400, plan_token=token)
        budget.set_limit("p", None, False, "测试")
        self.cloud.catalog()[0].update(source_label="更换服务")
        self.call("preview", 400, plan_token=token)
        token = self.call()["plan_token"]
        Image.new("RGB", (64, 36), "purple").save(self.root / "first.png")
        self.call("preview", 400, plan_token=token)
        self.key.assert_not_called()
        self.assert_empty()

    def test_preflight_failure_and_quote_drift_do_not_fallback(self):
        self.route.update(strategy="cost", max_cents=375)
        self.fast.quote.side_effect = ValueError("暂不可用")
        self.preview(400)
        self.cloud.quote.assert_not_called()
        self.fast.quote.side_effect = None
        self.fast.quote.return_value = 1.26
        self.preview(400)
        self.fast.quote.return_value = None
        self.preview(400)
        self.fast.quote.return_value = 1.25
        pending = self.preview()
        self.fast.quote.return_value = 1.24
        self.confirm(pending, 400)
        self.assert_empty()

    def test_live_quote_can_revise_offline_estimate_only_before_approval(self):
        self.route.update(strategy="cost")
        self.fast.quote.return_value = 1.07
        pending = self.preview()
        item = pending["items"][0]
        self.assertEqual((item["plan_price_cents"], item["price_cents"]), (125, 107))
        self.assertEqual(pending["total_cents"], 357)
        self.assertIn("¥1.07", item["reason"])
        self.confirm(pending, 400, max_cents=356)
        self.confirm(pending, max_cents=357)
        self.assertEqual(budget.read("p")["used_cents"], 357)

    def test_mixed_image_results_follow_original_order_not_completion_order(self):
        self.route.update(candidates=[candidate("still"), candidate("cli")], locks={"b": "cli"})

        def save(_, receipt, dst):
            path = dst / "output.png"
            Image.new("RGB", (64, 36), receipt["color"]).save(path)
            return [path]

        for adapter, color in [(self.photo, "red"), (self.codex, "blue")]:
            adapter.submit.return_value = {"status": "completed", "color": color}
            adapter.download = Mock(side_effect=save)
        pending = self.preview()
        active = self.confirm(pending, codex_quota=1, max_cents=50)
        for item in reversed(active["items"]):
            jobs.work(item["job"])
        result = self.client.get(self.url + "/" + active["id"]).json()
        self.assertEqual(result["status"], "completed")
        self.assertEqual([i["model"] for i in result["items"]], ["still", "cli"])
        for item, rgb in zip(result["items"], [(255, 0, 0), (0, 0, 255)]):
            aid, = item["results"]
            with Image.open(store.asset(aid, "p")["path"]) as image:
                self.assertEqual(image.getpixel((0, 0)), rgb)
        self.assertEqual(self.confirm(pending), result)
        self.photo.submit.assert_called_once()
        self.codex.submit.assert_called_once()

    def test_identical_shots_need_distinct_parameters_or_explicit_models(self):
        self.cards[2] = dict(self.cards[0], id="b")
        self.board()
        self.assertTrue(all(i["error"] for i in self.call()["items"]))
        self.preview(400)
        self.assert_empty()
        self.route.update(locks={"b": "quick"})
        pending = self.preview()
        self.assertEqual([i["model"] for i in pending["items"]], ["movie", "quick"])

    def test_mixed_quota_unpriced_paid_and_self_hosted_in_one_transaction(self):
        for shot in ("c", "d"):
            self.cards.append(dict(id=shot, kind="shot", title=shot, text="补拍" + shot, seconds=5))
        self.board()
        self.route.update(candidates=[candidate(i) for i in ("image", "cli", "local", "still")],
                          locks={"b": "cli", "c": "local", "d": "still"}, allow_unpriced=True)
        batch = self.preview()
        self.assertEqual((batch["total_cents"], batch["unpriced"], batch["codex_quota"]), (50, 1, 1))
        self.assertEqual([i["price_cents"] for i in batch["items"]], [None, None, 0, 50])
        self.confirm(batch, 400, max_cents=49, allow_unpriced=True, codex_quota=1)
        self.confirm(batch, 400, allow_unpriced=False, codex_quota=1)
        self.confirm(batch, 400, allow_unpriced=True, codex_quota=2)
        budget.set_limit("p", 50, True, "测试")
        self.confirm(batch, 400, allow_unpriced=True, codex_quota=1)
        self.assert_empty()
        budget.set_limit("p", 50, False, "测试")
        active = self.confirm(batch, allow_unpriced=True, codex_quota=1, max_cents=50)
        self.assertEqual(active["status"], "running")
        self.assertEqual(active["approval"]["codex_quota"], 1)
        self.assertEqual(self.workers.submit.call_count, 4)
        ledger = budget.read("p")
        self.assertEqual((ledger["unpriced_count"], ledger["used_cents"], ledger["quoted_count"]), (1, 50, 1))
        for item in active["items"]:
            self.assertEqual(jobs._get(item["job"])["provider"], item["provider"])
        jobs.startup()
        self.assertEqual(self.confirm(batch)["status"], "failed")
        self.assertEqual(self.workers.submit.call_count, 4)
        self.assertEqual(budget.read("p")["used_cents"], 0)

    def test_cost_ranks_unpriced_last_and_both_policy_gates_are_required(self):
        self.route.update(candidates=[candidate("image"), candidate("still")])
        self.assertEqual(self.call()["total_cents"], 100)
        self.assertEqual(self.call(allow_unpriced=True, strategy="cost")["total_cents"], 100)
        self.assertEqual(self.call(allow_unpriced=True)["unpriced"], 2)
        budget.set_limit("p", None, True, "测试")
        blocked = self.call(allow_unpriced=True)
        self.assertEqual(blocked["unpriced"], 0)
        self.assertIn("项目预算", blocked["items"][0]["alternatives"][0]["reason"])
        self.unknown.quote.assert_not_called()

    def test_service_switch_is_detected_before_new_endpoint_preflight(self):
        self.route.update(candidates=[candidate("local")])
        self.local._address = Mock(return_value="http://127.0.0.1:8188")
        with patch.object(jobs, "comfyui", self.local):
            pending = self.preview()
            self.local.quote.reset_mock()
            self.local._address.return_value = "http://127.0.0.1:9000"
            self.confirm(pending, 400)
            self.local.quote.assert_not_called()
        self.assert_empty()

    def test_expiry_board_change_and_project_isolation(self):
        pending = self.preview()
        path = "/api/p/q/batches/" + pending["id"] + "/confirm"
        self.assertEqual(self.client.post(path, json=self.approval).status_code, 400)
        with patch.object(batches, "time", SimpleNamespace(time=lambda: pending["expires"])):
            self.confirm(pending, 400)
        self.board(2)
        self.confirm(pending, 400)
        self.assert_empty()

    def test_routed_duplicate_of_regular_task_rolls_back_every_new_item(self):
        self.route.update(strategy="cost")
        pending = self.preview()
        other = self.post("/preview", dict(self.selection, shots=["b"]))
        self.confirm(other)
        before = logbook.list_events("p")
        self.confirm(pending, 400)
        self.assertEqual(before, logbook.list_events("p"))
        self.assertEqual(budget.read("p")["used_cents"], 250)
        self.workers.submit.assert_called_once()

    def test_concurrent_confirm_executes_each_approved_model_once(self):
        self.route.update(strategy="cost")
        pending = self.preview()
        ready = Barrier(2, timeout=10)
        def confirm(_):
            ready.wait()
            return self.confirm(pending)
        with ThreadPoolExecutor(2) as pool:
            a, b = pool.map(confirm, range(2))
        self.assertEqual(a, b)
        self.assertEqual(self.workers.submit.call_count, 2)
        self.fast.submit.side_effect = TimeoutError
        for item in a["items"]:
            jobs.work(item["job"])
            jobs.work(item["job"])
        self.cloud.submit.assert_called_once()
        self.fast.submit.assert_called_once()
        self.assertEqual(self.fast.submit.call_args.args[1]["model"], "quick")
        self.assertEqual(self.fast.submit.call_args.args[1]["ratio"], "9:16")
        self.assertEqual(self.fast.submit.call_args.args[1]["resolution"], "480p")
        self.assertEqual(self.cloud.submit.call_args.args[1]["model"], "movie")
        self.assertEqual(self.cloud.submit.call_args.args[1]["duration"], 6)
        history = self.confirm(pending)
        self.assertEqual(history["status"], "unknown")
        self.assertEqual(history["routing"], pending["routing"])
        self.assertEqual(history["items"][0]["alternatives"], pending["items"][0]["alternatives"])
        self.assertEqual(budget.read("p")["used_cents"], 375)
        self.assertEqual(self.workers.submit.call_count, 2)
