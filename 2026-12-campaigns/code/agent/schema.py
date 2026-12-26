"""JSON schemas for the two model calls, built per case so ids are restricted to that case's bundle.

`check` is our own validator: providers enforce the schema to different degrees, so it is always re-checked.
"""
from __future__ import annotations

from .data import Bundle

TOOL_NAMES = ["get_creative", "get_video_segments", "get_ab_test", "get_peer_evidence"]
NONE = "none"  # enum placeholder when a case has no ids of a kind (an empty enum is invalid)


def _enum(values):
    values = sorted(set(values))
    return {"type": "string", "enum": values or [NONE]}


def _object(**properties):
    return {"type": "object", "additionalProperties": False, "required": list(properties), "properties": properties}


def _array(items):
    return {"type": "array", "items": items}


def _maybe(schema):
    return {"anyOf": [schema, {"type": "null"}]}


def _ref(name):
    return {"$ref": f"#/$defs/{name}"}


STRING, NUMBER, INTEGER, BOOLEAN = {"type": "string"}, {"type": "number"}, {"type": "integer"}, {"type": "boolean"}
STRINGS = _array(STRING)


def with_shared_cap(schema: dict) -> dict:
    """The same schema plus a shared_cap key: offered only when the question states one."""
    extra = _maybe(_object(usd=NUMBER, ad_ids=_array(_ref("ad")), source_id=_ref("source"), reason=STRING))
    return dict(schema, required=schema["required"] + ["shared_cap"],
                properties=dict(schema["properties"], shared_cap=extra))


def reading_schema(bundle: Bundle) -> dict:
    """JSON schema of the reading reply for this case."""
    deliveries = bundle.deliveries + bundle.peer_deliveries
    comparisons = [row["comparison_id"] for row in bundle.ab_rows]
    defs = {
        "source": _enum(bundle.source_ids()),
        "delivery": _enum(d.delivery_id for d in deliveries),
        "report": _enum(r.report_id for d in deliveries for r in d.outcomes + d.secondaries),
        "limit": _enum(x.limit_id for x in bundle.limits if x.active),
        "scope": _enum(bundle.scopes),
        "ad": _enum(bundle.ads),
        "comparison": _enum(comparisons),
        "focus": _enum([d.delivery_id for d in deliveries] + [s["segment_report_id"] for s in bundle.segments]
                       + list(bundle.ads)),
    }
    cite = dict(source_id=_ref("source"), reason=STRING)
    schema = _object(
        tool_requests=_array(_object(tool=_enum(TOOL_NAMES),
                                     id=_enum(list(bundle.ads) + [d.delivery_id for d in deliveries] + comparisons))),
        snapshots=_array(_object(delivery_id=_ref("delivery"), kind=_enum(["outcome", "secondary"]),
                                 use_report_id=_maybe(_ref("report")),
                                 status=_maybe(_enum(["confirmed", "pending", "unavailable", "partial_window"])),
                                 **cite)),
        limits=_array(_object(scope_id=_ref("scope"), ad_id=_ref("ad"), use_limit_id=_maybe(_ref("limit")),
                              indivisible=BOOLEAN, **cite)),
        value_per_outcome=_array(_object(usd=NUMBER, ad_id=_maybe(_ref("ad")), **cite)),
        incentive_per_outcome=_maybe(_object(usd=NUMBER, **cite)),
        projection=_maybe(_object(**cite)),
        rules=_array(_object(type=_enum(["min_confirmed_outcomes", "max_one_booking", "exclude_ad",
                                         "extra_secondary_limit"]),
                             count=_maybe(INTEGER), ad_id=_maybe(_ref("ad")), scope_id=_maybe(_ref("scope")),
                             metric=_maybe(STRING), operator=_maybe(_enum(["<=", ">="])), limit_pct=_maybe(NUMBER),
                             **cite)),
        proposed_test=_maybe(_object(
            base_ad=_maybe(_ref("ad")),
            arms=_array(_object(label=STRING, ad_id=_maybe(_ref("ad")), change=_maybe(STRING))), varied=STRINGS, held_fixed=STRINGS, decision_rule=STRING,
            price_per_arm=_maybe(NUMBER), n_arms=_maybe(INTEGER), fees=_maybe(NUMBER), start=_maybe(STRING),
            delivery_days=_maybe(INTEGER), required_per_arm=_maybe(INTEGER), available_per_arm=_maybe(INTEGER),
            assigned_per_day=_maybe(INTEGER), review_days=_maybe(INTEGER), result_needed_by=_maybe(STRING),
            source_ids=_array(_ref("source")))),
        creative=_array(_object(ad_id=_maybe(_ref("ad")), element=STRING, proposed_change=STRING,
                                reference=_maybe(STRING), source_id=_maybe(_ref("source")), reason=STRING)),
        focus_records=_array(_object(source_id=_ref("focus"), reason=STRING)),
        also_compare=_array(_ref("comparison")),
        peers=_array(_object(ad_id=_ref("ad"), use=_enum(["idea_only", "benchmark", "ignore"]), reason=STRING)),
        unapplied_notes=_array(_object(rule_needed=STRING, source_id=_ref("source"), quote=STRING)),
        notes=STRINGS,
    )
    schema["$defs"] = defs
    return schema


def prose_schema(bundle: Bundle, comparison_ids) -> dict:
    """JSON schema of the text reply for this case and its analyzed comparisons."""
    schema = _object(
        rationale=STRING,
        findings=_array(_object(comparison_id=_enum(comparison_ids), finding=STRING, varied=STRINGS,
                                held_fixed=STRINGS)),
        decision_rule=_maybe(STRING),
        creative=_array(_object(ad_variant_id=_maybe(_ref("ad")), element=STRING, proposed_change=STRING,
                                reference=_maybe(STRING), source_id=_maybe(_ref("source")), reason=STRING)),
    )
    schema["$defs"] = {"ad": _enum(bundle.ads), "source": _enum(bundle.source_ids())}
    return schema


def empty_value(schema: dict):
    """Value used when a provider omits a key that may legitimately be empty."""
    if "anyOf" in schema:
        return None
    if schema.get("type") == "array":
        return []
    return ...


def fill_missing(value, schema):
    if isinstance(value, dict):
        for name, sub in schema["properties"].items():
            if name not in value and empty_value(sub) is not ...:
                value[name] = empty_value(sub)
    return value


def check(value, schema, defs=None, path="$") -> list:
    """Problems with `value` against the subset of JSON Schema used above."""
    defs = schema.get("$defs", defs or {})
    if "$ref" in schema:
        return check(value, defs[schema["$ref"].rsplit("/", 1)[1]], defs, path)
    if "anyOf" in schema:
        options = [check(value, option, defs, path) for option in schema["anyOf"]]
        return [] if any(not o for o in options) else min(options, key=len)
    kind = schema["type"]
    if kind == "null":
        return [] if value is None else [f"{path}: must be null"]
    if kind == "object":
        if not isinstance(value, dict):
            return [f"{path}: must be an object"]
        problems = [f"{path}: missing key {k!r}" for k in schema["required"] if k not in value]
        problems += [f"{path}: key {k!r} is not allowed" for k in value if k not in schema["properties"]]
        for name, sub in schema["properties"].items():
            if name in value:
                problems += check(value[name], sub, defs, f"{path}.{name}")
        return problems
    if kind == "array":
        if not isinstance(value, list):
            return [f"{path}: must be an array"]
        return [p for i, item in enumerate(value) for p in check(item, schema["items"], defs, f"{path}[{i}]")]
    ok = {"string": isinstance(value, str), "boolean": isinstance(value, bool),
          "integer": isinstance(value, int) and not isinstance(value, bool),
          "number": isinstance(value, (int, float)) and not isinstance(value, bool)}[kind]
    if not ok:
        return [f"{path}: must be a {kind}"]
    if "enum" in schema and value not in schema["enum"]:
        return [f"{path}: {value!r} is not one of the ids/values available for this case"]
    return []
