# Census rubric template

Copy this into the census, fill it before classifying and give it a version.
Change it only by issuing a new version; keep the earlier labels.

```text
rubric: <name> v1
cohort: product revision, scenario ids@versions, seeds, config hash, routes, limits, run ids
counting unit: run
stages (product order): 1 ... 2 ... 3 ...
first-blocker rule: the earliest stage whose expected result did not happen
clusters:
  - id: <stage>.<short-name>
    definition: observable condition
    example: run id + event seq
    counterexample: run id + event seq that looks similar but is not this cluster
cause classes: (a) missing input, (b) saw it and chose worse, (c) reasonable choice,
               not a choice (tool error, crash, environment)
evidence rule: each label cites event seqs and a verbatim quote
unknown rule: label unknown when the needed evidence is missing; never guess
```

## Census table

| Cluster | Count | Of all runs | Reached stage | Of reached | (a) | (b) | (c) | Not a choice | Representative events |
|---|---|---|---|---|---|---|---|---|---|

Below the table: success count, censored count, invalid count, unknown count,
the downstream multi-label view, and contrasting successes with citations.

## Calibration

Before several reviewers split a cohort:

1. All label the same three to five runs, including one success.
2. Compare labels; settle each disagreement against the quoted evidence.
3. Fix ambiguous definitions and bump the rubric version.
4. Record agreement on the calibration set.
