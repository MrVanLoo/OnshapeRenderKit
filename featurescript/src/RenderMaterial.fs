FeatureScript 3132;
// Render Material: records material intent on parts so the booth and the queue can render them.
// Source of truth: featurescript/src/RenderMaterial.fs in the onshape-render-kit repo.
// Paste steps: featurescript/README.md. Lines marked VERIFY are std-library guesses to check on first paste.
import(path : "onshape/std/common.fs", version : "3132.0");

// The generated library. Replace path and version with the Feature Studio's own import line
// (Feature Studio toolbar > import button > pick "RenderKitMaterials"). `export import` passes
// RenderFamily and the tint enums through to anything that imports this file.
// rk-import: generated/RenderKitMaterials.fs
export import(path : "REPLACE_WITH_RenderKitMaterials_ELEMENT", version : "REPLACE_WITH_RenderKitMaterials_VERSION");

/** Name of the attribute Render Material puts on every part it touches. */
export const RENDER_KIT_ATTRIBUTE = "renderKit";

/**
 * Render Material. Sets the exact palette color, optionally the Onshape material, and a
 * `renderKit` attribute on each selected part. A later Render Material on the same part wins.
 */
// VERIFY: "#rkName" refers to a computed parameter set with setFeatureComputedParameter. Old forum
// threads say string values may show in quotes; if so, try "Render: #family" plus a numeric #rkCount.
annotation { "Feature Type Name" : "Render Material",
        "Feature Name Template" : "Render: #rkName",
        "Feature Type Description" : "Tags parts with a render material: exact palette color, Onshape material, and a render tag." }
export const renderMaterial = defineFeature(function(context is Context, id is Id, definition is map)
    precondition
    {
        // CONFIRMED 2026-12-09: compiles. VERIFY (in the UI): only solid parts can be picked.
        annotation { "Name" : "Parts", "Filter" : EntityType.BODY && BodyType.SOLID }
        definition.parts is Query;

        annotation { "Name" : "Material", "UIHint" : UIHint.REMEMBER_PREVIOUS_VALUE }
        definition.family is RenderFamily;

        // Generated: one Color enum per family (and Brightness for Light), shown only for that family.
        renderTintParameters(definition);

        annotation { "Name" : "Set Onshape material", "Default" : true }
        definition.setMaterial is boolean;
    }
    {
        const result = applyRenderMaterial(context, definition);
        const count = result.count;
        const noun = count == 1 ? " part)" : " parts)";
        // CONFIRMED 2026-12-09: setFeatureComputedParameter with a string value runs without error.
    // VERIFY (in the UI): it feeds "#rkName" in the feature list name.
        setFeatureComputedParameter(context, id, {
                    "name" : "rkName",
                    "value" : result.choice.displayName ~ " (" ~ toString(count) ~ noun
                });
    }, { "setMaterial" : true });

/**
 * Resolves Render Material parameters to library ids and values.
 * Returns { familyId, tintId, levelId, key, displayName, rgb, alpha, materialName, density, usesPartColor }.
 * tintId, levelId, and rgb are undefined when they don't apply. key is the RENDER_PALETTE key, or the
 * bare family id for a family that keeps the part's own color.
 */
export function renderChoice(definition is map) returns map
{
    const fam = RENDER_FAMILIES[definition.family];
    if (fam == undefined)
        throw regenError("Pick a material.", ["family"]);

    if (fam.usesPartColor)
    {
        return {
                "familyId" : fam.id,
                "tintId" : undefined,
                "levelId" : undefined,
                "key" : fam.id,
                "displayName" : RENDER_DISPLAY_NAMES[fam.id],
                "rgb" : undefined,
                "alpha" : fam.alpha,
                "materialName" : fam.materialName,
                "density" : fam.density,
                "usesPartColor" : true
            };
    }

    var tintId = fam.fixedTint;
    if (fam.tintParam != "")
    {
        tintId = RENDER_TINT_IDS[definition[fam.tintParam]];
        if (tintId == undefined)
            throw regenError("Pick a color.", [fam.tintParam]);
    }
    var key = fam.id ~ "." ~ tintId;

    var levelId = undefined;
    if (fam.levelParam != "")
    {
        levelId = RENDER_TINT_IDS[definition[fam.levelParam]];
        if (levelId == undefined)
            throw regenError("Pick a brightness.", [fam.levelParam]);
        key = key ~ "." ~ levelId;
    }

    const rgb = RENDER_PALETTE[key];
    if (rgb == undefined)
        throw regenError("Render Kit library has no palette color for " ~ key ~ ". Regenerate RenderKitMaterials.");

    return {
            "familyId" : fam.id,
            "tintId" : tintId,
            "levelId" : levelId,
            "key" : key,
            "displayName" : RENDER_DISPLAY_NAMES[key],
            "rgb" : rgb,
            "alpha" : fam.alpha,
            "materialName" : fam.materialName,
            "density" : fam.density,
            "usesPartColor" : false
        };
}

/** The palette color of a choice as an Onshape Color. Alpha is 0.5 for transmission families. */
export function renderChoiceColor(choice is map) returns Color
{
    // Onshape colors are 0..1. The palette is 8-bit sRGB, so divide by 255.
    // CONFIRMED 2026-12-09: getProperty reads back the exact 8-bit color; alpha 0.5 is stored as 127/255.
    // VERIFY: a GLB export of a Render Material part carries the same 8-bit value (S2 showed it for
    // hand-set colors).
    return color(choice.rgb[0] / 255, choice.rgb[1] / 255, choice.rgb[2] / 255, choice.alpha);
}

/**
 * The work of Render Material, without the feature wrapper, so the dev fixture features can call it.
 * definition: { parts is Query, family is RenderFamily, <tint/level params>, setMaterial is boolean }.
 * Returns { choice, count }. Throws if no solid part is selected.
 */
export function applyRenderMaterial(context is Context, definition is map) returns map
{
    const choice = renderChoice(definition);

    // CONFIRMED in Onshape 2026-12-09 (std 3132, MCP paste test): qEntityFilter + qBodyType keep the solid parts; an empty selection throws.
    const parts = qBodyType(qEntityFilter(definition.parts, EntityType.BODY), BodyType.SOLID);
    const count = size(evaluateQuery(context, parts));
    if (count == 0)
        throw regenError("Select at least one part.", ["parts"]);

    // 1. Appearance: the exact palette color. Families that keep the part's color leave it alone.
    if (!choice.usesPartColor)
    {
        // CONFIRMED in Onshape 2026-12-09 (std 3132, MCP paste test): setProperty with PropertyType.APPEARANCE and a Color.
        // Spike S3: a hand-set appearance in the Parts list may override this; Render Check flags that.
        setProperty(context, {
                    "entities" : parts,
                    "propertyType" : PropertyType.APPEARANCE,
                    "value" : renderChoiceColor(choice)
                });
    }

    // 2. Onshape material, so mass properties are right. Density is ValueWithUnits (g/cm^3).
    if (definition.setMaterial != false)
    {
        // CONFIRMED in Onshape 2026-12-09 (std 3132, MCP paste test): material(name, density) and PropertyType.MATERIAL (Brass reads back 8500 kg/m^3).
        // The names are unverified guesses until spike S5 (materials.json "verified": false).
        setProperty(context, {
                    "entities" : parts,
                    "propertyType" : PropertyType.MATERIAL,
                    "value" : material(choice.materialName, choice.density)
                });
    }

    // 3. The render tag. Setting an attribute by name replaces an earlier one with that name, so a
    // later Render Material wins. undefined map values (tint/level for some families) are dropped.
    // CONFIRMED in Onshape 2026-12-09 (std 3132, MCP paste test): setAttribute with "name" replaces; a part tagged twice has one attribute.
    setAttribute(context, {
                "entities" : parts,
                "name" : RENDER_KIT_ATTRIBUTE,
                "attribute" : {
                    "schemaVersion" : RENDER_KIT_SCHEMA_VERSION,
                    "family" : choice.familyId,
                    "tint" : choice.tintId,
                    "level" : choice.levelId,
                    "key" : choice.key
                }
            });

    return { "choice" : choice, "count" : count };
}
