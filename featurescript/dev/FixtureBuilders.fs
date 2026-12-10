FeatureScript 3132;
// DEV ONLY. Builds the hand-drawn fixtures from docs/fixture-drawings.md, so Bill doesn't have to
// model them. Never ships to students. Insert each feature into its own Part Studio of the
// Fixtures document. Dimensions in mm, +Z up, positions as in the drawings.
//
// "Set colors" (on by default) applies the Phase 0 colors. Turn it off to set them by hand with
// Edit appearance instead, as a student would.
import(path : "onshape/std/common.fs", version : "3132.0");

function mm(x is number, y is number, z is number) returns Vector
{
    return vector(x, y, z) * millimeter;
}

function rgb(r is number, g is number, b is number, a is number) returns Color
{
    return color(r / 255, g / 255, b / 255, a);
}

function cyl(context is Context, id is Id, x is number, y is number, z0 is number, z1 is number, r is number)
{
    fCylinder(context, id, { "bottomCenter" : mm(x, y, z0), "topCenter" : mm(x, y, z1), "radius" : r * millimeter });
}

function name(context is Context, part is Query, partName is string)
{
    setProperty(context, { "entities" : part, "propertyType" : PropertyType.NAME, "value" : partName });
}

function paint(context is Context, entities is Query, c is Color)
{
    setProperty(context, { "entities" : entities, "propertyType" : PropertyType.APPEARANCE, "value" : c });
}

function drill(context is Context, id is Id, target is Query, tools is Query)
{
    opBoolean(context, id, { "tools" : tools, "targets" : target, "operationType" : BooleanOperationType.SUBTRACTION });
}

annotation { "Feature Type Name" : "RK-03 Face appearances",
        "Feature Type Description" : "Dev fixture: RK-03 parts A to C (docs/fixture-drawings.md)." }
export const rk03FaceAppearances = defineFeature(function(context is Context, id is Id, definition is map)
    precondition
    {
        annotation { "Name" : "Set colors", "Default" : true }
        definition.setColors is boolean;
    }
    {
        fCuboid(context, id + "A", { "corner1" : mm(0, 0, 0), "corner2" : mm(50, 50, 50) });
        fCuboid(context, id + "B", { "corner1" : mm(80, 0, 0), "corner2" : mm(130, 50, 50) });
        fCuboid(context, id + "C", { "corner1" : mm(160, 0, 0), "corner2" : mm(220, 60, 4) });
        const a = qCreatedBy(id + "A", EntityType.BODY);
        const b = qCreatedBy(id + "B", EntityType.BODY);
        const c = qCreatedBy(id + "C", EntityType.BODY);
        name(context, a, "A");
        name(context, b, "B");
        name(context, c, "C");
        if (definition.setColors)
        {
            paint(context, a, rgb(168, 34, 41, 1));
            paint(context, b, rgb(90, 140, 60, 1));
            paint(context, c, rgb(120, 180, 220, 0.4));
            // A's top face (+Z) and B's front face (-Y).
            paint(context, qContainsPoint(qCreatedBy(id + "A", EntityType.FACE), mm(25, 25, 50)), rgb(32, 82, 192, 1));
            paint(context, qContainsPoint(qCreatedBy(id + "B", EntityType.FACE), mm(105, 0, 25)), rgb(168, 34, 41, 1));
        }
    }, { "setColors" : true });

annotation { "Feature Type Name" : "RK-04 Pivot arm parts",
        "Feature Type Description" : "Dev fixture: RK-04 base plate, pin, arm and hub, in their assembled positions." }
export const rk04PivotArmParts = defineFeature(function(context is Context, id is Id, definition is map)
    precondition
    {
        annotation { "Name" : "Set colors", "Default" : true }
        definition.setColors is boolean;
    }
    {
        // Base plate 160 x 100 x 8, four 5.5 holes at X 20/50/80/110, Y 20, and an 8 hole at X 130, Y 70.
        fCuboid(context, id + "base", { "corner1" : mm(0, 0, 0), "corner2" : mm(160, 100, 8) });
        const holeXs = [20, 50, 80, 110];
        for (var i = 0; i < size(holeXs); i += 1)
        {
            cyl(context, id + ("baseHole" ~ i), holeXs[i], 20, -1, 9, 2.75);
        }
        cyl(context, id + "basePivotHole", 130, 70, -1, 9, 4);
        drill(context, id + "baseDrill", qCreatedBy(id + "base", EntityType.BODY), qUnion([
                        qCreatedBy(id + "baseHole0", EntityType.BODY), qCreatedBy(id + "baseHole1", EntityType.BODY),
                        qCreatedBy(id + "baseHole2", EntityType.BODY), qCreatedBy(id + "baseHole3", EntityType.BODY),
                        qCreatedBy(id + "basePivotHole", EntityType.BODY)]));

        // Pin 8 x 30, from the bottom of the base.
        cyl(context, id + "pin", 130, 70, 0, 30, 4);

        // Arm 120 x 20 x 6 with R10 ends and an 8 hole on the left end's center, built along +X
        // with the hole at the origin, then turned 30 degrees and moved onto the pin.
        fCuboid(context, id + "armBar", { "corner1" : mm(0, -10, 8), "corner2" : mm(100, 10, 14) });
        cyl(context, id + "armEnd0", 0, 0, 8, 14, 10);
        cyl(context, id + "armEnd1", 100, 0, 8, 14, 10);
        opBoolean(context, id + "armJoin", {
                    "tools" : qUnion([qCreatedBy(id + "armBar", EntityType.BODY), qCreatedBy(id + "armEnd0", EntityType.BODY),
                            qCreatedBy(id + "armEnd1", EntityType.BODY)]),
                    "operationType" : BooleanOperationType.UNION
                });
        cyl(context, id + "armHole", 0, 0, 7, 15, 4);
        drill(context, id + "armDrill", qCreatedBy(id + "armBar", EntityType.BODY), qCreatedBy(id + "armHole", EntityType.BODY));
        opTransform(context, id + "armPlace", {
                    "bodies" : qCreatedBy(id + "armBar", EntityType.BODY),
                    "transform" : transform(mm(130, 70, 0)) * rotationAround(line(mm(0, 0, 0), vector(0, 0, 1)), 30 * degree)
                });

        // Hub 24 x 12 with an 8 bore, on the arm around the pin.
        cyl(context, id + "hub", 130, 70, 14, 26, 12);
        cyl(context, id + "hubBore", 130, 70, 13, 27, 4);
        drill(context, id + "hubDrill", qCreatedBy(id + "hub", EntityType.BODY), qCreatedBy(id + "hubBore", EntityType.BODY));

        const base = qCreatedBy(id + "base", EntityType.BODY);
        const pin = qCreatedBy(id + "pin", EntityType.BODY);
        const arm = qCreatedBy(id + "armBar", EntityType.BODY);
        const hub = qCreatedBy(id + "hub", EntityType.BODY);
        name(context, base, "Base plate");
        name(context, pin, "Pin");
        name(context, arm, "Arm");
        name(context, hub, "Hub");
        if (definition.setColors)
        {
            paint(context, base, rgb(30, 30, 32, 1));
            paint(context, pin, rgb(150, 150, 152, 1));
            paint(context, arm, rgb(168, 34, 41, 1));
            paint(context, hub, rgb(182, 186, 191, 1));
        }
    }, { "setColors" : true });

annotation { "Feature Type Name" : "RK-04 Standoff",
        "Feature Type Description" : "Dev fixture: RK-04 standoff, 10 x 20 with a 5 bore, bottom center at the origin." }
export const rk04Standoff = defineFeature(function(context is Context, id is Id, definition is map)
    precondition
    {
        annotation { "Name" : "Set colors", "Default" : true }
        definition.setColors is boolean;
    }
    {
        cyl(context, id + "standoff", 0, 0, 0, 20, 5);
        cyl(context, id + "bore", 0, 0, -1, 21, 2.5);
        drill(context, id + "drill", qCreatedBy(id + "standoff", EntityType.BODY), qCreatedBy(id + "bore", EntityType.BODY));
        const part = qCreatedBy(id + "standoff", EntityType.BODY);
        name(context, part, "Standoff");
        if (definition.setColors)
        {
            paint(context, part, rgb(200, 160, 60, 1));
        }
    }, { "setColors" : true });
