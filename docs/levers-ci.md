# Check levers on every pull request

`improveloop levers check` fails when a change touches a protected path or a
path outside every lever. Nothing runs it for you: add it to your product's CI.

Example for GitHub Actions, with the product in `product/` and its levers file
at `product/levers.yaml`:

```yaml
name: levers
on: pull_request
permissions:
  contents: read
jobs:
  levers:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: python -m pip install ./tools/agent-improvement-loop  # wherever your copy of the loop lives
      - name: Changed files must be levers
        working-directory: product
        run: |
          changed=$(git diff --name-only --relative "origin/${{ github.base_ref }}...HEAD")
          [ -z "$changed" ] || improveloop levers check --levers levers.yaml $changed
```

- Paths are relative to the product directory, as in the levers file.
- Run this check only on research branches. Owner changes to graders or
  datasets touch protected paths on purpose and go through review instead.
- `improveloop study run --changed-from GIT_REF` runs the same check before a
  study spends anything. It lists files with `git diff --name-only --relative
  GIT_REF` in the product's source directory, so untracked files and files
  outside that directory are not checked.
