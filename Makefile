.PHONY: setup setup-tau2 test test-products schemas demo
setup:
	uv venv --allow-existing --python 3.12 .venv && uv pip install --python .venv -e '.[dev]'
setup-tau2: setup
	uv pip install --python .venv -e '.[tau2]'
	uv pip install --python .venv --no-deps -e products/tau2_baseline
	uv pip install --python .venv --no-deps -e products/airline_desk
	uv pip install --python .venv --no-deps -e products/tau2_retail
	.venv/bin/python -m tau2_baseline.data fetch
	.venv/bin/python -m tau2_retail.data fetch
test:
	.venv/bin/python -m pytest
# Every products/*/tests folder, one pytest run each (test file names repeat across products).
# Tests that need tau2 data skip without it.
test-products:
	@for t in products/*/tests; do \
	  [ -d "$$t" ] || continue; \
	  echo "== $$t"; \
	  .venv/bin/python -m pytest "$$t" || exit 1; \
	done
schemas:
	.venv/bin/python -m improveloop.schemas --write
# Free: the scripted airline desk through the whole loop (A/A, real fix, placebo). No keys, no model
# calls; about eight minutes (tau2 grading is CPU-bound, so more WORKERS threads do not help).
DEMO := runs/demo
DEMO_STUDIES := 1-aa-weak 2-ab-fix 3-ab-placebo
demo:
	rm -rf $(DEMO)
	.venv/bin/python -m airline_desk.designs $(patsubst %,examples/airline_desk/%.yaml,$(DEMO_STUDIES)) --out $(DEMO)/designs
	@for d in $(DEMO_STUDIES); do \
	  echo "running study $$d (log: $(DEMO)/$$d.log)"; \
	  .venv/bin/improveloop study run $(DEMO)/designs/$$d.yaml --project airline_desk.project \
	    --root $(DEMO) --workers $(or $(WORKERS),1) > $(DEMO)/$$d.log 2>&1 || { cat $(DEMO)/$$d.log; exit 1; }; \
	done
	.venv/bin/improveloop review --study desk-ab-fix --root $(DEMO) --out $(DEMO)/review
	.venv/bin/python -m airline_desk.loop_demo $(DEMO)
