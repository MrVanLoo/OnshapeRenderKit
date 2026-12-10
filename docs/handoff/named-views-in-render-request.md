# Handoff: named views in Render Request

Branch `named-views-in-render-request`. Written in a cloud session, which can't open Onshape or call
its API. Nothing here spent API calls.

## What changed

- **Render Request** (`featurescript/src/RenderRequest.fs`) has a **Named views** list under the six
  view boxes. Students press + and type the name of a view saved with Onshape's view cube menu,
  **Named views**. Up to six. An empty row or a repeated name fails on that row. A request may
  now have only named views. The map stored in `renderKit_request` gets `"namedViews": [names]`
  (schema version stays 1: a reader that predates the key ignores it).
- **Queue** (`render-queue/src/renderq/onshape/namedviews.py`): reads the element's named views
  with one GET, matches each requested name (exact, then ignoring case and extra spaces), and turns
  its view matrix into azimuth and elevation. `JobSpec.named_views` stores the angles, so rendering
  never calls Onshape. They render after the preset views as `named_<name>.png`, with the default
  view's lens and margin, and appear on the contact sheet under their own names.
  `plan_link_job(..., named_views=True)` adds the call to the estimate. The Phase 5b fetch calls
  `request_named_views(request)`, then `fetch_named_views` and `resolve_named_views` when the list
  isn't empty. A missing name stops the job with the list of names the document has.
- Not kept from the named view: roll, zoom, pan, perspective vs. orthographic. Named views need
  the model's up axis on auto (`validate_spec` refuses others).

## Left for Bill (needs Onshape)

1. **Paste test** (the UI; or about 3 FeatureScript MCP calls for the logic). Paste the new
   `RenderRequest.fs` into "Render Prep (paste test)" and check the lines marked `VERIFY` near
   named views: the + button's label, each row's title (`#viewName`), and that `match()` trims
   leading and trailing spaces. Then check the error cases in `featurescript/README.md`.
2. **First live named-views call** (1 call, with S4/S5, on your go-ahead): in RK-01, save a named view
   while looking at **Front** and one while looking at **Top**, then GET
   `/api/partstudios/d/{did}/e/{eid}/namedViews?skipPerspective=false`. Front must come out as
   azimuth 0, elevation 0, and Top as elevation 90. If not, set `ROW_MAJOR = False` in
   `namedviews.py`. Record the answer as a cassette to replace `fixtures/cassettes/synthetic/named_views.json`.
