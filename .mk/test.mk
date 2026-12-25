# MIT License
#
# Copyright (c) 2026 Roberto Leinardi
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

ifndef MK_LOCAL_TEST_INCLUDED
MK_LOCAL_TEST_INCLUDED := 1

PYTHON ?= python3

# uv, where installed, resolves requirements-dev.txt into a cached environment. An explicit PYTHON=
# on the command line wins.
UV := $(shell command -v uv 2>/dev/null)
ifeq ($(origin PYTHON),command line)
UV :=
endif

# Most tests start git or a script, so several run at once. More than 8 workers bring nothing. Set
# PYTEST_WORKERS=0 to debug a failure in one process, and PYTEST_ARGS for one file or test:
#   make test PYTEST_WORKERS=0 PYTEST_ARGS="tests/unit/test_text.py -x"
PYTEST_WORKERS ?= auto
PYTEST_ARGS ?=
PYTEST_PARALLEL := -n $(PYTEST_WORKERS) --maxprocesses 8

.PHONY: dev-deps
dev-deps: ## Install the Python development dependencies (not needed with uv)
	@$(PYTHON) -m pip install -r $(REPO_ROOT)/requirements-dev.txt

.PHONY: test
test: ## Run the unit tests (no network, no token)
ifneq ($(strip $(UV)),)
	@cd $(REPO_ROOT) && $(UV) run --no-project --with-requirements requirements-dev.txt python -m pytest $(PYTEST_PARALLEL) $(PYTEST_ARGS)
else
	@cd $(REPO_ROOT) && if $(PYTHON) -c 'import xdist' 2>/dev/null; then \
	  $(PYTHON) -m pytest $(PYTEST_PARALLEL) $(PYTEST_ARGS); \
	else \
	  printf 'pytest-xdist is not installed (make dev-deps), so the tests run one after the other.\n' >&2; \
	  $(PYTHON) -m pytest $(PYTEST_ARGS); \
	fi
endif

endif
