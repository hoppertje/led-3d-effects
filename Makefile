# Home Assistant add-on:  make setup | dev | fake-wled | check | smoke
# (see docs/20-development.md)
#
# Or run the command line script wled3d.py against the MariMapper point cloud:
#
#   make preview                      3D preview window, no WLED needed
#   make run                          stream to WLED (add HOST=<address>)
#   make run EFFECT=spiral            stream one effect
#   make both                         stream and preview at once
#   make list                         list effects
#
# While it runs, open http://localhost:8080 to switch effects and move the slice
# (WEB=0 turns the page off).
#
# Override any variable on the command line, e.g. make run FPS=60 BRIGHTNESS=0.4

PYTHON     ?= python
SCRIPT     := wled3d.py
MAP        ?= sample_tree.csv
HOST       ?=
EFFECT     ?= all
DURATION   ?= 30
FPS        ?= 40
BRIGHTNESS ?= 0.6
GAMMA      ?= 2.2
UP         ?= auto
WEB        ?= 8080
EXTRA      ?=
WLED_HTTP  ?= 8081
PORT       ?= 8099

ADDON      := addon/led-3d-effects
ifeq ($(OS),Windows_NT)
VENV       := .venv/Scripts
else
VENV       := .venv/bin
endif

ARGS = --map $(MAP) --effect $(EFFECT) --duration $(DURATION) --fps $(FPS) \
       --brightness $(BRIGHTNESS) --gamma $(GAMMA) --up $(UP) --web $(WEB) $(EXTRA)

.PHONY: help install list preview run both demo check-host \
        setup dev fake-wled check lint types test smoke

help:
	@echo "Add-on:"
	@echo "make setup                    create .venv with runtime and dev packages"
	@echo "make dev                      run the add-on on http://localhost:$(PORT)"
	@echo "make fake-wled                pretend WLED controller for make dev"
	@echo "make check                    lint, type check and tests (use -j3)"
	@echo "make smoke                    build the Docker image and test it"
	@echo ""
	@echo "Script:"
	@echo "make install                  install numpy and matplotlib"
	@echo "make list                     list effects"
	@echo "make preview                  3D preview of $(MAP)"
	@echo "make run                      stream to WLED (needs HOST=<address>)"
	@echo "make both                     stream to WLED and show preview"
	@echo "make demo                     preview a fake 500-LED tree"
	@echo "Control page: http://localhost:$(WEB) while run/both/preview is going"
	@echo "Variables: WEB MAP EFFECT DURATION FPS BRIGHTNESS GAMMA UP EXTRA (e.g. EXTRA=--flip)"

install:
	$(PYTHON) -m pip install numpy matplotlib

list:
	$(PYTHON) $(SCRIPT) --list

preview:
	$(PYTHON) $(SCRIPT) $(ARGS) --preview

run: check-host
	$(PYTHON) $(SCRIPT) $(ARGS) --host $(HOST)

both: check-host
	$(PYTHON) $(SCRIPT) $(ARGS) --host $(HOST) --preview

demo:
	$(PYTHON) $(SCRIPT) --demo-tree 500 --effect $(EFFECT) --preview

check-host:
ifeq ($(strip $(HOST)),)
	$(error HOST is not set. Use: make $(MAKECMDGOALS) HOST=192.168.1.50)
endif

# ---- Home Assistant add-on --------------------------------------------------

setup:
	$(PYTHON) -m venv .venv
	$(VENV)/python -m pip install -r requirements-dev.txt

dev: export PYTHONPATH = $(ADDON)/app
dev: export L3D_DATA_DIR = .local/data
dev: export L3D_PORT = $(PORT)
dev: export L3D_ALLOW_ANY_CLIENT = 1
dev: export L3D_WLED_HTTP_PORT = $(WLED_HTTP)
dev:
	$(VENV)/python -m led_3d_effects

fake-wled:
	$(VENV)/python tools/fake_wled.py --http-port $(WLED_HTTP)

check: lint types test

lint:
	$(VENV)/ruff check .
	$(VENV)/ruff format --check .

types:
	$(VENV)/mypy

test:
	$(VENV)/pytest

smoke:
	$(VENV)/python tools/smoke_test.py --build
