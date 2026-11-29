# Agent instructions

AGENTS.md and CLAUDE.md are byte-identical; `tests/test_mirror.py` checks it.

- Read `README.md`, then `docs/interfaces.md`. The product boundary, run record and levers file are frozen at version 1. Change them only with the lead's agreement, and bump the version.
- The loop reaches a product only through `improveloop.boundary.Product`. Never import product internals from loop code.
- A value that was not observed is `None` (unknown), never zero. A run stopped by a limit is censored, not failed.
- A judge never grades a model of its own family.
- Run `make test` before every commit. Keep raw runs, logs and keys out of Git (`runs/`, `outputs/` and `.env` are ignored).
- Plain language in docs and messages: lead with the result, keep it short.
- Lanes work in their own worktree and branch and hand work to the lead. Reports list what was not done.
