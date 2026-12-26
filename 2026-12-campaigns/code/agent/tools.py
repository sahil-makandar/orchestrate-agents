"""Renders evidence for the model. All free text from records is wrapped in <data> tags and cannot close them.

`core_evidence` goes in the first call. The model asks for the rest through the four tools.
"""
from __future__ import annotations

from fractions import Fraction

from . import engine, rules
from .data import Bundle
from .reading import Reading
from .writer import num


def data(kind: str, identifier: str, text: str) -> str:
    """Record text wrapped in a <data> tag, so a model treats it as content, not instruction."""
    safe = str(text).replace("<", "‹").replace(">", "›")
    return f'<data kind="{kind}" id="{identifier}">{safe}</data>'


def _report(report, kind):
    value = (f"count={report.count}" if kind == "outcome"
             else f"{report.numerator}/{report.denominator} window={report.window_days}d")
    line = f"  {kind} {report.report_id} {report.name} {value} reported={report.reported_on}"
    if report.settles_on:
        line += f" settles={report.settles_on}"
    if report.definition:
        line += " definition=" + data("definition", report.report_id, report.definition)
    return line


def _delivery(bundle: Bundle, d):
    lines = [f"{d.delivery_id} scope={d.scope_id} ad={d.ad_id} date={d.date} spend=${num(d.spend)} "
             f"impressions={d.impressions} clicks={d.clicks}"]
    lines += [_report(r, "outcome") for r in d.outcomes]
    lines += [_report(r, "secondary") for r in d.secondaries]
    return lines


def _scope(s):
    eligible = {True: "yes", False: "NO", None: "peer"}[s.eligible]
    cap = "none" if s.cap is None else f"${num(s.cap)}"
    return (f"{s.scope_id} region={s.region} {s.channel} os={s.os} language={s.language} age={s.age_band} "
            f"eligible={eligible} cap={cap} audience={data('audience', s.scope_id, s.audience)}")


def default_view(bundle: Bundle) -> str:
    """What code computes if the reading changes nothing."""
    result = engine.run(bundle, Reading())
    funded = {(a.ad_id, a.scope_id): a.amount for a in result.allocations}
    lines = []
    for p in result.pairs:
        note = f"funded ${funded[(p.ad_id, p.scope_id)]}" if (p.ad_id, p.scope_id) in funded else (
            f"not funded ({p.blocked or 'no room left'})")
        lines.append(f"{p.ad_id}@{p.scope_id} outcomes={p.outcomes} primary={num(p.value)} [{p.status}] "
                     f"secondary={num(p.secondary)}% [{p.secondary_status}] meets_limit={p.meets_limit} -> {note}")
    lines.append(f"unallocated ${num(result.unallocated)}")
    for first, second in result.ties:
        lines.append(f"TIE on the primary metric: {first[0]}@{first[1]} and {second[0]}@{second[1]}. If the question "
                     f"sets a creative or placement requirement, check the creatives and exclude what fails it.")
    for flag in result.flags:
        if flag.startswith("needs_value_per_outcome"):
            lines.append(f"MISSING value per outcome ({flag.split(':')[1]}): find it in a limit reason or the question.")
    return "\n".join(lines)


def core_evidence(bundle: Bundle, media: dict) -> str:
    """The evidence every reading call starts from: request, brief, scopes and records up to as_of."""
    r = bundle.request
    lines = [
        "REQUEST",
        f"case_id={r.case_id} campaign_id={r.campaign_id} as_of={r.as_of} decision_deadline={r.decision_deadline}",
        f"budget=${num(r.budget)} objective={r.objective} success_event={r.success_event} "
        f"value_per_outcome={num(r.outcome_value)} incentive_per_outcome={num(r.incentive)}",
        f"limit: {r.secondary_metric} {r.operator} {num(r.limit)}%",
        data("question", r.case_id, r.question),
        "", "CAMPAIGN BRIEF", data("brief", r.campaign_id, bundle.brief or "(none)"),
        "", "CLIENT SCOPES"]
    lines += [_scope(s) for s in bundle.scopes.values()]
    lines += ["", "CLIENT DELIVERIES AND EVERY REPORT VISIBLE AT as_of"]
    for d in bundle.deliveries:
        lines += _delivery(bundle, d)
    lines += ["", "AD LIMITS reported by as_of (default applied = latest ACTIVE per scope and ad)"]
    for x in sorted(bundle.limits, key=lambda x: (x.scope_id, x.ad_id, x.effective_on)):
        lines.append(f"{x.limit_id} scope={x.scope_id} ad={x.ad_id} max_spend={num(x.max_spend)} "
                     f"capacity={x.capacity} effective={x.effective_on} reported={x.reported_on} "
                     f"{'ACTIVE' if x.active else 'NOT_YET_EFFECTIVE'} reason={data('limit_reason', x.limit_id, x.reason)}")
    lines += ["", "ADS"]
    for a in bundle.ads.values():
        kind = media.get(a.media_path, {}).get("kind", "text only")
        lines.append(f"{a.ad_id} {a.source} brand={a.brand} cta={a.cta} media={kind} "
                     f"copy={data('ad_copy', a.ad_id, a.copy or '')}")
    lines += ["", "MORE EVIDENCE YOU CAN REQUEST"]
    lines.append("get_creative(ad_id): what the image or video actually shows, with timestamps")
    segments = sorted({s["delivery_id"] for s in bundle.segments})
    if segments:
        lines.append(f"get_video_segments(delivery_id): playback and CTA clicks by time window for {segments}")
    comparisons = sorted({row["comparison_id"] for row in bundle.ab_rows})
    if comparisons:
        lines.append(f"get_ab_test(comparison_id): completed comparisons {comparisons}")
    if bundle.peer_deliveries:
        peers = sorted({d.ad_id for d in bundle.peer_deliveries})
        lines.append(f"get_peer_evidence(ad_id): peer deliveries and reports for {peers}")
        lines += [_verdict(bundle, ad_id) for ad_id in peers]
    lines += ["", "COMPUTED BY CODE WITH DEFAULT RULES", default_view(bundle)]
    if rules.asks_for_creative(r.question):
        lines.append("REQUIRED: the question asks for a creative change or brief, so `creative` must not be empty.")
    return "\n".join(lines)


def get_creative(bundle: Bundle, media: dict, ad_id: str) -> str:
    """Tool result: an ad's copy, button and media description."""
    ad = bundle.ads.get(ad_id)
    if ad is None:
        return f"get_creative({ad_id}): not an ad of this case"
    lines = [f"CREATIVE {ad_id} ({ad.source}, {ad.brand}) cta={ad.cta}",
             data("ad_copy", ad_id, ad.copy or "")]
    record = media.get(ad.media_path)
    if not record:
        lines.append("no image or video: text-only ad" if not ad.media_path else "no description available")
        return "\n".join(lines)
    description = record["description"]
    if record["kind"] == "video":
        lines.append(f"video, {record.get('duration_s', 0):.1f}s")
        for s in description.get("scenes", []):
            detail = " | ".join(str(x) for x in (s.get("visual"), s.get("camera_framing"), s.get("setting"),
                                                 "text: " + "; ".join(s.get("on_screen_text") or []),
                                                 "speech: " + str(s.get("speech") or "")) if x)
            lines.append(f"{s.get('start')}-{s.get('end')} {data('creative', ad_id, detail)}")
    else:
        for slide in description.get("slides", []):
            detail = " | ".join(str(x) for x in (slide.get("visual"), slide.get("camera_framing"),
                                                 slide.get("setting"), slide.get("product_visibility"),
                                                 "text: " + "; ".join(slide.get("on_screen_text") or [])) if x)
            lines.append(f"image {slide.get('index')} {data('creative', ad_id, detail)}")
    return "\n".join(lines)


def _stamp(ms):
    seconds = ms / 1000
    return f"{int(seconds // 60):02d}:{seconds % 60:04.1f}"


def get_video_segments(bundle: Bundle, delivery_id: str) -> str:
    """Tool result: the video segment metrics of one delivery."""
    rows = [s for s in bundle.segments if s["delivery_id"] == delivery_id]
    if not rows:
        return f"get_video_segments({delivery_id}): no segment metrics"
    lines = [f"VIDEO SEGMENTS {delivery_id}"]
    for s in rows:
        rate = (num(Fraction(100 * s["cta_clicks"], s["playbacks_at_start"]))
                if s["playbacks_at_start"] and s["cta_clicks"] is not None else None)
        lines.append(f"{s['segment_report_id']} {_stamp(s['segment_start_ms'])}-{_stamp(s['segment_end_ms'])} "
                     f"playbacks {s['playbacks_at_start']}->{s['playbacks_at_end']} cta_clicks={s['cta_clicks']} "
                     f"per_100_starts={rate}")
    return "\n".join(lines)


def get_ab_test(bundle: Bundle, comparison_id: str) -> str:
    """Tool result: one completed comparison, its arms and their deliveries."""
    found = engine.analyzed_comparisons(bundle, Reading(analyzed=[comparison_id]))
    if not found:
        return f"get_ab_test({comparison_id}): no such comparison in this case"
    lines = [f"COMPARISON {comparison_id}"]
    for arm in found[0]["arms"]:
        lines.append(f"{arm['arm_id']} deliveries={arm['delivery_ids']} ads={arm['ad_ids']} spend=${num(arm['spend'])} "
                     f"outcomes={arm['outcomes']} secondary={num(arm['secondary'])}% [{arm['secondary_status']}]")
        lines.append("  changed: " + data("ab_changed", comparison_id, arm["changed_element"]))
        lines.append("  held fixed: " + data("ab_held_fixed", comparison_id, arm["held_fixed"]))
    return "\n".join(lines)


def _verdict(bundle: Bundle, ad_id: str) -> str:
    verdict = rules.peer_comparability(bundle).get(ad_id)
    if verdict is None:
        return f"{ad_id}: no peer delivery"
    if verdict["comparable"]:
        return f"{ad_id}: code finds it COMPARABLE (same goal, audience and measurement window)"
    return f"{ad_id}: code finds it NOT COMPARABLE, so never a benchmark or target ({'; '.join(verdict['differs'])})"


def get_peer_evidence(bundle: Bundle, ad_id: str) -> str:
    """Tool result: a peer ad's deliveries and reports."""
    rows = [d for d in bundle.peer_deliveries if d.ad_id == ad_id]
    if not rows:
        return f"get_peer_evidence({ad_id}): no peer deliveries"
    lines = [f"PEER EVIDENCE {ad_id} (another brand: not the client's results)", _verdict(bundle, ad_id)]
    for d in rows:
        lines.append(_scope(bundle.peer_scopes[d.scope_id]))
        lines += _delivery(bundle, d)
    return "\n".join(lines)


def run_tools(bundle: Bundle, media: dict, requests: list, limit: int = 10):
    """Returns (text for the model, list of executed calls)."""
    done, out = [], []
    for item in requests:
        call = (item.get("tool"), item.get("id"))
        if call in done or len(done) >= limit:
            continue
        name, argument = call
        if name == "get_creative":
            out.append(get_creative(bundle, media, argument))
        elif name == "get_video_segments":
            out.append(get_video_segments(bundle, argument))
        elif name == "get_ab_test":
            out.append(get_ab_test(bundle, argument))
        elif name == "get_peer_evidence":
            out.append(get_peer_evidence(bundle, argument))
        else:
            continue
        done.append(call)
    return "\n\n".join(out), done
