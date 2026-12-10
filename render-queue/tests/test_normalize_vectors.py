"""Runs shared/glb/vectors/ against the normalizer math in blender/render_job.py, without Blender.

Blender's glTF importer turns glTF's Y-up data into Z-up by conjugating every node matrix with the
axis change C, (x, y, z) -> (x, -z, y), and converting vertex positions with C. This test builds
the same matrices, so render_job's pure functions see what they see inside Blender. A case's
`upAxis` (the student's override) turns the imported scene by render_job.up_matrix first, as
import_and_normalize does; for auto, by the axis render_job.resolve_up_axis picks from the box. The booth runs
the same vectors in booth/src/glb/normalize.test.ts; tests/test_real_blender.py runs them through
the real importer.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest
from test_render_job_math import rj

VECTORS = Path(__file__).resolve().parents[2] / "shared" / "glb" / "vectors"
FILES = sorted(VECTORS.glob("*.json"))

Mat = list[list[float]]
C: Mat = [[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0]]  # glTF Y up -> Z up
C_INV: Mat = [[1, 0, 0, 0], [0, 0, 1, 0], [0, -1, 0, 0]]


def mul(a: Mat, b: Mat) -> Mat:
    out = []
    for i in range(3):
        row = [sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)]
        row.append(sum(a[i][k] * b[k][3] for k in range(3)) + a[i][3])
        out.append(row)
    return out


def apply(m: Mat, p: list[float]) -> list[float]:
    return [m[i][0] * p[0] + m[i][1] * p[1] + m[i][2] * p[2] + m[i][3] for i in range(3)]


def trs(node: dict[str, Any]) -> Mat:
    """glTF node matrix T * R * S."""
    t = node.get("translation", [0.0, 0.0, 0.0])
    x, y, z, w = node.get("rotation", [0.0, 0.0, 0.0, 1.0])
    s = node.get("scale", [1.0, 1.0, 1.0])
    r = [
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ]
    return [[r[i][0] * s[0], r[i][1] * s[1], r[i][2] * s[2], t[i]] for i in range(3)]


class ImportedMesh:
    """A mesh object as Blender's importer leaves it: Z-up local vertices and matrix_world."""

    def __init__(self, node: str, matrix_world: Mat, local: list[list[float]]):
        self.node = node
        self.matrix_world = matrix_world
        self.local = local
        self.flat = [c for p in local for c in p]
        self.local_box = rj.bbox(local)  # what obj.bound_box spans


def import_case(case: dict[str, Any]) -> list[ImportedMesh]:
    """The scene as import_and_normalize leaves it before the floor rule: imported, then turned.
    For auto, the turn is resolve_up_axis's pick from the box of the scene as imported."""
    return import_turned(case, used_up_axis(case))


def used_up_axis(case: dict[str, Any]) -> str:
    up = case.get("upAxis", "auto")
    return str(rj.resolve_up_axis(up, mesh_box(import_turned(case, "+Y")) if up == "auto" else None))


def mesh_box(meshes: list[ImportedMesh]) -> tuple[list[float], list[float]]:
    box = rj.empty_box()
    for m in meshes:
        box = rj.union_box(box, rj.mesh_world_box(m.matrix_world, m.local_box, lambda m=m: m.flat))
    return box


def import_turned(case: dict[str, Any], up: str) -> list[ImportedMesh]:
    out: list[ImportedMesh] = []
    # The scene's parent: the up-axis turn (identity for +Y, which the importer already did), as
    # import_and_normalize applies it.
    ident: Mat = [[float(c) for c in row] + [0.0] for row in rj.up_matrix(up)]

    def walk(i: int, parent: Mat) -> None:
        node = case["nodes"][i]
        world = mul(parent, mul(C, mul(trs(node), C_INV)))
        if "mesh" in node:
            local = [apply(C, [float(c) for c in p]) for p in case["meshes"][node["mesh"]]["positions"]]
            out.append(ImportedMesh(node["name"], world, local))
        for child in node.get("children", []):
            walk(child, world)

    for root in case["scene"]:
        walk(root, ident)
    return out


def normalize(meshes: list[ImportedMesh]) -> dict[str, Any]:
    frame: dict[str, Any] = rj.normalize_frame(*mesh_box(meshes))
    return frame


def cases() -> list[Any]:
    out = []
    for f in FILES:
        doc = json.loads(f.read_text(encoding="utf-8"))
        out += [pytest.param(doc, c, id=f"{f.stem}: {c['name']}") for c in doc["cases"]]
    return out


def test_vectors_exist() -> None:
    assert FILES, "no normalizer vectors in shared/glb/vectors/"


@pytest.mark.parametrize("doc,case", cases())
def test_normalize_vector(doc: dict[str, Any], case: dict[str, Any]) -> None:
    tol = doc["tolerance"]
    exp = case["expected"]
    assert doc["rules"] == {"upAxis": "Z", "metersPerUnit": 1}, "render_job implements only the provisional rules"
    meshes = import_case(case)
    frame = normalize(meshes)
    if "upAxisUsed" in exp:
        assert used_up_axis(case) == exp["upAxisUsed"]
    for key in ("translation", "bboxMin", "bboxMax", "center"):
        assert frame[key] == pytest.approx(exp[key], abs=tol), key
    assert frame["radius"] == pytest.approx(exp["radius"], abs=tol)

    t = frame["translation"]
    by_node = {m.node: m for m in meshes}
    for v in exp.get("vertices", []):
        m = by_node[v["node"]]
        at = [a + b for a, b in zip(apply(m.matrix_world, m.local[v["index"]]), t, strict=True)]
        assert at == pytest.approx(v["at"], abs=tol), v

    # The naive box (local box corners moved to world space) is what the old render_job computed.
    naive = rj.empty_box()
    for m in meshes:
        naive = rj.union_box(naive, rj.transform_box(m.matrix_world, *m.local_box))
    naive_min = [naive[0][i] + t[i] for i in range(3)]
    naive_max = [naive[1][i] + t[i] for i in range(3)]
    if "naiveBboxMin" in exp:
        assert naive_min == pytest.approx(exp["naiveBboxMin"], abs=tol)
        assert naive_max == pytest.approx(exp["naiveBboxMax"], abs=tol)
        assert naive_min != pytest.approx(exp["bboxMin"], abs=tol) or naive_max != pytest.approx(
            exp["bboxMax"], abs=tol
        )
    else:
        assert naive_min == pytest.approx(exp["bboxMin"], abs=tol)
        assert naive_max == pytest.approx(exp["bboxMax"], abs=tol)


@pytest.mark.parametrize("doc,case", cases())
def test_focus_frame_matches_booth(doc: dict[str, Any], case: dict[str, Any]) -> None:
    """The booth sends its DoF focusPoint in its normalized presets frame and frames the camera on
    its box's bounding sphere. With the same frame here, every vertex the booth could click gets the
    focus distance the expected values give (the booth's frame, from the same vectors)."""
    exp = case["expected"]
    frame = normalize(import_case(case))
    views = [
        {"id": "hero", "azimuthDeg": 35, "elevationDeg": 20, "focalLengthMm": 50, "margin": 0.08},
        {"id": "top", "azimuthDeg": 0, "elevationDeg": 90, "focalLengthMm": 50, "margin": 0.08},
    ]
    for v in exp.get("vertices", []):
        got = rj.view_focus_distances(frame["center"], frame["radius"], views, 1920, 1080, v["at"])
        want = rj.view_focus_distances(exp["center"], exp["radius"], views, 1920, 1080, v["at"])
        assert got == pytest.approx(want, abs=1e-5)


def test_axis_aligned() -> None:
    assert rj.axis_aligned([[2, 0, 0, 1], [0, 0, -3, 0], [0, 1, 0, 0]])
    s = math.sqrt(0.5)
    assert not rj.axis_aligned([[s, 0, s, 0], [0, 1, 0, 0], [-s, 0, s, 0]])
    # A 90 degree turn from a quaternion leaves ~1e-17 off-axis terms: still axis-aligned.
    assert rj.axis_aligned(trs({"rotation": [0, s, 0, s]}))


def test_rotated_mesh_reads_vertices_and_aligned_mesh_does_not() -> None:
    calls: list[int] = []

    def coords() -> list[float]:
        calls.append(1)
        return [0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0]

    local = ([0.0, 0.0, 0.0], [1.0, 1.0, 0.0])
    rj.mesh_world_box([[1, 0, 0, 0], [0, 2, 0, 0], [0, 0, 1, 0]], local, coords)
    assert calls == []
    s = math.sqrt(0.5)
    lo, hi = rj.mesh_world_box([[s, -s, 0, 0], [s, s, 0, 0], [0, 0, 1, 0]], local, coords)
    assert calls == [1]
    assert lo == pytest.approx([-s, 0, 0]) and hi == pytest.approx([s, s, 0])


def test_up_matrices_are_rotations() -> None:
    """Every override is a proper rotation (det +1, orthonormal): no mirrored models."""
    for up, m in rj.UP_MATRICES.items():
        det = (
            m[0][0] * (m[1][1] * m[2][2] - m[1][2] * m[2][1])
            - m[0][1] * (m[1][0] * m[2][2] - m[1][2] * m[2][0])
            + m[0][2] * (m[1][0] * m[2][1] - m[1][1] * m[2][0])
        )
        assert det == 1, up
        for i in range(3):
            for j in range(3):
                assert sum(m[i][k] * m[j][k] for k in range(3)) == (1 if i == j else 0), up


def test_up_matrix_turns_the_chosen_glb_axis_up() -> None:
    axes = {"+X": (1, 0, 0), "-X": (-1, 0, 0), "+Y": (0, 1, 0), "-Y": (0, -1, 0), "+Z": (0, 0, 1), "-Z": (0, 0, -1)}
    for up, a in {**axes, "auto": axes["+Z"]}.items():
        imported = apply(C, [float(c) for c in a])  # Blender's importer: glTF -> Z up
        m = rj.up_matrix(up)
        assert [sum(m[i][k] * imported[k] for k in range(3)) for i in range(3)] == [0, 0, 1], up


# World boxes (glTF frame, meters) of every real Onshape export on hand, from
# shared/glb/tools/inspect_glb.py: the fixtures' Medium files, the Skadis board (S1), and Bill's
# Walnut Box Test (2026-12-10), which rendered on its side under the old Z-up-only auto.
REAL_EXPORTS: dict[str, tuple[list[float], list[float], str]] = {
    "RK-01_medium_yup": ([0, 0, -0.04], [0.06, 0.03, 0], "+Y"),
    "RK-01_medium_zup": ([0, 0, 0], [0.06, 0.04, 0.03], "+Z"),
    "RK-03_medium_yup": ([0, 0, -0.06], [0.22, 0.05, 0], "+Y"),
    "RK-03_medium_zup": ([0, 0, 0], [0.22, 0.06, 0.05], "+Z"),
    "RK-04_asm_medium_yup": ([0, -0.0052, -0.15951], [0.224159, 0.03, 0], "+Y"),
    "RK-04_asm_medium_zup": ([0, 0, -0.0052], [0.224159, 0.15951, 0.03], "+Z"),
    "RK-04_ps_medium_yup": ([0, 0, -0.129998], [0.226596, 0.03, 0], "+Y"),
    "RK-04_ps_medium_zup": ([0, 0, 0], [0.226596, 0.129998, 0.03], "+Z"),
    "IKEA Skadis Board (Z up)": ([0, -0.005, 0], [0.36195, 0, 0.561975], "+Z"),
    "Walnut Box Test (Y up)": ([0, 0, -0.1016], [0.1016, 0.130175, 0], "+Y"),
    # RK-02 is built about the origin: nothing to detect, so both exports get the +Z fallback.
    "RK-02_medium_yup": ([-0.02, -0.02, -0.0199414], [0.44, 0.02, 0.0199414], "+Z"),
    "RK-02_medium_zup": ([-0.0199707, -0.0199414, -0.02], [0.44, 0.0199414, 0.02], "+Z"),
}


@pytest.mark.parametrize("name", REAL_EXPORTS)
def test_auto_up_axis_on_real_exports(name: str) -> None:
    lo, hi, want = REAL_EXPORTS[name]
    assert rj.auto_up_axis(lo, hi) == want


def test_auto_up_axis_reads_the_imported_box() -> None:
    """resolve_up_axis takes the box Blender's importer leaves, (x, -z, y) of glTF's."""
    lo, hi, _ = REAL_EXPORTS["Walnut Box Test (Y up)"]
    imported = ([lo[0], -hi[2], lo[1]], [hi[0], -lo[2], hi[1]])
    assert rj.gltf_box_from_imported(*imported) == (lo, hi)
    assert rj.resolve_up_axis("auto", imported) == "+Y"
    assert rj.resolve_up_axis("+Z", imported) == "+Z"
    assert rj.resolve_up_axis("auto", None) == "+Z"
    assert rj.auto_up_axis([0, 0, 0], [0, 0, 0]) == "+Z"


def test_unknown_up_axis_is_an_error() -> None:
    with pytest.raises(RuntimeError, match="unknown upAxis"):
        rj.up_matrix("Z")


def test_no_vertices_is_an_error() -> None:
    with pytest.raises(RuntimeError, match="no vertices"):
        rj.normalize_frame(*rj.empty_box())
