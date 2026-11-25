"""FeatureScript evaluation: POST a lambda to a Part Studio and decode what it returns.

One evaluation is one call (docs/plan.md, "Onshape API budget"). Against a version or
microversion the client caches the answer forever, so a rerun is free.

The response wraps every value in a typed message, for example::

    {"result": {"btType": "BTFSValueMap-1062", "message": {"value": [
        {"message": {"key": {"btType": "BTFSValueString-1422", "message": {"value": "partCount"}},
                     "value": {"btType": "BTFSValueNumber-772", "message": {"value": 3}}}}]}}}

Older answers name the type in ``typeName`` instead of ``btType``. `decode` turns either form into
plain Python. The exact shapes are a guess until spike S5 records real cassettes; the synthetic
cassettes in fixtures/cassettes/synthetic/ follow this docstring.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from renderq.config import REPO_ROOT
from renderq.onshape.client import OnshapeClient, PlannedCall
from renderq.onshape.links import DocRef

S5_PROBE = REPO_ROOT / "featurescript" / "dev" / "S5Probe.fs"
LAMBDA_MARKER = "// rk-eval-lambda"


class FsEvalError(ValueError):
    pass


def load_lambda(path: Path = S5_PROBE) -> str:
    """The function text from an `rk-eval-lambda` file, without its leading comment block."""
    text = path.read_text(encoding="utf-8")
    if not text.startswith(LAMBDA_MARKER):
        raise FsEvalError(f"{path.name} is not an evaluation lambda (first line must start {LAMBDA_MARKER!r})")
    lines = text.splitlines()
    while lines and (not lines[0].strip() or lines[0].lstrip().startswith("//")):
        lines.pop(0)
    script = "\n".join(lines).strip() + "\n"
    if not script.startswith("function"):
        raise FsEvalError(f"{path.name}: the lambda must start with `function(context is Context, ...)`")
    return script


def featurescript_path(ref: DocRef) -> str:
    return ref.api_path("partstudios", "/featurescript")


def plan_evaluation(ref: DocRef) -> PlannedCall:
    return PlannedCall("POST", featurescript_path(ref), 1, "FeatureScript evaluation")


def evaluate(client: OnshapeClient, ref: DocRef, script: str, *, note: str = "FeatureScript evaluation") -> Any:
    """POST `script` to the Part Studio. Returns the raw JSON answer, or None from a dry-run client."""
    body = {"script": script, "queries": []}
    return client.request("POST", featurescript_path(ref), json_body=body, note=note).json()


# -- decoding ---------------------------------------------------------------------------------


def _type_name(v: dict[str, Any]) -> str:
    raw = str(v.get("btType") or v.get("typeName") or "")
    return raw.split("-", 1)[0]


def decode(v: Any) -> Any:
    """A BTFSValue (map, array, string, number, boolean, undefined, ...) as plain Python."""
    if not isinstance(v, dict):
        return v
    kind = _type_name(v)
    msg = v.get("message", {})
    if not isinstance(msg, dict):
        raise FsEvalError(f"unexpected FeatureScript value {v!r:.200}")
    if kind == "BTFSValueMap":
        out: dict[Any, Any] = {}
        for entry in msg.get("value", []):
            em = entry.get("message", entry)
            key = decode(em.get("key"))
            if isinstance(key, list):
                key = tuple(key)
            out[key] = decode(em.get("value"))
        return out
    if kind == "BTFSValueArray":
        return [decode(x) for x in msg.get("value", [])]
    if kind in ("BTFSValueUndefined", ""):
        return msg.get("value") if kind == "" else None
    if kind == "BTFSValueWithUnits":
        # A value with units arrives as { value, unitToPower }; keep both so S5 sees what came back.
        return {"value": msg.get("value"), "units": msg.get("unitToPower")}
    # BTFSValueString, BTFSValueNumber, BTFSValueBoolean, BTFSValueEnum and friends carry `value`.
    return msg.get("value")


def decode_response(raw: Any) -> Any:
    """The decoded `result` of a /featurescript answer. Raises if Onshape reported an error."""
    if not isinstance(raw, dict):
        raise FsEvalError("the FeatureScript answer is not a JSON object")
    problems = [n for n in raw.get("notices", []) if _notice_level(n) == "ERROR"]
    if "result" not in raw or raw["result"] is None:
        detail = "; ".join(_notice_text(n) for n in problems) or "no result"
        raise FsEvalError(f"FeatureScript evaluation failed: {detail}")
    return decode(raw["result"])


def _notice_level(n: Any) -> str:
    msg = n.get("message", n) if isinstance(n, dict) else {}
    return str(msg.get("level", "")).upper() if isinstance(msg, dict) else ""


def _notice_text(n: Any) -> str:
    msg = n.get("message", n) if isinstance(n, dict) else {}
    return str(msg.get("message", "")) if isinstance(msg, dict) else str(n)


# -- the S5 probe's answer ---------------------------------------------------------------------


@dataclass
class ProbePart:
    id: str | None
    name: str | None
    render_kit: Any
    material_name: str | None
    density_g_cm3: float | None
    rgba: tuple[float, float, float, float] | None
    box_min: list[float] | None
    box_max: list[float] | None

    @property
    def rgb8(self) -> tuple[int, int, int] | None:
        """8-bit sRGB, if Onshape's appearance channels are already sRGB in 0..1 (S5 checks that)."""
        if self.rgba is None:
            return None
        r, g, b, _ = self.rgba
        return (round(r * 255), round(g * 255), round(b * 255))


@dataclass
class ProbeResult:
    probe_version: int | None
    parts: list[ProbePart] = field(default_factory=list)
    request: Any = None


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def _vec(v: Any) -> list[float] | None:
    if isinstance(v, list) and len(v) == 3 and all(_num(x) is not None for x in v):
        return [float(x) for x in v]
    return None


def _map(v: Any) -> dict[str, Any]:
    return v if isinstance(v, dict) else {}


def parse_probe(decoded: Any) -> ProbeResult:
    if not isinstance(decoded, dict):
        raise FsEvalError("the S5 probe should return a map")
    parts: list[ProbePart] = []
    for p in decoded.get("parts") or []:
        if not isinstance(p, dict):
            continue
        mat = _map(p.get("material"))
        col = _map(p.get("color"))
        rgba: tuple[float, float, float, float] | None = None
        if col:
            ch = [_num(col.get(k)) for k in ("red", "green", "blue", "alpha")]
            if all(c is not None for c in ch[:3]):
                rgba = (ch[0] or 0.0, ch[1] or 0.0, ch[2] or 0.0, 1.0 if ch[3] is None else ch[3])
        box = _map(p.get("box"))
        parts.append(
            ProbePart(
                id=p.get("id") if isinstance(p.get("id"), str) else None,
                name=p.get("name") if isinstance(p.get("name"), str) else None,
                render_kit=p.get("renderKit"),
                material_name=mat.get("name") if isinstance(mat.get("name"), str) else None,
                density_g_cm3=_num(mat.get("densityGPerCm3")),
                rgba=rgba,
                box_min=_vec(box.get("min")),
                box_max=_vec(box.get("max")),
            )
        )
    version = _num(decoded.get("probeVersion"))
    return ProbeResult(int(version) if version is not None else None, parts, decoded.get("request"))
