# shared/glb: Onshape GLB facts and the S1/S2 tools

`shared/glb/GLB.md` will record how Onshape writes GLB files: units, Y-up vs Z-up, node naming,
the separate mesh or primitive per face, UVs, and default colors. **It is written after spike S1,
from the results of the tools below**, and both renderers' normalizers test against the vectors
in `vectors/`. Until then, nothing in the booth or the queue assumes an Onshape layout.

`tools/` holds stdlib-only Python (3.12) that turns S1 and S2 into one command each once Bill's
exports exist. They make zero Onshape API calls: the GLBs come from the UI export.

| File | What it does |
| --- | --- |
| `tools/inspect_glb.py` | S1: node tree, transforms, meshes, primitives, materials (linear and 8-bit sRGB), alpha, metal/rough, textures, UVs, counts, bounding box, unit and up-axis hints, comparison across exports, default-color capture |
| `tools/check_palette.py` | S2: compares each primitive's 8-bit color with the RK-02 table in `docs/fixture-drawings.md` and/or the generated palette, runs the Python resolver, checks S4 vs S5 |
| `tools/spike_docs.py` | Templates for `docs/spikes/S1.md` and `S2.md`; fills their generated blocks |
| `tools/glbfile.py` | Minimal GLB reader (JSON + BIN chunks, accessors, node matrices) |
| `tools/synth.py` | Synthetic Onshape-like GLBs for the tests (never committed as binaries) |

Colors are converted with `renderq.resolver.to_srgb8`, imported from the render queue, so the
tools and the resolver can never disagree. The tools add `render-queue/src` to the path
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

`--colors` prints a ready-to-paste `reservedColors` snippet of colors that are neither hand-set in
`docs/fixture-drawings.md` nor within tolerance of a palette color. It never edits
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

## Tests

`uv run --project render-queue pytest` (root `pytest.ini` includes `shared/glb/tools`). The tests
write synthetic GLBs to temp folders: one primitive per face or one mesh per face, Onshape-style
names, RK-03-style face colors and a 0.4-alpha plate, Y-up baked or as a root rotation, meters or
millimeters, and the RK-02 swatch colors with exact, off-by-one, and collapsed S4/S5 variants.
`synth.SYNTH_DEFAULT_RGB` is a made-up stand-in for Onshape's default color.

Lint: `uv run --project render-queue ruff check shared/glb` and
`uv run --project render-queue ruff format --check shared/glb` (settings in `shared/glb/ruff.toml`).
