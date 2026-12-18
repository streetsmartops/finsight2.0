# FinSight — developer + demo shortcuts.  `make help`
PORT ?= 8000
export PYTHONPATH := $(CURDIR)/src

APP_PORT ?= 8100
BIN := $(CURDIR)/.venv/bin

.PHONY: setup app sync check help install test evals backtest showcase showcase-live tour run demo demo-offline demo-docker stop smoke docker video video-voiced static-demo space-dry-run

help:          ## list targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  \033[36m%-13s\033[0m %s\n", $$1, $$2}'

setup:         ## app: install everything and build the web pages
	python3 -m venv .venv
	$(BIN)/pip install -q -r requirements-app.txt pytest
	cd frontend && npm ci && npm run build

app:           ## app: start it, as the demo, or live if .env says so
	$(BIN)/uvicorn finsight.fleet.main:create_app --factory --port $(APP_PORT)

sync:          ## app: read the cost and capacity apps once (live mode)
	@$(BIN)/python -m finsight.fleet.sync

check:         ## app: run every test, lint and build
	$(BIN)/python -m pytest tests -q
	$(BIN)/python evals/run_evals.py --strict --report /dev/null
	cd frontend && npm run lint && npm test && npm run build

install:       ## install runtime + test deps into the current env
	pip install -r requirements.txt pytest

test:          ## run the test suite (engines, grounding contract, parity)
	python -m pytest tests -v

evals:         ## score RAG against evals/golden.json, write evals/REPORT.md
	python evals/run_evals.py --strict

backtest:      ## backtest every config scenario, write docs/backtest/BACKTEST_REPORT.md
	python -m finsight.config_backtest --all --check-expectations --report docs/backtest/BACKTEST_REPORT.md

showcase:      ## localhost interview showcase: fresh config, server, backtests, guided tour
	./demo/showcase/showcase.sh

showcase-live: ## same, pausing between tour acts so you can present over it
	./demo/showcase/showcase.sh --pause

tour:          ## re-run only the guided tour against a running showcase server
	python demo/showcase/tour.py --url http://localhost:$(PORT)

run:           ## run the sample cockpit in the foreground with reload
	uvicorn api.main:app --reload --port $(PORT)

demo:          ## one-command live demo (venv, tests, server, smoke test)
	./demo/demo.sh

demo-offline:  ## live demo forced into template mode (no network / key needed)
	./demo/demo.sh --offline

demo-docker:   ## live demo inside docker compose
	./demo/demo.sh --docker

stop:          ## stop the background demo server / container
	./demo/demo.sh --stop

smoke:         ## pre-flight check against a running server
	./demo/smoke_test.sh http://localhost:$(PORT)

docker:        ## build the container image
	docker build -t finsight:demo .

VOICE ?= en-us-libritts-high.onnx

video:         ## re-record the captioned demo video (server must be running)
	python demo/video/record_demo.py --url http://localhost:$(PORT)

video-voiced:  ## same, with Piper voice-over (VOICE=path/to/model.onnx, see docs/HOW_TO.md)
	python demo/video/record_demo.py --url http://localhost:$(PORT) --voice $(VOICE) --speaker 7

static-demo:   ## build the GitHub Pages demo into site/ and serve it on :8080
	python demo/static/build.py --out site && python -m http.server -d site 8080

space-dry-run: ## stage the Hugging Face Space files without uploading
	python demo/hf_space/deploy.py --space dry/run --dry-run
