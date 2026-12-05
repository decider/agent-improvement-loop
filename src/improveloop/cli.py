"""Command line for the loop.

    improveloop study run DESIGN.yaml --project MODULE --root runs/ [--campaign C --max-usd N --workers 4]
                          [--changed-from GIT_REF]   (parent_revision: CURRENT is filled from the product)
    improveloop study verdict STUDY --root runs/   (the official verdict stands; later calls recheck it)
    improveloop study rerun STUDY --project MODULE --root runs/ --reason TEXT [--campaign C --max-usd N --workers 4]
                            [--dry-run]   (reruns pairs a setup fault crashed, on the record; see skills/run-study)
    improveloop power (--study AA_STUDY --root runs/ | --pass-rate P | --discordance Q | --sd S)
                      [--min-effect D ...] [--pairs N ...] [--cost-per-run USD] [--harm-margin H ...]
    improveloop calibrate AA_STUDY --root runs/ [--effects D ...] [--pairs N ...] [--min-effect D] [--seed 0]
                          [--harm-margin H]   (replays the no-harm integration rule)
    improveloop summary STUDY --root runs/
    improveloop review (--study STUDY | RUN_ID ...) --root runs/ --out DIR
    improveloop census register SPEC.yaml --root runs/
    improveloop census run SPEC.yaml --root runs/ [--causes CAUSES.yaml]
    improveloop levers check --levers levers.yaml PATH ...

Every command prints plain text, or JSON with --json. Exit code 1 means refused or failed checks.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

import yaml

from .grading import write_review_packet
from .levers import load_levers
from .loop import Project, as_dict, load_design_file, load_project, rerun_as_dict, rerun_setup_faults, run_study
from .store import Store
from .study import (CensusSpec, calibrate_study, compute_verdict, explicit_variance, official_heads, power_report,
                    rechecks, register_census, run_census, run_costs, summarize_study, variance_of, verdict)
from .study.design import POWER, load_design


def _print(args: argparse.Namespace, text: str, data: Any) -> None:
    print(json.dumps(data, indent=2, default=str) if args.json else text)


def changed_paths(source_dir: str | Path, ref: str) -> list[str]:
    """Files changed since ``ref``, relative to ``source_dir`` (``git diff --name-only --relative``).
    Untracked files and changes outside ``source_dir`` are not listed."""
    out = subprocess.run(["git", "diff", "--name-only", "--relative", ref], cwd=source_dir,
                         capture_output=True, text=True, check=True).stdout
    return [line for line in out.splitlines() if line]


def _load(args: argparse.Namespace) -> Project:
    if args.project_path:
        sys.path.insert(0, str(Path(args.project_path).resolve()))
    return load_project(args.project)


def cmd_study_run(args: argparse.Namespace) -> int:
    project = _load(args)
    changed = None
    if args.changed_from:
        try:
            changed = changed_paths(project.source_dir, args.changed_from)
        except (OSError, subprocess.CalledProcessError) as exc:
            print(f"could not list changes from {args.changed_from}: {exc}", file=sys.stderr)
            return 1
    result = run_study(project, load_design_file(args.design, project.product), root=args.root, campaign=args.campaign,
                       max_usd=args.max_usd, max_calls=args.max_calls, workers=args.workers,
                       changed_paths=changed)
    _print(args, result.text(), as_dict(result))
    return 1 if result.problems else 0


def cmd_study_rerun(args: argparse.Namespace) -> int:
    project = _load(args)
    by = args.by or os.environ.get("USER") or os.environ.get("USERNAME") or "unknown"
    result = rerun_setup_faults(project, args.study, root=args.root, reason=args.reason, by=by,
                                campaign=args.campaign, max_usd=args.max_usd, max_calls=args.max_calls,
                                workers=args.workers, dry_run=args.dry_run)
    _print(args, result.text(), rerun_as_dict(result))
    return 1 if result.problems else 0


def cmd_study_investigate(args: argparse.Namespace) -> int:
    from .study.reconfirm import InvestigationRefused, record_investigation
    try:
        entry = record_investigation(Store(args.root), args.study, by=args.by, finding=args.finding)
    except InvestigationRefused as exc:
        print(f"Refused: {exc}")
        return 1
    print(f"Recorded an investigation of {entry['study_id']}. One fresh A/A with `reconfirms: {entry['study_id']}` "
          "may now register.")
    return 0


def cmd_study_verdict(args: argparse.Namespace) -> int:
    store = Store(args.root)
    before = official_heads(store).get(args.study)
    v = verdict(store, args.study)
    after = official_heads(store).get(args.study)
    superseded = before is not None and after is not None and after[1]["verdict_sha256"] != before[1]["verdict_sha256"]
    had = before is not None and not superseded and not v.interim
    text = f"{v.study_id}: {v.decision}" + (f" ({'; '.join(v.reasons)})" if v.reasons else "") + f"\npairs {v.counts}"
    if v.interim:
        text = (f"INTERIM ({v.counts['pending']} pairs still pending; nothing official logged, not citable)\n"
                + text)
    if superseded:
        text = (f"NEW OFFICIAL VERDICT after setup rerun {v.setup_rerun}; it supersedes {v.supersedes_sha256}, "
                "which stays in the log\n" + text)
    check = rechecks(store, args.study)[-1] if had else None
    if check is not None and check.rule_changed:
        now = check.recomputed.get("decision")
        text += (f"\nlogged under an earlier decision rule, which stands; the current rule gives {now}. "
                 "Only the evidence is compared.")
    if check is not None:
        text += ("\nrecomputed: matches the first logged verdict" if check.matches else
                 "\nMISMATCH: recomputing differs from the first logged verdict, which stands; fields: "
                 + ", ".join(f"{k} (logged {d['official']!r}, now {d['recomputed']!r})" for k, d in check.mismatch.items()))
    _print(args, text, {**v.model_dump(mode="json"),
                        "recheck": check.model_dump(mode="json") if check is not None else None})
    return 1 if check is not None and not check.matches else 0


def cmd_power(args: argparse.Namespace) -> int:
    costs = None
    alpha, power = 0.05, POWER
    if args.study:
        store = Store(args.root)
        first = official_heads(store).get(args.study)
        raw = first[1]["verdict"] if first else compute_verdict(store, args.study).model_dump(mode="json")
        design, _ = load_design(store, args.study)
        alpha = round(1 - design.confidence, 12)
        var = variance_of(raw)
        costs = run_costs(store, args.study)
    else:
        try:
            var = explicit_variance(pass_rate=args.pass_rate, discordance=args.discordance, sd=args.sd,
                                    aa_pairs=args.aa_pairs)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
    pairs = args.pairs or ([var.pairs] if var.pairs else [])
    margins = args.harm_margin or []
    if any(h <= 0 for h in margins):
        print("--harm-margin must be above 0", file=sys.stderr)
        return 1
    # With a harm margin, --min-effect is the diluted gain expected across the cohort (default 0: no gain).
    effects = args.min_effect if args.min_effect is not None else ([0.0] if margins else [0.10, 0.15, 0.20])
    report = power_report(var, min_effects=effects, pairs=pairs, alpha=alpha, power=power, costs=costs,
                          cost_per_run_usd=args.cost_per_run, harm_margins=margins)
    _print(args, report.text(), report.model_dump(mode="json"))
    return 0


def cmd_calibrate(args: argparse.Namespace) -> int:
    kw: dict[str, Any] = {"effects": args.effects, "replays": args.replays, "bootstrap_samples": args.bootstrap_samples,
                          "seed": args.seed, "harm_margin": args.harm_margin}
    if args.harm_margin is not None and args.harm_margin <= 0:
        print("--harm-margin must be above 0", file=sys.stderr)
        return 1
    if args.pairs:
        kw["pair_counts"] = args.pairs
    try:
        result = calibrate_study(Store(args.root), args.study, min_effect=args.min_effect, **kw)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    _print(args, result.text(), {**result.model_dump(mode="json"), "false_promote_rate": result.false_promote_rate})
    return 0


def cmd_summary(args: argparse.Namespace) -> int:
    summaries = summarize_study(Store(args.root), args.study)
    _print(args, "\n".join(s.text() for _, s in sorted(summaries.items())),
           {k: v.model_dump(mode="json") for k, v in summaries.items()})
    return 0


def cmd_review(args: argparse.Namespace) -> int:
    store = Store(args.root)
    run_ids = list(args.run_ids)
    if not run_ids and args.study:
        run_ids = [e.run_id for e in store.index(args.study)]
    if not run_ids:
        print("name a --study or run ids", file=sys.stderr)
        return 1
    js, md = write_review_packet(store, run_ids, args.out)
    _print(args, f"wrote {js} and {md}", {"json": str(js), "markdown": str(md)})
    return 0


def _spec(path: str) -> CensusSpec:
    return CensusSpec.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


def cmd_census_register(args: argparse.Namespace) -> int:
    digest = register_census(Store(args.root), _spec(args.spec))
    _print(args, f"registered census, sha256 {digest}", {"sha256": digest})
    return 0


def cmd_census_run(args: argparse.Namespace) -> int:
    causes = None
    if args.causes:
        raw = yaml.safe_load(Path(args.causes).read_text(encoding="utf-8")) or {}
        causes = {unit: (c["label"], c.get("quote")) for unit, c in raw.items()}
    census = run_census(Store(args.root), _spec(args.spec), causes)
    data = census.model_dump(mode="json")
    text = json.dumps({"counts": census.counts(), "stage_rates": census.stage_rates()}, indent=2, default=str)
    _print(args, text, data)
    return 0


def cmd_levers_check(args: argparse.Namespace) -> int:
    problems = load_levers(args.levers).check_change(list(args.paths))
    _print(args, "\n".join(problems) or "ok: every path is a lever and none is protected", {"problems": problems})
    return 1 if problems else 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="improveloop", description="Run the improvement loop.")
    p.add_argument("--json", action="store_true", help="print JSON")
    sub = p.add_subparsers(dest="cmd", required=True)

    study = sub.add_parser("study").add_subparsers(dest="sub", required=True)
    run = study.add_parser("run", help="validate, plan, queue, run, grade and decide one study")
    run.add_argument("design")
    run.add_argument("--project", required=True, help="module or module:factory giving the product and graders")
    run.add_argument("--project-path", help="directory to put on sys.path first")
    run.add_argument("--root", default="runs")
    run.add_argument("--campaign", default="default")
    run.add_argument("--max-usd", type=float)
    run.add_argument("--max-calls", type=int)
    run.add_argument("--workers", type=int, default=4)
    run.add_argument("--changed-from", metavar="GIT_REF",
                     help="refuse unless every file changed since GIT_REF (in the product source) is a lever")
    run.set_defaults(fn=cmd_study_run)
    rr = study.add_parser("rerun", help="rerun, on the record, the pairs a setup fault crashed before grading")
    rr.add_argument("study")
    rr.add_argument("--project", required=True, help="module or module:factory giving the product and graders")
    rr.add_argument("--project-path", help="directory to put on sys.path first")
    rr.add_argument("--root", default="runs")
    rr.add_argument("--reason", required=True, help="which setup fault destroyed the pairs, and how it was fixed")
    rr.add_argument("--by", help="who decided the rerun (default: $USER)")
    rr.add_argument("--campaign", default="default")
    rr.add_argument("--max-usd", type=float)
    rr.add_argument("--max-calls", type=int)
    rr.add_argument("--workers", type=int, default=4)
    rr.add_argument("--dry-run", action="store_true", help="list the pairs and the worst-case cost; record nothing")
    rr.set_defaults(fn=cmd_study_rerun)
    ver = study.add_parser("verdict", help="log the study's verdict, or recheck its official verdict")
    ver.add_argument("study")
    ver.add_argument("--root", default="runs")
    ver.set_defaults(fn=cmd_study_verdict)
    inv = study.add_parser("investigate", help="record what was checked after a failed A/A, before one "
                           "confirming A/A (reconfirms)")
    inv.add_argument("study")
    inv.add_argument("--root", default="runs")
    inv.add_argument("--by", required=True)
    inv.add_argument("--finding", required=True, help="what was checked and found")
    inv.set_defaults(fn=cmd_study_investigate)

    pw = sub.add_parser("power", help="pairs needed, smallest detectable effect and cost, from an A/A or numbers")
    pw.add_argument("--study", help="an A/A (or pilot) study whose logged verdict gives the per-pair spread")
    pw.add_argument("--root", default="runs")
    pw.add_argument("--pass-rate", type=float, help="baseline pass rate (arms independent: discordance 2p(1-p))")
    pw.add_argument("--discordance", type=float, help="share of pairs whose arms differ")
    pw.add_argument("--sd", type=float, help="standard deviation of the per-pair differences")
    pw.add_argument("--aa-pairs", type=int, help="pairs behind --discordance or --sd (applies the discordance floor)")
    pw.add_argument("--min-effect", type=float, nargs="+",
                    help="smallest gain worth finding (default 0.1 0.15 0.2); with --harm-margin, the diluted gain "
                    "expected across the parent cohort (default 0)")
    pw.add_argument("--harm-margin", type=float, nargs="+",
                    help="also size a no-harm integration that rules out a loss larger than this")
    pw.add_argument("--pairs", type=int, nargs="+", help="known pairs to report the smallest detectable effect for")
    pw.add_argument("--cost-per-run", type=float, help="USD per run (default: the study's measured mean)")
    pw.set_defaults(fn=cmd_power)

    cal = sub.add_parser("calibrate", help="replay the decision rule on an A/A's pairs with injected effects (free)")
    cal.add_argument("study")
    cal.add_argument("--root", default="runs")
    cal.add_argument("--effects", type=float, nargs="+", default=[0.0, 0.05, 0.10, 0.15, 0.20])
    cal.add_argument("--pairs", type=int, nargs="+", help="known pairs per replay (default: around the power need)")
    cal.add_argument("--min-effect", type=float, default=0.10,
                     help="A/B: the smallest gain worth having; with --harm-margin: the expected diluted gain")
    cal.add_argument("--harm-margin", type=float, help="replay the no-harm integration rule with this margin")
    cal.add_argument("--replays", type=int, default=400)
    cal.add_argument("--bootstrap-samples", type=int, default=1000)
    cal.add_argument("--seed", type=int, default=0)
    cal.set_defaults(fn=cmd_calibrate)

    summ = sub.add_parser("summary", help="per-arm sample summary")
    summ.add_argument("study")
    summ.add_argument("--root", default="runs")
    summ.set_defaults(fn=cmd_summary)

    rev = sub.add_parser("review", help="write a review packet (never regrades)")
    rev.add_argument("run_ids", nargs="*")
    rev.add_argument("--study")
    rev.add_argument("--root", default="runs")
    rev.add_argument("--out", required=True)
    rev.set_defaults(fn=cmd_review)

    census = sub.add_parser("census").add_subparsers(dest="sub", required=True)
    reg = census.add_parser("register", help="hash and log a census spec before counting")
    reg.add_argument("spec")
    reg.add_argument("--root", default="runs")
    reg.set_defaults(fn=cmd_census_register)
    crun = census.add_parser("run", help="count the cohort under a registered spec")
    crun.add_argument("spec")
    crun.add_argument("--root", default="runs")
    crun.add_argument("--causes", help="YAML: unit -> {label, quote}")
    crun.set_defaults(fn=cmd_census_run)

    lev = sub.add_parser("levers").add_subparsers(dest="sub", required=True)
    chk = lev.add_parser("check", help="check changed paths against the levers file")
    chk.add_argument("paths", nargs="+")
    chk.add_argument("--levers", required=True)
    chk.set_defaults(fn=cmd_levers_check)
    return p


def main(argv: Sequence[str] | None = None) -> int:
    args = parser().parse_args(argv)
    return int(args.fn(args))


if __name__ == "__main__":
    sys.exit(main())
