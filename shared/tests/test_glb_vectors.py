"""Loads every file in shared/glb/vectors/ and checks it against shared/glb/vectors.schema.json,
plus what a schema can't say: indices in range, a node tree, unique node names, unit quaternions,
and expected values that are consistent with the provisional normalizer's rules."""

from __future__ import annotations

import json
import math
import unittest
from pathlib import Path
from typing import Any

import jsonschema

GLB = Path(__file__).resolve().parents[1] / "glb"
SCHEMA = GLB / "vectors.schema.json"
VECTORS = GLB / "vectors"


def load(path: Path) -> Any:
    with path.open(encoding="utf-8") as f:
        return json.load(f)


class GlbVectorTests(unittest.TestCase):
    def setUp(self) -> None:
        schema = load(SCHEMA)
        jsonschema.Draft202012Validator.check_schema(schema)
        self.validator = jsonschema.Draft202012Validator(schema)
        self.files = sorted(VECTORS.glob("*.json"))

    def test_has_vectors(self) -> None:
        self.assertTrue(self.files, "no vectors in shared/glb/vectors/")
        self.assertIn("rotated.json", {f.name for f in self.files})

    def test_schema(self) -> None:
        for f in self.files:
            errors = [
                f"{'/'.join(map(str, e.absolute_path))}: {e.message}" for e in self.validator.iter_errors(load(f))
            ]
            self.assertEqual(errors, [], f.name)

    def test_up_axis_vectors_cover_every_choice(self) -> None:
        """The booth's Up axis control offers every value the schema allows; each needs a case."""
        choices = set(load(SCHEMA)["$defs"]["case"]["properties"]["upAxis"]["enum"])
        doc = load(VECTORS / "up_axis.json")
        self.assertEqual({c.get("upAxis", "auto") for c in doc["cases"]}, choices)
        # auto is Z up (Onshape with "Y axis up" off) unless the box shows a Y-up export (ADR
        # 0008): every auto case says which it picked, and where a twin exists, matches it.
        by_up = {c["upAxis"]: c for c in doc["cases"] if c["name"].startswith("nested wedge")}
        self.assertEqual(set(by_up), choices - {"auto"})

        def strip(e: dict[str, Any]) -> dict[str, Any]:
            return {k: v for k, v in e.items() if k != "upAxisUsed"}

        def same(a: dict[str, Any], b: dict[str, Any]) -> None:
            self.assertEqual(strip(a["expected"]), strip(b["expected"]))

        for c in doc["cases"]:
            if c.get("upAxis", "auto") == "auto":
                self.assertIn(c["expected"].get("upAxisUsed"), {"+Y", "+Z"}, c["name"])
        boards = {c["upAxis"]: c for c in doc["cases"] if c["name"].startswith("Skadis")}
        self.assertEqual(set(boards), {"+Y", "auto", "+Z"})
        same(boards["auto"], boards["+Z"])
        boxes = {c["upAxis"]: c for c in doc["cases"] if c["name"].startswith("walnut-box-like")}
        self.assertEqual(set(boxes), {"auto", "+Y"})
        self.assertEqual(boxes["auto"]["expected"]["upAxisUsed"], "+Y")
        same(boxes["auto"], boxes["+Y"])
        # Y up puts the pull on top: the 130 mm side is the height.
        self.assertAlmostEqual(boxes["auto"]["expected"]["bboxMax"][2], 0.130175, places=6)
        # Z up stands the board up: its tallest side becomes the height. +Y lays it flat.
        self.assertAlmostEqual(boards["+Z"]["expected"]["bboxMax"][2], 0.561975, places=6)
        self.assertAlmostEqual(boards["+Y"]["expected"]["bboxMax"][2], 0.005, places=6)

    def test_schema_rejects_bad_files(self) -> None:
        good = load(VECTORS / "basic.json")
        bad_rotation = json.loads(json.dumps(good))
        bad_rotation["cases"][0]["nodes"][0]["rotation"] = [0, 0, 1]
        missing_expected = json.loads(json.dumps(good))
        del missing_expected["cases"][0]["expected"]["radius"]
        two_points = json.loads(json.dumps(good))
        two_points["cases"][0]["meshes"][0]["positions"] = [[0, 0, 0], [1, 1, 1]]
        bad_up = json.loads(json.dumps(good))
        bad_up["cases"][0]["upAxis"] = "Z"
        for doc in (bad_rotation, missing_expected, two_points, bad_up, {**good, "kind": "resolve"}):
            self.assertFalse(self.validator.is_valid(doc))

    def test_structure(self) -> None:
        names = set()
        for f in self.files:
            doc = load(f)
            for case in doc["cases"]:
                where = f"{f.name}: {case['name']}"
                self.assertNotIn(case["name"], names, f"duplicate case name {where}")
                names.add(case["name"])
                nodes = case["nodes"]
                n = len(nodes)
                node_names = [node["name"] for node in nodes]
                # Blender names objects after nodes; the vertex checks look them up by name.
                self.assertEqual(len(node_names), len(set(node_names)), where)
                parents: dict[int, int] = {}
                for i, node in enumerate(nodes):
                    if "mesh" in node:
                        self.assertLess(node["mesh"], len(case["meshes"]), where)
                    if "rotation" in node:
                        self.assertAlmostEqual(math.hypot(*node["rotation"]), 1.0, places=9, msg=where)
                    for c in node.get("children", []):
                        self.assertLess(c, n, where)
                        self.assertNotIn(c, parents, f"node {c} has two parents in {where}")
                        self.assertNotEqual(c, i, where)
                        parents[c] = i
                for r in case["scene"]:
                    self.assertLess(r, n, where)
                    self.assertNotIn(r, parents, f"scene root {r} is also a child in {where}")
                # Every node reachable from the scene exactly once (a tree, no cycles).
                seen: list[int] = []
                stack = list(case["scene"])
                while stack:
                    i = stack.pop()
                    self.assertNotIn(i, seen, where)
                    seen.append(i)
                    stack.extend(nodes[i].get("children", []))
                self.assertEqual(sorted(seen), list(range(n)), f"unreachable nodes in {where}")
                self.assertTrue(any("mesh" in nodes[i] for i in seen), where)
                for v in case["expected"].get("vertices", []):
                    self.assertIn(v["node"], node_names, where)
                    node = nodes[node_names.index(v["node"])]
                    self.assertIn("mesh", node, where)
                    self.assertLess(v["index"], len(case["meshes"][node["mesh"]]["positions"]), where)

    def test_expected_follow_the_provisional_rules(self) -> None:
        for f in self.files:
            doc = load(f)
            self.assertEqual(doc["rules"], {"upAxis": "Z", "metersPerUnit": 1}, f.name)
            tol = doc["tolerance"]
            for case in doc["cases"]:
                e = case["expected"]
                where = f"{f.name}: {case['name']}"
                lo, hi = e["bboxMin"], e["bboxMax"]
                # Centered on x and y, floor at z = 0.
                self.assertAlmostEqual(lo[0] + hi[0], 0.0, delta=tol, msg=where)
                self.assertAlmostEqual(lo[1] + hi[1], 0.0, delta=tol, msg=where)
                self.assertAlmostEqual(lo[2], 0.0, delta=tol, msg=where)
                self.assertTrue(all(lo[i] <= hi[i] for i in range(3)), where)
                for i in range(3):
                    self.assertAlmostEqual(e["center"][i], (lo[i] + hi[i]) / 2, delta=tol, msg=where)
                diag = math.dist(lo, hi)
                self.assertAlmostEqual(e["radius"], diag / 2, delta=tol, msg=where)
                for v in e.get("vertices", []):
                    self.assertTrue(all(lo[i] - tol <= v["at"][i] <= hi[i] + tol for i in range(3)), where)
                if "naiveBboxMin" in e:
                    naive = (e["naiveBboxMin"], e["naiveBboxMax"])
                    # The naive box contains the true one and is larger on some side.
                    self.assertTrue(all(naive[0][i] <= lo[i] + tol and naive[1][i] >= hi[i] - tol for i in range(3)))
                    self.assertTrue(
                        any(abs(naive[0][i] - lo[i]) > tol or abs(naive[1][i] - hi[i]) > tol for i in range(3))
                    )
        rotated = load(VECTORS / "rotated.json")
        self.assertTrue(
            all("naiveBboxMin" in c["expected"] for c in rotated["cases"]),
            "every rotated case must tell the boxes apart",
        )


if __name__ == "__main__":
    unittest.main()
