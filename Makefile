.PHONY: help setup data popularity serve test test-fast lint type loadtest docker-up docker-down deploy \
	ingest snapshot contracts evaluate pipeline kafka-produce kafka-ingest test-kafka \
	evaluate-retrieval retrieval evaluate-ranking ranker ranker-rounds features test-redis

help:
	@echo "setup       - create venv and install deps (uv sync)"
	@echo "data        - generate synthetic events (no download needed)"
	@echo "popularity  - build artifacts/popularity.json from events"
	@echo "serve       - run the API locally on :8000"
	@echo "test        - run unit + integration tests"
	@echo "lint        - ruff, pylint and code rules (docstrings, top-level imports)"
	@echo "type        - mypy"
	@echo "loadtest    - run the asyncio load generator"
	@echo "docker-up   - start the local stack (redis, redpanda, minio, mlflow, api)"
	@echo "docker-down - stop the local stack"
	@echo "deploy      - apply k8s manifests (requires a configured cluster)"
	@echo ""
	@echo "Data pipeline"
	@echo "ingest      - validate events.jsonl into the offline store (data/offline)"
	@echo "snapshot    - content-addressed snapshot of the offline store"
	@echo "contracts   - data contracts on the latest snapshot"
	@echo "evaluate    - baseline metrics on the latest snapshot (run twice, must match)"
	@echo "pipeline    - all of the above, from freshly generated data"
	@echo "evaluate-retrieval - ALS and two-tower vs popularity, with Recall@100 gates"
	@echo "retrieval   - train two-tower on the latest snapshot -> artifacts/retrieval"
	@echo "evaluate-ranking - LambdaMART ranker vs two-tower, with NDCG@10 and ECE gates"
	@echo "ranker      - train the ranker over artifacts/retrieval -> artifacts/ranker"
	@echo "ranker-rounds - validation NDCG@10 by tree count, for choosing ranker.n_estimators"
	@echo "features    - load the latest snapshot and events.jsonl into the online store (Redis on :6380)"
	@echo "test-redis  - online store integration test (needs: docker compose up -d features-redis)"
	@echo "kafka-produce / kafka-ingest - the same ingestion through Redpanda"
	@echo "test-kafka  - Kafka integration test (needs: docker compose up -d redpanda)"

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

test-fast:
	uv run pytest -m "not slow"

lint:
	uv run ruff check src tests scripts
	uv run pylint src tests scripts
	uv run python scripts/check_code_rules.py src tests scripts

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

ingest:
	uv run python -m ranker.ingestion file --input data/events.jsonl --reset

snapshot:
	uv run python -m ranker.offline.snapshot --root data/offline

contracts:
	uv run python -m ranker.ingestion.contracts --root data/offline

evaluate:
	uv run python -m ranker.training.evaluate --root data/offline \
		--config configs/baseline.yaml --out reports/baseline --check

pipeline: data ingest snapshot contracts evaluate

evaluate-retrieval:
	uv run python -m ranker.training.evaluate --root data/offline \
		--config configs/retrieval.yaml --out reports/retrieval --check

retrieval:
	uv run python -m ranker.training.build_retrieval --root data/offline \
		--config configs/retrieval.yaml --out artifacts/retrieval

evaluate-ranking:
	uv run python -m ranker.training.evaluate --root data/offline \
		--config configs/ranking.yaml --out reports/ranking --check

ranker: retrieval
	uv run python -m ranker.training.build_ranker --root data/offline \
		--config configs/ranking.yaml --retrieval artifacts/retrieval --out artifacts/ranker

ranker-rounds:
	uv run python scripts/ranker_rounds.py --split val

features:
	uv run python -m ranker.ingestion.features --redis-url redis://localhost:6380/0 \
		--bootstrap file --input data/events.jsonl

test-redis:
	RANKER_REDIS_IT=redis://localhost:6380/15 uv run pytest tests/integration/test_redis_features.py

kafka-produce:
	uv run python -m ranker.ingestion produce --input data/events.jsonl

kafka-ingest:
	uv run python -m ranker.ingestion kafka --from-beginning --idle-timeout 15

test-kafka:
	RANKER_KAFKA_IT=1 uv run pytest tests/integration/test_kafka.py
