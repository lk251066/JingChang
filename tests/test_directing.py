"""Local-only director acceptance. A mock transport replaces every Ollama call."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
import httpx
from PIL import Image

from server import archive, directing, logbook, store as s


def sample():
    return {
        "source": "agent",
        "brief": {"script": "雾漫过港口。灯塔亮起。", "duration": 8, "goal": "从迷失到安心", "style": "水彩"},
        "plan": {
            "title": "归航", "summary": "从找不到岸线到看到灯塔。",
            "shots": [
                {"title": "雾", "scene": "港口", "seconds": 5, "framing": "远景", "movement": "慢移",
                 "intent": "藏住岸线", "prompt": "水彩天空，薄雾从左侧遮住小船。"},
                {"title": "灯", "scene": "港口", "seconds": 3, "framing": "特写", "movement": "固定",
                 "intent": "让人看到归途", "prompt": "灯塔的光从左向右扫过雾面。", "dialogue": "到了。"}
            ],
        },
    }


class DirectingTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.multiple(s, BASE=root, DATA=root, DB=root / "test.sqlite",
                                         CACHE=root / "cache", SOURCE=root / "projects"))
        self.enterContext(patch.object(httpx.HTTPTransport, "handle_request", side_effect=AssertionError("offline")))
        s.init()
        logbook.init()
        directing.init()
        directing.init()
        self.pid, self.other = s.uid(), s.uid()
        with s.db() as db:
            db.executemany("insert into projects values(?,?,?)", [(self.pid, "测试", 1), (self.other, "旁支", 1)])
        app = FastAPI()
        app.include_router(directing.router)
        app.add_exception_handler(ValueError, lambda _, e: JSONResponse({"detail": str(e)}, 400))
        self.client = self.enterContext(TestClient(app, headers={"X-Operator": "codex"}))
        self.path = f"/api/p/{self.pid}/directing"
        # Exercise HTTPX request construction and handling without sockets or host certificates.
        self.network = Mock(side_effect=AssertionError("unexpected HTTP request"))
        real_client = httpx.Client
        self.factory = self.enterContext(patch.object(httpx, "Client", side_effect=lambda **kwargs:
            real_client(transport=httpx.MockTransport(self.network), **kwargs)))

    def photo(self, pid, label):
        file = s.DATA / "projects" / pid / (s.uid() + ".png")
        file.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (40, 32), "teal").save(file)
        return s.add_file(pid, file, label, "场景")["id"]

    def post(self, data, suffix="", expect=200):
        reply = self.client.post(self.path + suffix, json=data)
        self.assertEqual(reply.status_code, expect, reply.text)
        return reply.json()

    def board(self, pid):
        row = s.one("select * from docs where project=? and key='board'", pid)
        return row["rev"], json.loads(row["value"])

    def test_rules_timing_history_and_no_implicit_execution(self):
        self.assertEqual(self.client.get(self.path).json(), {"board_rev": 0, "total": 0, "plans": []})
        request = {"source": "rules", "brief": sample()["brief"]}
        draft = self.post(request)
        self.assertEqual((draft["source"], draft["count"], draft["board_rev"]), ("rules", 2, 0))
        self.assertIn("离线规则", draft["plan"]["summary"])
        self.assertIn("水彩", draft["plan"]["shots"][0]["prompt"])
        self.assertIn("灯塔", draft["plan"]["shots"][1]["prompt"])
        self.assertEqual(draft["timeline"], [{"index": 1, "start": 0, "end": 4}, {"index": 2, "start": 4, "end": 8}])
        self.assertIsNone(draft["applied_rev"])
        self.assertEqual(self.post(request), draft)
        self.assertEqual(self.client.get(self.path + "/" + draft["id"]).json(), draft)
        event, = logbook.list_events(self.pid)
        self.assertEqual((event["actor"], event["status"], event["params"]["导演提案"]), ("Codex", "计划", draft["id"]))
        next_plan = self.post({"source": "rules", "brief": {"script": "第1场 海边\n小林：还记得那年岸边的这座灯塔吗？", "duration": 1}})
        self.assertTrue(next_plan["warnings"])
        self.assertIn("小林", next_plan["plan"]["shots"][0]["dialogue"])
        older = self.client.get(self.path + "?offset=1&limit=1").json()
        self.assertEqual(older["total"], 2)
        self.assertEqual(older["plans"][0]["id"], draft["id"])
        self.assertNotIn("brief", older["plans"][0])
        for n in (1, 7, 42, 61, 180):
            plan = self.post({"source": "rules", "brief": {"script": "冲向码头。" * 40, "duration": n}})
            self.assertLessEqual(plan["count"], 32)
            self.assertEqual(plan["timeline"][-1]["end"], n)
            self.assertTrue(all(1 <= shot["seconds"] <= 60 for shot in plan["plan"]["shots"]))
        self.assertFalse(s.all_rows("select * from docs"))
        self.assertFalse(s.all_rows("select * from jobs"))
        self.network.assert_not_called()

    def test_import_append_existing_board_and_portable_references(self):
        original = dict(id="existing", kind="shot", position=dict(x=-30, y=135), title="序", seconds=3, text="已有镜头")
        board = dict(graph=dict(cards=[original], links=[]), active="existing", viewport=dict(x=5, y=-9, zoom=1))
        with s.db() as db:
            db.execute("insert into docs values(?,'board',?,7)", (self.pid, s.js(board)))
        one, two = self.photo(self.pid, "雾"), self.photo(self.pid, "灯")
        draft = self.post(sample())
        self.assertEqual(draft["board_rev"], 7)
        suffix = "/" + draft["id"] + "/apply"
        self.post({"board_rev": 6}, suffix, 409)
        assignments = [{"index": 1, "first": one, "last": two, "references": [{"kind": "location", "assetId": one}]},
                       {"index": 2, "first": two}]
        applied = self.post({"board_rev": 7, "assignments": assignments}, suffix)
        self.assertEqual((applied["board_rev"], applied["added"], applied["already_applied"]), (8, 2, False))
        again = self.post({"board_rev": 7}, suffix)
        self.assertTrue(again["already_applied"])
        self.assertEqual((again["added"], again["card_ids"]), (0, applied["card_ids"]))
        saved = self.client.get(self.path + "/" + draft["id"]).json()
        self.assertEqual(saved["applied_rev"], 8)
        self.assertEqual(saved["assignments"], assignments)
        self.assertEqual(saved["card_ids"], applied["card_ids"])
        rev, new = self.board(self.pid)
        self.assertEqual(rev, 8)
        self.assertEqual(new["viewport"], board["viewport"])
        old, a, b = new["graph"]["cards"]
        self.assertEqual(old, original)
        self.assertEqual([a["id"], b["id"]], applied["card_ids"])
        self.assertEqual(new["active"], a["id"])
        self.assertEqual(a["position"], {"x": -30, "y": 431})
        self.assertEqual((a["first"], a["last"], b["first"]), (one, two, two))
        self.assertEqual(new["graph"]["links"], [dict(id=a["id"] + ">" + b["id"], source=a["id"], target=b["id"])])
        self.assertEqual((b["scene"], b["dialogue"], b["seconds"]), ("港口", "到了。", 3))
        for field in ("prompt", "framing", "movement", "intent"):
            self.assertIn(sample()["plan"]["shots"][0][field], a["text"])
        latest, created = logbook.list_events(self.pid)
        self.assertEqual(latest["inputs"], [one, two])
        self.assertEqual(latest["params"]["导演提案"], created["params"]["导演提案"])
        restored = archive.restore(archive.create(self.pid))["id"]
        _, restored_board = self.board(restored)
        copy = restored_board["graph"]["cards"][1]
        self.assertNotEqual(copy["first"], one)
        self.assertEqual(copy["first"], copy["references"][0]["assetId"])
        self.assertEqual(s.asset(copy["last"], restored)["name"], "灯")
        self.assertNotIn("导演提案", logbook.list_events(restored)[0]["params"])
        self.network.assert_not_called()

    def test_atomicity_races_and_project_boundaries(self):
        draft = self.post(sample())
        suffix = "/" + draft["id"] + "/apply"
        other = f"/api/p/{self.other}/directing"
        self.assertEqual(self.client.get(other + "/" + draft["id"]).status_code, 404)
        self.assertEqual(self.client.post(other + suffix, json={"board_rev": 0}).status_code, 404)
        foreign = self.photo(self.other, "旁支")
        local = self.photo(self.pid, "当前")
        refs = [{"kind": "prop", "assetId": local}] * 2
        for assignments in ([{"index": 1, "first": foreign}], [{"index": 1, "last": "missing"}],
                            [{"index": 1, "references": refs}], [{"index": 3}], [{"index": 1}, {"index": 1}]):
            self.post(dict(board_rev=0, assignments=assignments), suffix, 400)
        with patch.object(logbook, "emit", side_effect=ValueError("模拟事务中断")):
            self.post(dict(board_rev=0), suffix, 400)
        self.assertFalse(s.all_rows("select * from docs"))
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda _: self.post({"board_rev": 0}, suffix), range(2)))
        self.assertEqual(sorted(r["added"] for r in replies), [0, 2])
        self.assertEqual(len(logbook.list_events(self.pid)), 2)
        self.assertEqual(self.board(self.pid)[0], 1)
        changed = sample()
        changed["plan"]["title"] = "修订"
        revision = self.post(changed)
        self.assertNotEqual(revision["id"], draft["id"])
        self.post({"board_rev": 1}, "/" + revision["id"] + "/apply")
        first = self.client.get(self.path + "/" + draft["id"]).json()
        self.assertEqual((first["applied_rev"], first["board_rev"]), (1, 2))
        self.network.assert_not_called()

    def test_rejects_ambiguous_or_malformed_plans(self):
        payload = sample()
        for change in ({"source": "rules"}, {"source": "auto"}, {"plan": None}, {"model": "other"},
                       {"server": "https://invalid.invalid"}, {"brief": {"script": " ", "duration": 1}},
                       {"brief": {"script": "文本", "duration": True}}):
            self.post(dict(payload, **change), expect=422)
        self.post(dict(payload, brief=dict(payload["brief"], duration=9)), expect=400)
        for change in ({"seconds": 1.5}, {"prompt": ""}, {"first": "external"}, {"movement": "a" * 121}):
            item = sample()
            item["plan"]["shots"][0].update(change)
            self.post(item, expect=422)
        self.assertFalse(logbook.list_events(self.pid))
        self.network.assert_not_called()

    def test_ollama_structured_explicit_local_only(self):
        calls = []
        model = "qwen3:8b"
        def local(req):
            self.assertEqual((req.url.scheme, req.url.host, req.url.port), ("http", "127.0.0.1", 11434))
            self.assertTrue(all(h not in req.headers for h in ("Authorization", "Proxy-Authorization", "Cookie")))
            calls.append(req.url.path)
            body = json.loads(req.content) if req.content else {}
            if req.url.path == "/api/tags":
                return httpx.Response(200, headers={"Set-Cookie": "test=hidden"}, json={"models": [
                    {"name": model}, {"name": "test:cloud"}, {"name": "xx:30b-cloud"},
                    {"name": "bad", "remote_model": "cloud"}, {"name": "foo", "remote_host": "remote"},
                    {"name": "bad-alias", "model": "bad:cloud"}, {"name": "alias", "details": {"remote": True}}]})
            if req.url.path == "/api/show":
                self.assertEqual(body, {"model": model})
                return httpx.Response(200, json={"details": {"format": "gguf"}, "capabilities": ["completion"]})
            self.assertEqual(req.url.path, "/api/chat")
            self.assertEqual(body["model"], model)
            self.assertEqual(body["format"], directing.Plan.model_json_schema())
            self.assertEqual(json.loads(body["messages"][-1]["content"]), sample()["brief"])
            self.assertIs(body["stream"], False)
            return httpx.Response(200, json={"done": True, "message": {"content": s.js(sample()["plan"])}})
        self.network.side_effect = local
        self.assertEqual(self.client.get(self.path + "/models").json(), {"models": [model]})
        result = self.post(dict(source="ollama", brief=sample()["brief"], model=model))
        for call in self.factory.call_args_list:
            self.assertIs(call.kwargs["trust_env"], False)
            self.assertIs(call.kwargs["follow_redirects"], False)
        self.assertEqual(calls, ["/api/tags", "/api/tags", "/api/show", "/api/chat"])
        self.assertEqual((result["source"], result["model"], result["title"]), ("ollama", model, "归航"))
        self.assertFalse(s.all_rows("select * from jobs"))

    def test_refuses_redirect_cloud_errors_and_bad_llm_json_without_fallback(self):
        data = dict(source="ollama", brief=sample()["brief"], model="local:8b")
        for name in ("remote:cloud", "model:10b-cloud", "http://example.invalid", "../bad", "local@cloud"):
            self.post(dict(data, model=name), expect=400)
        self.network.assert_not_called()
        self.network.side_effect = [httpx.Response(302, headers={"Location": "https://invalid.invalid"})]
        self.post(data, expect=502)
        self.assertEqual(self.network.call_count, 1)
        self.network.side_effect = httpx.ReadTimeout("sensitive internal diagnostic")
        self.assertNotIn("sensitive", self.post(data, expect=504)["detail"])
        def tags():
            return httpx.Response(200, json={"models": [{"name": data["model"]}]})
        self.network.side_effect = [tags(), httpx.Response(200, json={"remote_model": "remote"})]
        self.post(data, expect=400)
        for content in ("secret diagnostic", "{}", s.js(dict(sample()["plan"], shots=sample()["plan"]["shots"][:1]))):
            self.network.side_effect = [tags(), httpx.Response(200, json={"details": {"format": "gguf"}}),
                                        httpx.Response(200, json={"done": True, "message": {"content": content}})]
            error = self.post(data, expect=502)
            self.assertNotIn("secret", error["detail"])
        self.assertFalse(logbook.list_events(self.pid))
        self.assertEqual(self.client.get(self.path).json()["total"], 0)
        self.assertFalse(s.all_rows("select * from docs"))
