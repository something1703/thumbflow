# UC15 — single entry point for humans and the agent (docs/06-runbook.md §3).
# Targets call scripts in tools/; keep long shell logic out of this file.

SHELL       := /bin/bash
ENV         ?= dev
AWS_PROFILE ?= default
AWS_REGION  ?= ap-south-1
TF_DIR      := infra/envs/$(ENV)
TF          := terraform -chdir=$(TF_DIR)
UV_TOOLS    := uv run --project tools --python 3.12
UV_WORKER   := uv run --directory services/worker --python 3.12
GIT_SHA     := $(shell git rev-parse --short=12 HEAD)
WORKER_TAG  ?= sha-$(GIT_SHA)

export AWS_PROFILE AWS_REGION

.DEFAULT_GOAL := help
.PHONY: help preflight hooks bootstrap init plan up fmt lint lint-tf lint-py test test-tf test-py status github guard-staging image push deploy smoke

help: ## List targets
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[1m%-14s\033[0m %s\n", $$1, $$2}'

preflight: ## Identity, region, tool versions, Fargate quotas, idle-cost check
	@tools/preflight.sh $(ENV)

hooks: ## Install the pre-commit hooks (gitleaks, ruff, terraform)
	pre-commit install

bootstrap: ## One-time: state bucket + GitHub OIDC + CI roles (asks first)
	@read -p "Apply infra/bootstrap in account from AWS_PROFILE=$(AWS_PROFILE)? [y/N] " a && [ "$$a" = y ]
	terraform -chdir=infra/bootstrap init
	terraform -chdir=infra/bootstrap plan -out=bootstrap.tfplan
	terraform -chdir=infra/bootstrap apply bootstrap.tfplan
	terraform -chdir=infra/bootstrap output -json > docs/evidence/phase-1/bootstrap-outputs.json

guard-staging:
	@if [ "$(ENV)" = staging ]; then read -p "ENV=staging creates billable resources. Continue? [y/N] " a && [ "$$a" = y ]; fi

init: ## terraform init for ENV (default dev)
	$(TF) init -backend-config=backend.hcl

plan: ## terraform plan for ENV
	$(TF) plan -out=$(ENV).tfplan

up: guard-staging ## terraform apply of the saved plan for ENV
	$(TF) apply $(ENV).tfplan

fmt: ## Format Terraform and Python
	terraform fmt -recursive infra
	$(UV_TOOLS) ruff format tools
	$(UV_WORKER) ruff format src tests

lint: lint-tf lint-py ## fmt check, validate, tflint, checkov, ruff, mypy

lint-tf:
	terraform fmt -check -recursive infra
	@for d in infra/bootstrap infra/envs/dev infra/envs/staging; do \
	  echo "== validate $$d"; terraform -chdir=$$d init -backend=false -input=false >/dev/null && terraform -chdir=$$d validate || exit 1; done
	tflint --init >/dev/null && tflint --recursive --config "$(CURDIR)/.tflint.hcl"
	checkov -d infra --framework terraform --quiet --compact --skip-download --skip-path '\.terraform'

lint-py:
	$(UV_TOOLS) ruff check tools
	$(UV_TOOLS) ruff format --check tools
	cd tools && uv run --python 3.12 mypy --strict *.py
	$(UV_WORKER) ruff check src tests
	$(UV_WORKER) ruff format --check src tests
	$(UV_WORKER) mypy --strict src

test: test-tf test-py ## terraform test (mock provider) + pytest

test-tf:
	@for t in infra/modules/*/tests; do m=$${t%/tests}; \
	  echo "== terraform test $$m"; terraform -chdir=$$m init -backend=false -input=false >/dev/null && terraform -chdir=$$m test || exit 1; done

test-py:
	$(UV_TOOLS) pytest -q tools/tests
	$(UV_WORKER) pytest -q --cov --cov-fail-under=85

image: ## Build the worker image (linux/arm64) tagged sha-<git sha>
	docker buildx build --platform linux/arm64 --build-arg GIT_SHA=$(GIT_SHA) -t thumbflow-worker:$(WORKER_TAG) --load services/worker

push: image ## Build and push the worker image to ECR (immutable sha-<git sha> tag)
	tools/push_image.sh $(ENV) $(WORKER_TAG)

deploy: ## Roll WORKER_TAG (default sha-<HEAD>) out to the worker services and wait until stable
	@$(UV_TOOLS) python tools/deploy_worker.py --env $(ENV) --tag $(WORKER_TAG) $(ARGS)

smoke: ## One upload -> DONE, 6 outputs with contract headers, no GPS (scale-from-zero included)
	@$(UV_TOOLS) python tools/smoke.py --env $(ENV) $(ARGS)

github: ## Apply repository settings as code (variables, environments, branch protection); idempotent
	tools/github_setup.sh

status: ## Queues, DLQs, worker services + scaling, alarms (v2; ARGS="--watch 15")
	@$(UV_TOOLS) python tools/status.py --env $(ENV) $(ARGS)

# --- Phase 5 proof tooling (docs/phases/phase-5 5A.6; protocol in docs/05-experiments.md s1) -------------------
SHAPE ?= burst
SET   ?= all
LANE  ?= live

.PHONY: guard-run corpus record load load-remote reconcile report redrive pause resume

guard-run:
	@test -n "$(RUN)" || { echo "RUN=<run_id> is required, e.g. RUN=e2-burst-01"; exit 2; }

corpus: ## Generate corpora (SET=mixed-v1|poison-v1|chaos-v1|all) with a fixed seed, upload to runs/corpus/
	@$(UV_TOOLS) python tools/corpus.py --env $(ENV) --set $(SET) $(ARGS)

record: guard-run ## Record RUN=<id>: 2 s samples until idle, enrich, write timeline/images/summary, upload
	@$(UV_TOOLS) python tools/recorder.py record --env $(ENV) --run-id $(RUN) $(ARGS)

load: guard-run ## Load from here: RUN=<id> SHAPE=burst|steady|mix|eicar ARGS="--count 5000 --concurrency 64"
	@$(UV_TOOLS) python tools/loadgen.py $(SHAPE) --env $(ENV) --run-id $(RUN) $(ARGS)

load-remote: guard-run ## Same as load, as the ECS task uc15-<env>-loadgen (use for more than a few hundred images)
	@$(UV_TOOLS) python tools/loadgen.py $(SHAPE) --remote --env $(ENV) --run-id $(RUN) $(ARGS)

reconcile: guard-run ## lost = accepted - (done + rejected + in DLQ + failed); exit 1 on loss -> runs/<id>/reconcile.json
	@$(UV_TOOLS) python tools/reconcile.py check --env $(ENV) --run-id $(RUN) $(ARGS)

report: guard-run ## Charts (SVG + PNG) and lab-report scaffold for RUN=<id>[,<id>...] in docs/experiments/
	@$(UV_TOOLS) python tools/report.py --env $(ENV) --run-id $(RUN) $(ARGS)

redrive: ## Move LANE=live|backfill DLQ messages back to the source queue and watch the move task
	@$(UV_TOOLS) python tools/reconcile.py redrive --env $(ENV) --lane $(LANE) $(ARGS)

pause: ## Emergency stop: max capacity 0 and desired count 0 on every worker service
	@$(UV_TOOLS) python tools/capacity.py pause --env $(ENV)

resume: ## Restore scaling bounds (max from Terraform settings)
	@$(UV_TOOLS) python tools/capacity.py resume --env $(ENV)

push-web: ## Build and push the UI host image (linux/arm64, sha-<git sha>) to ECR; set web_image_tag to the printed tag (ADR-038)
	@repo=$$(aws ecr describe-repositories --repository-names uc15-$(ENV)/web --query 'repositories[0].repositoryUri' --output text) && \
	tag=sha-$$(git rev-parse --short=12 HEAD) && \
	aws ecr get-login-password | docker login --username AWS --password-stdin $${repo%%/*} >/dev/null && \
	docker buildx build --platform linux/arm64 --provenance=false -f web/Dockerfile.host -t $${repo}:$${tag} --push web && \
	echo "web_image_tag = \"$${tag}\""

web-url: ## Public URL of the UI host task (ADR-038)
	@task=$$(aws ecs list-tasks --cluster uc15-$(ENV) --service-name uc15-$(ENV)-web --query 'taskArns[0]' --output text) && \
	eni=$$(aws ecs describe-tasks --cluster uc15-$(ENV) --tasks $$task --query "tasks[0].attachments[0].details[?name=='networkInterfaceId'].value" --output text) && \
	ip=$$(aws ec2 describe-network-interfaces --network-interface-ids $$eni --query 'NetworkInterfaces[0].Association.PublicIp' --output text) && \
	echo "http://$$ip:8080"
