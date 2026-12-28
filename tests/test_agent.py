"""代理工作流仅走 MockTransport。所有素材编号、计划标识、价格和报告均为测试数据。"""

import json
from unittest.mock import patch

import httpx

import director
if __package__:
    from .test_director import B, ID, P, DirectorHarness, batch
else:
    from test_director import B, ID, P, DirectorHarness, batch


TOKEN = "ab" * 32
SHOT = {"title": "港口", "scene": "外景", "seconds": 8, "framing": "全景", "movement": "推近",
        "intent": "交代位置", "prompt": "雾漫过港口"}
BRIEF = {"script": "雾漫过港口。", "duration": 8}
PLAN = {"title": "雾港", "summary": "薄雾", "shots": [SHOT]}
DRAFT = {"id": ID, "board_rev": 2, "plan": PLAN, "brief": BRIEF, "warnings": []}
VISION = {"reference": "ref", "candidates": ["image-a", "movie-b"], "engine": "baseline",
          "samples": 4, "threshold": 60, "roi": [0, 0, 0.4, 1]}
GROUPS = {"groups": [{"shot": "s1", "assets": ["take-a", "take-b"]}], "engine": "baseline"}
REPORT = {"id": ID, "cut_rev": 8, "rev": 2, "choices": {"s1": "take-b"}, **GROUPS}


def route(status="preview"):
    candidates = [{"model": model, "ratio": "16:9", "resolution": "1K"}
                  for model in ("paid-art", "openai-image", "codex-image", "comfy-moss-image")]
    candidates[2]["resolution"] = "auto"
    candidates[3]["resolution"] = "1MP"
    record = batch((125, None, None, 0), "mixed", status=status, model="mixed", rev=4, plan_token=TOKEN,
                   routing=dict(candidates=candidates, strategy="priority", locks={"shot-3": "codex-image"},
                                max_cents=180, allow_unpriced=True, remaining_cents=203, block_unpriced=False),
                   total_cents=125, unpriced=1, codex_quota=1)
    for item, candidate, provider in zip(record["items"], candidates,
                                         ("grsai", "openai_image", "codex_local", "comfyui")):
        item.update(candidate, provider=provider, alternatives=[{"model": "other"}], reason="测试")
    if status == "plan":
        record["id"] = ""
    return record


class AgentTest(DirectorHarness):
    def setUp(self):
        super().setUp()
        for target in ("socket.create_connection", "httpx.HTTPTransport.handle_request", "subprocess.Popen"):
            guard = self.enterContext(patch(target, side_effect=AssertionError("禁止访问实际服务或进程")))
            self.addCleanup(guard.assert_not_called)

    def calls_to(self, *pairs):
        self.assertEqual([(r.method, r.url.path) for r in self.calls], list(pairs))

    def linked(self, result, kind):
        self.assertEqual(result["web_url"], f"{director.BASE}/?project=default&{kind}={ID}")

    def test_lists_and_persistent_record_links_are_scoped(self):
        for kind, path, field in (("direction", "/directing", "plans"), ("vision", "/vision", "reports"),
                                  ("selection", "/selections", "selections")):
            with self.subTest(kind=kind):
                item = {"id": ID, "actor": "Codex", "web_url": "https://outside.invalid"}
                result = self.cli(kind + "-list", replies=[{field: [item]}])
                self.calls_to(("GET", P + path))
                self.linked(result[field][0], kind)
                if kind == "direction":
                    self.assertEqual(dict(self.calls[0].url.params), {"limit": "20", "offset": "0"})
                self.linked(self.cli(kind, ID, replies=[item]), kind)
                self.calls_to(("GET", P + path + "/" + ID))
                self.cli(kind, ID, replies=[{"id": "other"}], error=True)
                self.cli(kind, ID, replies=[dict(item, project="other")], error=True)
                self.cli(kind + "-list", replies=[{field: [{"id": "bad&project=other"}]}], error=True)

    def test_rules_script_and_agent_plan_never_apply_implicitly(self):
        result = self.cli("direction-create", "--script", "-", "--duration", "8",
                          stdin=BRIEF["script"].encode("utf-8-sig"), replies=[DRAFT])
        self.assertEqual(self.body(), {"source": "rules", "brief": BRIEF})
        self.linked(result, "direction")
        self.calls_to(("POST", P + "/directing"))
        body = {"source": "agent", "brief": BRIEF, "plan": PLAN}
        file = self.folder / "分镜.json"
        file.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
        self.cli("direction-create", "--file", str(file), replies=[DRAFT])
        self.assertEqual(self.body(), body)
        self.calls_to(("POST", P + "/directing"))
        self.cli("direction-create", "--text", '{"source":"agent","brief":{}}', error=True)
        self.cli("direction-create", "--script", "-", "--duration", "181", error=True)

    def test_ollama_requires_explicit_source_model_and_consent(self):
        request = {"source": "ollama", "brief": BRIEF, "model": "local:4b"}
        self.cli("direction-create", "--text", json.dumps(request), error=True)
        self.cli("direction-create", "--allow-ollama", "--text", '{"source":"ollama","brief":{}}', error=True)
        self.cli("direction-create", "--allow-ollama", "--text", '{"source":"rules","brief":{}}', error=True)
        self.cli("direction", "models", error=True)
        self.cli("direction-models", replies=[{"models": ["local:4b"]}])
        self.calls_to(("GET", P + "/directing/models"))
        self.cli("direction-create", "--allow-ollama", "--text", json.dumps(request), replies=[DRAFT])
        self.calls_to(("POST", P + "/directing"))
        self.assertEqual(self.body(), request)
        self.assertGreaterEqual(self.calls[0].extensions["timeout"]["read"], 190)
        self.cli("direction-create", "--allow-ollama", "--text", json.dumps(request),
                 replies=[httpx.ReadTimeout("never-show")], error=True)
        self.calls_to(("POST", P + "/directing"))

    def test_apply_version_and_assignments_without_automatic_retry(self):
        assignments = [{"index": 1, "first": "image", "references": [{"kind": "prop", "assetId": "bag"}]}]
        result = self.cli("direction-apply", ID, "--rev", "0", "--file", "-", stdin=json.dumps(assignments).encode(),
                          replies=[{"id": ID, "board_rev": 1, "added": 1, "already_applied": False}])
        self.assertEqual(self.body(), {"board_rev": 0, "assignments": assignments})
        self.linked(result, "direction")
        self.calls_to(("POST", P + "/directing/" + ID + "/apply"))
        self.cli("direction-apply", ID, "--rev", "1", replies=[httpx.Response(409)], error=True)
        self.assertEqual(len(self.calls), 1)
        self.cli("direction-apply", ID, "--rev", "3", "--text", '{"board_rev":4}', error=True)

    def test_vision_and_selection_reports_are_only_created_on_request(self):
        for cmd, path, body, kind in (("vision-analyze", "/vision", VISION, "vision"),
                                      ("selection-create", "/selections", GROUPS, "selection")):
            result = self.cli(cmd, "--file", "-", stdin=json.dumps(body).encode(), replies=[{"id": ID, **body}])
            self.assertEqual(self.body(), body)
            self.calls_to(("POST", P + path))
            self.linked(result, kind)
            self.cli(cmd, "--text", "[]", error=True)
            self.cli(cmd, "--text", '{"a":1,"a":2}', error=True)
            self.cli(cmd, "--text", json.dumps(body), replies=[httpx.ReadTimeout("never-show")], error=True)
            self.calls_to(("POST", P + path))

    def test_choices_and_append_require_separate_revisions(self):
        path = P + "/selections/" + ID
        choices = {"s1": "take-a"}
        result = self.cli("selection-choices", ID, "--rev", "2", "--text", json.dumps(choices),
                          replies=[dict(REPORT, rev=3, choices=choices)])
        self.linked(result, "selection")
        self.calls_to(("POST", path + "/choices"))
        self.assertEqual(self.body(), {"rev": 2, "choices": choices})
        appended = self.cli("selection-append", ID, "--rev", "8", "--selection-rev", "3",
                            replies=[{"rev": 9, "added": 1, "choices": choices, "replayed": False}])
        self.linked(appended, "selection")
        self.assertEqual(self.body(), {"rev": 8, "selection_rev": 3})
        self.calls_to(("POST", path + "/append"))
        self.cli("selection-append", ID, "--rev", "8", "--file", "-", stdin=json.dumps(choices).encode(),
                 replies=[httpx.Response(409)], error=True)
        self.assertEqual(self.body(), {"rev": 8, "choices": choices})
        self.calls_to(("POST", path + "/append"))
        self.cli("selection-choices", ID, "--rev", "1", "--text", '{"choices":{"s1":"a"}}', error=True)

    def test_routing_no_plan_link_or_implicit_preview(self):
        spec = {"rev": 4, "shots": [], "strategy": "cost", "candidates": route()["routing"]["candidates"]}
        result = self.cli("routing-plan", "--text", json.dumps(spec), replies=[route("plan")])
        self.calls_to(("POST", P + "/routing/plan"))
        self.assertEqual(self.body(), spec)
        self.assertNotIn("web_url", result)
        self.assertEqual(result["plan_token"], TOKEN)
        self.assertEqual(result["items"][0]["alternatives"], [{"model": "other"}])
        saved = self.cli("routing-plan", "--save", "--file", "-", stdin=json.dumps(spec).encode(),
                         replies=[route("draft")])
        self.calls_to(("POST", P + "/routing/draft"))
        self.linked(saved, "batch")
        result = self.cli("routing-preview", "--text", json.dumps(spec), "--plan-token", TOKEN, replies=[route()])
        self.assertEqual(self.body(), dict(spec, plan_token=TOKEN))
        self.calls_to(("POST", P + "/routing/preview"))
        self.linked(result, "batch")
        self.cli("routing-preview", "--text", json.dumps(spec), error=True)
        self.cli("routing-preview", "--text", json.dumps(spec), "--plan-token", "incomplete", error=True)
        self.cli("routing-preview", "--text", json.dumps(dict(spec, plan_token=TOKEN)), "--plan-token", "x", error=True)

    def test_routing_from_saved_draft_reuses_reviewed_selection_only(self):
        draft = route("draft")
        self.cli("routing-preview", "--from-draft", ID, replies=[draft, route()])
        self.calls_to(("GET", B), ("POST", P + "/routing/preview"))
        self.assertEqual(self.body(), {"rev": 4, "shots": [i["shot"] for i in draft["items"]],
                                      "plan_token": TOKEN, **{key: draft["routing"][key] for key in
                                      ("candidates", "strategy", "locks", "max_cents", "allow_unpriced")}})
        for wrong in (batch(status="draft"), route(), dict(draft, id="other"), dict(draft, plan_token="")):
            self.cli("routing-preview", "--from-draft", ID, replies=[wrong], error=True)
            self.calls_to(("GET", B))

    def test_mixed_confirmation_counts_only_chosen_items(self):
        check = ["batch-confirm", ID, "--max-yuan", "1.25", "--allow-unpriced", "--codex-quota", "1"]
        self.linked(self.cli(*check, replies=[route(), route("running")]), "batch")
        self.calls_to(("GET", B), ("POST", B + "/confirm"))
        self.assertEqual(self.body(), {"approved": True, "max_cents": 125, "allow_unpriced": True, "codex_quota": 1})
        for args in (["--max-yuan", "1.25", "--allow-unpriced"], ["--max-yuan", "1.25", "--codex-quota", "1"],
                     ["--max-yuan", "1.24", "--allow-unpriced", "--codex-quota", "1"]):
            self.cli("batch-confirm", ID, *args, replies=[route()], error=True)
            self.calls_to(("GET", B))
        for key, value in (("total_cents", 124), ("unpriced", 2), ("codex_quota", 2), ("status", "draft")):
            self.cli(*check, replies=[dict(route(), **{key: value})], error=True)
            self.calls_to(("GET", B))
        for key, value in (("max_cents", 124), ("block_unpriced", True), ("allow_unpriced", False),
                           ("locks", {"shot-1": "codex-image"})):
            bad = route()
            bad["routing"][key] = value
            self.cli(*check, replies=[bad], error=True)
            self.calls_to(("GET", B))
        for i, key, value in ((0, "provider", "unknown"), (0, "ratio", "9:16"),
                              (2, "price_cents", 0), (3, "price_cents", None)):
            bad = route()
            bad["items"][i][key] = value
            self.cli(*check, replies=[bad], error=True)
            self.calls_to(("GET", B))
        self.cli(*check, replies=[route(), httpx.ReadTimeout("never-show")], error=True)
        self.calls_to(("GET", B), ("POST", B + "/confirm"))
