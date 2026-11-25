# renderq

The Render Kit render queue. Phase 1 holds only the Python material resolver
(`src/renderq/resolver.py`), which must pass every vector in `shared/resolver/vectors/`.

From the repo root:

```bash
uv run --project render-queue pytest        # every Python test in the repo (root pytest.ini)
uv run --directory render-queue pytest      # only render-queue/tests, with this folder's settings
uv run --directory render-queue ruff check .
uv run --directory render-queue mypy
```

`src/renderq/generated/materials.py` is written by `shared/codegen/gen.py`. Don't edit it.
Blender scripts go in `blender/` and import only `bpy` and the standard library.
