"""Promote a candidate bundle to champion if, and only if, it passes the quality gate.

Usage (from the repository root):

    python ml/promote.py ml/outputs/candidates/<version> --dry-run          # gate report only, writes nothing
    python ml/promote.py ml/outputs/candidates/<version>                    # promote on a non-inferior pass
    python ml/promote.py ml/outputs/candidates/<version> --accept-inconclusive   # explicit human approval
    python ml/promote.py <candidate> --eval-set validation-v2 --dry-run          # between-season retrain (A11)

Steps:
1. Load and validate the candidate (load_bundle: metadata, versions, SHA-256) and refuse leakage against the
   chosen frozen evaluation set (--eval-set, a registered name; default validation-v1).
2. Verify that frozen evaluation set; load the current champion from models/champion.json. If champion.json
   exists but its bundle cannot be loaded, stop: a reset is never automatic (docs/contracts.md section 7).
3. Run the gate (ml/quality_gate.py): compare mode against the champion, or first-model mode when there is
   no champion.json. The JSON report is always written (default ml/outputs/gate-reports/, gitignored).
4. Decide:
   - non-inferior on both metrics (or first model above the base rate): promote;
   - regression, failed inconclusive, or no change: reject;
   - passed inconclusive: promote only with --accept-inconclusive (recorded in champion.json).
5. Promote: the candidate must come from committed code (metadata reproducibility.code_dirty is false). Its
   bundle is copied with gate-report.json into a temporary directory under models/, checked with
   load_bundle(), and renamed to models/<version>/. Then champion.json is written to a temporary file,
   validated (it names an existing bundle that load_bundle() accepts) and moved into place with os.replace,
   with `previous` set to the old champion. If writing champion.json fails, the new bundle directory is
   removed again. Existing bundles and the old champion are never modified or deleted.

Exit codes: 0 promoted (or a dry run that would promote), 1 rejected, 2 error (nothing changed),
3 inconclusive pass that needs explicit human approval (nothing changed).

This only changes files in the working tree. Deployment follows the normal path: review, commit, push to main;
Jenkins re-checks the champion (quality_gate.py --check-champion) before it builds and deploys the images.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import quality_gate as G
from ipl_core.model import CHAMPION_FILE, METADATA_FILE, MODEL_FILE, BundleError, load_bundle, load_champion
from snapshot import REPO_ROOT

MODELS_DIR = REPO_ROOT / "models"
REPORTS_DIR = REPO_ROOT / "ml" / "outputs" / "gate-reports"
GATE_REPORT_FILE = "gate-report.json"


def install_bundle(candidate_dir: Path, models_dir: Path, report: bytes, expected_sha: str) -> Path:
    """Copy the candidate into models/<version>/ through a temporary directory and an atomic rename."""
    candidate = load_bundle(candidate_dir)
    target = models_dir / candidate.version
    if target.exists():
        raise G.GateError(f"{target} already exists; bundles are never overwritten")
    tmp = Path(tempfile.mkdtemp(prefix=".bundle-", dir=models_dir))
    try:
        for name in (MODEL_FILE, METADATA_FILE):
            shutil.copyfile(candidate_dir / name, tmp / name)
        (tmp / GATE_REPORT_FILE).write_bytes(report)
        copied = load_bundle(tmp)
        if copied.metadata["model_sha256"] != expected_sha or copied.version != candidate.version:
            raise G.GateError("the copied bundle differs from the gated candidate")
        os.chmod(tmp, 0o755)          # mkdtemp creates 0700; bundles must be readable by the serving user
        os.rename(tmp, target)
    finally:
        if tmp.exists():
            shutil.rmtree(tmp)
    return target


def write_champion(models_dir: Path, record: dict) -> None:
    """Replace champion.json atomically after validating the new pointer; the old file survives any failure."""
    fd, tmp = tempfile.mkstemp(prefix=".champion-", suffix=".json", dir=models_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(record, indent=2) + "\n")
        written = json.loads(Path(tmp).read_text(encoding="utf-8"))
        bundle = load_bundle(models_dir / written["version"])
        if bundle.version != record["version"]:
            raise G.GateError(f"champion pointer names {record['version']}, the bundle says {bundle.version}")
        os.chmod(tmp, 0o644)          # mkstemp creates 0600
        os.replace(tmp, models_dir / CHAMPION_FILE)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def champion_record(report: dict, previous: str | None, report_sha: str, approved: bool, now: datetime) -> dict:
    return {
        "version": report["candidate"]["version"],
        "previous": previous,
        "promoted_at": now.replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "promoted_by": "ml/promote.py (quality gate)",
        "promotion_pr": None,
        "gate": {
            "mode": report["mode"],
            "result": report["result"],
            "outcome": report["outcome"],
            "human_approval": approved,
            "eval_set": report["eval_set"]["name"],
            "eval_set_checksum": report["eval_set"]["checksum"],
            "report": GATE_REPORT_FILE,
            "report_sha256": report_sha,
        },
        "reset_reason": None,
    }


def promote(candidate_dir: Path, *, models_dir: Path = MODELS_DIR, eval_set: str = G.DEFAULT_EVAL_SET,
            report_path: Path | None = None, accept_inconclusive: bool = False, dry_run: bool = False,
            now: datetime | None = None) -> tuple[int, dict]:
    """Gate the candidate on the registered frozen set `eval_set` and promote it only on a pass.
    Returns (exit code, gate report)."""
    spec = G.eval_set_spec(eval_set)
    candidate = G.load(candidate_dir)
    G.check_no_leakage(candidate, spec.seasons)
    if not dry_run:
        rep = candidate.metadata.get("reproducibility") or {}
        if rep.get("code_dirty") is not False or not rep.get("training_commit"):
            raise G.GateError(f"candidate {candidate.version} was not trained from a clean commit "
                              f"(reproducibility: {rep or 'not recorded'}); commit the code, retrain, then promote "
                              "(--dry-run gates it without promoting)")
    frozen = G.load_eval_set(name=spec.name)        # its pinned checksum, files, seasons and counts
    previous = None
    if (models_dir / CHAMPION_FILE).is_file():
        try:
            champion = load_champion(models_dir)
        except BundleError as exc:
            raise G.GateError(f"the current champion cannot be loaded ({exc}). A reset is never automatic: it "
                              "needs an explicit reset PR (docs/contracts.md section 7). Nothing was changed.") from exc
        if champion.metadata["model_sha256"] == candidate.metadata["model_sha256"]:
            print(f"candidate {candidate.version} is the current champion's model file "
                  f"({champion.version}); comparing anyway")
        report = G.compare(candidate, champion, frozen)
        previous = champion.version
    else:
        report = G.first_model(candidate, frozen)

    data = G.report_bytes(report)
    report_path = report_path or REPORTS_DIR / f"{candidate.version}.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_bytes(data)
    G.print_summary(report)
    print(f"report: {report_path}")

    code = G.exit_code(report, approved=accept_inconclusive)
    if code == G.EXIT_FAILED:
        print(f"REJECTED: {candidate.version} is not promoted; models/ and {CHAMPION_FILE} are unchanged")
        return code, report
    if code == G.EXIT_NEEDS_APPROVAL:
        print(f"NOT PROMOTED: inconclusive result. Review the report; promote only with --accept-inconclusive. "
              f"models/ and {CHAMPION_FILE} are unchanged")
        return code, report
    if dry_run:
        print(f"DRY RUN: {candidate.version} would be promoted; nothing was written to models/")
        return code, report

    target = install_bundle(candidate_dir, models_dir, data, candidate.metadata["model_sha256"])
    try:
        record = champion_record(report, previous, "sha256:" + G.sha256_hex(data),
                                 approved=report["requires_human_approval"], now=now or datetime.now(timezone.utc))
        write_champion(models_dir, record)
    except BaseException:
        shutil.rmtree(target)         # the pointer was not replaced: leave models/ exactly as it was
        raise
    print(f"PROMOTED: {CHAMPION_FILE} -> {candidate.version} (previous: {previous}). Review, commit and push to "
          "deploy it through Jenkins.")
    return code, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("candidate", type=Path, help="staged candidate bundle (ml/outputs/candidates/<version>)")
    parser.add_argument("--accept-inconclusive", action="store_true",
                        help="explicit human approval of an inconclusive (but within-margin) result")
    parser.add_argument("--dry-run", action="store_true", help="run the gate and write the report only")
    parser.add_argument("--models-dir", type=Path, default=MODELS_DIR)
    parser.add_argument("--eval-set", choices=sorted(G.EVAL_SETS), default=G.DEFAULT_EVAL_SET, metavar="NAME",
                        help=f"registered frozen evaluation set: {', '.join(sorted(G.EVAL_SETS))} "
                             f"(default {G.DEFAULT_EVAL_SET})")
    parser.add_argument("--report", type=Path, help="gate report path (default ml/outputs/gate-reports/<version>.json)")
    args = parser.parse_args(argv)
    try:
        code, _ = promote(args.candidate, models_dir=args.models_dir, eval_set=args.eval_set,
                          report_path=args.report, accept_inconclusive=args.accept_inconclusive, dry_run=args.dry_run)
    except (G.GateError, BundleError) as exc:
        print(f"ERROR: {exc}\nNothing was promoted; models/ and {CHAMPION_FILE} are unchanged.", file=sys.stderr)
        return G.EXIT_ERROR
    return code


if __name__ == "__main__":
    sys.exit(main())
