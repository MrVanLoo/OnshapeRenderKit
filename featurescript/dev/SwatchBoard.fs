FeatureScript 3132;
// DEV ONLY. Builds the RK-02 full sampler (docs/plan.md, "Fixture build specs"). Never ships to students.
// One swatch per family and tint (and per brightness level for Light): a diameter 40 sphere on a
// 50 x 50 x 5 matte gray plinth, sphere center at Z 25. 60 mm grid: rows in materials.json family order
// from Y 0, columns in tint order (tint-major, then level) from X 0. Dimensions in mm, origin
// front-left-bottom, +Z up. Rows come from the generated RENDER_SWATCH_ROWS, so regenerate the
// library (and this Part Studio) whenever materials.json changes.
import(path : "onshape/std/common.fs", version : "3132.0");

// RenderMaterial.fs re-exports the generated library (RENDER_SWATCH_ROWS, enums).
// rk-import: RenderMaterial.fs
import(path : "REPLACE_WITH_RenderMaterial_ELEMENT", version : "REPLACE_WITH_RenderMaterial_VERSION");

const GRID = 60;
const PLINTH = 50;
const PLINTH_HEIGHT = 5;
const SPHERE_RADIUS = 20;

annotation { "Feature Type Name" : "RK Swatch Board",
        "Feature Type Description" : "Dev fixture: RK-02 full sampler, one tagged sphere per library color." }
export const rkSwatchBoard = defineFeature(function(context is Context, id is Id, definition is map)
    precondition
    {
    }
    {
        var plinthIds = [];
        var rowNames = [];
        var swatchCount = 0;

        for (var r = 0; r < size(RENDER_SWATCH_ROWS); r += 1)
        {
            const row = RENDER_SWATCH_ROWS[r];
            rowNames = append(rowNames, toString(r + 1) ~ " " ~ row.label);

            for (var c = 0; c < size(row.swatches); c += 1)
            {
                const swatch = row.swatches[c];
                const x0 = c * GRID;
                const y0 = r * GRID;
                // VERIFY: Id + string with digits, e.g. id + "plinth_3_12", is a valid sub-id.
                const cell = "_" ~ toString(r) ~ "_" ~ toString(c);
                const plinthId = id + ("plinth" ~ cell);
                const sphereId = id + ("sphere" ~ cell);

                fCuboid(context, plinthId, {
                            "corner1" : vector(x0, y0, 0) * millimeter,
                            "corner2" : vector(x0 + PLINTH, y0 + PLINTH, PLINTH_HEIGHT) * millimeter
                        });
                plinthIds = append(plinthIds, plinthId);

                // VERIFY: opSphere(context, id, { "center" : Vector, "radius" : ValueWithUnits }).
                opSphere(context, sphereId, {
                            "center" : vector(x0 + PLINTH / 2, y0 + PLINTH / 2, PLINTH_HEIGHT + SPHERE_RADIUS) * millimeter,
                            "radius" : SPHERE_RADIUS * millimeter
                        });

                applyRenderMaterial(context, mergeMaps(swatch.definition, {
                                "parts" : qCreatedBy(sphereId, EntityType.BODY),
                                "setMaterial" : true
                            }));
                swatchCount += 1;
            }
        }

        // All plinths in one call: matte gray PLA.
        var plinthQueries = [];
        for (var plinthId in plinthIds)
            plinthQueries = append(plinthQueries, qCreatedBy(plinthId, EntityType.BODY));
        applyRenderMaterial(context, {
                    "parts" : qUnion(plinthQueries),
                    "family" : RenderFamily.PLASTIC_MATTE,
                    "printColor" : PrintColor.GRAY,
                    "setMaterial" : true
                });

        // The info message lists the row order so a reader can match rows (Y = 60 x (row - 1)) to families.
        // Plastic, satin keeps the part's own color, so its single sphere shows Onshape's default color.
        var rowList = "";
        for (var i = 0; i < size(rowNames); i += 1)
            rowList = rowList ~ (i == 0 ? "" : "; ") ~ rowNames[i];
        reportFeatureInfo(context, id, toString(swatchCount) ~ " swatches. Rows from Y 0: " ~ rowList);
    });
