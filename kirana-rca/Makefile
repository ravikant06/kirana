# kirana-rca: everyday commands. Run from kirana-rca/.
.PHONY: setup lint format typecheck test test-integration ci check migrate image deploy-check

setup:            ## install dependencies (from uv.lock) and the git hooks
	uv sync
	cd .. && uv run --project kirana-rca pre-commit install

lint:             ## ruff: lint + formatting check
	uv run ruff check .
	uv run ruff format --check .

format:           ## apply ruff's fixes and formatting
	uv run ruff check --fix .
	uv run ruff format .

typecheck:        ## mypy, strict
	uv run mypy

test:             ## unit tests (no cluster needed; what CI runs)
	uv run pytest -m "not integration"

test-integration: ## against the kind cluster + compose infra
	uv run pytest -m integration

ci: lint typecheck test   ## everything CI runs

migrate:          ## apply Alembic migrations to schema rca
	uv run alembic upgrade head

check:            ## rca check from the Mac (read-only identity via impersonation)
	uv run rca check

image:            ## build the image and load it into kind
	docker build -t kirana-rca:dev .
	kind load docker-image kirana-rca:dev --name kirana

deploy-check: image  ## run `rca check` as a pod in the cluster (ServiceAccount rca-reader)
	kubectl apply -f deploy/k8s/namespace.yaml -f deploy/k8s/rbac.yaml -f deploy/k8s/config.yaml
	kubectl create secret generic rca-secrets -n rca --dry-run=client -o yaml \
	  --from-env-file=deploy/k8s/rca-dev-secrets.env | kubectl apply -f -
	kubectl -n rca delete job rca-check --ignore-not-found
	kubectl apply -f deploy/k8s/check-job.yaml
	kubectl -n rca wait --for=condition=complete job/rca-check --timeout=120s || true
	kubectl -n rca logs job/rca-check
