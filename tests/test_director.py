"""CLI 完整入口测试。HTTP 全量拦截，不需要启动工作台或配置任何账号。"""

import contextlib
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import httpx

import director


P = "/api/p/default"
ID = "1a" * 16
J = "/api/jobs/" + ID
B = P + "/batches/" + ID
MODEL = {
    "id": "kling-v4.5-preview-line-b1080", "name": "可灵 B", "provider": "mxb_video",
    "kind": "video", "default_ratio": "16:9", "default_duration": 45, "default_resolution": "1080p",
}
INIT = {"projects": [{"id": "default", "name": "测试项目"}], "models": [MODEL], "connections": {"secret": "never-show"}}


def job(**changes):
    return {"id": ID, "project": "default", "status": "preview", "provider": "mxb_video",
            "created": time.time(), "price": 2.8, "spec": {"model": MODEL["id"], "prompt": "示例"}, **changes}


def batch(prices=(105, 98), provider="mxb_video", **changes):
    items = [{"shot": f"shot-{i}", "number": i, "status": "preview", "error": "", "price_cents": price,
              "job": "", "prompt": f"镜头 {i}", "inputs": [], "progress": 0, "results": []}
             for i, price in enumerate(prices, 1)]
    return {"id": ID, "rev": 7, "status": "preview", "created": time.time(), "expires": time.time() + 300,
            "model": MODEL["id"], "provider": provider, "items": items,
            "total_cents": sum(n for n in prices if n is not None),
            "unpriced": 0 if provider == "codex_local" else prices.count(None),
            "codex_quota": len(prices) if provider == "codex_local" else 0, **changes}


class DirectorHarness(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.calls = []
        self.queue = []
        real_client = httpx.Client

        def respond(req):
            self.assertEqual((req.url.scheme, req.url.host, req.url.port),
                             ("http", "127.0.0.1", httpx.URL(director.BASE).port))
            self.assertEqual(req.headers["x-studio"], "1")
            self.assertEqual(req.headers["x-operator"], "codex")
            self.assertNotIn("authorization", req.headers)
            self.calls.append(req)
            reply = self.queue.pop(0)
            if isinstance(reply, Exception):
                raise reply
            if isinstance(reply, httpx.Response):
                return reply
            return httpx.Response(200, json=reply)

        def offline(**kwargs):
            self.assertFalse(kwargs["trust_env"])
            self.assertFalse(kwargs["follow_redirects"])
            return real_client(transport=httpx.MockTransport(respond), **kwargs)

        self.enterContext(patch.object(director.httpx, "Client", side_effect=offline))

    def cli(self, *args, replies=(), error=False, stdin=b""):
        self.calls.clear()
        self.queue = list(replies)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                patch("sys.stdin", io.TextIOWrapper(io.BytesIO(stdin), encoding="utf-8")):
            code = director.main(list(args))
        self.assertEqual(code, 1 if error else 0, err.getvalue())
        self.assertFalse(self.queue)
        self.assertFalse(out.getvalue() if error else err.getvalue())
        result = json.loads(err.getvalue() if error else out.getvalue())
        self.assertNotIn("never-show", str(result))
        return result

    def body(self):
        return json.loads(self.calls[-1].content)


class DirectorTest(DirectorHarness):
    def test_project_and_compact_listing(self):
        self.assertEqual(self.cli("projects", replies=[INIT])["total"], 1)
        self.assertEqual(self.cli("models", MODEL["id"], replies=[INIT]), MODEL)
        self.cli("new-project", "新镜头", replies=[{"id": "new"}])
        self.assertEqual(self.body(), {"name": "新镜头"})
        self.assertEqual(self.calls[0].url.path, "/api/projects")
        self.cli("-p", "new", "pause", replies=[{"paused": True}])
        self.assertEqual(self.calls[0].url.path, "/api/p/new/pause")
        self.assertEqual(self.body(), {"paused": True})
        self.cli("resume", replies=[{"paused": False}])
        self.assertEqual(self.body(), {"paused": False})
        self.cli("-p", "../other", "status", error=True)

    def test_overview_filters_history_and_costs(self):
        data = {
            "project": INIT["projects"][0], "version": 9, "paused": False,
            "assets": [{"id": "v1", "kind": "video"}, {"id": "p1", "kind": "image"}],
            "prompts": [{"id": "a", "text": "never-show"}],
            "events": [{"seq": i, "title": "第一镜", "stage": "生成", "text": "never-show"} for i in (6, 4)],
            "jobs": [job(status="completed"), job(status="completed", price=0.1),
                     job(status="running", provider="codex_local", price=None), job(status="unknown", price=None)],
        }
        self.assertEqual(self.cli("assets", "--kind", "video", replies=[data])["total"], 1)
        self.assertEqual(self.cli("prompts", replies=[data])["prompts"][0]["characters"], 10)
        self.assertEqual(self.cli("events", "--after", "4", replies=[data])["total"], 1)
        self.assertEqual(self.cli("jobs", "--status", "completed", replies=[data])["total"], 2)
        result = self.cli("status", replies=[data])
        self.assertEqual([s["seq"] for s in result["latest_steps"]], [6])
        self.assertEqual(len(result["open_jobs"]), 2)
        costs = self.cli("costs", replies=[data])["by_status"]
        self.assertEqual(costs["completed"]["estimated_yuan"], "2.9")
        self.assertEqual(costs["running"]["codex_quota"], 1)
        self.assertEqual(costs["unknown"]["unpriced"], 1)

    def test_steps_notes_and_selection(self):
        file = self.folder / "分镜.txt"
        file.write_bytes("雨夜\r\n追击".encode("utf-8-sig"))
        self.cli("step", "分镜", "第一镜", "进行中", "--file", str(file), "-i", "pic", "-o", "scene",
                 "--note-file", "-", "--param", "镜头=近景", replies=[{"seq": 3}], stdin="准备中".encode())
        self.assertEqual(self.calls[0].url.path, P + "/event")
        self.assertEqual(self.body(), {"title": "第一镜", "stage": "分镜", "status": "进行中",
                                       "inputs": ["pic"], "outputs": ["scene"], "params": {"镜头": "近景"},
                                       "note": "准备中", "text": "雨夜\r\n追击"})
        self.cli("step", "分镜", "第一镜", "完成", replies=[{"seq": 4}])
        self.assertEqual(self.body()["status"], "完成")
        self.cli("note", "审片", "节奏", "--file", "-", "-i", "v", replies=[{"seq": 5}], stdin="转场太快\n再调".encode())
        self.assertEqual(self.body()["note"], "转场太快\n再调")
        self.cli("select", "交付", "定稿", "v", "p", "--note", "保留", replies=[{"seq": 6}])
        self.assertEqual((self.body()["status"], self.body()["outputs"]), ("采用", ["v", "p"]))
        self.cli("step", "分镜", "第一镜", "完成", "--note-file", "-", "--file", "-", error=True)

    def test_prompt_save_and_preview_does_not_submit(self):
        self.cli("save-prompt", "雨夜", "--text", "追击", replies=[{"id": "new", "text": "追击"}])
        self.assertEqual(self.body()["id"], "")
        result = self.cli("preview", MODEL["id"], "--prompt-id", "new", "-i", "a", "-i", "b",
                          replies=[INIT, {"prompts": [{"id": "new", "text": "追击"}]},
                                   {"id": ID, "price": 2.8, "expires": time.time() + 300}])
        self.assertEqual(result["billing"], "CNY")
        self.assertEqual([(r.method, r.url.path) for r in self.calls],
                         [("GET", "/api/init"), ("GET", P), ("POST", P + "/preview")])
        self.assertEqual(self.body(), {"model": MODEL["id"], "ratio": "16:9", "duration": 45,
                                       "resolution": "1080p", "prompt": "追击", "inputs": ["a", "b"]})

    def test_only_matching_approval_can_confirm_once(self):
        for approval, record in (
            (["--max-yuan", "2.80"], job()),
            (["--codex-quota"], job(provider="codex_local", price=None, spec={"model": "codex-image"})),
            (["--allow-unpriced"], job(price=None, provider="mxb_image")),
            (["--allow-unpriced"], job(price=None, provider="openai_image")),
        ):
            with self.subTest(approval=approval):
                self.cli("confirm", ID, *approval, replies=[record, job(status="queued")])
                self.assertEqual([(r.method, r.url.path) for r in self.calls], [("GET", J), ("POST", J + "/confirm")])
                self.assertEqual(self.body(), {"approved": True})

    def test_malformed_or_unauthorized_confirm_never_posts(self):
        for args in ([], ["--max-yuan", "9", "--codex-quota"], ["--allow-unpr"]):
            self.cli("confirm", ID, *args, error=True)
        self.cli("confirm", "short", "--max-yuan", "1", error=True)
        for approval, record in (
            (["--max-yuan", "NaN"], job()), (["--max-yuan", "Infinity"], job()),
            (["--max-yuan", "-1"], job()), (["--max-yuan", "2.799999999999999999"], job()),
            (["--max-yuan", "99"], job(status="queued")), (["--max-yuan", "99"], job(project="other")),
            (["--max-yuan", "99"], job(id="f" * 32)), (["--max-yuan", "99"], job(created=time.time() - 301)),
            (["--max-yuan", "99"], job(price=None)), (["--allow-unpriced"], job()),
            (["--allow-unpriced"], job(provider="codex_local", price=None, spec={"model": "codex-image"})),
            (["--codex-quota"], job(price=None)), (["--codex-quota"], job()),
        ):
            with self.subTest(approval=approval, status=record["status"]):
                self.cli("confirm", ID, *approval, replies=[record], error=True)
                self.assertEqual([r.method for r in self.calls], ["GET"])

    def test_timeout_and_recovery_are_distinct(self):
        self.cli("confirm", ID, "--max-yuan", "3", replies=[job(), httpx.ReadTimeout("never-show")], error=True)
        self.assertEqual([r.method for r in self.calls], ["GET", "POST"])
        self.cli("recover", ID, replies=[job(status="unknown", recoverable=True), {"ok": True}])
        self.assertEqual([(r.method, r.url.path) for r in self.calls], [("GET", J), ("POST", J + "/recover")])
        self.assertEqual(self.body(), {})
        self.cli("recover", ID, replies=[job(status="unknown", recoverable=False)], error=True)
        self.assertEqual(len(self.calls), 1)
        self.cli("job", ID, replies=[job(receipt={"private": "never-show"}, spec={"_hashes": ["never-show"]})])

    def test_upload_capture_edit(self):
        file = self.folder / "原片.mp4"
        file.write_bytes(b"local-only")
        self.cli("upload", str(file), replies=[{"id": "v"}])
        self.assertEqual(self.calls[0].url.path, P + "/upload")
        self.assertIn(b'name="file"', self.calls[0].content)
        self.assertIn(b"local-only", self.calls[0].content)
        self.cli("capture", "v", "1.5", "--role", "last", replies=[{"id": "last"}])
        self.assertEqual(self.body(), {"asset": "v", "time": 1.5, "role": "last"})
        self.cli("concat", "剪辑", "--clip", "v", "1", "3.5", "--clip", "b", "0", "2", replies=[{"id": "out"}])
        self.assertEqual(self.calls[0].url.path, P + "/concat")
        self.assertEqual(self.body()["clips"], [{"asset": "v", "start": 1, "end": 3.5},
                                                {"asset": "b", "start": 0, "end": 2}])
        self.cli("concat", "剪辑", "--clip", "v", "1", "0", error=True)
        self.cli("capture", "v", "nan", error=True)

    def test_document_revisions_and_sorted_review(self):
        notes = [{"id": "m", "time": 1.25, "text": "确认"}]
        doc = self.cli("doc", "review", "v2", "v1", replies=[{"rev": 3, "value": notes}])
        self.assertEqual(self.calls[0].url.path, P + "/doc/review-v1-v2")
        self.assertEqual(doc["value"], notes)
        self.cli("doc-set", "review", "v1", "v2", "--rev", "3", "--file", "-",
                 stdin=json.dumps(notes).encode(), replies=[{"rev": 4}])
        self.assertEqual(self.body(), {"value": notes, "rev": 3})
        board = {"graph": {"cards": [], "links": []}, "active": ""}
        out = self.cli("doc-set", "board", "--rev", "1", "--text", json.dumps(board),
                       replies=[httpx.Response(409)], error=True)
        self.assertIn("版本", out["error"])
        self.assertEqual(len(self.calls), 1)
        self.cli("doc-set", "cut", "--rev", "0", "--text", '[{"asset":"v","start":0,"end":3}]',
                 replies=[{"rev": 1}])
        self.assertEqual(self.calls[0].url.path, P + "/doc/cut")
        self.cli("doc-set", "board", "--rev", "0", "--text", "{}", error=True)
        self.cli("doc-set", "review", "v", "--text", "[]", error=True)
        self.cli("doc", "review", "../other", error=True)

    def test_export_original_never_overwrites(self):
        dest = self.folder / "file.png"
        state = {"assets": [{"id": "a"}]}
        self.cli("export", "a", str(dest), replies=[state, httpx.Response(200, content=b"original")])
        self.assertEqual(dest.read_bytes(), b"original")
        self.cli("export", "a", str(dest), replies=[state, httpx.Response(200, content=b"second")], error=True)
        self.assertEqual(dest.read_bytes(), b"original")
        self.cli("export", "other", str(dest), replies=[state], error=True)
        self.assertEqual(len(self.calls), 1)
        empty = self.folder / "empty.png"
        self.cli("export", "a", str(empty), replies=[state, httpx.Response(200, content=b"")], error=True)
        self.assertFalse(empty.exists())

    def test_no_redirect_or_credential_echo(self):
        self.cli("status", replies=[httpx.Response(307, headers={"Location": "https://example.org"})], error=True)
        self.assertEqual(len(self.calls), 1)
        self.cli("status", replies=[httpx.Response(400, json={"detail": "Bearer never-show"})], error=True)
        self.cli("projects", replies=[httpx.ConnectError("never-show")], error=True)

    def test_demo_budget_and_saved_animatic(self):
        self.assertEqual(self.cli("demo", replies=[{"id": "sample"}])["id"], "sample")
        self.assertEqual([(r.method, r.url.path) for r in self.calls], [("POST", "/api/demo")])
        self.assertEqual(self.body(), {})
        self.cli("-p", "sample", "budget", replies=[{"limit_cents": None}])
        self.assertEqual([(r.method, r.url.path) for r in self.calls], [("GET", "/api/p/sample/budget")])
        self.cli("animatic", replies=[{"rev": 7}, {"id": "movie"}])
        self.assertEqual([(r.method, r.url.path) for r in self.calls],
                         [("GET", P + "/doc/board"), ("POST", P + "/animatic")])
        self.assertEqual(self.body(), {"rev": 7})
        self.cli("animatic", replies=[{"rev": 0}], error=True)
        self.assertEqual(len(self.calls), 1)

    def test_archive_stream_and_restore_create_independent_copy(self):
        class Blocks(httpx.SyncByteStream):
            def __iter__(self):
                yield b"PK"
                yield b"x" * 300000

        path = self.folder / "副本.zip"
        response = httpx.Response(200, stream=Blocks(), headers={"Content-Type": "application/zip"})
        result = self.cli("-p", "sample", "archive", str(path), replies=[response])
        self.assertEqual([(r.method, r.url.path) for r in self.calls], [("GET", "/api/p/sample/archive")])
        self.assertEqual((result["project"], result["bytes"]), ("sample", 300002))
        self.assertEqual(path.read_bytes(), b"PK" + b"x" * 300000)
        with self.assertRaises(httpx.ResponseNotRead):
            _ = response.content
        self.cli("archive", str(path), error=True)
        self.assertEqual(self.calls, [])
        self.assertEqual(path.stat().st_size, 300002)
        copy = self.cli("-p", "sample", "restore", str(path), replies=[{"id": "copy"}])
        self.assertEqual(copy["id"], "copy")
        self.assertEqual([(r.method, r.url.path) for r in self.calls], [("POST", "/api/restore")])
        req = self.calls[0]
        self.assertEqual(int(req.headers["content-length"]), len(req.content))
        self.assertIn(b'name="file"', req.content)
        self.assertIn(b"application/zip", req.content)
        self.assertIn(path.read_bytes(), req.content)
        self.assertNotIn(b"sample", req.content)

    def test_archive_failure_removes_only_its_own_partial_file(self):
        class Interrupted(httpx.SyncByteStream):
            def __iter__(self):
                yield b"x" * 300000
                raise httpx.ReadTimeout("never-show")

        dest = self.folder / "partial.zip"
        for reply in (httpx.Response(200, stream=Interrupted()),
                      httpx.Response(200, content=b"short", headers={"Content-Length": "123"}),
                      httpx.Response(200, content=b""), httpx.Response(200, json={"error": "missing"}),
                      httpx.Response(302, headers={"Location": "https://example.org"})):
            self.cli("archive", str(dest), replies=[reply], error=True)
            self.assertFalse(dest.exists())
            self.assertEqual(len(self.calls), 1)

    def test_restore_rejects_empty_and_does_not_retry_unknown_outcome(self):
        source = self.folder / "backup.zip"
        source.touch()
        self.cli("restore", str(source), error=True)
        self.assertFalse(self.calls)
        source.write_bytes(b"PK-test")
        error = self.cli("restore", str(source), replies=[httpx.ReadTimeout("never-show")], error=True)
        self.assertIn("projects", error["error"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(source.read_bytes(), b"PK-test")

    def test_batch_plan_and_preview_never_confirm(self):
        planned = batch(id="", status="plan")
        self.cli("batch-plan", MODEL["id"], replies=[INIT, {"rev": 7}, planned])
        self.assertEqual([(r.method, r.url.path) for r in self.calls],
                         [("GET", "/api/init"), ("GET", P + "/doc/board"), ("POST", P + "/batches/plan")])
        self.assertEqual(self.body(), {"rev": 7, "model": MODEL["id"], "ratio": "16:9",
                                       "resolution": "1080p", "shots": []})
        checked = self.cli("batch-preview", MODEL["id"], "--rev", "7", "--ratio", "9:16",
                           "--resolution", "720p", "--shot", "shot-2", "--shot", "shot-1",
                           replies=[batch()])
        self.assertEqual(checked["id"], ID)
        self.assertEqual([r.url.path for r in self.calls], [P + "/batches/preview"])
        self.assertEqual(self.body(), {"rev": 7, "model": MODEL["id"], "ratio": "9:16",
                                       "resolution": "720p", "shots": ["shot-2", "shot-1"]})
        self.cli("batch-plan", MODEL["id"], replies=[INIT, {"rev": 0}], error=True)
        self.assertTrue(all(r.method == "GET" for r in self.calls))

    def test_batch_list_compact_and_full_query(self):
        record = batch()
        summary = self.cli("batches", "--limit", "1", replies=[{"batches": [record, batch(status="expired")]}])
        self.assertEqual((summary["total"], len(summary["batches"])), (2, 1))
        self.assertNotIn("items", summary["batches"][0])
        self.assertEqual(self.calls[0].url.path, P + "/batches")
        self.assertEqual(self.cli("batch", ID, replies=[record]),
                         {**record, "web_url": director.BASE + "/?project=default&batch=" + ID})
        self.assertEqual([(r.method, r.url.path) for r in self.calls], [("GET", B)])
        self.cli("batch", "../bad", error=True)

    def test_saved_batch_plan_has_project_link_and_cannot_confirm(self):
        draft = batch(status="draft", expires=0)
        draft["items"][0]["error"] = "镜头时长不匹配"
        result = self.cli("-p", "film_2", "batch-plan", MODEL["id"], "--save", "--rev", "7",
                          "--ratio", "16:9", "--resolution", "1080p", replies=[draft])
        self.assertEqual([(r.method, r.url.path) for r in self.calls], [("POST", "/api/p/film_2/batches/draft")])
        self.assertEqual(self.body(), {"rev": 7, "ratio": "16:9", "resolution": "1080p",
                                       "model": MODEL["id"], "shots": []})
        self.assertEqual(result["web_url"], director.BASE + "/?project=film_2&batch=" + ID)
        self.assertEqual(result["items"][0]["error"], "镜头时长不匹配")
        self.cli("-p", "film_2", "batch-confirm", ID, "--max-yuan", "10", replies=[draft], error=True)
        self.assertEqual([(r.method, r.url.path) for r in self.calls], [("GET", "/api/p/film_2/batches/" + ID)])
        self.cli("batch-preview", MODEL["id"], "--save", error=True)

    def test_draft_link_uses_active_port_and_refuses_unsafe_identifier(self):
        with patch.object(director, "BASE", "http://127.0.0.1:9001"):
            draft = batch(status="draft", expires=0)
            result = self.cli("batch-plan", MODEL["id"], "--save", replies=[INIT, {"rev": 7}, draft])
            self.assertEqual(result["web_url"], "http://127.0.0.1:9001/?project=default&batch=" + ID)
            self.cli("batch-plan", MODEL["id"], "--save", error=True,
                     replies=[INIT, {"rev": 7}, dict(draft, id="bad&project=other")])

    def test_batch_approval_checks_each_cost_category_and_posts_once(self):
        for args, record, cents, unknown, quota in (
            (["--max-yuan", "2.03"], batch(), 203, False, 0),
            (["--max-yuan", "2.1", "--allow-unpriced"], batch((201, None)), 210, True, 0),
            (["--max-yuan", "0", "--codex-quota", "2"],
             batch((None, None), "codex_local", model="codex-image"), 0, False, 2),
            (["--max-yuan", "0"], batch((0, 0), "comfyui", model="h3-preview"), 0, False, 0),
            (["--max-yuan", "0", "--allow-unpriced"], batch((None,), "openai_image"), 0, True, 0),
        ):
            with self.subTest(args=args):
                self.cli("batch-confirm", ID, *args, replies=[record, dict(record, status="running")])
                self.assertEqual([(r.method, r.url.path) for r in self.calls], [("GET", B), ("POST", B + "/confirm")])
                self.assertEqual(self.body(), {"approved": True, "max_cents": cents,
                                               "allow_unpriced": unknown, "codex_quota": quota})

    def test_batch_confirm_rejects_stale_mismatched_or_excess_cost_without_post(self):
        for record, args in (
            (batch(), ["--max-yuan", "2.02"]), (batch((None,)), ["--max-yuan", "100"]),
            (batch((None, None), "codex_local", model="codex-image"), ["--max-yuan", "0", "--codex-quota", "1"]),
            (batch(), ["--max-yuan", "3", "--codex-quota", "1"]),
            (batch(status="running"), ["--max-yuan", "3"]),
            (batch(id="f" * 32), ["--max-yuan", "3"]),
            (batch(expires=time.time() - 1), ["--max-yuan", "3"]),
            (batch(total_cents=1), ["--max-yuan", "3"]),
            (batch(total_cents=True), ["--max-yuan", "3"]),
            (batch(provider="other"), ["--max-yuan", "3"]),
            (batch((0,), "comfyui"), ["--max-yuan", "3"]),
        ):
            with self.subTest(args=args, record=record):
                self.cli("batch-confirm", ID, *args, replies=[record], error=True)
                self.assertEqual([(r.method, r.url.path) for r in self.calls], [("GET", B)])
        for amount in ("NaN", "Inf", "-1", "0.005", "100000000.01", "1e2"):
            self.cli("batch-confirm", ID, "--max-yuan", amount, error=True)
            self.assertFalse(self.calls)
        self.cli("batch-confirm", ID, error=True)

    def test_duplicate_authorization_flags_and_shots_are_rejected_locally(self):
        for command in ("batch-confirm", "confirm"):
            self.cli(command, ID, "--max-yuan", "0", "--max-yuan", "99", error=True)
        self.cli("batch-confirm", ID, "--max-yuan", "0", "--codex-quota", "1", "--codex-quota", "2", error=True)
        self.cli("batch-preview", MODEL["id"], "--shot", "a", "--shot", "a", error=True)
        self.cli("batch-preview", MODEL["id"], "--shot", "", error=True)

    def test_batch_timeout_never_retries(self):
        result = self.cli("batch-confirm", ID, "--max-yuan", "3",
                          replies=[batch(), httpx.ReadTimeout("never-show")], error=True)
        self.assertIn("batch", result["error"])
        self.assertEqual([(r.method, r.url.path) for r in self.calls], [("GET", B), ("POST", B + "/confirm")])

    def test_continuity_and_quality(self):
        report = {"rev": 3, "shots": [], "issues": []}
        self.assertEqual(self.cli("-p", "film", "continuity", replies=[report]), report)
        self.assertEqual([(r.method, r.url.path) for r in self.calls], [("GET", "/api/p/film/continuity")])
        findings = {"asset": "movie", "findings": [{"kind": "black", "start": 0, "end": 0.5}]}
        self.assertEqual(self.cli("quality", "movie", replies=[findings]), findings)
        self.assertEqual(self.body(), {"asset": "movie"})
        self.cli("quality", "movie", "--black-seconds", "0.5", "--freeze-seconds", "2",
                 "--silence-seconds", "3", replies=[findings])
        self.assertEqual(self.body(), {"asset": "movie", "black_seconds": 0.5, "freeze_seconds": 2,
                                       "silence_seconds": 3})
        self.assertEqual([(r.method, r.url.path) for r in self.calls], [("POST", P + "/quality")])
        self.cli("quality", "movie", "--black-seconds", "nan", error=True)
        self.cli("quality", "movie", "--freeze-seconds", "61", error=True)
        self.cli("quality", "movie", "--silence-seconds", "0", error=True)
        busy = self.cli("quality", "movie", replies=[httpx.Response(409, json={"detail": "正在审片"})], error=True)
        self.assertIn("正在审片", busy["error"])

    def test_mix_source_upload_save_and_render(self):
        source = self.folder / "旁白.wav"
        source.write_bytes(b"local voice")
        self.cli("mix-upload", str(source), replies=[{"id": "voice"}])
        self.assertEqual((self.calls[0].method, self.calls[0].url.path), ("POST", P + "/mix/sources"))
        self.assertIn(b'name="file"', self.calls[0].content)
        self.assertIn(b"local voice", self.calls[0].content)
        self.cli("mix-sources", replies=[{"sources": []}])
        self.assertEqual((self.calls[0].method, self.calls[0].url.path), ("GET", P + "/mix/sources"))
        value = {"video": "v", "tracks": [{"id": "track", "asset": "voice", "start": 0, "end": 3,
                                            "offset": 2, "gain_db": -4.5, "fade_in": 0.3, "fade_out": 0.5}]}
        self.cli("mix-set", "--rev", "0", "--file", "-", stdin=json.dumps(value).encode(), replies=[{"rev": 1}])
        self.assertEqual(self.body(), {"rev": 0, "value": value})
        self.assertEqual([(r.method, r.url.path) for r in self.calls], [("POST", P + "/mix")])
        mix = {"rev": 1, "value": value}
        self.assertEqual(self.cli("mix", replies=[mix]), mix)
        self.cli("mix-render", "试剪", replies=[mix, {"id": "output"}])
        self.assertEqual(self.body(), {"rev": 1, "name": "试剪"})
        self.assertEqual([(r.method, r.url.path) for r in self.calls], [("GET", P + "/mix"), ("POST", P + "/mix/render")])
        self.cli("mix-render", "指定稿", "--rev", "2", replies=[{"id": "output"}])
        self.assertEqual(self.body(), {"rev": 2, "name": "指定稿"})
        self.assertEqual(len(self.calls), 1)

    def test_mix_invalid_document_or_conflict_never_overwrites(self):
        for value in ('[]', '{"video":"v","tracks":{}}', '{"video":"v","original_db":NaN}', '{"rev":0,"value":{}}'):
            self.cli("mix-set", "--rev", "0", "--text", value, error=True)
            self.assertFalse(self.calls)
        self.cli("mix-set", "--rev", "4", "--text", '{"video":"v"}', replies=[httpx.Response(409)], error=True)
        self.assertEqual(len(self.calls), 1)
        self.cli("mix-render", "试剪", replies=[{"rev": 0, "value": None}], error=True)
        self.assertEqual([r.method for r in self.calls], ["GET"])
