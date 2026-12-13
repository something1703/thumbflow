"""Roll a worker image out to the ECS services (make deploy; CI's deploy-worker job does the same steps).

Steps per lane: latest ACTIVE revision of the family -> swap the container image -> register a new
revision -> update-service (rolling, circuit breaker) -> wait services-stable. Terraform ignores
task_definition (ADR-007), so `make plan` stays clean afterwards.

Refuses to roll out while the environment's CHAOS_HOOKS parameter is "on", unless --experiment (Phase 3.4).

Usage: python tools/deploy_worker.py --env dev --tag sha-<12> [--lane L ...] [--force] [--experiment]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from typing import Any

import boto3

from uc15 import stack_outputs

# Fields describe-task-definition returns that register-task-definition accepts.
REGISTERABLE = (
    "family",
    "taskRoleArn",
    "executionRoleArn",
    "networkMode",
    "containerDefinitions",
    "volumes",
    "placementConstraints",
    "requiresCompatibilities",
    "cpu",
    "memory",
    "runtimePlatform",
    "ephemeralStorage",
    "pidMode",
    "ipcMode",
    "proxyConfiguration",
    "inferenceAccelerators",
)


def log(message: str) -> None:
    sys.stderr.write(f"[deploy {time.strftime('%H:%M:%S')}] {message}\n")


def next_revision(described: dict[str, Any], tags: list[dict[str, str]], image: str) -> dict[str, Any]:
    """Registration input for a copy of `described` whose worker container runs `image`."""
    spec = {k: described[k] for k in REGISTERABLE if described.get(k) not in (None, [], {})}
    containers = [dict(c) for c in spec["containerDefinitions"]]
    worker = [c for c in containers if c["name"] == "worker"]
    if len(worker) != 1:
        raise SystemExit("task definition has no single container named 'worker'")
    worker[0]["image"] = image
    spec["containerDefinitions"] = containers
    if tags:
        spec["tags"] = tags
    return spec


class RolledBack(SystemExit):
    """ECS rolled the deployment back (circuit breaker or the error-rate alarm)."""


def deploy_lane(ecs: Any, cluster: str, lane: dict[str, Any], image: str, *, force: bool) -> dict[str, Any]:
    service, family = lane["service_name"], lane["task_family"]
    current = ecs.describe_task_definition(taskDefinition=family, include=["TAGS"])
    td, tags = current["taskDefinition"], current.get("tags", [])
    old_image = next(c["image"] for c in td["containerDefinitions"] if c["name"] == "worker")
    if old_image == image and not force:
        log(f"{service}: already on {image.rsplit(':', 1)[1]} (rev {td['revision']}); nothing to register")
        arn = td["taskDefinitionArn"]
    else:
        arn = ecs.register_task_definition(**next_revision(td, tags, image))["taskDefinition"][
            "taskDefinitionArn"
        ]
        log(f"{service}: registered {arn.rsplit('/', 1)[1]}")
    running = ecs.describe_services(cluster=cluster, services=[service])["services"][0]["taskDefinition"]
    if running != arn or force:
        ecs.update_service(cluster=cluster, service=service, taskDefinition=arn, forceNewDeployment=force)
        log(f"{service}: update-service -> {arn.rsplit('/', 1)[1]}; waiting for services-stable")
    t0 = time.monotonic()
    ecs.get_waiter("services_stable").wait(
        cluster=cluster, services=[service], WaiterConfig={"Delay": 10, "MaxAttempts": 90}
    )
    svc = ecs.describe_services(cluster=cluster, services=[service])["services"][0]
    primary = next(d for d in svc["deployments"] if d["status"] == "PRIMARY")
    if primary["taskDefinition"] != arn or primary.get("rolloutState") == "FAILED":
        raise RolledBack(
            f"{service}: rolled back to {primary['taskDefinition'].rsplit('/', 1)[1]} "
            f"({primary.get('rolloutStateReason')})"
        )
    return {
        "service": service,
        "from_image": old_image,
        "task_definition": arn,
        "rollout": primary.get("rolloutState"),
        "desired": svc["desiredCount"],
        "running": svc["runningCount"],
        "stable_after_s": round(time.monotonic() - t0, 1),
    }


def chaos_guard(ssm: Any, env: str, *, experiment: bool) -> str | None:
    """A refusal message when chaos hooks are on and this is not an experiment, else None."""
    value = ssm.get_parameter(Name=f"/uc15/{env}/worker/CHAOS_HOOKS")["Parameter"]["Value"].strip().lower()
    if value == "on" and not experiment:
        return (
            f"refused: /uc15/{env}/worker/CHAOS_HOOKS is 'on'. Turn chaos_hooks off in Terraform, "
            "or pass --experiment (workflow input experiment=true) for a deliberate experiment."
        )
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env", default="dev")
    parser.add_argument("--tag", required=True)
    parser.add_argument("--lane", action="append", choices=["live", "backfill"])
    parser.add_argument(
        "--force", action="store_true", help="force a new deployment even if the image is unchanged"
    )
    parser.add_argument(
        "--experiment", action="store_true", help="allow a rollout while CHAOS_HOOKS=on (experiments only)"
    )
    parser.add_argument(
        "--expect-rollback",
        action="store_true",
        help="rollback rehearsal (Phase 3.8): succeed only if ECS rolls the new revision back",
    )
    args = parser.parse_args()
    if not args.tag.startswith("sha-"):
        parser.error("tag must be sha-<git sha>")
    refusal = chaos_guard(boto3.client("ssm"), args.env, experiment=args.experiment)
    if refusal:
        log(refusal)
        return 2

    out = stack_outputs(args.env)
    image = f"{out['ecr_repository_urls']['worker']}:{args.tag}"
    ecr = boto3.client("ecr")
    repo = image.split("/", 1)[1].split(":", maxsplit=1)[0]
    ecr.describe_images(repositoryName=repo, imageIds=[{"imageTag": args.tag}])  # fails fast if not pushed

    ecs = boto3.client("ecs")
    results: list[dict[str, Any]] = []
    for lane in args.lane or ["live", "backfill"]:
        try:
            lane_out = out["worker_services"][lane]
            results.append(deploy_lane(ecs, out["cluster_name"], lane_out, image, force=args.force))
        except RolledBack as exc:
            log(str(exc))
            if not args.expect_rollback:
                raise
            results.append({"service": out["worker_services"][lane]["service_name"], "rolled_back": str(exc)})
    sys.stdout.write(json.dumps({"image": image, "lanes": results}, indent=2) + "\n")
    if args.expect_rollback and not all("rolled_back" in r for r in results):
        log("expected a rollback, but the new revision stayed: the error-rate alarm did not trip")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
