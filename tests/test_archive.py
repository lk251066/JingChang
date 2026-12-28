"""Round trips and rejection paths use disposable projects and synthetic media only."""

import hashlib
import json
from pathlib import Path
import socket
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4
import zipfile

from PIL import Image

from server import archive, logbook, store as s


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.multiple(s, BASE=root, DATA=root, SOURCE=root / "projects",
                                         CACHE=root / "cache", DB=root / "test.sqlite"))
        network = self.enterContext(patch.object(socket.socket, "connect", side_effect=AssertionError("offline")))
        self.addCleanup(network.assert_not_called)
        s.init()
        logbook.init()
        self.pid = s.uid()
        self.project = root / "projects" / self.pid
        self.project.mkdir(parents=True)
        with s.db() as db:
            db.execute("insert into projects values(?,?,?)", (self.pid, "晴空", 123))
        self.image = self.project / "private-source-name.png"
        Image.new("RGB", (64, 48), "teal").save(self.image)
        self.aid = s.add_file(self.pid, self.image, "天空", "场景", "本地导入")["id"]

    def bundle(self):
        path = archive.create(self.pid)
        with zipfile.ZipFile(path) as src:
            return {k: src.read(k) for k in src.namelist()}

    def invalid(self, entries, *, compression=zipfile.ZIP_STORED, duplicate=False):
        original = self.image.read_bytes()
        before = logbook.revision()
        folders = set(self.project.parent.iterdir())
        path = s.DATA / "incoming.zip"
        with zipfile.ZipFile(path, "w", compression) as out:
            for key, value in entries.items():
                out.writestr(key, value)
            if duplicate:
                with self.assertWarns(UserWarning):
                    out.writestr("manifest.json", entries["manifest.json"])
        with self.assertRaises(ValueError) as error:
            archive.restore(path)
        self.assertNotIn(str(s.DATA), str(error.exception))
        self.assertEqual(logbook.revision(), before)
        self.assertEqual(set(self.project.parent.iterdir()), folders)
        self.assertEqual(self.image.read_bytes(), original)
        self.assertTrue(path.is_file())

    @staticmethod
    def replace_manifest(entries, data):
        raw = s.js(data).encode()
        return {**entries, "manifest.json": raw, "manifest.sha256": hashlib.sha256(raw).hexdigest().encode()}

    def test_independent_copies_keep_media_and_remap_all_references(self):
        jid = s.uid()
        tasks = s.DATA / "tasks" / jid
        tasks.mkdir(parents=True)
        movie = tasks / "provider-private.mp4"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        "color=c=blue:s=96x64:r=24:d=1", "-c:v", "libx264", str(movie)],
                       check=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        alt = self.project / "other.mp4"
        alt.write_bytes(movie.read_bytes())
        clip = s.add_file(self.pid, movie, "主片", "生成", "本地模型", 0.25, jid + "-0", 2)["id"]
        other = s.add_file(self.pid, alt, "候选", "导入", aid="variant-A-1")["id"]
        key = "review-" + "-".join(sorted([clip, other]))
        card = dict(id="shot1", kind="shot", title="天光", text="白云掠过", seconds=1, position={"x": -15, "y": 0},
                    first=self.aid, last=self.aid, references=[dict(kind="location", assetId=self.aid)],
                    scene="外景", dialogue="看天。", private_url="https://private.invalid")
        note = dict(id="note", kind="note", title="", text="注意调色", seconds=0, position={"x": 10, "y": 12})
        board = dict(active="shot1", viewport=dict(x=0, y=-20, zoom=1.1),
                     graph=dict(cards=[card, note], links=[dict(id="shot1>note", source="shot1", target="note")]))
        docs = {"board": board, "cut": [dict(asset=clip, start=0, end=0.5), dict(asset=other, start=0.2, end=0.7),
                                        dict(asset=clip, start=17/24, end=1)],
                key: [dict(id=str(uuid4()), time=0.25, text="处理高光", shot="01", status="resolved", asset=clip),
                      dict(id=str(uuid4()), time=13/24, text="调整节奏", shot="02", status="open", asset=other),
                      dict(id=str(uuid4()), time=0.75, text="保留", shot="", status="open", asset="")],
                "review-" + clip: [dict(id="m2", time=0.3, text="注意饱和度")]}
        with s.db() as db:
            db.execute("insert into prefs values ('api_key','never-copy-me')")
            db.execute("insert into jobs(id,project,status,receipt,price,spec) values(?,?,?,?,?,?)",
                       (jid, self.pid, "completed", "private-receipt", 99.99, "private-order"))
            db.execute("insert into prompts values(?,?,?,?,?,?)", (self.pid, "p1", "多云", "山间/云海", "背景", 1))
            db.executemany("insert into docs values(?,?,?,?)", ((self.pid, k, s.js(v), 3) for k, v in docs.items()))
        logbook.emit(self.pid, "Codex", "生成", "试拍", f"导入成功 {jid}\nhttps://private.invalid/sign?token=abc",
                     [self.aid], [clip], "白云掠过", {"模型": "本地", "token": "do-not-copy", "预估费用": "99.99"},
                     job=jid, when=10)
        logbook.emit(self.pid, "手动", "审片", "取舍", "保留\nBearer bearer-secret", [clip, other],
                     params={"文档": key}, when=11)
        logbook.emit(self.pid, "系统", "剪辑", "成片", text=f"{clip}  0 – 0.5 秒", params={"片段 1": f"{other}  0.2 – 0.7 秒"}, when=12)
        path = archive.create(self.pid)
        with zipfile.ZipFile(path) as src:
            raw = src.read("manifest.json")
            self.assertEqual(hashlib.sha256(raw).hexdigest(), src.read("manifest.sha256").decode())
            self.assertEqual(len(src.namelist()), 5)
            for token in [str(s.DATA), self.pid, self.aid, jid, "variant-A-1", "provider-private", "private-source",
                          "private.invalid", "never-copy-me", "do-not-copy", "bearer-secret", "private-receipt",
                          "private-order", "99.99", '"job"', '"path"', '"private_url"']:
                self.assertNotIn(token.encode(), raw)
        first, second = archive.restore(path), archive.restore(path)
        self.assertEqual(len({first["id"], second["id"], self.pid}), 3)
        self.assertEqual(first, s.project(first["id"]))
        self.assertEqual(first["name"], "晴空（副本）")
        pid = first["id"]
        restored = {a["name"]: a["id"] for a in s.list_assets(pid)}
        self.assertTrue(set(restored.values()).isdisjoint(a["id"] for a in s.list_assets(second["id"])))
        for name, original in (("主片", movie), ("候选", alt), ("天空", self.image)):
            file = Path(s.asset(restored[name], pid)["path"])
            self.assertTrue(file.is_relative_to(s.DATA / "projects" / pid))
            self.assertEqual(file.read_bytes(), original.read_bytes())
        self.assertEqual(s.asset(restored["主片"], pid)["focus"], 0.25)
        self.assertEqual(s.one("select text from prompts where project=?", pid)["text"], "山间/云海")
        self.assertEqual(s.all_rows("select * from jobs where project=?", pid), [])
        self.assertEqual(len(s.all_rows("select * from prefs")), 1)
        new_key = "review-" + "-".join(sorted([restored["主片"], restored["候选"]]))
        saved = {r["key"]: json.loads(r["value"]) for r in s.all_rows("select * from docs where project=? and rev=3", pid)}
        card.pop("private_url")
        card.update(first=restored["天空"], last=restored["天空"], references=[dict(kind="location", assetId=restored["天空"])])
        self.assertEqual(saved["board"], board)
        self.assertEqual(saved["review-" + restored["主片"]], docs["review-" + clip])
        self.assertEqual(saved[new_key], [dict(docs[key][0], asset=restored["主片"]),
                                          dict(docs[key][1], asset=restored["候选"]), docs[key][2]])
        self.assertEqual(saved["cut"], [dict(c, asset=restored["主片" if c["asset"] == clip else "候选"])
                                         for c in docs["cut"]])
        edit, review, event = logbook.list_events(pid)
        self.assertEqual((event["actor"], event["created"], event["text"]), ("Codex", 10, "白云掠过"))
        self.assertEqual((event["inputs"], event["outputs"]), ([restored["天空"]], [restored["主片"]]))
        self.assertEqual((event["job"], event["params"]), ("", {"模型": "本地"}))
        self.assertEqual(review["params"]["文档"], new_key)
        self.assertIn(restored["主片"], edit["text"])
        self.assertIn(restored["候选"], edit["params"]["片段 1"])
        self.assertEqual(s.asset(clip, self.pid)["path"], str(movie))
        # Exporting a restored project must not depend on the old order, job or receipt.
        next_pid = archive.restore(archive.create(pid))["id"]
        next_assets = {a["name"]: a["id"] for a in s.list_assets(next_pid)}
        next_pair = "review-" + "-".join(sorted([next_assets["主片"], next_assets["候选"]]))
        next_docs = {r["key"]: json.loads(r["value"]) for r in s.all_rows(
            "select * from docs where project=?", next_pid)}
        self.assertEqual([n["asset"] for n in next_docs[next_pair]], [next_assets["主片"], next_assets["候选"], ""])
        self.assertEqual([c["asset"] for c in next_docs["cut"]], [next_assets[n] for n in ("主片", "候选", "主片")])
        self.assertEqual(logbook.list_events(next_pid)[1]["params"]["文档"], next_pair)

    def test_browser_edge_selection_continuity_and_saved_prompt_elements(self):
        # Board.tsx can publish after a reorder with a selected edge. Link IDs from
        # makeLink() are local to the graph, even when the numeric shot order changes.
        ids = [str(uuid4()) for _ in range(3)]
        links = [dict(id=a + ">" + b, source=a, target=b) for a, b in zip(ids, ids[1:])]
        for name in ("演员", "怀表"):
            file = self.project / (s.uid() + ".png")
            file.write_bytes(self.image.read_bytes())
            s.add_file(self.pid, file, name, "参考图")

        def board_for(pid):
            media = {a["name"]: a["id"] for a in s.list_assets(pid)}
            refs = [dict(kind=key, assetId=media[name]) for key, name in (
                ("character", "演员"), ("location", "天空"), ("prop", "怀表"))]
            shots = [dict(id=key, kind="shot", title=f"镜头 {i+1}", text="回头望向天边。",
                          seconds=3, scene="INT./EXT. 天台", dialogue="小林：等我。", references=refs,
                          position={"x": i * 350, "y": -19.25}) for i, key in enumerate(ids)]
            shots[0].update(first=media["演员"], last=media["怀表"])
            shots[1].update(first=media["怀表"], last=media["天空"])
            shots[2].update(first=media["天空"])
            shots.reverse()
            return dict(graph=dict(cards=shots, links=links), active=links[1]["id"],
                        viewport=dict(x=-152.3, y=19.5, zoom=0.82))

        prompts = [("小林", "银灰色外套", "角色"), ("道具镜头", "{{景别}}。{{角色}}拿起怀表。\n\n避免闪烁", "图生视频")]
        original = board_for(self.pid)
        with s.db() as db:
            db.execute("insert into docs values(?,?,?,?)", (self.pid, "board", s.js(original), 5))
            db.executemany("insert into prompts values(?,?,?,?,?,?)",
                           ((self.pid, str(uuid4()), *p, i) for i, p in enumerate(prompts)))
        pid = self.pid
        for _ in range(2):
            pid = archive.restore(archive.create(pid))["id"]
            doc = s.one("select value from docs where project=? and key='board' and rev=5", pid)
            self.assertEqual(json.loads(doc["value"]), board_for(pid))
            saved = s.all_rows("select title,text,category from prompts where project=? order by updated", pid)
            self.assertEqual([tuple(p.values()) for p in saved], prompts)

    def test_chunked_transfer_to_another_data_directory(self):
        image = self.project / "large.png"
        Image.new("RGB", (1024, 512), "blue").save(image, compress_level=0)
        self.assertGreater(image.stat().st_size, archive._CHUNK)
        s.add_file(self.pid, image, "大图", "场景")
        body = "江面映出月光。" * 5000
        with s.db() as db:
            db.executemany("insert into prompts values(?,?,?,?,?,?)",
                           ((self.pid, str(i), "运镜", body, "画面", 123) for i in range(11)))
        path = archive.create(self.pid)
        with zipfile.ZipFile(path) as src:
            self.assertGreater(src.getinfo("manifest.json").file_size, archive._CHUNK)
        root = s.DATA / "second-install"
        with patch.multiple(s, BASE=root, DATA=root, SOURCE=root / "projects",
                            CACHE=root / "cache", DB=root / "new.sqlite"):
            s.init()
            logbook.init()
            new_pid = archive.restore(path)["id"]
            restored = s.one("select path from assets where name=? and project=?", "大图", new_pid)
            self.assertTrue(Path(restored["path"]).is_relative_to(root))
            self.assertEqual(Path(restored["path"]).read_bytes(), image.read_bytes())
            prompts = s.all_rows("select text from prompts where project=?", new_pid)
            self.assertEqual([p["text"] for p in prompts], [body] * 11)

    def test_text_redaction_and_empty_project(self):
        logbook.emit(self.pid, "Codex", "设定", "人物", "\n".join([
            "保留这句。", "路径 D:\\unpublished frames\\source.png", "/home/user/private.txt",
            "sk-private-token", "api_key: fake-personal-key", "file:///private.txt", "签名 https://private.invalid",
            r"\\private-server\share\source", "secret=private-key", "Authorization: Basic dGVzdA=="]))
        raw = self.bundle()["manifest.json"].decode()
        self.assertIn("保留这句", raw)
        for token in ("private", "unpublished", "source.png", "personal-key", "dGVzdA"):
            self.assertNotIn(token, raw)
        with s.db() as db:
            db.execute("insert into projects values('empty','空白',1)")
        result = archive.restore(archive.create("empty"))
        self.assertEqual(s.list_assets(result["id"]), [])

    def test_rejects_noncanonical_entries_links_and_bombs(self):
        entries = self.bundle()
        for name in ("../escape", "media/../../escape", "C:/escape", "/root/escape", r"..\escape",
                     "media/M000000.png", "media/m000000.png:extra", "nested.zip"):
            with self.subTest(name=name):
                self.invalid({**entries, name: b"bad"})
        self.assertFalse((s.DATA / "escape").exists())
        self.invalid(entries, duplicate=True)
        link = zipfile.ZipInfo("media/m000000.png")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        self.invalid({link if k == link.filename else k: v for k, v in entries.items()})
        self.invalid(entries, compression=zipfile.ZIP_DEFLATED)
        with patch.object(archive, "_MAX_ASSETS", 0):
            self.invalid(entries)
        with patch.object(archive, "_MAX_JSON", 10):
            self.invalid(entries)
        with patch.object(archive, "_CHUNK", 64):  # Even the initial ZIP directory read is bounded.
            self.invalid(entries)
        with patch.object(archive, "_MAX_IMAGE", 50):
            self.invalid(entries)
        with patch.object(archive, "MAX_ARCHIVE_BYTES", 40):
            self.invalid(entries)

    def test_rejects_damage_invalid_media_and_foreign_references(self):
        entries = self.bundle()
        name = "media/m000000.png"
        self.invalid({**entries, "manifest.json": entries["manifest.json"] + b" "})
        self.invalid({k: v for k, v in entries.items() if k != name})
        broken = b"X" + entries[name][1:]
        self.invalid({**entries, name: broken})
        data = json.loads(entries["manifest.json"])
        data["assets"][0]["sha256"] = hashlib.sha256(broken).hexdigest()
        self.invalid(self.replace_manifest({**entries, name: broken}, data))
        data = json.loads(entries["manifest.json"])
        self.invalid(self.replace_manifest(entries, dict(data, jobs=[{"approved": True}])))
        self.invalid(self.replace_manifest(entries, dict(data, version=2)))
        for key, value in (("cut", [{"asset": self.aid, "start": 0, "end": 1}]),
                           ("review-" + self.aid, []), ("unknown", [])):
            self.invalid(self.replace_manifest(entries, dict(data, documents={key: dict(rev=1, value=value)})))
        data["assets"][0]["ext"] = "/../../outside"
        self.invalid(self.replace_manifest(entries, data))

    def test_rollback_and_directory_collision_leave_original_intact(self):
        logbook.emit(self.pid, "手动", "设定", "试镜", outputs=[self.aid])
        entries = self.bundle()
        data = json.loads(entries["manifest.json"])
        data["events"][0]["outputs"] = [self.aid]  # IDs in the host DB cannot be referenced by a bundle.
        self.invalid(self.replace_manifest(entries, data))
        with patch.object(logbook, "emit", side_effect=ValueError("simulated transaction failure")):
            self.invalid(entries)
        with patch.object(s, "uid", return_value=self.pid):
            self.invalid(entries)
        self.assertEqual(len(logbook.list_events(self.pid)), 1)

    def test_export_only_reads_owned_files_and_cleans_incomplete_zip(self):
        another = self.project.parent / "other"
        another.mkdir()
        file = another / "hidden.png"
        file.write_bytes(self.image.read_bytes())
        s.add_file(self.pid, file, "越界素材", "测试")
        with self.assertRaises(ValueError):
            archive.create(self.pid)
        self.assertEqual(list(s.DATA.glob("*.zip")), [])
        self.assertEqual(file.read_bytes(), self.image.read_bytes())
