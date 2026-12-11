# Render Kit: make a realistic picture of your CAD model

You'll turn your Onshape model into a photo-quality image, right in your browser. Four steps:

1. **Tag** your parts with materials in Onshape.
2. **Export** a GLB file.
3. **Render** it in the Render Booth.
4. **Submit** your files on Schoology.

You need a school MacBook with **Chrome**. Plug it in: rendering works the computer hard.

---

## 1. Tag your parts with Render Material

Render Material tells the renderer what each part is made of, like anodized aluminum, birch
plywood, or clear acrylic.

> TODO (spike S10): how to add the Render Kit features to your toolbar. Mr. Van Loo will show
> you the first time.

1. In your Part Studio, click **Render Material** in the toolbar.
2. **Parts:** click every part that gets this material. You can pick many at once.
3. **Material:** choose one, like *Aluminum, anodized* or *Plywood, birch*.
4. **Color:** pick a color if the material has them. *Light* parts also get **Brightness**.
5. Leave **Set Onshape material** checked. That also fixes your part's mass properties.
6. Click the green check.

The feature list names it for you, like `Render: Aluminum, anodized red (3 parts)`.

Tips:

- Add one Render Material per material. A later one wins if a part is tagged twice.
- Add **Render Check** at the bottom of the feature list. It counts untagged parts and turns
  them red while its dialog is open.
- Don't recolor a tagged part by hand. Change its Render Material instead.
- No time to tag? The booth still works. Untagged parts show as plastic in their own color,
  and you can change them in the booth (step 3).

## 2. Export a GLB from Onshape

Exporting from the Onshape website is free and doesn't use up the school's Onshape allowance.

1. Right-click your Part Studio or Assembly tab and choose **Export**.
2. **Format:** GLB (glTF binary).
3. **Resolution:** **Medium**.
4. **Y axis up:** leave "Export models oriented Y axis up" **unchecked**. The booth expects
   that, and your model will stand the right way up.
5. Click **Export** and save the `.glb` file.

Name it `Lastname-Project.glb`, for example `Rivera-Gearbox.glb`.

If the booth says your model has more than 2 million triangles, export again at **Coarse**.

## 3. Render in the Render Booth

Open the booth at **https://billvanloo.com/util/renderkit/booth/**. (GitHub Pages is blocked at school, so
use this link, not a github.io one.) The booth runs on your laptop. Your files never leave it.

### Load your model

Drag your `.glb` into the window, or click **Open GLB or setup…**.

### Model lying flat or on its side?

Under **Model**, change **Up axis** until your model stands the right way up. **Auto** is right
for an export with "Export models oriented Y axis up" unchecked, and usually for one with it
checked too. If Auto still gets it wrong, try **Z up** or **Y up**.
The camera,
floor and shadow follow the model. Your setup file remembers the choice.

### Check the parts list

**Parts and materials** lists every part. The **Why** column says how the booth chose its
material:

| Why says | Means |
| --- | --- |
| render tag / palette match | Your Render Material worked |
| fallback | Untagged: plain plastic in the part's color |
| your override | You changed it in the booth |

### Change a material (override)

In a part's **Override** column, pick a material, then a color or brightness. **All this color**
applies it to every part with the same color. **Reset** undoes it.

### Scene

- **Environment:** the lighting. *Studio, white (like Onshape)* is the default: your colors as
  Onshape shows them, on white, with a soft shadow. Use *Studio, night* if your model has Light
  parts.
- **Background:** *White, like Onshape*, a *Sweep*, or *Transparent (PNG)* for slides.
- **Backdrop sweep** is the curved floor behind your model. You can change its color.

### Lighting

- **Fill light** makes the soft light from all around brighter or darker.
- **Turn environment** moves the reflections around.
- **Key light** is one strong light, like a lamp. It gives each side of your model a different
  shade and casts a crisp shadow. Change its **strength**, its **direction** (seen from the camera:
  front left, the right, behind…) and its **height**.
- Colors look pale or washed out? Turn **Fill light** down and **Key strength** up, or go
  back to *Studio, white (like Onshape)*.

### Camera

- Click a view: **Hero**, **Front**, **Isometric**, and more.
- Drag the image to orbit. Scroll to zoom out or in.
- **Focal length:** higher numbers flatten the look, like a zoom lens.

### Depth of field (blurry background)

1. Check **Depth of field**. The aperture starts at **f/2.8**.
2. **Click the spot on your model** you want sharp. The booth focuses there.
3. Lower f-numbers blur more. f/5.6 and up looks almost all sharp.

### Transparent PNG (for slides and posters)

Set **Background** to **Transparent (PNG)**. Keep **Keep the ground shadow** checked so your
model doesn't float. The checkerboard shows where the PNG will be see-through.

### Render and save the picture

1. Pick an **Output** size (Slide 16:9 is a good start).
2. Pick a quality: **Draft** to test, **Good** for most work, **Final** for your best shot. Each
   button shows about how long it will take on your computer.
3. Click **Render** and wait for the bar to fill. The time left is shown next to it.
4. Click **Save PNG**.

### Save your setup file

Click **Save setup**. The file is named after your GLB: `Rivera-Gearbox.glb` gives you
`Rivera-Gearbox.renderbooth.json`. It remembers your materials, camera, lighting, and scene.
Mr. Van Loo's render queue uses it to make your final render in Blender, with the same settings.
The booth explains this too, under **Render**: *Turning it in*. Don't rename
either file. Matching names are how Mr. Van Loo's renderer finds your settings.

### Changed your design? Reapply your setup

1. Export a new GLB (same settings as before).
2. Click **Open GLB or setup…** and pick **both** the new `.glb` and your `.renderbooth.json`
   (hold ⌘ to pick two). Or drag both in together.
3. Your materials and camera come back. The booth tells you about any overrides whose part is
   gone.

## 4. Submit on Schoology

Upload **both** files to the Schoology assignment:

- `Lastname-Project.glb`
- `Lastname-Project.renderbooth.json`

Same name, two endings. Add your PNG too if the assignment asks for it.

---

**Stuck?**

- Booth is blank or says WebGL failed: make sure you're in Chrome, then quit and reopen Chrome.
- Rendering is very slow: use Draft, a smaller Output, or export your model at Coarse.
- Model lying flat, on its side, or upside down: change **Model → Up axis** (step 3). If no
  choice fixes it, tell Mr. Van Loo, and include your GLB.
- Parts look wrong: tell Mr. Van Loo, and include your GLB.
