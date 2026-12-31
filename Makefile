.PHONY: help setup data popularity bootstrap serve test test-fast lint type alerts dashboards loadtest docker-up \
	docker-down deploy publish-artifacts \
	ingest snapshot contracts evaluate pipeline kafka-produce kafka-ingest test-kafka \
	evaluate-retrieval retrieval evaluate-ranking ranker ranker-rounds features test-redis redis-cluster test-redis-cluster redis-cluster-ha test-redis-cluster-ha expire-logs outcomes abtest promote \
	als ranker-als \
	retailrocket-fetch retailrocket-data retailrocket-ingest retailrocket-evaluate retailrocket \
	retailrocket-tune retailrocket-tokens retailrocket-seeds retailrocket-als retailrocket-diverse retailrocket-drift

RR := data/retailrocket
RR_EVAL := uv run python -m ranker.training.evaluate --root $(RR)/offline \
	--catalog $(RR)/catalog.json --check --no-gates

help:
	@echo "setup       - create venv and install deps (uv sync)"
	@echo "data        - generate synthetic events (no download needed)"
	@echo "popularity  - build artifacts/popularity.json from events"
	@echo "bootstrap   - create missing synthetic events, popularity artifact and snapshot"
	@echo "serve       - run the API locally on :8000"
	@echo "test        - run unit + integration tests"
	@echo "lint        - ruff, pylint and code rules (docstrings, top-level imports)"
	@echo "type        - mypy"
	@echo "alerts      - promtool tests of the alert rules, a check of the Kubernetes scrape config and of every dashboard query (needs docker)"
	@echo "dashboards  - regenerate the Grafana dashboards from scripts/build_dashboards.py"
	@echo "publish-artifacts - publish ./artifacts to object storage (SYNC_ENV=local: Compose MinIO)"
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
	@echo "als         - fit ALS on the latest snapshot -> artifacts/als"
	@echo "ranker-als  - train the ranker over artifacts/als -> artifacts/ranker_als"
	@echo "              (serve it with RANKER_CANDIDATE_SOURCE=als)"
	@echo "ranker-rounds - validation NDCG@10 by tree count, for choosing ranker.n_estimators"
	@echo "features    - load the latest snapshot and events.jsonl into the online store (Redis on :6380)"
	@echo "test-redis  - online store integration test (needs: docker compose up -d features-redis)"
	@echo "redis-cluster / test-redis-cluster - a local three-node Redis Cluster, and the store tests on it"
	@echo "redis-cluster-ha / test-redis-cluster-ha - three primaries with replicas, and the failover and slot-migration tests"
	@echo "expire-logs - a lifecycle rule on the bucket: request logs expire after 90 days"
	@echo "outcomes    - click-through and conversion per model version from the offline store and SERVE_LOG"
	@echo "abtest      - judge a canary against its plan: PLAN=plans/x.json, events and SERVE_LOG as for outcomes"
	@echo "promote     - the promotion job, as a dry run: judge the running canary by PLAN and say what it would do"
	@echo "kafka-produce / kafka-ingest - the same ingestion through Redpanda"
	@echo "test-kafka  - Kafka integration test (needs: docker compose up -d redpanda)"
	@echo ""
	@echo "RetailRocket (real data)"
	@echo "retailrocket-fetch    - download the CSVs (~1 GB) and verify their SHA-256"
	@echo "retailrocket-data     - convert a filtered subset to events and a catalog"
	@echo "retailrocket-ingest   - ingest, snapshot and contracts into $(RR)/offline"
	@echo "retailrocket-evaluate - baseline, retrieval and ranking reports (gates reported, not enforced)"
	@echo "retailrocket          - all of the above"
	@echo "retailrocket-tune     - validation-split search behind configs/retailrocket (hours)"
	@echo "retailrocket-tokens   - hashed item-property tokens for the item_tokens option"
	@echo "retailrocket-seeds    - retrieval and ranking evaluations repeated with seeds 1 and 2"
	@echo "retailrocket-als      - ranker over ALS vs two-tower candidates, then seeds 1 and 2"
	@echo "retailrocket-diverse  - both rankers with and without category diversity, then seeds 1 and 2"
	@echo "retailrocket-drift    - feature and score PSI over time, online store healthy or stopped"

setup:
	uv sync

data:
	uv run python -m ranker.data.synthetic --out data/events.jsonl

popularity:
	uv run python -m ranker.data.build_popularity \
		--events data/events.jsonl \
		--out artifacts/popularity.json \
		--half-life-days 7

bootstrap:
	uv run python -m ranker.data.bootstrap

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

# Publish every local artifact to the bucket in RANKER_SYNC_*; SYNC_ENV=local targets the
# MinIO in Docker Compose.
SYNC_LOCAL = RANKER_SYNC_ENDPOINT_URL=http://localhost:9000 \
	AWS_ACCESS_KEY_ID=minioadmin AWS_SECRET_ACCESS_KEY=minioadmin
PUBLISH = $(if $(filter local,$(SYNC_ENV)),$(SYNC_LOCAL)) uv run python -m ranker.sync.publish

publish-artifacts:
	$(PUBLISH) popularity artifacts/popularity.json
	@for kind in retrieval als ranker ranker_als; do \
		if [ -f artifacts/$$kind/LATEST ]; then $(PUBLISH) $$kind artifacts/$$kind || exit 1; fi; \
	done

alerts:
	docker run --rm -v "$(CURDIR)/deploy/prometheus:/rules:ro" --entrypoint promtool \
		prom/prometheus:v3.1.0 test rules /rules/alerts_test.yml
	docker run --rm -v "$(CURDIR)/deploy/prometheus:/rules:ro" --entrypoint promtool \
		prom/prometheus:v3.1.0 check config /rules/kubernetes.yml
	uv run python scripts/build_dashboards.py --rules build/dashboard-queries.yml
	docker run --rm -v "$(CURDIR)/build:/rules:ro" --entrypoint promtool \
		prom/prometheus:v3.1.0 check rules /rules/dashboard-queries.yml

dashboards:
	uv run python scripts/build_dashboards.py

loadtest:
	uv run python scripts/loadtest.py --url http://localhost:8000/v1/recommend --rps 200 --duration 15

docker-up: bootstrap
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

als:
	uv run python -m ranker.training.build_als --root data/offline \
		--config configs/retrieval.yaml --out artifacts/als

ranker-als: als
	uv run python -m ranker.training.build_ranker --source als --root data/offline \
		--config configs/ranking.yaml --retrieval artifacts/als --out artifacts/ranker_als

ranker-rounds:
	uv run python scripts/ranker_rounds.py --split val

features:
	uv run python -m ranker.ingestion.features --redis-url redis://localhost:6380/0 \
		--bootstrap file --input data/events.jsonl

test-redis:
	RANKER_REDIS_IT=redis://localhost:6380/15 uv run pytest tests/integration/test_redis_features.py

# Three Redis Cluster primaries on 127.0.0.1:7001-7003 in one container on the host network.
redis-cluster:
	docker rm -f ranker-redis-cluster >/dev/null 2>&1 || true
	docker run -d --name ranker-redis-cluster --network host redis:7.4-alpine sh -c '\
		for p in 7001 7002 7003; do mkdir -p /tmp/$$p; redis-server --port $$p \
		--cluster-enabled yes --cluster-config-file /tmp/$$p/nodes.conf --dir /tmp/$$p \
		--save "" --appendonly no --daemonize yes; done; sleep 1; \
		echo yes | redis-cli --cluster create 127.0.0.1:7001 127.0.0.1:7002 127.0.0.1:7003 \
		--cluster-replicas 0; tail -f /dev/null'
	for i in $$(seq 1 30); do \
		docker exec ranker-redis-cluster redis-cli -p 7001 cluster info 2>/dev/null \
			| grep -q cluster_state:ok && exit 0; sleep 1; done; exit 1

# A lifecycle rule on the artifact bucket: request logs expire after 90 days.
expire-logs:
	uv run python -m ranker.sync.lifecycle --expire logs/serve/=90

test-redis-cluster:
	RANKER_REDIS_CLUSTER_IT=redis://127.0.0.1:7001/0 uv run pytest tests/integration/test_redis_features.py

# Three primaries with a replica each and a 2 s node timeout, for the failover and
# slot-migration tests; those tests put primaries to sleep and move slots.
redis-cluster-ha:
	docker rm -f ranker-redis-cluster-ha >/dev/null 2>&1 || true
	docker run -d --name ranker-redis-cluster-ha --network host redis:7.4-alpine sh -c '\
		for p in 7101 7102 7103 7104 7105 7106; do mkdir -p /tmp/$$p; redis-server --port $$p \
		--cluster-enabled yes --cluster-config-file /tmp/$$p/nodes.conf --dir /tmp/$$p \
		--cluster-node-timeout 2000 --enable-debug-command yes \
		--save "" --appendonly no --daemonize yes; done; sleep 1; \
		echo yes | redis-cli --cluster create 127.0.0.1:7101 127.0.0.1:7102 127.0.0.1:7103 \
		127.0.0.1:7104 127.0.0.1:7105 127.0.0.1:7106 --cluster-replicas 1; tail -f /dev/null'
	for i in $$(seq 1 30); do \
		docker exec ranker-redis-cluster-ha redis-cli -p 7101 cluster info 2>/dev/null \
			| grep -q cluster_state:ok && exit 0; sleep 1; done; exit 1

test-redis-cluster-ha:
	RANKER_REDIS_HA_IT=redis://127.0.0.1:7101/0 uv run pytest tests/integration/test_redis_cluster_ha.py

# The API's JSON request log, e.g. docker compose logs --no-log-prefix api > logs/api.jsonl
SERVE_LOG ?= logs/api.jsonl
outcomes:
	uv run python -m ranker.offline.outcomes --serve-log $(SERVE_LOG)

# A plan written before the canary starts: python -m ranker.offline.abtest plan --help
abtest:
	uv run python -m ranker.offline.abtest analyse --plan $(PLAN) --serve-log $(SERVE_LOG)

# Add --apply (python -m ranker.offline.promote ... --apply) to promote or stop for real.
promote:
	uv run python -m ranker.offline.promote --plan $(PLAN) --serve-log $(SERVE_LOG)

kafka-produce:
	uv run python -m ranker.ingestion produce --input data/events.jsonl

kafka-ingest:
	uv run python -m ranker.ingestion kafka --from-beginning --idle-timeout 15

test-kafka:
	RANKER_KAFKA_IT=1 uv run pytest tests/integration/test_kafka.py

retailrocket-fetch:
	uv run python scripts/fetch_retailrocket.py --out $(RR)/raw

retailrocket-data:
	uv run python -m ranker.data.retailrocket --input $(RR)/raw/events.csv \
		--item-properties $(RR)/raw/item_properties_part1.csv $(RR)/raw/item_properties_part2.csv \
		--out $(RR)/events.jsonl --catalog-out $(RR)/catalog.json

# Hashed item-property tokens for the two-tower option item_tokens (not used by the
# configured model).
retailrocket-tokens:
	uv run python -m ranker.data.item_tokens --catalog $(RR)/catalog.json \
		--item-properties $(RR)/raw/item_properties_part1.csv $(RR)/raw/item_properties_part2.csv \
		--out $(RR)/item_tokens.json

retailrocket-ingest:
	uv run python -m ranker.ingestion file --input $(RR)/events.jsonl --root $(RR)/offline \
		--catalog $(RR)/catalog.json --reset
	uv run python -m ranker.offline.snapshot --root $(RR)/offline
	uv run python -m ranker.ingestion.contracts --root $(RR)/offline --catalog $(RR)/catalog.json

retailrocket-evaluate:
	$(RR_EVAL) --config configs/baseline.yaml --out reports/retailrocket/baseline
	$(RR_EVAL) --config configs/retailrocket/retrieval.yaml --out reports/retailrocket/retrieval
	$(RR_EVAL) --config configs/retailrocket/ranking.yaml --out reports/retailrocket/ranking

retailrocket: retailrocket-fetch retailrocket-data retailrocket-ingest retailrocket-evaluate

retailrocket-tune:
	uv run python scripts/tune_retrieval.py --grid configs/retailrocket/retrieval_grid.yaml
	uv run python scripts/ranker_rounds.py --root $(RR)/offline --catalog $(RR)/catalog.json \
		--config configs/retailrocket/ranking.yaml --split val --trees 400

RR_SEED_EVAL := uv run python -m ranker.training.evaluate --root $(RR)/offline \
	--catalog $(RR)/catalog.json --no-gates

retailrocket-seeds:
	for seed in 1 2; do \
		$(RR_SEED_EVAL) --config configs/retailrocket/retrieval.yaml \
			--set als.seed=$$seed --set two_tower.seed=$$seed \
			--out reports/retailrocket/seeds/retrieval_seed$$seed || exit 1; \
		$(RR_SEED_EVAL) --config configs/retailrocket/ranking.yaml \
			--set two_tower.seed=$$seed --set ranker.seed=$$seed \
			--out reports/retailrocket/seeds/ranking_seed$$seed || exit 1; \
	done

retailrocket-als:
	$(RR_EVAL) --config configs/retailrocket/ranking_als.yaml --out reports/retailrocket/ranking_als
	for seed in 1 2; do \
		$(RR_SEED_EVAL) --config configs/retailrocket/ranking_als.yaml \
			--set als.seed=$$seed --set two_tower.seed=$$seed --set ranker.seed=$$seed \
			--out reports/retailrocket/seeds/ranking_als_seed$$seed || exit 1; \
	done

retailrocket-diverse:
	uv run python scripts/diversity_sweep.py --source two_tower
	uv run python scripts/diversity_sweep.py --source als
	$(RR_EVAL) --config configs/retailrocket/ranking_diverse.yaml \
		--out reports/retailrocket/ranking_diverse
	for seed in 1 2; do \
		$(RR_SEED_EVAL) --config configs/retailrocket/ranking_diverse.yaml \
			--set als.seed=$$seed --set two_tower.seed=$$seed --set ranker.seed=$$seed \
			--out reports/retailrocket/seeds/ranking_diverse_seed$$seed || exit 1; \
	done

retailrocket-drift:
	uv run python scripts/drift_replay.py
