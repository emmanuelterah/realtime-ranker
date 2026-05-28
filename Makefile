.PHONY: help setup data popularity serve test lint type loadtest docker-up docker-down deploy

help:
	@echo "setup       - create venv and install deps (uv sync)"
	@echo "data        - generate synthetic events (no download needed)"
	@echo "popularity  - build artifacts/popularity.json from events"
	@echo "serve       - run the API locally on :8000"
	@echo "test        - run unit + integration tests"
	@echo "lint        - ruff check"
	@echo "type        - mypy"
	@echo "loadtest    - run the asyncio load generator"
	@echo "docker-up   - start the local stack (redis, redpanda, minio, mlflow, api)"
	@echo "docker-down - stop the local stack"
	@echo "deploy      - apply k8s manifests (requires a configured cluster)"

setup:
	uv sync

data:
	uv run python -m ranker.data.synthetic --out data/events.jsonl

popularity:
	uv run python -m ranker.data.build_popularity \
		--events data/events.jsonl \
		--out artifacts/popularity.json \
		--half-life-days 7

serve:
	uv run uvicorn ranker.serving.app:app --host 0.0.0.0 --port 8000 --reload

test:
	uv run pytest

lint:
	uv run ruff check src tests

type:
	uv run mypy

loadtest:
	uv run python scripts/loadtest.py --url http://localhost:8000/v1/recommend --rps 200 --duration 15

docker-up:
	docker compose up -d --build

docker-down:
	docker compose down -v

deploy:
	kubectl apply -k deploy/k8s
