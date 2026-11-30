"""The counting rules and the ratchet.

Pure functions over loaded entries, so each rule is testable without a filesystem.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from typing import Any

from beancount.core import data, flags

# Either ONE of these, non-empty, marks a transaction as traceable. `source` names the
# document it came from, `script` the code or agent that wrote it. `created_at` is a
# timestamp, not an origin, so it does not count on its own (W3C PROV: generatedAtTime
# is an attribute of provenance, not a substitute for wasDerivedFrom/wasGeneratedBy).
PROVENANCE_KEYS = ("source", "script")

METRICS = ("provenance", "payee", "narration", "legacy", "balance", "agent_unscripted")

# `source: "legacy"` with no `script` is the explicit "unknown" a backfill writes where an
# entry records no evidence of its origin (mike.dotfiles ADR 0014). It is not a gap, but
# it is not provenance either, so it is counted on its own.
LEGACY_SOURCE = "legacy"

# Metrics whose undeclared baseline means 0 rather than "unmeasured". Zero is the
# strictest value, so the default can only fail a ledger, never hide anything; and a
# ledger that has never written `legacy` need not declare it.
DEFAULT_ZERO = frozenset({"legacy", "balance", "agent_unscripted"})

# A `source` naming an AI agent ("Pasted text via Claude ...", "pasted into claude") says
# where the data came from but not who wrote the entry. An agent sets `script` too
# (mike.dotfiles Ledger Provenance Policy P5), so such an entry with no `script` is counted
# as `agent_unscripted`. It is still provenance, never a `provenance` gap. The category is
# "an agent wrote it", so it names agents, not one vendor; extend the list, never narrow it.
AGENT_SOURCE = re.compile(r"\b(claude|codex|chatgpt|gemini)\b", re.IGNORECASE)

# `<date> custom "wnd-baseline" "<metric>" "<count>"` in the ledger.
BASELINE_DIRECTIVE = "wnd-baseline"


def _blank(value: object) -> bool:
    return not str(value or "").strip()


def _is_legacy(meta: dict[str, Any]) -> bool:
    return _blank(meta.get("script")) and str(meta.get("source")).strip() == LEGACY_SOURCE


def _is_agent_unscripted(meta: dict[str, Any]) -> bool:
    return _blank(meta.get("script")) and bool(AGENT_SOURCE.search(str(meta.get("source") or "")))


def pad_synthesised(entries: Iterable[Any]) -> Callable[[Any], bool]:
    """A predicate for the `P` transactions beancount synthesised from a `Pad`.

    `beancount.ops.pad` builds each one with `active_pad.meta.copy()`, so its
    filename/lineno is the pad directive's own. A hand-written `P` has a line of its
    own that no `Pad` shares, so it is not exempt (ledger-provenance policy P1).
    """
    pad_sites = {(e.meta.get("filename"), e.meta.get("lineno")) for e in entries if isinstance(e, data.Pad) and e.meta}

    def is_synthesised(entry: Any) -> bool:
        meta = entry.meta or {}
        return isinstance(entry, data.Transaction) and entry.flag == flags.FLAG_PADDING and (meta.get("filename"), meta.get("lineno")) in pad_sites

    return is_synthesised


def count_gaps(entries: Iterable[Any]) -> dict[str, int]:  # noqa: C901
    """Count transactions missing provenance, payee and narration; `balance` assertions
    missing provenance; and entries of either kind marked `legacy`.

    Per transaction, not per posting: provenance describes the entry's origin. The
    transactions beancount synthesises from a `Pad` at load time carry no metadata of
    their own and are exempt with their pad; the assertion that drives them is the
    thing with a source. A `P`-flagged transaction written in a file is not synthesised
    and counts like any other.
    """
    entries = list(entries)
    is_pad = pad_synthesised(entries)
    gaps: dict[str, int] = dict.fromkeys(METRICS, 0)
    for entry in entries:
        if isinstance(entry, data.Balance):
            # An assertion is the reconciliation authority; its source is the statement
            # (mike.dotfiles ADR 0007, P2). It has no payee or narration.
            meta = entry.meta or {}
            if all(_blank(meta.get(key)) for key in PROVENANCE_KEYS):
                gaps["balance"] += 1
            elif _is_legacy(meta):
                gaps["legacy"] += 1
            if _is_agent_unscripted(meta):
                gaps["agent_unscripted"] += 1
            continue
        if not isinstance(entry, data.Transaction) or is_pad(entry):
            continue
        meta = entry.meta or {}
        if all(_blank(meta.get(key)) for key in PROVENANCE_KEYS):
            gaps["provenance"] += 1
        elif _is_legacy(meta):
            gaps["legacy"] += 1
        if _is_agent_unscripted(meta):
            gaps["agent_unscripted"] += 1
        if _blank(entry.payee):
            gaps["payee"] += 1
        if _blank(entry.narration):
            gaps["narration"] += 1
    return gaps


def read_baselines(entries: Iterable[Any]) -> dict[str, int]:
    """The ledger's declared baselines, for the metrics we know.

    A malformed or unknown declaration is ignored and so surfaces as missing, which
    fails with the correct line to paste -- better than trusting a number nobody can
    parse.
    """
    out: dict[str, int] = {}
    for entry in entries:
        if not isinstance(entry, data.Custom) or entry.type != BASELINE_DIRECTIVE:
            continue
        values = [getattr(v, "value", v) for v in (entry.values or [])]
        if len(values) != 2 or str(values[0]) not in METRICS:
            continue
        try:
            out[str(values[0])] = int(str(values[1]))
        except ValueError:
            continue
    return out


def evaluate(gaps: dict[str, int], baselines: dict[str, int]) -> dict[str, Any]:
    """The gate's verdict: pass only when every metric sits exactly at its baseline.

    Growth is a new gap. Slack (a baseline above the count) fails too: it is room a new
    gap could spend unseen, so the baseline is ratcheted down in the same change that
    burned the backlog. A missing baseline is unmeasured, never clean -- except for
    the `DEFAULT_ZERO` metrics, where undeclared means 0.
    """
    grown: list[dict[str, Any]] = []
    slack: list[dict[str, Any]] = []
    missing: list[str] = []
    for metric in METRICS:
        if metric not in baselines and metric not in DEFAULT_ZERO:
            missing.append(metric)
            continue
        base = baselines.get(metric, 0)
        row = {"metric": metric, "count": gaps[metric], "baseline": base, "delta": gaps[metric] - base}
        if row["delta"] > 0:
            grown.append(row)
        elif row["delta"] < 0:
            slack.append(row)
    fix = [f'custom "{BASELINE_DIRECTIVE}" "{m}" "{gaps[m]}"' for m in missing] + [f'custom "{BASELINE_DIRECTIVE}" "{r["metric"]}" "{r["count"]}"' for r in slack]
    return {"ok": not (grown or slack or missing), "grown": grown, "slack": slack, "missing": missing, "fix": fix}
