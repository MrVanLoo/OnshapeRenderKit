# Wood rendering

How both renderers draw the eight texture families in `materials.json` (every family whose
`texture` is not null). One rule from docs/plan.md drives it: **grain runs along each part's
longest bounding-box axis.** The booth (`booth/src/uv/wood-uv.ts`) and the queue
(`render-queue/blender/render_job.py`) implement this spec separately. Both must pass every
vector in `shared/materials/wood_vectors/`. A change here starts with a new vector, then both
implementations, the same way resolver changes do.

Onshape GLBs are not expected to carry usable UVs, so both renderers generate their own and
ignore any UVs in the file. Spike S1 confirms this; see `shared/glb/GLB.md` once S1 writes it.

## Inputs

| Input | Source |
| --- | --- |
| Part | Every primitive (booth) or polygon (queue) that belongs to one part, taken together. A part is a glTF node that owns a mesh, the same grouping the booth's part list uses. |
| Positions | Vertex positions in the normalized frame: Z up, meters, after the GLB normalizer (`shared/presets/PRESETS.md`). The booth converts from three.js Y-up with `threeToPreset`. |
| Part key | The part key from the booth's part list: the glTF node name, or the `h:` hash when the name is empty. |
| `grainAxis` | The texture asset's `grainAxis` in `shared/assets/manifest.json`: `u`, `v`, or null. Null (MDF) is treated as `u`. |
| `physicalSizeCm` | The asset's `physicalSizeCm`, or null. |
| `tint` | The asset's `tint` in the manifest: `family` or `none` (see "Color"). |

## UVs

UV convention: origin at the image's bottom-left, `u` to the right, `v` up (OpenGL, Blender,
and three.js textures with `flipY = true`). Textures repeat in both directions.

1. **Bounding box.** `min` and `max` over every vertex position of the part. `size = max - min`.
2. **Longest axis `L`.** Start with `L = x`. For `a` in `y`, `z`: `a` replaces `L` only when
   `size[a] > size[L] + 1e-6 * max(size)`. Ties go to the earlier axis, so a cube gets `L = x`.
3. **Repeat `R`.** `R = physicalSizeCm / 100` meters, or `DEFAULT_REPEAT_M = 0.6` when
   `physicalSizeCm` is null. One copy of the image covers `R x R` meters. 0.6 m is a placeholder
   until look tuning against real wood parts.
4. **Offset.** `h = FNV-1a 32-bit` of the part key's UTF-8 bytes (offset basis `0x811c9dc5`,
   prime `0x01000193`). `ou = (h & 0xffff) / 65536`, `ov = (h >>> 16) / 65536`, both in [0, 1).
   The offset is in meters, `OFFSET_SPAN_M = 2` times those, so it doesn't depend on the
   texture. Every part starts at a different spot in the image, so two identical boards side by
   side don't show the same figure.
5. **Projection plane per triangle.** Face normal `n = (b - a) x (c - a)` from the triangle's
   corner positions `a, b, c` in winding order (Newell's normal for a polygon with more corners,
   which is the same vector for a triangle). The dominant axis `N` is the axis of the largest
   `|n|` component, with the same tie rule as step 2 (start at `x`; a later axis wins only when
   it is larger by more than `1e-6 * max(|n|)`). A degenerate triangle (`n = 0`) gets `N = x`.
6. **Grain and cross axes** for the triangle:
   - **Side faces** (`N != L`). The face contains the long axis. Grain axis `G = L`, cross axis
     `C` = the axis that is neither `N` nor `L`.
   - **End faces** (`N == L`). The face is perpendicular to the long axis. v1 does not model
     real end grain (rings and pores). The face gets the same texture at a fixed rotation:
     `G = (L + 1) mod 3`, `C = (L + 2) mod 3`, with axes numbered x = 0, y = 1, z = 2.
7. **Wood coordinates.** For each corner `p` of the triangle, in meters:
   `a = p[G] - min[G] + 2 * ou`, `b = p[C] - min[C] + 2 * ov`.
   `a` runs along the grain and `b` across it. They don't depend on the texture.
8. **Corner UVs.** If `grainAxis` is `u`: `(u, v) = (a / R, b / R)`. If it is `v`:
   `(u, v) = (b / R, a / R)`.

Step 8 is the only step that depends on the texture. The queue writes the final UVs. The booth
stores `(a, b)` in the geometry of every part once at load time, not only parts that resolve to a
wood family, because a student can override any part to any wood later and new UVs would need a
BVH rebuild. Each texture then applies step 8 itself: a repeat of `1 / R`
in the texture transform, and for a `v`-grain texture (pine) the map is transposed when it is
decoded (the color and roughness pixels mirrored across the diagonal, and the normal map's red
and green channels swapped along with them), which samples exactly the same texel as step 8.
A transform-matrix swap would sample the same color but leave the normal map's tangent frame
crossed, so the booth transposes the image.

Moving along the part's long axis on a side face therefore moves along the image's grain
direction, which is the plan's rule. Opposite faces (for example +Y and -Y) use the same mapping,
so the texture is mirrored on one of them. Wood figure has no handedness, so v1 accepts that.

A UV depends only on the corner position and the triangle's projection axis `N`. An
implementation may share one vertex among triangles with the same `N` and must split a vertex
used by triangles with different `N`, since box mapping is discontinuous at those edges.

Floating point: the booth stores positions as float32 and the queue as Blender float32 with
double math on top, so results agree to about 1e-6. The vectors compare with a tolerance of
1e-5. They avoid near-ties in steps 2 and 5 and test exact ties, which float32 keeps exact.

## Color

Each texture has a color map (sRGB), a roughness map (raw data), and an OpenGL normal map
(`NormalGL`, raw data), named in the manifest's `maps`. sRGB decoding is the standard curve:
`lin(s) = s / 12.92` when `s <= 0.04045`, else `((s + 0.055) / 1.055) ^ 2.4`, with `s = byte / 255`.

**Tint `none`** (plywood, MDF, walnut, maple, birch, pine). The color map is used as is: the
material's base color factor is white, so the scan's own color shows. The family's nominal tint
in `materials.json` is the color students see in Onshape and in the booth's part list, and the
flat color a renderer draws when the texture files are missing. It is not applied to the map,
so a scan whose average drifts from the tint shows the scan's color. Switching a family to
`family` tinting is a manifest change, with no code change.

**Tint `family`** (balsa and basswood, which share Wood021). The map is normalized so its average
is white, then multiplied by the family tint, so the tint in `materials.json` is the average color
the render shows:

```
mean[k]   = average over every pixel of lin(color[k])         k = r, g, b
factor[k] = lin(tint[k]) / max(mean[k], 1e-4)
albedo[k] = lin(color[k]) * factor[k]                         per pixel, linear
```

Renderers apply `factor` as a linear color multiplied into the sampled map (three.js:
`material.color` in linear sRGB; Blender: a Multiply mix node). Pixels brighter than the mean can
give an albedo slightly above the tint. Wood021 is low contrast, so that stays below 1.

**Roughness.** The roughness map is scaled so its average equals the family's `pbr.roughness`,
which keeps the library value meaningful for textured families:

```
meanR      = average over every pixel of (green byte / 255)   no sRGB decode: raw data
roughness  = clamp(map * pbr.roughness / max(meanR, 1e-4), 0, 1)
```

The maps are grayscale, so any channel works; green is the one three.js reads.

**Normal map.** Tangent space, OpenGL convention, strength 1, using the UVs above. The booth may
leave normal maps out to stay inside the single-file size limit (see below).

The booth computes the means from the image it embeds (512 px) and the queue from the 2K map, so
the factors differ by well under 1%.

## Where the maps come from

- **Booth.** The 1K zips in `assets-cache/booth/`. At build time `booth/scripts/wood-plugin.ts`
  reads the three JPGs straight out of each zip (a small central-directory reader and
  `zlib.inflateRawSync`), downscales them to 512 px with macOS `sips`, and embeds them in the
  bundle, because the page's CSP (`connect-src 'none'`) blocks fetching anything. The `.blend`
  and other files in the zip are never extracted. When the zips are missing (CI, a fresh clone)
  or no resizer is available, the build embeds nothing and parts render in the flat tint color.
- **Queue.** The 2K zips in `assets-cache/queue/`. `render_job.py` extracts the three JPGs with
  Python's `zipfile` into the job's `scene/textures/<asset id>/` folder and loads them. The
  `.blend` is never extracted or opened, because a `.blend` can carry Python. When a zip is
  missing, the part renders in the flat tint color and `blender_info.json` says so.

## Vectors

`shared/materials/wood_vectors/uv.json` holds small meshes with expected bounding boxes, long
axes, offsets, and the wood coordinates `(a, b)` and final UVs of chosen triangles. `tint.json` holds the tint and roughness
math on tiny pixel lists and the FNV-1a hash of a few keys. Tests:
`booth/src/uv/wood-uv.test.ts` and `render-queue/tests/test_wood.py`.
