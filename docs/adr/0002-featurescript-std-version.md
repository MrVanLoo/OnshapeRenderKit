# ADR 0002: Pinning the FeatureScript std version

Date: 2026-11-24. Status: **Accepted** (2026-11-25): std version **3132**.

## Context

Every Feature Studio starts with two lines that name a standard library version:

```
FeatureScript 1234;
import(path : "onshape/std/common.fs", version : "1234.0");
```

The plan says to pin the language version to the current std library at build time and record it in
`docs/adr/`. Nobody can read that number outside Onshape, and this repo makes no Onshape calls to
find it. So `shared/codegen/gen.py` holds `FS_STD_VERSION = "0"`, and every `.fs` file in
`featurescript/src/` and `featurescript/dev/` starts with `FeatureScript 0;`. Onshape rejects version 0,
so a paste fails loudly instead of quietly running against a version nobody chose.

`featurescript/tools/lint_fs.py` fails if any `.fs` header or std import disagrees with
`FS_STD_VERSION`, so the files can't drift apart.

## Decision

Use the std version that a brand-new Feature Studio gets on the day Bill first pastes Render Prep,
and keep it until a deliberate bump.

How Bill pins it:

1. In the "Render Kit (dev)" document, create a new Feature Studio (the + menu at the bottom left,
   then "Create Feature Studio").
2. Read the number on its first line, `FeatureScript NNNN;`. The import on line 2 shows `"NNNN.0"`.
   Delete that scratch Feature Studio.
3. In `shared/codegen/gen.py`, set `FS_STD_VERSION = "NNNN"`.
4. Regenerate: `uv run --directory render-queue python ../shared/codegen/gen.py`.
5. Update the hand-written headers to match:

   ```
   sed -i '' -e 's/^FeatureScript 0;/FeatureScript NNNN;/' \
             -e 's/version : "0.0"/version : "NNNN.0"/' \
             featurescript/src/*.fs featurescript/dev/*.fs
   ```

6. Check: `uv run --directory render-queue python ../featurescript/tools/lint_fs.py` and
   `uv run --directory render-queue python ../shared/codegen/gen.py --check`.
7. Fill in the number below, change the status to Accepted, and commit everything in one commit.

Pinned version: **`3132`** (Bill read it from a new Feature Studio on 2026-11-25).

## Bumping later

A newer std version can change behavior. Bump only between units, the same way library changes are
batched: repeat steps 1 to 7 with the new number, retest on the fixture documents with the
checklist in `featurescript/README.md`, then publish a new Render Prep version.

## Consequences

- Before the pin, every file carried version 0 so a paste failed at line 1 on purpose. Since 2026-11-25
  every file carries 3132.
- The generated library and the hand-written features always carry the same version, enforced by the
  lint in CI.
- If Onshape ever retires the pinned version, Feature Studios keep working at their saved version,
  but a bump becomes the first task of the next release.
