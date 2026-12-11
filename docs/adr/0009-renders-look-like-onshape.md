# ADR 0009: Renders that look like Onshape: PBR Neutral, a key light, a white background

Date: 2026-12-10. Status: proposed (Bill asked for lighting controls and for renders "as close to
the Onshape screenshot as possible"; the settings are Claude's, measured on Bill's drivetrain).

## Context

Bill's drivetrain came out of the queue washed out next to Onshape's shaded view. The frame's
color is #981FAC. Onshape shows its lit faces at about that color, (148, 71, 160), and the faces
turned away at about (86, 40, 94). The queue rendered every purple face around (185, 155, 190):
pale lavender on a gray sweep. A first try (a key light and the studio HDRI 1.5 stops down) was
still washed out.

Measured with Blender drafts on the drivetrain, three things caused it, in this order:

1. **AgX tone mapping** rolls bright, saturated colors toward white. That suits photographs, but
   it can't show a part at its own color.
2. **White surroundings.** Satin plastic reflects its surroundings, and the soft studio HDRI is
   white in every direction, so every face mirrored a white haze. Onshape draws no reflections.
3. **Flat light.** Light from all around lit every face alike, with no face-to-face shading. Onshape
   lights from above and to the right of the view, so its top and side faces are bright and the
   faces toward the camera are about 60% as bright.

## Decision

1. **Tone mapping: Khronos PBR Neutral** in both renderers (`look.json` `pbr_neutral`: three.js
   `NeutralToneMapping`, Blender's "Khronos PBR Neutral" view transform). Under white light it shows
   a base color as itself.
2. **A new default environment, "Studio, white (like Onshape)"** (`studio_white`):
   - the dark studio HDRI at −5 stops, as faint fill with dark reflections;
   - a key light (a directional light in the booth, a sun with angle 0 in Blender) of strength 3.2,
     75° to the camera's right and 50° up, so top and right faces are lit and front faces fall to
     about 55%;
   - the **white background**: rendered like transparent with the ground shadow, then laid over
     white with the shadow at 50% (`shadowOpacity`), so the background is pure white whatever the
     lighting. The floor under the shadow is mid-gray (160), so it doesn't bounce extra light into
     the front faces.
3. **Lighting controls** in the booth, saved in the setup file and rendered the same by the queue:
   fill light (the environment's light, `intensityEv`, −2 to +2 stops on the preset), turn environment, and the key
   light's strength, direction and height (`keyLight`). The key light's direction is relative to
   the camera, so every view (and the sweep, in sweep presets) is lit alike, and a turntable turns
   the model under it.
4. **A third background mode, `white`**, next to `sweep` and `transparent`, in the booth, the queue,
   student-blender and Render Request. A setup file without a background takes its environment's.
5. The other presets keep their character: soft and dark studios keep their sweeps (−2.5 and −2
   stops, key light at 45° camera-left and 35° up, where the sweep's floor and wall get the same
   light); workshop, overcast and night keep the key light off.
6. Blender's shadow-catcher floor now has the backdrop's color, as the booth's ground plane always
   did, so both bounce the same light.

## Results (drivetrain, hero view, Draft)

| Face | Before | Queue now | Booth now | Onshape |
| --- | --- | --- | --- | --- |
| Purple, lit top | (177, 150, 185) | (148, 61, 165) | (148, 59, 166) | (148, 71, 160) |
| Purple, lit side | (163, 126, 173) | (148, 66, 162) | (147, 63, 161) | (148, 71, 160) |
| Purple, front | (191, 163, 188) | (78, 41, 72) | (76, 39, 70) | (86, 40, 94) |
| Tan plate, front | (203, 197, 185) | (122, 116, 94) | (122, 116, 94) | (127, 116, 87) |
| Background | (204, 204, 204) | (255, 255, 255) | (255, 255, 255) | white |

## Consequences

- Default renders are on white with a gray shadow, not on a sweep. Students who want the sweep
  pick another environment or set Background to the sweep.
- The booth's preview shows the gray floor that catches the shadow; the saved PNG and every queue
  image show white. A live white preview is possible later (composite the preview once it settles).
- The key light's shadows are sharp in both renderers; neither softens it.
- Older setup files get the new tone mapping and their preset's lighting. A file saved with
  `studio_soft` renders brighter and less contrasty than `studio_white`.
- Render Request gained `studio_white` and the White background. Bill pastes the new
  `RenderRequest.fs` into the Fixtures document; nothing reads it until Phase 5b.
- `shared/sidecar/vectors/lighting.json` and `shadows.json` keep the booth, the queue and
  student-blender in step.
