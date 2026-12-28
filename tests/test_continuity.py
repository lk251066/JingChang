"""Exercise the read-only continuity route against an isolated project database."""

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from server import continuity, store


def shot(sid, scene="车站", refs=(), **fields):
    return dict(id=sid, kind="shot", scene=scene, text="未公开内容",
                references=[dict(kind=kind, assetId=aid) for kind, aid in refs], **fields)


class ContinuityTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        data = self.root / "sandbox"
        self.enterContext(patch.multiple(store, DATA=data, DB=data / "test.sqlite", CACHE=data / "cache"))
        store.init()
        with store.db() as db:
            db.execute("create table docs(project text,key text,value text,rev integer)")
        app = FastAPI()
        app.include_router(continuity.router)
        self.client = self.enterContext(TestClient(app))

    def asset(self, aid, project="default", kind="image", missing=False, outside=False):
        path = (self.root if outside else store.DATA) / (aid + ".jpg")
        if not missing:
            path.write_bytes(b"never decoded")
        with store.db() as db:
            db.execute("insert into assets(id,project,kind,path) values(?,?,?,?)",
                       (aid, project, kind, str(path)))

    def report(self, *cards):
        if cards:
            board = dict(graph=dict(cards=cards, links=[dict(source="3", target="1")]))
            with store.db() as db:
                db.execute("insert into docs values('default','board',?,7)", (json.dumps(board),))
        before = store.all_rows("select * from docs")
        result = self.client.get("/api/p/default/continuity")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(before, store.all_rows("select * from docs"))
        self.assertNotIn(str(self.root), str(result.json()))
        self.assertNotIn("未公开内容", str(result.json()))
        return result.json()

    def test_empty_project(self):
        self.assertEqual(self.report(), dict(rev=0, shots=[], issues=[], unavailable=[]))

    def test_gap_by_exact_role_and_asset_ignores_notes_and_links(self):
        self.asset("a")
        self.asset("b")
        refs = [("character", "a"), ("location", "a"), ("prop", "b")]
        report = self.report(shot("1", refs=refs), {"kind": "note", "id": "n"},
                             shot("2", refs=[("location", "a"), ("character", "b")]), shot("3", refs=refs))
        self.assertEqual(report["rev"], 7)
        self.assertEqual([s["id"] for s in report["shots"]], ["1", "2", "3"])
        self.assertEqual([(i["kind"], i["assetId"]) for i in report["issues"]],
                         [("character", "a"), ("prop", "b")])
        for issue in report["issues"]:
            self.assertEqual((issue["code"], issue["shotId"], issue["order"]), ("reference_gap", "2", 2))
            self.assertEqual(issue["relatedIds"], ["1", "3"])

    def test_frame_boundaries(self):
        self.asset("a")
        self.asset("b")
        report = self.report(shot("1", last="a"), shot("2", first="b", last="b"),
                             shot("3"), shot("4", first="a", last="b"), shot("5", first="b"))
        self.assertEqual([(i["code"], i["shotId"], i["frame"]) for i in report["issues"]],
                         [("frame_mismatch", "2", "first"), ("frame_gap", "3", "first"),
                          ("frame_gap", "3", "last")])

    def test_scene_changes_and_absent_scene(self):
        self.asset("a")
        refs = [("character", "a")]
        report = self.report(shot("1", refs=refs, last="a"), shot("2", "家里"), shot("3", refs=refs),
                             shot("4", "", refs), shot("5", ""), shot("6", "", refs))
        self.assertEqual(report["issues"], [])

    def test_unavailable_files_and_foreign_assets(self):
        self.asset("a", missing=True)
        self.asset("b", project="another")
        self.asset("c", kind="video")
        self.asset("d", outside=True)
        self.asset("unused", missing=True)
        report = self.report(shot("1", first="a", last="b", refs=[("prop", "c"), ("character", "d")]),
                             shot("2", first="e"))
        self.assertEqual(report["unavailable"], list("abcde"))
        self.assertCountEqual([i["code"] for i in report["issues"]], ["missing_reference"] * 2 + ["missing_frame"] * 3)

    def test_bad_card_does_not_report_a_clean_board(self):
        with self.assertRaises(ValueError):
            continuity._shots({"graph": {"cards": [shot("1", refs=[("unknown", "a")])]}})
