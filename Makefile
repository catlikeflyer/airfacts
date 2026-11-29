.PHONY: help setup up down seed sync harvest api mcp web test clean dashboard

help: ## Show available commands
	@echo 'Usage: make [target]'
	@echo ''
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

setup: ## Sync Python (uv) and Web (npm) dependencies
	uv sync --extra mcp --extra dev
	cd web && npm install

up: ## Start local Neo4j 5 via Docker Compose
	docker compose up -d neo4j
	@echo "✅ Neo4j starting at http://localhost:7474 (bolt://localhost:7687)"

down: ## Stop local Neo4j container
	docker compose down

sync: ## Sync live OurAirports + ADSB.lol/VRS + Wikidata + live ADS-B graph into Neo4j
	uv run python database/loader.py --mode full

seed: sync ## Alias for `make sync`

harvest: ## Harvest real-time airborne ADS-B routes across global hubs into Neo4j
	uv run python database/loader.py --mode harvest

api: ## Run FastAPI server with hot reload on port 8000
	uv run uvicorn api.main:app --reload --host 0.0.0.0 --port 8000

mcp: ## Run Airfacts MCP server (stdio)
	uv run --extra mcp python -m mcp_server.server

web: ## Run React + Vite live radar web app on port 5173
	cd web && npm run dev

test: ## Run automated pytest suite
	uv run --extra dev --extra mcp pytest -v

dashboard: ## Start legacy Streamlit dashboard
	cd dashboard && streamlit run app.py

clean: ## Clean Python and build caches
	find . -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
	rm -rf .pytest_cache .ruff_cache web/dist
