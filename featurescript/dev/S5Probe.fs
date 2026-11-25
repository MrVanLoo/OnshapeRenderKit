// rk-eval-lambda: spike S5 probe (docs/spikes/S5.md). Not a Feature Studio, so no header or imports.
// renderq.onshape.fseval strips these leading // lines and POSTs the function below to
// /api/partstudios/d/{did}/{wvm}/{wvmid}/e/{eid}/featurescript through OnshapeClient: one call per Part Studio.
// Run it with spikes/s5/run_s5.py (dry run by default). Lines marked VERIFY are std-library guesses.
//
// Returns { probeVersion, partCount, parts, request }, where each part is
// { id, name, renderKit, material : { name, densityGPerCm3 }, color : { red, green, blue, alpha }, box : { min, max } }.
// A value the probe couldn't read comes back undefined (the Python side reads it as None or a missing key).
function(context is Context, queries is map)
{
    // VERIFY: qAllSolidBodies() returns every solid part, the same question RenderCheck.fs asks.
    const bodies = evaluateQuery(context, qAllSolidBodies());
    var parts = [];
    for (var body in bodies)
    {
        // VERIFY: transientQueriesToStrings on one body returns one string, the same id the REST API
        // calls partId (like "JHD"). This is the join key candidate S5 decides on.
        const partId = transientQueriesToStrings(body);

        // VERIFY: `try silent(expression)` evaluates to undefined instead of throwing.
        // VERIFY: getProperty with PropertyType.NAME returns the parts-list name as a string.
        const name = try silent(getProperty(context, { "entity" : body, "propertyType" : PropertyType.NAME }));

        // VERIFY: getProperty with PropertyType.MATERIAL returns a Material map { "name", "density" }, and
        // undefined (or a throw) when no material is assigned. S5 records the exact library names it returns.
        const material = try silent(getProperty(context, { "entity" : body, "propertyType" : PropertyType.MATERIAL }));
        var materialOut = undefined;
        if (material != undefined)
        {
            // VERIFY: density is a ValueWithUnits, and dividing by (gram / centimeter ^ 3) leaves a plain number.
            materialOut = {
                    "name" : try silent(material.name),
                    "densityGPerCm3" : try silent(material.density / (gram / centimeter ^ 3))
                };
        }

        // VERIFY: getProperty with PropertyType.APPEARANCE returns a Color map { red, green, blue, alpha }
        // in 0..1, and it shows a hand-set parts-list appearance (RK-03 part D, spike S3).
        const appearance = try silent(getProperty(context, { "entity" : body, "propertyType" : PropertyType.APPEARANCE }));
        var colorOut = undefined;
        if (appearance != undefined)
        {
            colorOut = {
                    "red" : try silent(appearance.red),
                    "green" : try silent(appearance.green),
                    "blue" : try silent(appearance.blue),
                    "alpha" : try silent(appearance.alpha)
                };
        }

        // VERIFY: getAttributes with "name" returns only the attribute Render Material sets with that name
        // (an array, expected length 0 or 1; RenderMaterial.fs asks whether setAttribute replaces or adds).
        const renderKit = try silent(getAttributes(context, { "entities" : body, "name" : "renderKit" }));

        // VERIFY: evBox3d takes "topology" and "tight", and its corners are length Vectors that divide
        // by meter into plain numbers. The box is in the Part Studio's frame, in meters.
        const box = try silent(evBox3d(context, { "topology" : body, "tight" : true }));
        var boxOut = undefined;
        if (box != undefined)
        {
            boxOut = {
                    "min" : [box.minCorner[0] / meter, box.minCorner[1] / meter, box.minCorner[2] / meter],
                    "max" : [box.maxCorner[0] / meter, box.maxCorner[1] / meter, box.maxCorner[2] / meter]
                };
        }

        // VERIFY: a map literal keeps keys whose value is undefined, or drops them; the Python side handles both.
        parts = append(parts, {
                    "id" : partId,
                    "name" : name,
                    "renderKit" : renderKit,
                    "material" : materialOut,
                    "color" : colorOut,
                    "box" : boxOut
                });
    }

    // VERIFY (S5): a variable that Render Request sets with setVariable is visible to an evaluation lambda,
    // which sees the Part Studio at the end of its feature list, and it can hold a nested map.
    // getVariable's third argument is the value when the variable isn't set (RenderRequest.fs uses the same form).
    const request = try silent(getVariable(context, "renderKit_request", undefined));

    return {
            "probeVersion" : 1,
            "partCount" : size(parts),
            "parts" : parts,
            "request" : request
        };
}
