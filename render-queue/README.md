# renderq

The Render Kit render queue. Phase 1 holds only the Python material resolver
(`src/renderq/resolver.py`), which must pass every vector in `shared/resolver/vectors/`.

```bash
uv run --project render-queue pytest
uv run --project render-queue ruff check render-queue
uv run --project render-queue mypy --config-file render-queue/pyproject.toml
```

`src/renderq/generated/materials.py` is written by `shared/codegen/gen.py`. Don't edit it.
Blender scripts go in `blender/` and import only `bpy` and the standard library.
