# Plan approved work

Run from the repository root with a workspace that has fresh quota readings.

```sh
python3 -I -B skills/uos-benchmarks/scripts/plan.py --workspace . --units examples/plan.json
```

Use `--format json` for structured output or `--now 2026-12-26T16:00:00Z` to replay a snapshot.
The planner reads the same workspace files as the resolver. It starts and reserves nothing.
Recheck quota before dispatch. Exit 0 means every required unit fits in the current windows.
Exit 3 means at least one must wait or needs attention. Exit 2 means invalid input.

## Units

Use version 1 and one to twelve units. Give each a unique `id` and an explicit `restricted` boolean.
Use a resolver role and size `xs`, `s`, `m` or `l`. Set `lane` to `MODEL:EFFORT` to pin work.
Set `min_score` to a number from 0 to 100 or null. Only the operator can lower a floor or widen access.
List prerequisites in `after`. Set `priority` from 0 to 3, highest first.
The `assumed` map lists defaults for omitted fields. They are coding, m, no score floor,
no prerequisites, required, priority 1 and no requested review.

A normal review can use the author's family. An independent review needs another known family.
For below-tier work with no requested review, the plan shows `recommended`. It includes an independent
reviewer when one fits. Work can proceed without one. Explicit review requests still apply.
Reviews use size s and the same data restrictions.
A deadline is an ISO completion time. The planner adds benchmark seconds for serial work and review.
A missing duration cannot confirm a deadline. Times without an offset use UTC.

## Reading the plan

The planner maximizes required units, then favors higher priorities, fewer extra reviews,
more room in the tightest pool and shorter time. Optional work can use spare capacity.
Up to six units get an exact search. Larger plans say `best found` and show a 128-node limit.
The order includes only work that fits before a reset. Follow it even for units marked `now`.
Lane lists show current options. Percentages include running reservations and earlier planned work.
Reset hints are individual estimates. They clear only windows with known future resets.
Refresh readings before relying on them. A missing reset time stays unknown.
