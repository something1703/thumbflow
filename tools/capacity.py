"""`make pause` / `make resume`: emergency stop and restore of the worker services' scaling bounds.

pause:  every lane's scalable target gets min = max = 0 and the service is set to 0 tasks at once
        (the bounds that were in force are saved to runs/pause-<env>.json).
resume: max capacity comes back from Terraform (stack output settings.max_tasks_*), min from the saved
        file (else 0).
Terraform does not know about the change: `make plan` shows drift for the target until you resume or apply.

Usage: python tools/capacity.py pause|resume --env dev
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from runlib import ROOT, Targets, resolve_targets
from runlib import log as _log


def log(message: str) -> None:
    _log("capacity", message)


def state_path(env: str) -> Path:
    return ROOT / "runs" / f"pause-{env}.json"


def current_bounds(aas: Any, resource: str) -> tuple[int, int] | None:
    found = aas.describe_scalable_targets(ServiceNamespace="ecs", ResourceIds=[resource])["ScalableTargets"]
    return (int(found[0]["MinCapacity"]), int(found[0]["MaxCapacity"])) if found else None


def set_bounds(aas: Any, resource: str, low: int, high: int) -> None:
    aas.register_scalable_target(
        ServiceNamespace="ecs",
        ResourceId=resource,
        ScalableDimension="ecs:service:DesiredCount",
        MinCapacity=low,
        MaxCapacity=high,
    )


def pause(aas: Any, ecs: Any, targets: Targets, path: Path) -> dict[str, dict[str, int]]:
    """Stop scaling and drop every worker service to 0 tasks. Returns the bounds that were replaced."""
    saved: dict[str, dict[str, int]] = {}
    if path.exists():
        saved = json.loads(path.read_text())  # a second pause must not overwrite the original bounds
    for lane in targets.services:
        resource = targets.resource_id(lane)
        bounds = current_bounds(aas, resource)
        if bounds and lane not in saved and bounds != (0, 0):
            saved[lane] = {"min": bounds[0], "max": bounds[1]}
        set_bounds(aas, resource, 0, 0)
        ecs.update_service(cluster=targets.cluster, service=targets.services[lane], desiredCount=0)
        log(f"{lane}: bounds {bounds} -> (0, 0), desired count 0")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(saved, indent=2) + "\n")
    return saved


def resume(aas: Any, targets: Targets, path: Path) -> dict[str, tuple[int, int]]:
    """Restore the bounds: max from Terraform's settings, min from the saved file (default 0)."""
    saved: dict[str, dict[str, int]] = json.loads(path.read_text()) if path.exists() else {}
    restored: dict[str, tuple[int, int]] = {}
    for lane in targets.services:
        low, high = min(saved.get(lane, {}).get("min", 0), targets.max_tasks[lane]), targets.max_tasks[lane]
        set_bounds(aas, targets.resource_id(lane), low, high)
        restored[lane] = (low, high)
        log(f"{lane}: bounds restored to ({low}, {high})")
    path.unlink(missing_ok=True)
    return restored


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("action", choices=["pause", "resume"])
    parser.add_argument("--env", default="dev")
    args = parser.parse_args(argv)
    import boto3

    targets = resolve_targets(args.env)
    aas, ecs = boto3.client("application-autoscaling"), boto3.client("ecs")
    if args.action == "pause":
        pause(aas, ecs, targets, state_path(args.env))
        sys.stdout.write("paused: max capacity 0 and desired count 0 on every worker service\n")
    else:
        resume(aas, targets, state_path(args.env))
        sys.stdout.write("resumed: scaling bounds restored from Terraform settings\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
