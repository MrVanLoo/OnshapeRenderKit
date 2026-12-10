FeatureScript 3132;
// Render Check: tells a student which parts still have no render material.
// Source of truth: featurescript/src/RenderCheck.fs in the onshape-render-kit repo.
// Paste steps: featurescript/README.md. Lines marked VERIFY are std-library guesses to check on first paste.
import(path : "onshape/std/common.fs", version : "3132.0");

// RenderMaterial.fs re-exports the generated library (RENDER_PALETTE etc.), so one import covers both.
// VERIFY: `export import` makes the generated constants visible here without a second import.
// rk-import: RenderMaterial.fs
import(path : "REPLACE_WITH_RenderMaterial_ELEMENT", version : "REPLACE_WITH_RenderMaterial_VERSION");

/**
 * Render Check. Counts solid parts with no `renderKit` tag, reports "4 of 17 parts have no render
 * material" as a warning, and highlights those parts while the feature dialog is open.
 * It sees only parts that exist at its place in the feature list, so keep it at the end.
 */
annotation { "Feature Type Name" : "Render Check",
        "Feature Type Description" : "Finds parts that have no Render Material yet." }
export const renderCheck = defineFeature(function(context is Context, id is Id, definition is map)
    precondition
    {
        // Off by default until spikes S3 and S5 confirm the mismatch check can work. See below.
        annotation { "Name" : "Also check for changed colors (experimental)", "Default" : false }
        definition.checkColors is boolean;
    }
    {
        runRenderCheck(context, id, definition.checkColors == true);
    }, { "checkColors" : false });

/**
 * The check itself, shared with Render Request. Reports through the feature `id` and returns
 * { total, untagged, mismatched } counts. mismatched is undefined when the color check is off.
 */
export function runRenderCheck(context is Context, id is Id, checkColors is boolean) returns map
{
    // CONFIRMED in Onshape 2026-12-09 (std 3132, MCP paste test): qAllSolidBodies() counts plain solid parts.
    // VERIFY: whether it also returns mesh or in-context bodies (not tested).
    // If it also returns mesh or in-context bodies students can't tag, switch to qAllModifiableSolidBodies().
    const allParts = qAllSolidBodies();
    const tagged = qHasAttribute(allParts, RENDER_KIT_ATTRIBUTE);
    const untagged = qSubtraction(allParts, tagged);

    const total = size(evaluateQuery(context, allParts));
    const missing = size(evaluateQuery(context, untagged));

    if (total == 0)
    {
        reportFeatureInfo(context, id, "No parts yet. Render Check looks at parts above it in the feature list.");
        return { "total" : 0, "untagged" : 0, "mismatched" : undefined };
    }

    if (missing > 0)
    {
        // VERIFY: addDebugEntities shows only while the feature dialog is open, like debug().
        addDebugEntities(context, untagged, DebugColor.RED);
        reportFeatureWarning(context, id, toString(missing) ~ " of " ~ toString(total) ~ " parts have no render material");
    }

    var mismatched = undefined;
    if (checkColors)
    {
        mismatched = checkPaletteMismatches(context, tagged);
        if (size(mismatched) > 0)
        {
            // CONFIRMED in Onshape 2026-12-09 (std 3132, MCP paste test): DebugColor.MAGENTA exists.
            addDebugEntities(context, qUnion(mismatched), DebugColor.MAGENTA);
            reportFeatureWarning(context, id, toString(size(mismatched)) ~ " tagged parts no longer show their render color. " ~
                        "Reset the part's appearance in the Parts list, or run Render Material again.");
        }
    }

    if (missing == 0 && (mismatched == undefined || size(mismatched) == 0))
        reportFeatureInfo(context, id, "All " ~ toString(total) ~ " parts have a render material.");

    return { "total" : total, "untagged" : missing, "mismatched" : mismatched == undefined ? undefined : size(mismatched) };
}

// =====================================================================================================
// EXPERIMENTAL: palette mismatch check. DEPENDS ON SPIKES S3 AND S5. Off by default.
//
// S3 asks whether a hand-set appearance (Parts list > Appearance) overrides the color a feature set.
// Forum reports say a manual appearance wins over FeatureScript's setProperty, which is exactly the case
// this flags. S5 asks whether getProperty can read APPEARANCE back during regeneration. If it can't, or
// it returns the feature-set color instead of the displayed one, this check can never fire and should
// be removed (and the checkbox with it). Tolerance matches the resolver: +/-2 per 8-bit channel.
// =====================================================================================================

/** Tagged parts whose current appearance is not their palette color. Returns an array of part queries. */
export function checkPaletteMismatches(context is Context, tagged is Query) returns array
{
    var out = [];
    for (var part in evaluateQuery(context, tagged))
    {
        // CONFIRMED in Onshape 2026-12-09 (std 3132, MCP paste test): getAttribute returns the map setAttribute stored.
        const tag = getAttribute(context, { "entity" : part, "name" : RENDER_KIT_ATTRIBUTE });
        if (tag == undefined || tag.key == undefined)
            continue;
        const expected = RENDER_PALETTE[tag.key];
        if (expected == undefined)
            continue; // plastic_satin keeps the part's own color, or the tag is from an older library
        // CONFIRMED in Onshape 2026-12-09 (std 3132, MCP paste test): getProperty reads APPEARANCE as { red, green, blue, alpha } in 0..1,
        // and it sees a later feature's setProperty. VERIFY (S3): whether it sees a Parts-list appearance.
        const current = try silent(getProperty(context, { "entity" : part, "propertyType" : PropertyType.APPEARANCE }));
        if (current == undefined)
            continue;
        const actual = [round(current.red * 255), round(current.green * 255), round(current.blue * 255)];
        for (var i = 0; i < 3; i += 1)
        {
            if (abs(actual[i] - expected[i]) > 2)
            {
                out = append(out, part);
                break;
            }
        }
    }
    return out;
}
