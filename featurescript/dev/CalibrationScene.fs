FeatureScript 3132;
// DEV ONLY. Builds the RK-02 calibration scene (docs/plan.md, "Fixture build specs"). Never ships to students.
// Dimensions in mm. Origin at the front-left-bottom corner, +Z up. Every part gets Render Material
// through applyRenderMaterial, the same code the Render Material feature runs.
import(path : "onshape/std/common.fs", version : "3132.0");

// RenderMaterial.fs re-exports the generated library, so RenderFamily and the tint enums come with it.
// rk-import: RenderMaterial.fs
import(path : "REPLACE_WITH_RenderMaterial_ELEMENT", version : "REPLACE_WITH_RenderMaterial_VERSION");

function mmPoint(x is number, y is number, z is number) returns Vector
{
    return vector(x, y, z) * millimeter;
}

function tag(context is Context, partId is Id, materialDefinition is map)
{
    applyRenderMaterial(context, mergeMaps(materialDefinition, {
                    "parts" : qCreatedBy(partId, EntityType.BODY),
                    "setMaterial" : true
                }));
}

annotation { "Feature Type Name" : "RK Calibration Scene",
        "Feature Type Description" : "Dev fixture: RK-02 calibration scene, tagged with Render Material." }
export const rkCalibrationScene = defineFeature(function(context is Context, id is Id, definition is map)
    precondition
    {
    }
    {
        // Base plate, 300 x 200 x 5, birch plywood, from the origin.
        fCuboid(context, id + "plate", { "corner1" : mmPoint(0, 0, 0), "corner2" : mmPoint(300, 200, 5) });
        tag(context, id + "plate", { "family" : RenderFamily.PLYWOOD_BIRCH });

        // Matte white 50 mm cube, X 30-80, Y 30-80, resting on the plate.
        fCuboid(context, id + "whiteCube", { "corner1" : mmPoint(30, 30, 5), "corner2" : mmPoint(80, 80, 55) });
        tag(context, id + "whiteCube", { "family" : RenderFamily.PLASTIC_MATTE, "printColor" : PrintColor.WHITE });

        // Matte mid-gray 50 mm cube, X 110-160, Y 30-80.
        fCuboid(context, id + "grayCube", { "corner1" : mmPoint(110, 30, 5), "corner2" : mmPoint(160, 80, 55) });
        tag(context, id + "grayCube", { "family" : RenderFamily.PLASTIC_MATTE, "printColor" : PrintColor.GRAY });

        // Stainless sphere, diameter 50, centered X 220, Y 55, Z 30 (so it rests on the plate).
        // fSphere takes its center as a vertex query, so use opSphere, which takes a point.
        // VERIFY: opSphere(context, id, { "center" : Vector, "radius" : ValueWithUnits }).
        opSphere(context, id + "sphere", { "center" : mmPoint(220, 55, 30), "radius" : 25 * millimeter });
        tag(context, id + "sphere", { "family" : RenderFamily.STAINLESS });

        // Clear acrylic plate on edge, X 40-140, Y 130-135, Z 5-65.
        fCuboid(context, id + "acrylic", { "corner1" : mmPoint(40, 130, 5), "corner2" : mmPoint(140, 135, 65) });
        tag(context, id + "acrylic", { "family" : RenderFamily.ACRYLIC, "acrylicColor" : AcrylicColor.CLEAR });

        // Black rubber cylinder, diameter 40 x 30, centered X 220, Y 150, Z 5 to 35.
        fCylinder(context, id + "rubber", {
                    "bottomCenter" : mmPoint(220, 150, 5),
                    "topCenter" : mmPoint(220, 150, 35),
                    "radius" : 20 * millimeter
                });
        tag(context, id + "rubber", { "family" : RenderFamily.RUBBER, "rubberColor" : RubberColor.BLACK });

        // Light disc, diameter 30 x 3, warm white, medium, centered X 270, Y 110, resting on the plate.
        fCylinder(context, id + "light", {
                    "bottomCenter" : mmPoint(270, 110, 5),
                    "topCenter" : mmPoint(270, 110, 8),
                    "radius" : 15 * millimeter
                });
        tag(context, id + "light", {
                    "family" : RenderFamily.LIGHT,
                    "lightColor" : LightColor.WARM_WHITE,
                    "lightBrightness" : LightBrightness.MEDIUM
                });

        reportFeatureInfo(context, id, "RK-02 calibration scene: 7 parts, all tagged. Library " ~ RENDER_KIT_MATERIALS_SHA256);
    });
