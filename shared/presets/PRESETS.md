# Scene presets

The booth and the queue read the same four files, so a booth draft and a queue final are framed
and lit the same way. They won't match pixel for pixel: one is a WebGL path tracer, the other Cycles.

| File | Holds |
| --- | --- |
| `environments.json` | HDRI asset id (from `shared/assets/manifest.json`), rotation, exposure in EV, key light, backdrop sweep color and roughness, shadow catcher; and `lighting`, the booth's lighting slider ranges |
| `views.json` | Azimuth, elevation, focal length, framing margin |
| `outputs.json` | Output sizes, which consumer offers each, turntable and CI settings, and the quality sample counts |
| `look.json` | Tone mapping (Khronos PBR Neutral, ADR 0009), exposure, white balance |

`shared/tests/test_presets.py` checks the files and their cross-references in CI.

## Coordinates

After the normalizer (`shared/glb/GLB.md`) runs, the model is Z up, in meters, resting on the
floor at z = 0 and centered on x and y. Onshape's Front view looks from −Y toward +Y, and its
Right view looks from +X.

- **Azimuth** 0° puts the camera on the −Y side (Front). Positive azimuth turns the camera
  counterclockwise seen from above, toward +X, so 90° is Right and 180° is Back.
- **Elevation** 0° is level, 90° is straight down (Top). At 90° the camera's up vector is +Y so
  the Top view reads like Onshape's.

The camera direction (from the model toward the camera) is

```
d = ( sin(az) * cos(el),  -cos(az) * cos(el),  sin(el) )
```

## Onshape named views

A Render Request can also name Onshape named views (queue only; a GLB has none, so the booth
doesn't offer them). The queue turns each one's view matrix into an azimuth and elevation in this
frame and uses the default view's focal length and margin, so a named view sets where the camera
looks from, and framing stays the math below. Its roll, zoom, pan and projection are not kept.
`render-queue/src/renderq/onshape/namedviews.py` has the details.

## Framing

Framing is math, not left to each renderer.

1. Take the model's bounding box, after normalizing. Its center `c` and half-diagonal `r` give the
   bounding sphere.
2. The sensor is 36 mm across the image's **longer** side (Blender's `sensor_fit = AUTO`).
   `fovLong = 2 * atan(18 / focalLengthMm)`.
   `fovShort = 2 * atan(tan(fovLong / 2) * short / long)`, where `short` and `long` are the
   output's pixel sides.
3. Distance `D = r / sin(fovShort / 2) * (1 + margin)`.
4. Camera position `c + D * d`, looking at `c`.

Both renderers set their camera's field of view from the same focal length and sensor, so the
same `D` frames the same way. Depth of field, when a student turns it on in the booth, doesn't
change framing.

## Lighting

Each environment preset has a base `exposureEv` and a `keyLight`. A student's setup file can add
`environment.intensityEv` (stops on top of `exposureEv`) and change any `keyLight` field
(ADR 0009). `lighting` in `environments.json` holds the sliders' ranges; both consumers clamp to it.

- **Environment light:** both renderers scale the HDRI (and so the background) by
  `2^(exposureEv + intensityEv)`: three.js `environmentIntensity` and `backgroundIntensity`,
  Blender's world Background Strength.
- **Key light:** a directional light (three.js `DirectionalLight`, a Blender sun with angle 0), so
  shadows are sharp in both. `strength` is its irradiance: three.js `intensity`, Blender Strength.
  Its azimuth is **relative to the camera**: world azimuth = camera azimuth + `azimuthDeg`, so 0
  lights from the camera, 90 from the camera's right and 315 from 45° to its left. `elevationDeg`
  is the angle above the floor. The direction from the model toward the light is the camera
  formula above with those angles. A turntable turns the model under the light.
- `studio_white` (the default) lights from 75° and 50°, above and to the camera's right, like
  Onshape's shaded view: top and right faces lit, front faces at about 55%. Its background is
  `white` (below).
- The sweep presets light from 315° and 35°: there the sweep's floor and its back wall get about
  the same key light (tan 35° ≈ cos 45°), so the sweep stays seamless.

## Backgrounds

A preset's `background` (default `sweep`) is where a new setup starts. `transparent` renders a
see-through PNG, optionally with the ground shadow. `white` renders the same way, then lays the
image over pure white with the ground shadow at the preset's `shadowOpacity`: Onshape's white
background with a soft shadow. The floor that catches the shadow keeps the backdrop color (160
gray in `studio_white`), which only sets how much light bounces back onto the model.
`flatten_on_white` (render_job.py) and `flattenOnWhite` (booth `render/transparent.ts`) do the
same arithmetic.

`shared/sidecar/vectors/lighting.json` pins how a setup file resolves and where the key light
points; the booth, the render queue and student-blender all run it.
