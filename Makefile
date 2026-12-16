.PHONY: setup test secret discover sample features train-model score replay shadow-report up down smoke e2e

setup:
	uv sync --extra api

test:
	uv run pytest -q

secret:
	@mkdir -p secrets
	@if [ -s secrets/hmac_key ]; then echo "secrets/hmac_key exists"; else \
		umask 077; openssl rand -hex 32 > secrets/hmac_key; echo "secrets/hmac_key created"; fi

discover:
	@mkdir -p logs
	nohup uv run ueba discover > logs/discover.log 2>&1 &
	@echo "running in background; tail -f logs/discover.log"

sample:
	uv run ueba sample

up: secret
	docker compose up -d --build

down:
	docker compose down

smoke:
	curl -fsS http://localhost:8000/health

features:
	@mkdir -p logs
	nohup uv run ueba features > logs/features.log 2>&1 &
	@echo "running in background; tail -f logs/features.log"

train-model:
	uv run ueba train-model

score:
	@mkdir -p logs
	nohup uv run ueba score > logs/score.log 2>&1 &
	@echo "running in background; tail -f logs/score.log"

replay:
	@mkdir -p logs
	DATABASE_URL=postgresql://ueba:change-me@localhost:5432/ueba nohup uv run ueba replay --period test > logs/replay.log 2>&1 &
	@echo "running in background; tail -f logs/replay.log"

shadow-report:
	uv run ueba shadow-report

e2e:
	uv run --no-project --with playwright==1.64.1 playwright install chromium
	uv run --no-project --with playwright==1.64.1 python e2e/e2e_test.py
