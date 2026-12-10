# shared/glb: Onshape GLB facts and the S1/S2 tools

`shared/glb/GLB.md` will record how Onshape writes GLB files: units, Y-up vs Z-up, node naming,
the separate mesh or primitive per face, UVs, and default colors. **It is written after spike S1,
from the results of the tools below**, and both renderers' normalizers test against the vectors
in `vectors/` (see "Normalizer vectors"). Until then, nothing in the booth or the queue assumes an
Onshape layout.

`tools/` holds stdlib-only Python (3.12) that turns S1 and S2 into one command each once Bill's
exports exist. They make zero Onshape API calls: the GLBs come from the UI export.

| File | What it does |
| --- | --- |
| `tools/inspect_glb.py` | S1: node tree, transforms, meshes, primitives, materials (the floats, and 8-bit sRGB read both as linear and as raw sRGB / 255, each with its palette match; whether an Onshape-style material name equals `baseColorFactor`), alpha, metal/rough, textures, UVs, counts, bounding box, unit and up-axis hints, comparison across exports, default-color capture |
| `tools/check_palette.py` | S2: compares each primitive's 8-bit color with the RK-02 table in `docs/fixture-drawings.md` and/or the generated palette, runs the Python resolver, checks S4 vs S5 |
| `tools/spike_docs.py` | Templates for `docs/spikes/S1.md` and `S2.md`; fills their generated blocks |
| `tools/glbfile.py` | Minimal GLB reader (JSON + BIN chunks, accessors, node matrices) |
| `tools/synth.py` | Synthetic Onshape-like GLBs for the tests (never committed as binaries) |

Colors are converted with `renderq.resolver.part_color`, imported from the render queue, so the
tools and the resolver can never disagree. Whether `baseColorFactor` is linear (the glTF spec) or
Onshape's 8-bit sRGB / 255 is still open (`docs/spikes/S1.md`), so every material and distinct
color is shown both ways, each with the palette entry and hand-set fixture color it matches.
`srgb8`/`hex`, the candidate-default check, the `reservedColors` snippet, and `check_palette.py`
use the resolver's reading, `paletteRules.colorEncoding` (`shared/resolver/RESOLVER.md`, "Color
encoding"). The tools add `render-queue/src` to the path
themselves, so they run with any Python 3.12, but the commands below use the repo's uv env.

## When the exports arrive

1. Export each fixture from the Onshape UI per "Exports for S1" in `docs/plan.md`: Coarse,
   Medium, and Fine, with "Export models oriented Y axis up" on and off. Name them
   `RK-01_medium_zup.glb`, `RK-01_medium_yup.glb`, and so on. An optional tag between the id and
   the detail is allowed, such as `RK-04_asm_medium_zup.glb` vs `RK-04_ps_medium_zup.glb`.
2. Medium exports under 5 MB go in `fixtures/glb/` (committed). Everything else goes in the
   fixture GLB cache, `~/Library/Application Support/RenderKit/cache/fixtures-glb/` (or
   `$RENDERKIT_HOME/cache/fixtures-glb/`). The tools read both folders when given no paths; a
   file name in `fixtures/glb/` wins over the same name in the cache. Each report prints every
   file's sha256 for the record the plan asks for.
3. Run, from the repo root:

```bash
# S1: full report for every export, plus the S1 doc
uv run --project render-queue python shared/glb/tools/inspect_glb.py --write-docs > /tmp/s1-report.md
uv run --project render-queue python shared/glb/tools/inspect_glb.py --json > /tmp/s1-report.json

# S1: Onshape's default part colors (RK-06, and S8 on RK-02) as a reservedColors snippet
uv run --project render-queue python shared/glb/tools/inspect_glb.py --colors \
    fixtures/glb/RK-06_medium_zup.glb fixtures/glb/RK-02_medium_zup.glb

# S2: RK-02 swatches against the hand-set table, the palette, and the resolver, plus the S2 doc
uv run --project render-queue python shared/glb/tools/check_palette.py --write-docs
```

Useful variations:

- One file or folder: pass paths, e.g. `inspect_glb.py fixtures/glb/RK-04_medium_zup.glb`.
- Every primitive in markdown: `--primitives`. Long trees are cut at `--tree-limit 300`.
- `check_palette.py --against palette FILE` checks any export (the Phase 2 swatch board, a
  student file) against the generated palette instead of the RK-02 table; `--against both` does both.
- `check_palette.py --strict` exits 1 if any of S1 to S7 is off by more than the match tolerance.
- `--docs-dir DIR` writes S1.md/S2.md somewhere else (tests use a temp dir).

`--write-docs` replaces only the blocks between `<!-- generated:NAME -->` markers in
`docs/spikes/S1.md` and `S2.md`. Findings written in words and the Decision sections live outside
the markers and survive reruns. `spike_docs.py --init` recreates a missing doc from its template.

`--colors` prints every distinct color read both ways, then a ready-to-paste `reservedColors`
snippet of colors that, in the resolver's reading, are neither hand-set in
`docs/fixture-drawings.md` nor within tolerance of a palette color. If `colorEncoding` flips,
rerun it: the snippet's values change with it. It never edits
`shared/materials/materials.json`: check each color in Onshape, paste by hand, then run
`python shared/codegen/gen.py`. Vendor colors from RK-05 belong in `knownCotsColors` instead.

## What the hints mean

- **Units**: the largest bbox extent is compared with the fixture's drawing size (RK-01 to
  RK-03). Without a drawing (RK-04 to RK-06) the tool guesses, and says "guess".
- **Up axis**: from the bbox size against the drawing, then its position (the drawing's origin),
  then a root node that rotates +Z onto +Y, then where the model sits on the floor. The comparison
  table also checks that each `_yup` file's Y and Z extents are its `_zup` twin's swapped. A file
  whose name disagrees with its contents is flagged **MISMATCH**.
- **Names / Colors same**: every export of a fixture is compared with its Medium Z-up export.

## Normalizer vectors

`vectors/*.json` pin down the normalizer both renderers run: the booth's
`booth/src/glb/normalize.ts` and the queue's `render-queue/blender/render_job.py`
(`normalize_frame` and `mesh_world_box`, pure stdlib so pytest runs them without Blender). **Any
normalizer change, including what S1 decides, starts with a new or changed vector here, then both
implementations**, the same rule as `shared/resolver/vectors/`. Until S1 the vectors describe the
provisional rules (`"rules": {"upAxis": "Y", "metersPerUnit": 1}`, glTF's defaults): convert
glTF's Y up to the presets frame's Z up, (x, y, z) -> (x, -z, y), keep meters, then center the
bounding box on x and y and put its floor at z = 0.

Each file has a `description`, the `rules`, an absolute `tolerance` in meters (both sides read
float32 positions), and `cases`. A case is a minimal glTF scene: `meshes` (vertex positions, at
least 3), `nodes` (`name`, optional `mesh`, `translation`, `rotation` as a unit quaternion
[x, y, z, w], `scale`, `children`), `scene` (root node indices), and an optional `upAxis` (see
"Up-axis override"). `expected` is in the presets frame after normalizing:

| Key | Meaning |
| --- | --- |
| `translation` | What the normalizer adds to every point of the Z-up scene |
| `bboxMin`, `bboxMax` | The model's box: of its **world-space vertices** |
| `center`, `radius` | Bounding sphere (box center, half diagonal): the framing target and radius, and the default focus point |
| `naiveBboxMin`, `naiveBboxMax` | Rotated cases only: the larger box of each mesh's local box corners moved to world space. Each side shows it can tell the two apart |
| `vertices` | `{node, index, at}`: where one vertex lands. The booth picks a DoF `focusPoint` in this frame and the queue uses it unconverted, so this is the check that the two frames agree |

`vectors.schema.json` is the file format; `shared/tests/test_glb_vectors.py` checks each file
against it and checks the rest (indices, a node tree, unique node names, unit quaternions, and
expected values consistent with the rules). The runners:

- Booth: `booth/src/glb/normalize.test.ts` (Vitest) builds each case as GLTFLoader would and
  calls `normalize()`.
- Queue, without Blender: `render-queue/tests/test_normalize_vectors.py` builds the matrices
  Blender's glTF importer makes and calls `render_job`'s pure functions.
- Queue, with Blender: `test_real_blender_normalizer_vectors` in
  `render-queue/tests/test_real_blender.py` writes each case as a GLB
  (`tests/glbgen.py write_vector_glb`) and runs `import_and_normalize` in Blender, no render.

### Up-axis override

Onshape's "Export models oriented Y axis up" option decides whether a part's up direction lands
on glTF +Y or +Z, and nothing in the file says which (S1's Skadis board, `docs/spikes/S1.md`). So
the student can say which GLB axis points up: the booth's **Model → Up axis**, saved as
`.renderbooth.json` `model.upAxis` (schema version 2), and job.json `upAxis` in the queue. The
values are `auto`, `+Y`, `+Z`, `-Y`, `-Z`, `+X`, `-X`. `auto` is Z up (ADR 0004) unless the model's box,
measured in glTF's own frame, shows the "Y axis up" option was on: the model lies entirely at
z <= 0 touching z = 0, and sits mostly above y = 0, each within 1% of its largest extent. Then it
is `+Y` (ADR 0008; `autoUpAxis` in the booth, `auto_up_axis` in `render_job.py`). Both report the
axis they used (`upAxisUsed`), and the auto cases in `vectors/up_axis.json` pin it.
The normalizer turns the chosen axis onto the presets frame's +Z **before** measuring the box, so
centering, the floor, framing, and the ground shadow all follow. Every turn is a proper rotation
(no mirroring); from glTF (x, y, z) to the presets frame: +Y (x, -z, y); +Z (x, y, z);
-Y (x, z, -y); -Z (x, -y, -z); +X (-z, y, x); -X (z, y, -x); auto is whichever of +Z and +Y it
picked. The booth's table is
`booth/src/glb/up-axis.ts` (in three's frame, P⁻¹·R·P), the queue's `render_job.UP_MATRICES`
(applied to the imported Z-up scene's root objects). `vectors/up_axis.json` has a case for every
value, including a Skadis-like board that stands up on auto and +Z and lies flat on +Y; its expected
values come from an independent calculation, not from either implementation.

The box is of world-space vertices on both sides: three's `Box3.setFromObject(root, true)` in the
booth, and in the queue each mesh's local box when its matrix only scales or permutes axes, and
every vertex otherwise. Before these vectors the queue moved each mesh's local box corners
(`obj.bound_box`) instead, which for a rotated part gave a larger box, so its framing center,
radius, floor, and with them the DoF focus frame drifted from the booth's.

## Tests

`uv run --project render-queue pytest` (root `pytest.ini` includes `shared/glb/tools`). The tests
write synthetic GLBs to temp folders: one primitive per face or one mesh per face, Onshape-style
names, RK-03-style face colors and a 0.4-alpha plate, Y-up baked or as a root rotation, meters or
millimeters, and the RK-02 swatch colors with exact, off-by-one, and collapsed S4/S5 variants.
`synth.SYNTH_DEFAULT_RGB` is a made-up stand-in for Onshape's default color. `synth.onshape_style`
writes faces the way the Skadis export looked (material named after its color floats, the same
floats in `baseColorFactor`), as raw sRGB / 255 or as linear, and `synth.skadis()` is a
Skadis-like board; the real file is never committed.

`synth.py --standins FOLDER` (or `synth.write_standin_set`) writes the **synthetic stand-ins** the
booth's acceptance tests load until Bill's fixtures exist: an RK-02 palette sampler, RK-04 before
and after a dimension change, a 300-part RK-05-lite, and an untagged RK-06, plus a
`standins.json` manifest (booth/README.md, "Acceptance tests"). `test_synth_standins.py` checks
them. Replace them with the real exports when those arrive.

Lint: `uv run --project render-queue ruff check shared/glb` and
`uv run --project render-queue ruff format --check shared/glb` (settings in `shared/glb/ruff.toml`).
