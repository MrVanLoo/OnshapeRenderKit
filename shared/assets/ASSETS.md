# Assets

Every HDRI and texture the renderers use, from `manifest.json`. All are CC0 1.0. Poly Haven
([license](https://polyhaven.com/license)) and ambientCG
([license](https://docs.ambientcg.com/license/)) publish every asset under CC0, so no credit is
required. Each pick was checked on 2026-11-24 through the public APIs (api.polyhaven.com,
ambientcg.com/api/v2), downloaded once, and hashed with `fetch_assets.py --record`.

```
python shared/assets/fetch_assets.py                    # fetch everything, verifying SHA-256
python shared/assets/fetch_assets.py --consumer booth   # booth variants only (about 47 MB)
```

Files land in the gitignored `assets-cache/<consumer>/<asset id>.<format>`. Never commit them.

## HDRIs (Poly Haven)

Booth variant is the 1K `.hdr`; queue variant is the 4K `.exr`. The HDRI downloads match the MD5s
in Poly Haven's file API.

| Asset | Used by | Source | Why chosen | Booth (1K HDR) | Queue (4K EXR) |
| --- | --- | --- | --- | --- | --- |
| `hdri_studio_soft` | `studio_soft` | [studio_small_09](https://polyhaven.com/a/studio_small_09) | White infinity cove with an octabox and umbrella softboxes; soft, medium-contrast light, 18 EV range. Candidate kept. | 1.6 MB | 18.5 MB |
| `hdri_studio_dark` | `studio_dark`, `studio_night` (−4 EV) | [studio_small_03](https://polyhaven.com/a/studio_small_03) | Black curtain walls and a single octabox; high contrast with dark reflections, which suits the dark sweep. Candidate kept. | 1.7 MB | 21.9 MB |
| `hdri_workshop` | `workshop` | [university_workshop](https://polyhaven.com/a/university_workshop) | **Swapped** from `industrial_workshop_foundry`, whose green-painted floor with yellow lane lines fills the lower hemisphere, casts green onto parts, and dominates the background behind the shadow catcher. This is a spacious school shop with workbenches, a neutral concrete floor, and skylights (5400 K, 8 EV range). | 1.7 MB | 85.5 MB |
| `hdri_outdoor_overcast` | `outdoor_overcast` | [kloofendal_overcast_puresky](https://polyhaven.com/a/kloofendal_overcast_puresky) | Soft overcast sky, low contrast, 6 EV range. The pure-sky version replaces the ground with a plain fill, so small parts on the shadow catcher don't sit in front of rocks and bushes at the wrong scale. Candidate kept. | 1.2 MB | 69.2 MB |

**Spike S8 (Ultra HDR).** Poly Haven offers only `.hdr` and `.exr` at 1K. There is no 1K JPG or
Ultra HDR variant; the only JPG is a full-size tonemapped LDR preview. If S8 shows the path tracer
accepts Ultra HDR JPEG, generate it locally from the 1K `.hdr` and add it as a new variant.

## Wood textures (ambientCG)

Booth variant is the 1K JPG zip; queue variant is the 2K JPG zip. ambientCG names almost no
species. Only birch is tagged, so the other woods were picked by eye from the color maps. Each
zip holds `<id>_<res>_Color.jpg`, `_Roughness.jpg`, `_NormalGL.jpg` (the OpenGL convention both
three.js and Blender use), plus `_NormalDX`, `_Displacement`, and preview, `.blend`, `.usdc`,
`.mtlx` and `.tres` files. Extract only the three maps named in `maps`. Never open the bundled
`.blend`, because a `.blend` can carry Python.

`grainAxis` says which image axis the grain runs along (`u` horizontal, `v` vertical). Renderers
rotate the map so that axis follows the part's longest bounding-box axis. `physicalSizeCm` is the
real-world width ambientCG gives for the scan, or null if it doesn't give one. `tint` is `family` when
the renderers normalize the color map and multiply it by the family tint, or `none` when they use
the map as is. `shared/materials/WOOD.md` specifies the UVs and the color math.

| Asset | Families | Source | Why chosen | Grain | Booth (1K) | Queue (2K) |
| --- | --- | --- | --- | --- | --- | --- |
| `tex_plywood_birch` | `plywood_birch` | [Wood048](https://ambientcg.com/a/Wood048) | Pale wood with the broad wavy figure of a rotary-cut face veneer. ambientCG's "plywood" scans (Wood087 to Wood089) show ply edges, not faces. 80 cm scan. | u | 7.0 MB | 24.4 MB |
| `tex_mdf` | `mdf` | [Wood037](https://ambientcg.com/a/Wood037) | No MDF or fiberboard scan exists. This flat, even brown board with faint marks and no visible grain is the closest. Cardboard scans were rejected as yellow and creased. | none | 7.3 MB | 27.1 MB |
| `tex_wood_walnut` | `wood_walnut` | [Wood027](https://ambientcg.com/a/Wood027) | Dark chocolate-brown hardwood with fine, straight, low-contrast grain, close to natural walnut. Runner-up Wood051 is greyer, with a stained look. | u | 6.6 MB | 23.5 MB |
| `tex_wood_maple` | `wood_maple` | [Wood095](https://ambientcg.com/a/Wood095) | Pale, fine, subtle grain with little figure, like hard maple. | u | 3.9 MB | 12.9 MB |
| `tex_wood_birch` | `wood_birch` | [Wood090A](https://ambientcg.com/a/Wood090A) | The only species-tagged match: an edge-glued birch countertop, so narrow strips run along the grain, the look of glued-up birch board. Siblings Wood090B, Wood091A and Wood091B are alternatives. 140 cm scan. | u | 4.6 MB | 16.9 MB |
| `tex_wood_pine` | `wood_pine` | [Wood096](https://ambientcg.com/a/Wood096) | Tagged softwood with knots and clear growth rings. 50 cm scan. Its grain is vertical in the image. | v | 5.4 MB | 19.6 MB |
| `tex_wood_fine_generic` | `wood_balsa`, `wood_basswood` | [Wood021](https://ambientcg.com/a/Wood021) | No balsa or basswood scan exists. This is a pale, very low-contrast fine grain that takes a tint well. | u | 6.4 MB | 22.9 MB |

**Tint plan for balsa and basswood.** Divide the Wood021 color map by its mean color so it
averages to white, then multiply by the family tint from `materials.json` (balsa 236, 222, 190;
basswood 230, 212, 176). This is `"tint": "family"` in the manifest. The same normalize-and-multiply
would work for every wood family; the other species use their scans as is (`"tint": "none"`). Balsa may need its grain contrast reduced further. That
needs a per-family value that `materials.json` doesn't have yet.

## Totals

| Consumer | Files | Size |
| --- | --- | --- |
| Booth | 4 HDR + 7 zips | 47.4 MB |
| Queue | 4 EXR + 7 zips | 342.5 MB |
| All | 22 | 389.9 MB |

No single file is over the 150 MiB cap in `fetch_assets.py`. The largest is the workshop EXR at
85.5 MB.

## Hosts

`allowedHosts` covers `dl.polyhaven.org`, `ambientcg.com`, and
`acg-download.struffelproductions.com`. The third is ambientCG's download CDN:
`https://ambientcg.com/get?file=…` answers with a 302 there. The manifest keeps the canonical
`ambientcg.com` URL, and `fetch_assets.py` refuses any redirect hop that leaves https or the
allowlist.

## When a hash stops matching

ambientCG has repackaged its zips before, for example by adding `.usdc` and `.mtlx` files, and a
repackaged zip has a new hash even when the maps are the same. If a fetch fails its SHA-256 check,
look at the asset page. If it is the same scan, set that variant's `sha256` and `bytes` to null,
rerun with `--record`, and note the date in the asset's notes.
