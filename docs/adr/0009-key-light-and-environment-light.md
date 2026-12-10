# ADR 0009: A key light and an environment light control

Date: 2026-12-10. Status: proposed (Bill asked for both controls; the defaults are Claude's).

## Context

Bill's first drivetrain render from the queue looked washed out next to Onshape's shaded view:
the purple frame came out lavender, and every face was about as bright as every other. The
studio presets lit the model only with the HDRI, from all around, at `exposureEv` 0. Flat
all-around light removes the face-to-face shading that shows a shape, and under AgX a brighter
scene is also a less saturated one. The booth let students rotate the environment, but not change
how strong the light was or where a main light came from.

## Decision

1. **Environment light.** `environment.intensityEv`, −2 to +2 stops in quarter steps, scales the
   HDRI and the background on top of the preset's `exposureEv`, in both renderers.
2. **Key light.** `environment.keyLight` = `{ enabled, strength, azimuthDeg, elevationDeg }`: a
   directional light in the booth and a sun with angle 0 in Blender. Strength is irradiance in
   both (three.js light intensity, Blender sun Strength), 0 to 10.
3. **The key light's azimuth is relative to the camera,** not the world. A world-fixed light made
   the hero view's sweep wall go gray while its floor stayed bright (the light came from beside
   the wall), and lit each contact-sheet view differently. Relative to the camera, every view looks
   alike, and at 45° left and 35° up the sweep's floor and wall get the same light. A turntable
   turns the model, so the light stays put relative to the camera there too.
4. **New defaults** for both studio presets: `exposureEv` −1.5 (was 0) and a key light at strength
   3, 45° to the camera's left (`azimuthDeg` 315), 35° up. Workshop, overcast and night keep
   their look, with the key light off. Setup files saved before this get the preset's lighting,
   so re-rendering an older file uses the new defaults.
5. Setup files keep schema version 2: the fields are optional, and an older booth ignores them.

Picked by eye on the drivetrain with Blender drafts (environment 0, −1, −1.5, −2 stops; key
strength 2.5 to 5; key world-fixed and camera-relative). Bill should look at the defaults on a few
more student models.

## Consequences

- Studio renders are darker around the model and the sweep reads light gray instead of white.
  Students who want the old look set Environment light to +1.5 and turn the key light off.
- Booth and Blender shadows from the key light are both sharp. Neither renderer softens it.
- The transparent-background composite counts the key light's irradiance on the floor
  (`unshadowedFloorLuminance`), so key-light shadows are kept like environment shadows.
- `shared/sidecar/vectors/lighting.json` keeps the booth, the queue and student-blender in step.
