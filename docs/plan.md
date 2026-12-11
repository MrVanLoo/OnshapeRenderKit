# Onshape Render Kit: dev plan for Claude Code

As of November 24, 2026. Author: Bill Van Loo. Drawings live in `docs/drawings/`. Fixture build drawings and specs live in `docs/fixture-drawings.md`.

## Summary and constraints

Build one monorepo, `onshape-render-kit`, with a shared material library at its center and three components around it:

- A FeatureScript that tags parts with render materials.
- A browser render booth students use every day.
- A Blender render queue on the teacher M5 for final images.

The components never talk to each other directly. They agree only through the shared library, so one JSON file decides what "anodized aluminum, red" means everywhere.

### Goals

1. A student gets a realistic render of any Part Studio or assembly within one 58-minute period, on an M4 MacBook Air, with nothing installed.
2. A student picks a material once in Onshape. Both renderers then show that material without a second pick.
3. Bill queues a batch of student work on the M5 and collects finished image sets later, with no hand-tuning per job.

### Hard constraints

- **Onshape plan.** Education plan, so no Render Studio. Onshape Labs AI features are out of scope.
- **Student machines.** M4 MacBook Airs with no installs, so the student side is a web page. Software goes only on the teacher M5.
- **No outside services.** Only Onshape and tools Bill builds. Students create no third-party accounts, and student files stay on student laptops or the teacher Mac.
- **API budget.** Onshape's annual API allowance is [2,500 calls for an EDU Educator company and 2,500 per user for personal keys](https://onshape-public.github.io/docs/auth/limits/). Exports done in the Onshape browser UI don't count against it, so every design choice below pushes work toward manual exports and away from API calls.

### Not in v1

Keyframed animation other than turntables, exploded views, matching Render Studio feature-for-feature, Onshape App Store publication, and Chromebook testing. The booth should still run in desktop Chrome on other hardware, but nobody will test it there in v1.

## Architecture: shared vs. separate

Use one repo with a shared core and three components. Every component imports the shared core. No component imports another component, so each one builds, tests, and ships on its own.

![Architecture: shared core, three components, two roads](drawings/architecture.svg)

Road 1 costs nothing and is where students spend their time. Road 2 spends API calls, and only when Bill hands the queue a link.

### What is shared and what is separate

| Piece | Kind | Used by | Lives in |
| --- | --- | --- | --- |
| Material library (`materials.json` + schema) | Shared data, the single source of truth | All three | `shared/materials/` |
| Codegen | Shared tool. Emits constants in FeatureScript, TypeScript, and Python | All three | `shared/codegen/` |
| Material resolver | Shared spec + JSON test vectors, implemented twice (TS and Python) | Booth, queue | `shared/resolver/` |
| Scene presets | Shared data: environments, camera views, output sizes, tone mapping | Booth, queue | `shared/presets/` |
| Asset manifest | Shared data + fetch script for HDRIs and textures, with licenses and SHA-256 hashes | Booth, queue | `shared/assets/` |
| Onshape GLB conventions | Shared spec + vectors for units, up axis, part grouping | Booth, queue | `shared/glb/` |
| Fixtures | Reference Onshape documents, exported GLBs, recorded API responses | All three | `fixtures/` |
| Render Prep | Component A, FeatureScript custom features | Students, inside Onshape | `featurescript/` → an Onshape document |
| Render Booth | Component B, static web app | Students, in the browser | `booth/` → a static host |
| Render queue | Component C, Python CLI + Blender scripts | Bill, on the M5 | `render-queue/` → the M5 |

### Why one repo instead of four

A material change has to reach all three components in one commit. CI regenerates the constants and fails if a committed generated file is stale. The fixtures and resolver vectors also have to test both renderers against identical inputs. And Claude Code works better when the whole contract sits in one checkout.

Three things live outside git on purpose:

- **The Feature Studio.** It sits in an Onshape document that students link to. It is a deployment target, synced from `featurescript/src/`.
- **M5 runtime state.** Config, the queue database, renders, and logs go in `~/Library/Application Support/RenderKit/`. API keys go in the macOS Keychain.
- **The booth's built site.** CI deploys it to GitHub Pages for development and to billvanloo.com for students.

Splitting into separate repos only makes sense later, for example if the booth goes public as open source. Even then, `shared/` should travel with it as a package and not be copied.

### Repo layout

```
onshape-render-kit/
├── CLAUDE.md
├── README.md
├── docs/
│   ├── plan.md           # this plan
│   ├── fixture-drawings.md
│   ├── drawings/         # SVG drawings referenced by the plan
│   ├── adr/              # one file per architecture decision
│   ├── spikes/           # Phase 0 findings, one file per spike
│   └── handoff/          # steps a cloud session left for the M5
├── shared/
│   ├── materials/        # materials.json, materials.schema.json
│   ├── presets/          # environments.json, views.json, outputs.json, look.json
│   ├── resolver/         # RESOLVER.md + vectors/*.json
│   ├── glb/              # GLB.md (Onshape export conventions) + vectors/
│   ├── assets/           # manifest.json, fetch_assets.py (downloads; never commits binaries)
│   └── codegen/          # gen.py writes into each component's generated/ folder
├── fixtures/
│   ├── onshape-docs.md   # links to Bill's reference documents
│   ├── glb/              # small exported GLBs, under 5 MB each
│   └── cassettes/        # recorded API responses, keys scrubbed
├── featurescript/
│   ├── src/              # RenderMaterial.fs, RenderRequest.fs, generated/RenderKitMaterials.fs
│   ├── dev/              # dev-only fixture generators, never shipped
│   └── tools/sync.py     # optional push to the Feature Studio through the API
├── booth/                # Vite + TypeScript
│   └── src/generated/
├── render-queue/         # Python (uv) orchestrator
│   ├── src/renderq/
│   │   └── generated/
│   └── blender/          # runs inside Blender's bundled Python, no extra packages
├── scripts/where.sh      # SessionStart hook: reports where Claude Code is running
├── .claude/settings.json # registers the hook
└── .github/workflows/ci.yml
```

### Two roads from Onshape to a PNG

The first road uses no API calls. A student tags parts with Render Material and exports a GLB from the Onshape UI. They drop that file into the booth, which reads materials from the GLB's colors and renders a PNG. The same GLB can go to Bill as a Schoology submission, and `renderq add-glb` renders it in Blender.

The second road spends API calls. Bill hands the queue an Onshape link. The queue exports the GLB and runs one FeatureScript evaluation to read the tags, the Onshape materials, and any Render Request settings. Blender renders the views, and the PNGs land in a local outbox. If Bill turns it on, the queue also uploads them into the student's document as an image tab.

## Shared core

The shared core is data and specs, with almost no runtime code. It defines what a material is, how a renderer recognizes one in an Onshape export, and how a scene is lit and framed.

### How material identity travels

Onshape appearances hold only a color and an opacity, and the GLB export keeps that color. So the library gives every family and tint pair its own exact RGB value, called its palette color. The Render Material feature sets that exact color on the part, and any renderer that sees the color knows the material. That one trick lets the booth work from a plain GLB with zero API calls.

| Channel | Written by | Survives GLB export | Read by |
| --- | --- | --- | --- |
| Palette color (exact RGB) | Render Material feature | Expected yes, confirm in spike S2 | Booth and queue |
| Onshape Material (name + density) | Render Material feature, or the student by hand | Expected no, confirm in S1 | Queue through FeatureScript eval, and Onshape mass properties |
| Render tag (FeatureScript attribute) | Render Material feature | No | Queue through FeatureScript eval |

Setting the real Onshape Material has a side benefit. Mass properties become correct, which matters in any unit where students calculate weight or inertia.

### Material library

`shared/materials/materials.json` is the single source of truth, validated against `materials.schema.json`. A trimmed example:

```json
{
  "schemaVersion": 1,
  "families": [
    {
      "id": "al_anodized",
      "label": "Aluminum, anodized",
      "onshapeMaterial": { "name": "<exact Onshape library name, verified in S5>", "density_g_cm3": 2.70 },
      "pbr": { "metalness": 1.0, "roughness": 0.35, "clearcoat": 0.3, "clearcoatRoughness": 0.2,
               "anisotropy": 0.0, "transmission": 0.0, "ior": 1.5 },
      "texture": null,
      "tints": [
        { "id": "clear", "label": "Clear", "rgb": [182, 186, 191] },
        { "id": "red",   "label": "Red",   "rgb": [168, 34, 41] }
      ]
    }
  ],
  "onshapeMaterialAliases": { "<Onshape material name>": "al_machined" },
  "knownCotsColors": [],
  "fallback": { "family": "plastic_satin" }
}
```

v1 families. Every family becomes a FeatureScript enum value.

| Family id | Label | Tints | Notes |
| --- | --- | --- | --- |
| `al_machined` | Aluminum, machined | 1 fixed | Brushed look via anisotropy if the path tracer supports it (S8), otherwise roughness only |
| `al_anodized` | Aluminum, anodized | clear, black, red, blue, gold, purple, green | Metal with a thin clearcoat |
| `steel` | Steel, machined | 1 fixed | Shafts, fasteners, gears |
| `stainless` | Stainless steel | 1 fixed | Brighter, less rough than `steel` |
| `brass` | Brass | 1 fixed | Bushings, fittings |
| `metal_painted` | Painted or powder-coated metal | 8 colors | Dielectric paint over metal |
| `plastic_gloss` | Plastic, glossy (ABS, injection molded) | 9 colors | |
| `plastic_matte` | PLA, 3D-printed | print colors, 9 | Matte, high roughness |
| `petg_printed` | PETG, 3D-printed | print colors, 9 | Glossier than PLA, roughness about 0.25 |
| `tpu_printed` | TPU, 3D-printed | print colors, 9 | Flexible filament look: high roughness with a soft sheen |
| `plastic_satin` | Plastic, satin | any color | The fallback family. It takes the part's own color, not a palette tint |
| `rubber` | Rubber | black, gray | Wheels, belts, grips |
| `acrylic` | Acrylic, laser-cut | clear, smoke, red, blue, green, orange | Transmission material. The tint drives attenuation color |
| `polycarb` | Polycarbonate sheet | clear | FTC shielding |
| `plywood_birch` | Birch plywood | 1 fixed | Wood texture on the faces. Visible plies on cut edges are out of scope for v1 |
| `mdf` | MDF | 1 fixed | Flat texture |
| `wood_walnut` | Walnut | 1 fixed | Dark brown, open grain |
| `wood_maple` | Maple | 1 fixed | Pale, tight grain |
| `wood_birch` | Birch, solid | 1 fixed | Pale yellow. Separate from birch plywood |
| `wood_balsa` | Balsa | 1 fixed | Very pale, soft look from high roughness |
| `wood_basswood` | Basswood | 1 fixed | Pale and nearly grainless |
| `wood_pine` | Pine | 1 fixed | Yellow, strong grain |
| `light` | Light (emissive) | warm white, cool white, red, green, blue, amber, each at low, medium, high | Emissive color and strength. Glows only in renders, not in the Onshape viewport |

Codegen enforces these palette rules:

- Every palette color is unique, and sits at least 4 units away in some channel from every other entry and from Onshape's default part colors. Spike S1 captures that default list.
- No channel is 0 or 255, because clipping breaks matching.
- Each palette color stays visually close to its tint, so the Onshape viewport still looks right to the student.

**Shared tint sets.** A family can name a shared tint set instead of listing its own tints. The `print_colors` set holds the 9 filament colors and feeds `plastic_matte`, `petg_printed`, and `tpu_printed`, so adding a filament color is one edit. Codegen offsets each family's palette colors by a few units. Every family and tint pair keeps a unique RGB, while PLA, PETG, and TPU in the same color look identical in the Onshape viewport. In FeatureScript the set becomes one shared `PrintColor` enum.

**Wood grain.** All eight wood families follow one rule: grain runs along each part's longest bounding-box axis. Both renderers generate box-projected UVs and rotate the texture to match. Use a CC0 scan for each species where one exists. Where none does, likely balsa and basswood, tint a generic fine-grain texture. Booth variants are 1K JPEGs to stay inside the single-file size limit.

**Densities.** Render Material sets the Onshape material by name and density, so a species doesn't need to exist in Onshape's library. Starting values in g/cm³, all approximate and editable in `materials.json`: walnut 0.61, maple 0.70, solid birch 0.66, balsa 0.16, basswood 0.42, pine 0.50, PLA 1.24, PETG 1.27, TPU 1.21. Real wood varies piece to piece, so treat wood mass properties as estimates.

**Lights.** The `light` family marks parts that emit light, such as LEDs, status lights, and lamp shades. Brightness comes in three fixed levels, not a continuous value. The booth only sees the GLB, and the palette color is the only material signal that survives export, so each color at each level needs its own palette entry: 6 colors × 3 levels = 18 entries. The schema gets an optional `levels` list on a family, and codegen crosses tints with levels when it assigns palette colors. In FeatureScript the family shows a `LightBrightness` enum next to the color. Emissive strength per level starts as a placeholder in `materials.json`, and S8 and S9 set the final values.

### Codegen

`shared/codegen/gen.py` uses only Python's standard library plus `jsonschema`. It writes:

- `featurescript/src/generated/RenderKitMaterials.fs`. A `RenderFamily` enum, one tint enum per family (plus the shared `PrintColor` and `LightBrightness` enums), and a lookup from family and tint to color, Onshape material name, and density.
- `booth/src/generated/materials.ts` and `render-queue/src/renderq/generated/materials.py`. Typed constants plus the palette lookup table.
- `shared/materials/palette.md` and `palette.svg`. A swatch sheet for the student handout.

Every generated file starts with a header holding the SHA-256 of `materials.json`. CI runs codegen, then `git diff --exit-code`, so a stale file fails the build.

FeatureScript enums are fixed when a Feature Studio version is created. Adding a tint therefore means regenerating, publishing a new Feature Studio version, and having students update the feature. Batch library changes between units, not mid-project.

### Material resolver

`shared/resolver/RESOLVER.md` specifies one algorithm, implemented in TypeScript for the booth and Python for the queue. It resolves each GLB primitive, not each part, because Onshape allows a different appearance on each face. For each primitive it tries these steps in order and stops at the first match:

1. Render tag from the FeatureScript evaluation. Queue only.
2. Palette color match, within ±2 per channel after converting the GLB's float color to 8-bit sRGB (as linear per the glTF spec, or as Onshape's raw sRGB / 255 if S1 shows that: `paletteRules.colorEncoding`, `shared/resolver/RESOLVER.md`).
3. Onshape Material alias, using the part's own color as the tint. Queue only.
4. Known COTS vendor color, for FTC parts imported from vendor libraries. The list stays empty until the RK-05 fixture shows which colors to add.
5. Fallback to `plastic_satin` in the part's own color. An opacity below 1 with no palette match becomes tinted clear plastic.

The output records which step matched, so both renderers can show students why a part looks the way it does. Test vectors in `shared/resolver/vectors/*.json` hold `{input, expected}` pairs, and both implementations must pass all of them. When a render comes out wrong, the fix starts with a new vector.

### Scene presets and look

Both renderers read the same preset files, so a booth draft and a queue final are framed and lit the same way. They won't match pixel for pixel, because one is a browser path tracer (WebGPU, or WebGL as the fallback) and the other is Cycles.

| File | Holds | v1 contents |
| --- | --- | --- |
| `environments.json` | HDRI asset id, rotation, exposure, backdrop color and roughness, shadow catcher on or off | `studio_white` (the default: white background, key light from the upper right, like Onshape; ADR 0009), `studio_soft` (white sweep), `studio_dark`, `workshop`, `outdoor_overcast`, `studio_night` (dim, so Light parts read) |
| `views.json` | Azimuth, elevation, focal length, framing margin | `hero` (35° az, 20° el), `front`, `right`, `top`, `iso`, `back_three_quarter` |
| `outputs.json` | Aspect and pixel size | `slide_16x9` 1920×1080, `portfolio_4x5` 1600×2000, `square` 1600×1600, `poster` 3840×2160 (queue only), `turntable` (set after S9) |
| `look.json` | Tone mapping, exposure, white balance | Khronos PBR Neutral in both renderers (ADR 0009): it keeps base colors as students picked them. AgX washed saturated colors toward white |

Framing is specified as math, not left to each renderer. Fit the model's bounding sphere to the frame at the view's focal length, then add the margin. The model sits on the floor at z = 0, centered on x and y.

`shared/glb/GLB.md` records how Onshape writes GLB files. That covers units, the Z-up or Y-up choice, since the exporter has a [Y-axis-up option](https://cad.onshape.com/help/Content/File/exporting_files.htm), node naming, and the [separate mesh per face](https://forum.onshape.com/discussion/23958/exporting-parts-as-single-meshes-instead-of-many-sub-meshes). Spike S1 writes this file, and both renderers' normalizers test against its vectors. Until then, `shared/glb/vectors/` holds vectors for the provisional rules (Y-up to Z-up, meters, centered on x/y, floor at z=0), including nested and rotated meshes, and both the booth and the queue pass them. Any normalizer change, S1's included, starts with a new vector.

### Assets

`shared/assets/manifest.json` lists every HDRI and texture with its id, source URL, license, SHA-256, and per-consumer variants. The booth gets small variants, about 1K equirect, as Ultra HDR JPEG if spike S8 shows the path tracer accepts it. The queue gets 4K EXR or HDR. Use CC0 sources such as Poly Haven for HDRIs and ambientCG for wood textures, and record the license per asset. `fetch_assets.py` downloads into a gitignored `assets-cache/`. Binaries never enter git.

### Fixtures

Bill creates these reference documents in his own Onshape account. Their links go in `fixtures/onshape-docs.md`.

| Id | Contents | Tests |
| --- | --- | --- |
| RK-01 | One part with Render Material applied | The basic path end to end |
| RK-02 | Material sampler: one swatch per family and tint, plus a calibration scene | Palette round trip, look parity between renderers |
| RK-03 | Mixed face appearances and a transparent part | Per-primitive resolving, transmission |
| RK-04 | Assembly with a sub-assembly, a pattern, and a linked document | Assembly export, linked parts |
| RK-05 | Large FTC-style robot with COTS parts | Performance and vendor colors |
| RK-06 | Untagged student-style model in default colors | Fallback behavior |

Export each fixture to GLB from the Onshape UI, which costs zero API calls. Commit GLBs under 5 MB. Keep larger ones in the cache, with their hash recorded. API responses are recorded once during the spikes as cassettes with keys scrubbed, and tests replay them, never calling the live API.

### Fixture build specs

Bill builds most fixtures by hand, from the dimensioned drawings in `docs/fixture-drawings.md`. Claude Code generates two of RK-02's Part Studios in Phase 2 through the FeatureScript MCP server, in the same sessions where it tests Render Material. That way every test run of those two features also exercises Render Material.

Keep all six documents in an Onshape folder named "Render Kit fixtures", and save a version named `fixture-v1` in each one. The links in `fixtures/onshape-docs.md` point at those versions, so cassettes and caches never go stale. Save a new version, `fixture-v2` and so on, only when a spike needs a change.

| Fixture | Built by | When |
| --- | --- | --- |
| RK-01 single part | Bill, from the drawing | Phase 0 |
| RK-02 Phase 0 swatches | Bill, from the drawing | Phase 0 |
| RK-02 calibration scene | Claude Code, `CalibrationScene.fs` | Phase 2 |
| RK-02 full sampler | Claude Code, `SwatchBoard.fs` | Phase 2 |
| RK-03 parts A to C | Bill, from the drawing | Phase 0 |
| RK-03 part D | Bill, from the drawing | After Phase 2 |
| RK-04 pivot arm assembly and its linked part | Bill, from the drawings | Phase 0 |
| RK-05 FTC robot | Bill, as a copy of a robot with at least 300 parts | Phase 0 |
| RK-06 untagged model | Bill, as a student-style project in default colors | Phase 0 |

**RK-05 and RK-06.** These need no drawings. RK-05 is a copy of one of the program's FTC robots, or another complete robot built from goBILDA or REV parts. Make the copy in Bill's account so its links never break, and leave vendor colors as they import. RK-06 is a typical student project with no Render Prep features. Use Bill's own rebuild of a past project, or a copy made with the student's permission and the name removed.

**Generated features.** Both live in `featurescript/dev/`, import the generated library constants, and apply Render Material to everything they make. Neither ships to students. Their MCP calls count toward the 300-call FeatureScript cap in the API budget. Dimensions are in mm, with the origin at the front-left-bottom corner and +Z up.

`CalibrationScene.fs` builds:

- a 300 × 200 × 5 base plate in birch plywood, from the origin
- a matte white 50 mm cube at X 30 to 80, Y 30 to 80, resting on the plate
- a matte mid-gray 50 mm cube at X 110 to 160, Y 30 to 80
- a Ø50 stainless sphere centered at X 220, Y 55, Z 30
- a clear acrylic plate standing on edge, at X 40 to 140, Y 130 to 135, Z 5 to 65
- a Ø40 × 30 black rubber cylinder centered at X 220, Y 150, from Z 5 to 35

It also adds a Ø30 × 3 disc in Light, warm white, medium, centered at X 270, Y 110 and resting on the plate, for checking light emission in both renderers.

`SwatchBoard.fs` builds one swatch per family and tint. Each swatch is a Ø40 sphere resting on a 50 × 50 × 5 plinth in matte gray plastic, so the sphere's center sits at Z 25. Swatches sit on a 60 mm grid, with rows in the family order of `materials.json` starting at Y 0, and columns in tint order starting at X 0. The feature's info message lists the row order so a reader can match rows to families. Regenerate the Part Studio whenever the library changes.

**Exports for S1.** Export each document to GLB at Coarse, Medium, and Fine, once with "Export models oriented Y axis up" on and once with it off. Name the files like `RK-01_medium_zup.glb` and `RK-01_medium_yup.glb`. Commit Medium exports under 5 MB to `fixtures/glb/`. The rest go to the cache with their hashes recorded.

## Component A: Render Prep FeatureScript (option 5)

Render Prep is one Feature Studio holding three custom features. Bill publishes it from a single Onshape document, and students add it to their toolbar from a released version. It renders nothing. It records material intent in places both renderers can read.

### Features

**Render Material.** This is the feature students use most. It takes these parameters:

- **Parts.** Solid bodies.
- **Family.** A `RenderFamily` enum.
- **Tint.** A per-family tint enum, shown only for the chosen family through conditional parameters in the precondition. The Light family also shows a Brightness enum with three levels.
- **Set Onshape material.** A boolean, on by default.

For each selected part, the feature:

1. Sets the appearance to the exact palette color. Alpha is 1, except transmission families like `acrylic`, which get 0.5 so they look see-through in the viewport. The resolver compares RGB only, so alpha never breaks a match.
2. Sets the Onshape material, as `material(name, density)` with density in `gram / centimeter ^ 3`.
3. Attaches a `renderKit` attribute: `{ schemaVersion, family, tint }`.
4. Names itself from a feature name template, for example "Render: Acrylic, smoke (2 parts)".

If a later Render Material feature touches the same part, the later one wins. That matches how students expect the feature list to work.

**Render Request.** This feature makes no geometry. It holds the settings for a queue render. Its parameters are:

- **Target.** Either this Part Studio, or an assembly named in a string field.
- **Views.** One boolean per view preset, plus one for a turntable.
- **Named views.** A list of up to six Onshape named views, typed by name. FeatureScript can't read named views, so the map only carries the names; the queue reads the element's named views with one more GET (`/api/partstudios|assemblies/d/{did}/e/{eid}/namedViews`) and renders each as a camera angle. See `render-queue/src/renderq/onshape/namedviews.py`.
- **Environment, output, and background.** Enums. Background is white (the default, ADR 0009), the sweep, or transparent.
- **Request number.** An integer the student bumps to ask for a re-render.
- **Note.** A string.

It also runs the checks described next, and stores its settings as a map with `setVariable(context, "renderKit_request", ...)`. Spike S5 confirms variables can hold a map. If they can't, the queue reads the parameters through the Features API instead, which costs one more call. Two Render Request features in one Part Studio raise an error.

**Render Check.** A standalone check for students on the booth road who never use the queue. It counts solid parts with no `renderKit` tag and reports "4 of 17 parts have no render material" as a feature warning. It highlights those parts with debug entities, which show only while the feature is open. If S3 shows that a hand-set appearance can override the feature's color, the check also flags tagged parts whose current color no longer matches their palette color. That flag only works if `getProperty` can read appearance, which S5 checks.

Render Camera goes in the backlog. Students would place a mate connector to set the camera for Part Studio renders, and the queue would read its transform in the same FeatureScript evaluation.

### Source, testing, and deployment

Nobody can run FeatureScript outside Onshape, so the workflow is:

1. Claude Code writes `featurescript/src/*.fs`, importing the generated `RenderKitMaterials.fs`.
2. Bill pastes the source into the Feature Studio of a dev document, "Render Kit (dev)", and tests it on the fixture documents.
3. Bill reports errors back, or Claude Code reads them directly through Onshape's [FeatureScript MCP Server](https://www.onshape.com/en/blog/ai-artificial-intelligence-cloud-native-cad-pdm-platform). Every call that server makes [counts toward Bill's personal 2,500](https://techdrawai.com/blog/connect-claude-to-onshape), so the agent rules in `CLAUDE.md` cap it.
4. A release is a named version, such as `v1.0.0`, in a separate release document, "Render Kit", shared with each class. Students pick up a new release with the custom feature's update action.

`tools/sync.py` can push source through the Feature Studio API at about 2 calls per push. Manual paste stays the default because of the budget.

Pin the FeatureScript language version in the file header to the current standard library at build time, and record it in `docs/adr/`. Pinned at std 3132 on November 25, 2026 (ADR 0002).

### Acceptance criteria

- [ ] Render Material on RK-02 sets the exact palette RGB on every swatch. Proof is a GLB export run through the resolver vectors.
- [ ] RK-02 mass properties show the Onshape material and density from the library.
- [ ] Feature names follow the template, for example "Render: Aluminum, anodized red (3 parts)".
- [ ] Render Check on RK-06 reports the right untagged count and highlights every untagged part.
- [ ] On RK-01 and on one Part Studio of RK-04, one FeatureScript evaluation returns all tags plus the Render Request map.
- [ ] Regeneration on the largest RK-05 Part Studio adds under 200 ms.

## Component B: Render Booth (option 3)

The booth is a static single-page app that path traces on the student's own GPU. It makes no network requests after the page loads, needs no account, and never uploads a file. That makes it the everyday tool, and it costs zero API calls.

### Stack

- Vite and strict TypeScript, with Preact for the UI to keep the bundle small.
- three.js, pinned to the version the current three-gpu-pathtracer release supports. The [three-gpu-pathtracer](https://github.com/gkjohnson/three-gpu-pathtracer) package ships both a WebGL path tracer and a WebGPU one. Ship the WebGPU `WebGPUPathTracer`, falling back to the WebGL `WebGLPathTracer` when WebGPU isn't available (S8; ADR 0007, 2026-11-28).
- `@gltf-transform/core` to merge Onshape's per-face primitives into one mesh per part and material. Fewer objects means faster BVH builds and a part list that reads as parts.
- Vitest for the resolver, normalizer, and framing math. Playwright smoke tests in Chromium and WebKit (not a stand-in for checking Chrome by hand) load fixture GLBs and check the part list and that the sample counter rises. Full path traces are too slow for CI.

### Student flow

1. **Load.** Drag in a GLB or use the file picker. The booth shows part and triangle counts, and warns above 2 million triangles with advice to re-export at Coarse or Medium resolution. If the GPU then can't render the model, the booth says so, with the same advice, instead of showing a blank preview.
2. **Normalize.** Apply `shared/glb/GLB.md`: fix the up axis, convert units, put the model on the floor, and center it. Because the export's up axis depends on Onshape's "Y axis up" option, Auto reads the GLB as Z up, which is what Onshape writes with "Y axis up" off (ADR 0004), or as Y up when the model's box shows that option was on (ADR 0008), and the student can override it (Model → Up axis: Auto, Z up, Y up, X up, or upside down), saved in the setup file as `model.upAxis` and applied the same way by the queue (`shared/glb/vectors/up_axis.json`).
3. **Parts and materials.** The booth lists parts by GLB node name, with each part's resolved material and the resolver step that chose it, for example "palette match" or "fallback". A student can override any part with the same family and tint lists the FeatureScript uses, or apply one material to every part of a given color. Overrides are keyed by part, using the node name, or a hash of bounding box and triangle count when names are missing.
4. **Scene.** Pick an environment preset, toggle the backdrop sweep and its color, and toggle the shadow catcher. **Lighting:** set the environment light in stops, turn the environment, and set a key light's strength, direction (relative to the camera) and height; the queue renders the same lighting (ADR 0009).
5. **Camera.** View preset buttons, orbit, focal length, framing margin, and optional depth of field focused by clicking a point.
6. **Render.** Quality presets are Draft at 64 samples, Good at 256, and Final at 1024. Pick an output preset, watch a progress bar with samples and time left, then save the PNG.
7. **Save the setup.** Export a `.renderbooth.json` holding overrides, camera, environment, and output. After a design change, the student re-exports the GLB, loads it with this file, and the booth reapplies everything by part key. Students can keep this file in their Onshape document by uploading it through the UI, at no API cost. The booth names the file after the loaded GLB (`Rivera-Gearbox.glb` → `Rivera-Gearbox.renderbooth.json`), so the queue pairs the two without the student renaming anything.

### Rendering details

- **Output size.** Size the render target to the chosen output, not the window, and scale the canvas with CSS. Use the path tracer's tiling and `renderScale` to keep the page responsive. Save with `toBlob` right after a `renderSample()` call in the same task, the pattern in [this path tracing guide](https://bakery3.com/articles/three-js-path-tracing/).
- **Materials.** Build `MeshPhysicalMaterial` from the library's PBR values, with transmission for acrylic and polycarbonate and clearcoat for anodized and painted metal. Use anisotropy for brushed aluminum only if S8 shows the path tracer honors it. Light parts get emissive color and strength. If S8 shows small emitters stay grainy at Good quality, Light parts switch to glow-only mode, where they look bright but cast no light on other parts.
- **Wood.** Generate box-projected UVs at load time for parts in texture families, because Onshape GLBs are not expected to carry usable UVs. S1 confirms.
- **Backdrop.** A sweep mesh, a floor that curves up into a wall, sized from the bounding box. A transparent-background PNG option, with a "keep the ground shadow" toggle. The setup file stores that toggle as `environment.groundShadow`, separate from the sweep's `environment.shadowCatcher`.
- **Provenance.** Write a PNG `tEXt` chunk with the booth version, presets, and per-part resolver results. That lets Bill see how an image was made.

Performance targets on an M4 Air, to be confirmed or revised in S8 (measured on Bill's M5 Air and converted to M4 estimates, because no student M4 is available):

| Measure | Target |
| --- | --- |
| Load plus BVH build, 1M-triangle model | under 10 s |
| Good quality (256 samples), 1920×1080, RK-02 | under 3 min |
| UI response while rendering | under 100 ms per interaction |

### Hosting and privacy

- **Static build.** `dist/` deploys to two places. CI publishes every merge to GitHub Pages for development and testing. Students need a billvanloo.com subpath, because the school network blocks GitHub Pages for them. For now Bill builds the release zip on the M5 with `scripts/release-booth.sh`, which embeds the HDRIs and wood, and uploads it to the site by hand. A `booth-v*` tag also builds an asset-less fallback zip in GitHub Actions (`release.yml`). The site is on DreamHost today and will move to its own Cloudflare account. Automated deploys wait until that move, and until a student release is actually needed. The booth page must not load the portfolio site's shared scripts, such as analytics, or it breaks the no-network rule. The live booth is at https://billvanloo.com/util/renderkit/booth/. Cloudflare, which proxies the site, injects its Web Analytics beacon into HTML pages, so the booth folder carries an `.htaccess` with `Header set Cache-Control "no-transform"` to turn that off.
- **Single-file build.** `dist-single/booth.html` inlines everything for offline use. It must stay under 15 MB, which also lets it be published as a Claude artifact if Bill wants that.
- **Network lockdown.** A CSP meta tag with `connect-src 'none'` makes "no network" something the browser enforces, not just a promise.
- **Browsers.** Test in Chrome on macOS, the students' default browser. Safari is dropped for now (ADR 0006).

### Acceptance criteria

- [ ] Every resolver and normalizer vector passes in Vitest.
- [ ] RK-02 loads, and every swatch resolves by palette match with no fallbacks.
- [ ] RK-06 loads, and every part shows "fallback" with a working override.
- [ ] A saved `.renderbooth.json` reapplies overrides to a re-exported RK-04 after a dimension change.
- [ ] Saved PNGs match the chosen output size and carry the provenance chunk.
- [ ] DevTools shows zero network requests after load, in both builds.
- [ ] S8's revised performance targets are met on an M4 Air in Chrome.
- [ ] The release build loads and renders from billvanloo.com on a student Mac on the school network.
- [ ] On the RK-02 calibration scene in `studio_night`, the Light disc reaches Good quality without visible sparkle, or glow-only mode ships instead.

## Component C: Render queue on the M5 (option 4)

`renderq` is a Python CLI. It turns a GLB file or an Onshape link into a standard image set, rendered by Blender Cycles on the M5's GPU. Bill runs it in batches on render day. Nothing polls Onshape, which keeps the API budget intact for the whole year.

### Stack

- **Orchestrator.** Python 3.12+ managed with uv. Typer for the CLI, httpx for HTTP, pydantic for job and preset models, stdlib `sqlite3` for the queue and API ledger, `keyring` to keep Onshape keys in the macOS Keychain, and Pillow for contact sheets.
- **Blender.** The current LTS release, 5.2 LTS (ADR 0003), installed in `/Applications` under any `Blender*.app` name, with the version pinned in config. The queue finds the install that matches the pin. Scripts in `render-queue/blender/` import only `bpy` and the standard library. The queue calls `blender -b --factory-startup --python-exit-code 1 -P blender/render_job.py -- <job.json>`.
- **Render settings.** Cycles on the Metal GPU, OpenImageDenoise, and the Khronos PBR Neutral view transform (ADR 0009).
- **ffmpeg.** From Homebrew, to encode turntable MP4s. `renderq doctor` checks that it is installed.

### Intake

| Command | Input | API calls | Notes |
| --- | --- | --- | --- |
| `renderq add-glb <file or folder>` | GLB files, such as Schoology submissions | 0 | Settings come from CLI flags, or from a `.renderbooth.json` sidecar if the student included one. The sidecar pairs by name (`Name.glb` with `Name.renderbooth.json`, ignoring a browser's " (1)" suffix), or is the only sidecar in a one-GLB folder |
| `renderq add <url>` | Link to a Part Studio or assembly | About 4 to 8, set by S4 | Reads the Render Request if one exists. Until Phase 5b's fetch exists, it validates the link and queues it as "needs fetch" at 0 calls |
| `renderq add-batch <urls.txt>` | One link per line, with an optional student name | About 4 to 8 each | Prints the estimated call total and refuses a batch over the cap. Queuing spends nothing; the fetch asks before spending |

v1 has no polling and no webhooks. [Webhook notifications don't count against the limit](https://onshape-public.github.io/docs/auth/limits/), but they need a public HTTPS endpoint, and a teacher laptop on a school network doesn't have one. They go in the backlog.

### Pipeline

Each stage writes its output into the job folder, so a failed job resumes where it stopped.

1. **Fetch.** For a GLB job, copy the file. For a link, parse the document, workspace or version, and element ids. Then export the GLB using the method S4 picks, and run one FeatureScript evaluation per Part Studio. That evaluation returns tags, Onshape materials, part colors, and the Render Request map.
2. **Resolve.** The Python resolver writes `resolved.json`, which gives each part's family, tint, PBR values, and the resolver step that matched.
3. **Build the scene.** Inside Blender: import the GLB, normalize per `GLB.md`, join the per-face meshes of each part, and build Principled BSDF materials from the PBR values, using emission for Light parts. Then add the sweep backdrop and the HDRI world, and place one camera per view using the shared framing math.
4. **Render.** One image per requested view, at the chosen output size and quality, denoised.
5. **Post.** Make a contact sheet PNG with all views, the student's name, the date, and a material legend. Write a provenance JSON, and render the turntable if the job asks for one.
6. **Deliver.** Write to a local outbox at `Outbox/<class>/<student>/<date>-<job>/`. If Bill turns on Onshape delivery, also upload the hero image and the contact sheet into the student's document as image tabs. That costs about 2 calls, and S6 confirms the upload works.

The queue needs a reliable way to match GLB parts to FeatureScript results. S1 and S4 determine whether node names or part ids can do it. If neither can, the queue resolves by palette color only, like the booth, and drops the Onshape material alias step.

### Turntables

Turntables are in v1, and only the queue renders them. Path tracing about a hundred frames in a browser would tie up a student laptop for the whole period.

- **Request.** Pass `--turntable` to `add` or `add-glb`, or tick Turntable in the Render Request feature.
- **Motion.** The model spins one full turn on the floor while the camera, lights, and backdrop stay still. Reflections then slide across the surfaces the way they do in a product video. The last frame stops one step short of 360°, so the MP4 loops without a stutter.
- **Defaults.** 1280×720, 96 frames at 24 fps for a 4-second loop, 64 samples with denoising. These are starting values. S9's timings set the final numbers in a `turntable` entry in `shared/presets/outputs.json`.
- **Speed.** Turn on Cycles persistent data so Blender keeps the scene loaded between frames.
- **Encoding.** Render a PNG sequence into the job folder. ffmpeg then encodes H.264 with the `yuv420p` pixel format so QuickTime and browsers play it. Delete the frames after a good encode.
- **Time check.** A turntable costs far more GPU time than a set of stills. Before a run, `renderq run` estimates the total from S9's sustained per-frame time and asks before starting a batch that includes turntables.
- **Delivery.** The MP4 goes to the outbox with the stills. Onshape delivery uploads stills only.

### Other commands

- `renderq doctor` checks for Blender, the Metal device, ffmpeg, keys, fetched assets, and remaining API budget.
- `renderq run [--max N]` processes the queue, one GPU job at a time.
- `renderq status`, `renderq retry <id>`, and `renderq budget` report on and manage jobs.
- `renderq purge --older-than 120d` deletes old jobs, GLBs, and renders. Run it at the end of each semester.

During a run the queue wraps itself in `caffeinate -i`, applies a timeout per view, and saves Blender's output to the job log. Failed jobs keep their files for debugging. A launchd agent can come later. In v1 Bill starts runs by hand.

### Testing the Blender scripts in CI

A GitHub Actions job on a Linux runner tests the Blender side of the queue. It runs on every pull request that touches `render-queue/` or `shared/`.

1. Download the pinned Blender LTS build and cache it between runs.
2. Fetch the smallest variant of the `studio_soft` HDRI, cached by its SHA-256.
3. Run `renderq add-glb fixtures/glb/RK-01.glb`, then `renderq run --preset ci`. The `ci` preset renders the hero view only, on the CPU, at 320×180 with 8 samples and no denoising.
4. Fail if Blender exits with an error, if the PNG is missing or the wrong size, or if `resolved.json` differs from the expected copy in `fixtures/expected/`.
5. Upload the PNG as a build artifact so a reviewer can look at it.

The job proves the scene builds and renders. It doesn't judge the look, because an 8-sample CPU render looks nothing like a final, so look parity stays a manual check with the RK-02 calibration scene. `renderq doctor` checks the Metal GPU path on the M5 itself. The job reads only committed fixtures, never student files, and makes no Onshape API calls. Running on Linux also forces the Blender path to come from config, which keeps the scripts free of Mac-only paths.

### Acceptance criteria

- [ ] `renderq doctor` passes on the M5.
- [ ] `add-glb` on RK-01 through RK-06 produces the hero, front, and iso views plus a contact sheet with no manual steps.
- [ ] `add` on RK-01 and RK-04 spends 8 calls or fewer each, per the ledger. Its material assignments match the GLB road's for the same model.
- [ ] Bumping the request number causes a re-render. An unchanged request skips the render after a single microversion check call.
- [ ] A hero render at 1920×1080, Good quality, finishes within the time S9 sets.
- [ ] Every contact sheet shows the student's name, the date, and the material legend.
- [ ] The Blender CI job passes on every pull request that touches `render-queue/` or `shared/`.
- [ ] `--turntable` on RK-04 produces an MP4 that loops cleanly and plays in QuickTime and Safari.
- [ ] Before a run, the queue prints an estimated render time that includes any turntables.

## Onshape API budget

Plan for 2,500 calls a year and treat each one as spent money. Bill confirmed on November 25, 2026 that the API allowance belongs to the AAPS organization: 10,000 calls a year, shared by everyone in the district, with a billing cycle that starts around August 21 (day 96 of 365 that day, 0 calls used). Render Kit keeps its own 2,500-call budget inside that pool, because other district users draw from it too and a 402 stops everyone. Details in `docs/spikes/S7.md`. After development and a reserve, that leaves roughly 250 link-based render jobs a year. GLB jobs are unlimited because they make no calls, which is why the GLB road is the default for students.

### Rules that shape the design

From Onshape's [API limits page](https://onshape-public.github.io/docs/auth/limits/):

- An EDU Educator company gets 2,500 calls a year. EDU Student, Free, and Standard users get 2,500 each.
- Apps created in Company or Classroom settings count against that company's allocation. Apps and keys created under My Account count against the user's own.
- Only responses in the 2xx and 3xx range count. Work in the Onshape browser and mobile apps doesn't count, so manual exports are free.
- When the allocation runs out, every call fails with HTTP 402 until the next cycle.

It's unclear whether each classroom gets its own 2,500-call pool. Spike S7 asks Onshape's education team. If each one does, use a classroom-owned key per class in production and Bill's personal key for development.

Update, November 25, 2026: the AAPS organization's usage page shows one pool of 10,000 calls a year for the whole organization. Whether Bill's development key counts against that pool or his own personal allowance depends on where the key is created (Company settings or My Account). Bill confirmed the same day that his key is on his own account and draws from the organization's pool, and that the cycle starts August 21. Production uses Bill's key; there are no classroom keys. See `docs/spikes/S7.md`.

### Yearly plan

| Use | Calls per year |
| --- | --- |
| Phase 0 spikes and cassette recording | about 150 |
| FeatureScript development through the MCP server or `sync.py` | capped at 300 |
| Reserve for mistakes and surprises | 500 |
| Production link jobs at about 6 calls each | about 1,550, roughly 250 jobs |

### Accounting in code

- `OnshapeClient` is the only code allowed to call Onshape. It records every 2xx and 3xx response in an SQLite ledger, by endpoint and date.
- The client refuses calls past a configurable cap, 80% of the annual allocation by default. `renderq budget` prints usage against the cap.
- Batches print an estimate and ask for confirmation before spending. `--dry-run` prints the estimate and stops.
- Export endpoints [answer with a 307 redirect](https://onshape-public.github.io/docs/api-adv/translation/) to a download URL. The follow-up request counts too, because 3xx responses count. The ledger records both.
- Responses for a version or microversion never change, so the client caches them permanently on disk.
- One FeatureScript evaluation that returns a map replaces many small REST reads.
- If S4 picks the asynchronous export, poll it with backoff, waiting 5, 10, 20, then 40 seconds, with a cap. Every poll counts.
- Tests replay cassettes and never call the live API. A live call during development needs Bill's go-ahead, per the agent rules.

## Phase 0 spikes

Ten short spikes test the assumptions this plan rests on before anyone writes product code. Seven of them cost zero API calls. Each spike writes `docs/spikes/S<n>.md` with its findings and the decision it made, and Bill reviews them all before Phase 1.

| Id | Question | Method | Decides | API calls |
| --- | --- | --- | --- | --- |
| S1 | What exactly is in an Onshape GLB? | Export RK-01 to RK-06 from the UI, as Part Studio and assembly, Y-up on and off, at Coarse, Medium, and Fine. Dump the node tree, names, materials, base colors, alpha, UVs, units, and triangle counts with `gltf-transform inspect` and a script. Record Onshape's default part colors | Part grouping key, normalizer rules, the UV plan, and the default-color exclusion list. Writes `shared/glb/GLB.md` | 0 |
| S2 | Does an exact RGB survive export? | Set hand-picked appearances on RK-02, export, convert base color back to 8-bit sRGB, and compare | Match tolerance, and whether palette colors work at all. The fallback is a tag in the part name, such as `[rk:al_anodized.red]`, if S1 shows names survive | 0 |
| S3 | Which appearance wins? | In the UI, compare a feature-set appearance with a parts-list edit and with face appearances | Render Check's mismatch warning, and the student instructions | 0 |
| S4 | Cheapest reliable export for a link | Compare synchronous glTF export for Part Studios and assemblies, the asynchronous translation, and assembling from tessellated faces as [onshape_exporter](https://github.com/glinscott/onshape_exporter) does. Measure calls, file size, names kept, and linked-document failures | Fetch implementation and the per-job call estimate. `spikes/s4/run_s4.py` is ready: dry run by default, about 31 calls planned | about 40 |
| S5 | What can one FeatureScript evaluation return? | One lambda that reads attributes, material and appearance through `getProperty`, bounding boxes, and a `setVariable` map. Also record Onshape's exact material library names | Request storage, the join key, and the library's `onshapeMaterial` names. `spikes/s5/run_s5.py` and `featurescript/dev/S5Probe.fs` are ready: dry run by default, about 5 calls planned | about 10 |
| S6 | Can the queue deliver into Onshape? | Upload a PNG to a classroom-owned student document as a blob element | Whether Onshape delivery ships in v1 | about 4 |
| S7 | Whose call allocation does production use? | Email educustomersuccess@ptc.com, and check the Classroom settings Developer page | Which key the queue uses in production | 0 |
| S8 | How does the booth perform on an M4? | A prototype page running RK-02 and RK-05 in Safari and Chrome. Measure BVH build time, samples per second at 1080p, and memory. Compare WebGL with WebGPU. Test transmission, clearcoat, anisotropy, transparent backgrounds, Ultra HDR environments, and an LED-sized Light part in `studio_night`. Run 10 minutes to check thermal throttling | Booth performance targets, renderer choice, and material feature list. Runs on Bill's M5 Air; `docs/spikes/S8.md` converts to M4 estimates (GPU × 1.4, CPU × 1.15, 20% margin) | 0 |
| S9 | How does Blender perform on the M5? | Import RK-05, join meshes per part, render 1080p at 256 samples with denoising, time 10 turntable frames at the default turntable settings, time one view with 20 small Light parts, and render hero views back to back for 20 minutes to measure sustained speed once the fanless MacBook Air heats up. The calibration scene only exists after Phase 2, so the look-parity comparison in both renderers moves to Phase 4 | Queue timing targets, using the sustained number and not the first render, and look parity adjustments in `look.json` | 0 |
| S10 | How do students get and update the features? | Share the release document with a test student in a class, add the custom features, publish v1.0.1, and update | The distribution steps in the student handout. Runs in Phase 2, once features exist | 0 |
| S11 | Can students render in Blender on their own MacBooks? | Proposed 2026-11-26. Ask IT about installing Blender on student Macs, measure `render_job.py` with Blender 5.3 on the M5 and convert to M4, and prototype an extension zip and a launcher `.blend` (IT won't push an add-on folder) | Whether students get a Blender road, how the script reaches them, supported Blender versions. See `docs/spikes/S11.md` | 0 |

Run the zero-cost spikes first: S1, S2, S3, and S7, then S8 and S9 side by side. Spend calls on S4, S5, and S6 only after S1 and S2 confirm the palette approach works. Record cassettes during S4 and S5 so later tests never repeat those calls.

## Build phases

The build runs in three lanes after Phase 1: FeatureScript on the left, the queue in the middle, and the booth on the right. Each gate is the acceptance list from that component's section, and a phase starts only after the phase above it passes its gate.

![Build order: 7 phases, a gate on each](drawings/build-phases.svg)

The booth lane doesn't strictly need Render Prep. If Phase 2 runs late, Phase 3 can test against the hand-set palette colors from S2. The queue's link road waits on Render Prep 1.1, because the Render Request map is what its single FeatureScript evaluation reads. Give each phase its own Claude Code session, starting from `CLAUDE.md` and this plan, and finish with a short handoff note in `docs/`.

### Minimum useful slice

Phases 0, 1, and 3 give students a working booth on their own, so they are the critical path. Build them first. At the Phase 3 gate, Bill decides whether to continue to Render Prep and the queue, or to ship the booth and pause.

The slice needs less than the full phases:

- **Phase 0.** Only S1, S2, and S8. The other spikes can wait until their phase starts.
- **Phase 1.** Everything except the Python resolver, which only the queue uses.
- **Phase 3.** The full booth MVP, tested against the hand-built fixtures.

Without Render Prep, the booth still works. Parts with hand-set palette colors resolve to their material. Everything else falls back to satin plastic in the part's own color, and students assign materials from the booth's part list, including Light. A saved `.renderbooth.json` reapplies those choices after each re-export.

The slice gives up these things until the later phases ship: materials chosen inside Onshape, correct mass properties, Blender-quality finals, and turntables. Release it as a zip that Bill uploads to billvanloo.com, as with any booth release.

## Where each task runs

Bill's M5 is home base. Cloud sessions handle well-specified tasks that only need the repo. The dividing line is hardware and secrets. A cloud session is a Linux VM with no Mac GPU, no Safari, no Keychain, and no MCP servers that Bill added on his laptop. Claude Code checks this table at the start of every task and tells Bill when a task needs the other environment.

| Phase | Cloud session | M5 only |
| --- | --- | --- |
| 0: spikes | The S1 inspection script, run against committed GLBs | S1 to S3 exports in the Onshape UI by Bill. S4 to S6 live API calls. S8 in Chrome (on Bill's M5 Air; Safari dropped, ADR 0006). S9 on the Metal GPU |
| 1: shared core | All of it: schema, codegen, both resolvers, vectors, CI | Nothing |
| 2: Render Prep 1.0 and fixture features | Drafting FeatureScript source | Testing through the FeatureScript MCP server, and Bill's checks in Onshape |
| 3 and 3b: booth | Logic, UI, unit tests, Playwright smoke tests, the single-file build | Performance targets, look tuning, and acceptance in Chrome |
| 4: queue, GLB road | Pipeline code, the scene builder, the Linux CPU smoke render | `renderq doctor`, Metal timing, turntable timing, and acceptance |
| 5a: Render Prep 1.1 | Drafting FeatureScript source | MCP testing and Bill's checks |
| 5b: queue, link road | `OnshapeClient`, the ledger, and fetch code against cassettes | Every live API call, including recording new cassettes |
| 6: rollout | Handout and runbook drafts | The pilot, and the release zip Bill uploads |

Three rules keep the split safe:

- **Keys never leave the M5.** Onshape keys stay in the Keychain. Never add them to a cloud environment, not even as a network secret, because every live call should happen where Bill can watch the budget.
- **The repo carries everything.** Cloud sessions clone from GitHub, so the plan, `CLAUDE.md`, fixtures, and cassettes must be committed and pushed. Files that live only on Bill's Mac don't reach the cloud.
- **Handoffs are written down.** When a cloud task stops at an M5-only step, it writes the remaining steps to `docs/handoff/<branch>.md` and pushes. The next M5 session starts from that file.

A `SessionStart` hook in `.claude/settings.json` runs `scripts/where.sh` at the start of each session. The script prints the OS, whether Blender and the Metal device are present, and whether an Onshape key exists in the Keychain without printing the key. Its output tells Claude Code where it is before any work starts. A starter version of both files ships with this plan.

## Agent rules

The rules for Claude Code live in `CLAUDE.md` at the repo root. That file is the single copy. Edit it there, not here.

## Open decisions for Bill

### Decided

| Decision | Answer | Sections changed |
| --- | --- | --- |
| Material families and tints | Keep the proposed list, and add six solid woods plus 3D-printed PETG and TPU | Shared core |
| Booth hosting | Both. GitHub Pages for development, billvanloo.com for students, because the school blocks GitHub Pages | Architecture, Component B, CLAUDE.md, build phases |
| Turntable MP4s | In v1, rendered by the queue only | Component A, Component C, Phase 0 spikes, build phases |
| Where the fixture specs come from | This plan. Bill builds most fixtures by hand from `docs/fixture-drawings.md`. Claude Code generates RK-02's calibration scene and full sampler in Phase 2 | Shared core |
| FeatureScript MCP server | Yes. Claude Code uses it in Phase 2 for Render Prep and the two generated fixture features, within the 300-call FeatureScript cap | Shared core (fixture build specs) |
| Palette pins | Pin every palette color at the first Render Prep release (`gen.py --pin-all`, ADR 0001) | Shared core |
| Blender version | 5.2 LTS (ADR 0003) | Component C |
| API allocation (S7) | The AAPS organization's 10,000-call pool, shared district-wide, cycle starting August 21. Bill's key is on his own account and draws from it. Render Kit budgets 2,500 a year and caps at 2,000. No classroom keys | API budget, Component C |
| FeatureScript std version | 3132 (ADR 0002) | Component A |
| Fixture blue | RK-02 S6 and RK-03 A's top face are 32, 82, 192 | Fixture drawings |
| Booth defaults | Ultra HDR environments, 1024 px wood, transparent PNG with a ground shadow, depth of field at f/2.8 | Component B |
| Queue and booth settings | The queue honors the booth's background and depth of field. Setup files are named after the GLB | Components B and C |
| BVH build | Main thread with a status message, until S8 decides on a worker | Component B |
| S8 hardware | Bill's M5 MacBook Air, converted to an 8-core M4 Air | Phase 0 spikes |
| Branch protection | `main` requires a pull request and the four always-run CI checks (ruleset "Protect main") | Agent rules, CLAUDE.md |
| Light-emitting parts | In v1, as a Light family with 6 colors at 3 fixed brightness levels | Shared core, Components A to C, Phase 0 spikes, fixture build specs |

### Still open

- [ ] Build fixture documents RK-01 to RK-06 from the fixture build specs, and export their GLBs from the UI. Claude Code generates RK-02's calibration scene and full sampler in Phase 2.
- [ ] Deferred: automated booth deploys to billvanloo.com. The site is on DreamHost with manual uploads and will move to a separate Cloudflare account. Until then, releases ship as a zip Bill uploads by hand. Revisit after the move.
- [ ] Decide on Onshape delivery into student documents, once S6 reports.
- [x] Decide which key production uses, once S7 reports. Bill's key, drawing from the organization's pool (S7, November 25, 2026).
- [ ] Set how many days renders and student GLBs stay on the M5 before `renderq purge` deletes them. Turntable MP4s make this more pressing, because they take far more disk space than stills.
- [ ] Choose the student-facing names. This plan uses Render Prep, Render Booth, and render queue.
