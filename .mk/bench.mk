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

ifndef MK_LOCAL_BENCH_INCLUDED
MK_LOCAL_BENCH_INCLUDED := 1

PYTHON ?= python3

# Small cases of every kind: two with bugs, one with nothing to find, a second round and an accepted
# finding that comes back worse.
BENCH_CASES ?= batched-writes renamed-setting clean-size-check follow-up accepted-worse
BENCH_ARGS ?=

.PHONY: bench-quick
bench-quick: ## Review five small benchmark cases once, before a release (uses your Claude plan)
	@cd $(REPO_ROOT) && $(PYTHON) tests/bench/bench.py matrix --runs 1 $(addprefix --case ,$(BENCH_CASES)) $(BENCH_ARGS)

endif
