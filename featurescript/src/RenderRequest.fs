FeatureScript 3132;
// Render Request: the settings for a render-queue render. Makes no geometry.
// Source of truth: featurescript/src/RenderRequest.fs in the onshape-render-kit repo.
// Paste steps: featurescript/README.md. Lines marked VERIFY are std-library guesses to check on first paste.
//
// The view, environment, and output ids below mirror shared/presets/*.json. featurescript/tools/lint_fs.py
// fails if a preset id is missing here, so update both together.
import(path : "onshape/std/common.fs", version : "3132.0");

// rk-import: RenderCheck.fs
import(path : "REPLACE_WITH_RenderCheck_ELEMENT", version : "REPLACE_WITH_RenderCheck_VERSION");

/** Variable name the queue's FeatureScript evaluation reads (spike S5 confirms a map fits). */
export const RENDER_REQUEST_VARIABLE = "renderKit_request";
export const RENDER_REQUEST_SCHEMA_VERSION = 1;

/** Most named views one Render Request may ask for. Each one is one more Blender render. */
export const MAX_NAMED_VIEWS = 6;
export enum RenderTarget
{
    annotation { "Name" : "This Part Studio" }
    PART_STUDIO,
    annotation { "Name" : "An assembly in this document" }
    ASSEMBLY
}

/** shared/presets/environments.json, in file order. */
export enum RenderEnvironment
{
    annotation { "Name" : "Studio, white (like Onshape)" }
    STUDIO_WHITE,
    annotation { "Name" : "Studio, soft white sweep" }
    STUDIO_SOFT,
    annotation { "Name" : "Studio, dark sweep" }
    STUDIO_DARK,
    annotation { "Name" : "Workshop" }
    WORKSHOP,
    annotation { "Name" : "Outdoors, overcast" }
    OUTDOOR_OVERCAST,
    annotation { "Name" : "Studio, night (for Light parts)" }
    STUDIO_NIGHT
}

/** shared/presets/outputs.json stills the queue offers. Turntable is a view toggle; "ci" is internal. */
export enum RenderOutput
{
    annotation { "Name" : "Slide 16:9 (1920 x 1080)" }
    SLIDE_16X9,
    annotation { "Name" : "Portfolio 4:5 (1600 x 2000)" }
    PORTFOLIO_4X5,
    annotation { "Name" : "Square (1600 x 1600)" }
    SQUARE,
    annotation { "Name" : "Poster 4K (3840 x 2160)" }
    POSTER
}

export enum RenderBackground
{
    annotation { "Name" : "Sweep" }
    SWEEP,
    annotation { "Name" : "Transparent" }
    TRANSPARENT,
    annotation { "Name" : "White" }
    WHITE
}

const ENVIRONMENT_IDS = {
        RenderEnvironment.STUDIO_WHITE : "studio_white",
        RenderEnvironment.STUDIO_SOFT : "studio_soft",
        RenderEnvironment.STUDIO_DARK : "studio_dark",
        RenderEnvironment.WORKSHOP : "workshop",
        RenderEnvironment.OUTDOOR_OVERCAST : "outdoor_overcast",
        RenderEnvironment.STUDIO_NIGHT : "studio_night"
    };

const OUTPUT_IDS = {
        RenderOutput.SLIDE_16X9 : "slide_16x9",
        RenderOutput.PORTFOLIO_4X5 : "portfolio_4x5",
        RenderOutput.SQUARE : "square",
        RenderOutput.POSTER : "poster"
    };

const BACKGROUND_IDS = {
        RenderBackground.SWEEP : "sweep",
        RenderBackground.TRANSPARENT : "transparent",
        RenderBackground.WHITE : "white"
    };

/** View preset id (shared/presets/views.json) to the boolean parameter that asks for it, in file order. */
const VIEW_PARAMS = [
        ["hero", "viewHero"],
        ["front", "viewFront"],
        ["right", "viewRight"],
        ["top", "viewTop"],
        ["iso", "viewIso"],
        ["back_three_quarter", "viewBackThreeQuarter"]
    ];

// CONFIRMED in Onshape 2026-12-09 (std 3132, MCP paste test): the IntegerBoundSpec literal form.
const REQUEST_NUMBER_BOUNDS = { (unitless) : [1, 1, 9999] } as IntegerBoundSpec;

/**
 * Render Request. Stores the render settings as a map with setVariable so one FeatureScript evaluation
 * can read them, and runs Render Check. Only one per Part Studio.
 */
// VERIFY: "##" is a literal "#" in a Feature Name Template, so "###requestNumber" shows "Render Request #3".
annotation { "Feature Type Name" : "Render Request",
        "Feature Name Template" : "Render Request ###requestNumber",
        "Feature Type Description" : "Asks the render queue for renders of this Part Studio or an assembly." }
export const renderRequest = defineFeature(function(context is Context, id is Id, definition is map)
    precondition
    {
        // CONFIRMED 2026-12-09: compiles. VERIFY (in the UI): HORIZONTAL_ENUM shows a two-value enum as buttons.
        annotation { "Name" : "Render", "UIHint" : UIHint.HORIZONTAL_ENUM }
        definition.target is RenderTarget;

        if (definition.target == RenderTarget.ASSEMBLY)
        {
            annotation { "Name" : "Assembly name", "Default" : "Assembly 1" }
            definition.assemblyName is string;
        }

        annotation { "Name" : "Hero view", "Default" : true }
        definition.viewHero is boolean;
        annotation { "Name" : "Front view", "Default" : false }
        definition.viewFront is boolean;
        annotation { "Name" : "Right view", "Default" : false }
        definition.viewRight is boolean;
        annotation { "Name" : "Top view", "Default" : false }
        definition.viewTop is boolean;
        annotation { "Name" : "Isometric view", "Default" : false }
        definition.viewIso is boolean;
        annotation { "Name" : "Back three-quarter view", "Default" : false }
        definition.viewBackThreeQuarter is boolean;

        // Onshape's Named views (the view cube menu, "Named views"). FeatureScript can't read them, so the
        // student types each name and the queue looks it up with one API call (docs/plan.md, "Render Request").
        // VERIFY (in the UI): "Item name" labels the + button, and "Item label template" titles each row.
        annotation { "Name" : "Named views", "Item name" : "named view", "Item label template" : "#viewName" }
        definition.namedViews is array;
        for (var namedView in definition.namedViews)
        {
            annotation { "Name" : "Named view", "Default" : "" }
            namedView.viewName is string;
        }

        annotation { "Name" : "Turntable video", "Default" : false }
        definition.turntable is boolean;

        annotation { "Name" : "Environment" }
        definition.environment is RenderEnvironment;

        annotation { "Name" : "Output size" }
        definition.output is RenderOutput;

        annotation { "Name" : "Background", "UIHint" : UIHint.HORIZONTAL_ENUM }
        definition.background is RenderBackground;

        // Bump this to ask for a re-render with the same settings.
        annotation { "Name" : "Request number" }
        isInteger(definition.requestNumber, REQUEST_NUMBER_BOUNDS);

        // CONFIRMED in Onshape 2026-12-09 (std 3132, MCP paste test): an empty string default is allowed.
        annotation { "Name" : "Note for your teacher", "Default" : "" }
        definition.note is string;
    }
    {
        // Two Render Requests in one Part Studio: the second one sees the first one's variable.
        // FIXED 2026-12-09: getVariable(context, name, undefined) throws VARIABLE_NOT_FOUND when the
        // variable is missing (undefined isn't taken as a default), which broke every first Render Request.
        if (try silent(getVariable(context, RENDER_REQUEST_VARIABLE)) != undefined)
            throw regenError("This Part Studio already has a Render Request. Delete or suppress the other one.");

        var views = [];
        for (var pair in VIEW_PARAMS)
        {
            if (definition[pair[1]] == true)
                views = append(views, pair[0]);
        }

        // Names as typed, trimmed at the ends. The queue matches them to the document's named views (exactly,
        // else ignoring case and extra spaces) and stops with the list of real names if one is missing.
        // VERIFY (in the UI): "namedViews[i].viewName" highlights that row's field.
        var namedViews = [];
        const rows = definition.namedViews == undefined ? [] : definition.namedViews;
        if (size(rows) > MAX_NAMED_VIEWS)
            throw regenError("Pick at most " ~ MAX_NAMED_VIEWS ~ " named views.", ["namedViews"]);
        for (var i = 0; i < size(rows); i += 1)
        {
            const name = trimNamedView(rows[i].viewName);
            if (name == "")
                throw regenError("Type the named view's name, or delete the empty row.", ["namedViews[" ~ i ~ "].viewName"]);
            if (isIn(name, namedViews))
                throw regenError("\"" ~ name ~ "\" is in the list twice.", ["namedViews[" ~ i ~ "].viewName"]);
            namedViews = append(namedViews, name);
        }

        if (size(views) == 0 && size(namedViews) == 0 && definition.turntable != true)
            throw regenError("Pick at least one view, a named view, or the turntable.", ["viewHero", "namedViews", "turntable"]);

        var target = { "kind" : "partStudio" };
        if (definition.target == RenderTarget.ASSEMBLY)
        {
            // A whitespace-only name passes here; the queue rejects it when it looks the tab up.
            if (definition.assemblyName == undefined || definition.assemblyName == "")
                throw regenError("Type the assembly's tab name.", ["assemblyName"]);
            target = { "kind" : "assembly", "assemblyName" : definition.assemblyName };
        }

        const request = {
                "schemaVersion" : RENDER_REQUEST_SCHEMA_VERSION,
                "target" : target,
                "views" : views,
                // Added after schema 1 shipped; a reader that predates it just ignores the key.
                "namedViews" : namedViews,
                "turntable" : definition.turntable == true,
                "environment" : ENVIRONMENT_IDS[definition.environment],
                "output" : OUTPUT_IDS[definition.output],
                "background" : BACKGROUND_IDS[definition.background],
                "requestNumber" : definition.requestNumber,
                "note" : definition.note == undefined ? "" : definition.note
            };

        // CONFIRMED 2026-12-09: a variable holds the nested map and getVariable reads it back in the same
        // Part Studio. VERIFY (S5): a FeatureScript evaluation through the API reads it too.
        // If not, the queue reads these parameters through the Features API instead (one more call).
        setVariable(context, RENDER_REQUEST_VARIABLE, request);

        // Same counts and highlights as Render Check, so queue users see untagged parts too.
        runRenderCheck(context, id, false);
    }, {
        "target" : RenderTarget.PART_STUDIO,
        "viewHero" : true, "viewFront" : false, "viewRight" : false, "viewTop" : false,
        "viewIso" : false, "viewBackThreeQuarter" : false, "namedViews" : [], "turntable" : false,
        "environment" : RenderEnvironment.STUDIO_WHITE,
        "output" : RenderOutput.SLIDE_16X9,
        "background" : RenderBackground.WHITE,
        "requestNumber" : 1,
        "note" : ""
    });

/** A named view name without leading or trailing spaces; undefined becomes "". */
function trimNamedView(name) returns string
{
    if (name == undefined)
        return "";
    // VERIFY: match() (Java regex) returns { hasMatch, captures } with captures[0] the whole match.
    const found = match(name, "^\\s*(.*?)\\s*$");
    return found.hasMatch ? found.captures[1] : name;
}
