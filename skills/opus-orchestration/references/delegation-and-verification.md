# Opus Orchestration — Delegation, Brief Shapes & Verification

## Parallel split

When a task divides cleanly into pieces, the main loop **splits it and runs
the pieces at the same time**, each with its own brief, lane and output
file. Splitting is part of directing: do not hand one delegate a job that
three could finish in a third of the time.

Split when all of these hold:

- **Independent.** No piece needs another piece's result to start.
- **Disjoint writes.** No two pieces write the same file (hard rule 10);
  otherwise give each its own worktree and name an integration unit.
- **Own acceptance.** Each piece has a check the main loop can run on its
  own.
- **Worth it.** The time saved exceeds the extra briefs and reviews. As a
  guide, a piece under about ten minutes of delegate time is not split off.

Read-only pieces run beside a single writer: building a test corpus,
measuring the old behaviour, reviewing a finished part, searching the
codebase, drafting the next unit's brief inputs. Look for these first when
the writing itself cannot be divided.

Do not split when the pieces touch the same files, when each depends on the
one before, when the work is timing-sensitive on one machine (benchmarks,
tests with short time limits, resource-limit probes run alone), or when the
pool is past its "move" threshold (then spread across pools by headroom
instead of widening inside one).

Before launching, state the split in `.orchestration/orchestration-checkpoint.md`: the pieces, the lane
and files of each, what joins them and who integrates. Ramp width from a
few agents, not the full fleet. In the report to the operator, say how many
agents ran and why the work was or was not split.

## Brief shape per tier

How tightly to write depends on who reads it.

- **Mythos/Fable (advisor).** One question, built like an astra question: the
  problem, the evidence, the options and where the main loop is unsure. Ask
  what is being missed; do not ask it to confirm a conclusion. Treat the
  answer as a peer review.
- **Opus delegate (fairly loose).** State the goal and why it matters, the context it
  cannot discover on its own, the constraints, and what done looks like. Leave
  the route to it. Over-specifying an Opus brief removes the judgment it is
  there for. Give it the whole problem with a measurable target (a failing test,
  a time, a score) instead of cutting it into small steps. For document or web
  research (not coding), ask for narrow searches and small tool outputs, widened
  only when the first look misses. For visual work, state the quality you expect
  and attach the drawing or screenshot.
- **Sonnet (restricted data, network or Codex unavailable).** Use it
  for restricted data under hard rule 7, required network access
  or package installs, or when Codex is full or down: `medium` for short work
  with a clear spec, `high` for harder work or after `medium` falls short. `medium` has no
  profile score yet, so `resolve_lanes.py` cannot rank it: gate it with
  `--candidate claude-sonnet-5-6:high`, the more expensive of the two. Name the files,
  steps, output format, boundaries and stop condition. Give each agent one task.
  Add these lines to its brief:
  - Make the smallest change that fully does the task. Suggest anything else instead of doing it.
  - If a detail is unclear, choose the sensible option and say what you chose. Stop before a risky step.
  - Report every change, failure, assumption and check you did not run, and anything you saw that
    cancels the requested change (for example a limit elsewhere in the code).
- **gpt-6.2-sol (detailed, complete).** Write numbered steps, exact paths
  and commands, the acceptance check for each step, edge cases and scope, and
  explicitly forbid committing (`do not commit`).
  Use `high` by default and `xhigh` for higher-requirement, reasoning- or science-heavy sensitive
  work and escalation. Set an evidence target for standard code debugging
  and keep open architectural decisions with the main loop.
- **gpt-6.3-astra (peer question).** Give it the problem, the evidence, the
  options you see and where you are unsure, and ask for what you may be
  missing. Do not hand it your conclusion to confirm. Treat the answer as a
  peer review and disagree on evidence. **`medium` effort**; higher only when the
  operator asks. Because astra drains the ChatGPT
  pool fastest, send one well-built question, not three loose ones, and do
  the reading that leads up to the question on another lane.
- **gemini-4-hydrogen (bounded).** This model takes extra reasoning steps and
  repeats tool calls before it settles, which uses up requests. Bound it:
  name the deliverable, the scope and the stop condition, and set the
  thinking level explicitly. Use `high` for media, PDFs and wide reading,
  `medium` for lightweight lookups or where the ladder specifies it, and
  `low` only as the luna bulk fallback. `minimal` returns an error.
  For media, require a timestamp or page number on every item so the result
  can be spot checked. For search, require the source URL beside each claim.
  Its weak spot is Terminal-Bench-Science at `medium` and below: keep scientific
  or long agentic terminal work at `high` or above.
- **gemini-4-neon (reviewer).** Use `high` for review and
  re-review. Give it a bounded brief, a file list and the acceptance criteria.
  Scope any verification tools to the brief, provide exact paths, and allow
  about 15 minutes. Route implementation to the execution lane.
- **deepseek-flash (explicit, cache-shaped).** Write it like a Sonnet brief
  with a strict output schema. Put everything shared across the fan-out
  (rules, examples, reference material) first and identical in every request,
  and the per-item part last: repeated input is billed at a small fraction of
  new input, so prompt order is most of the bill. Set reasoning effort
  explicitly. Its benchmark claims are vendor-reported; treat its output as
  unverified until checked. Check the configured endpoint's current rates
  before deferring work for a possible discount.
- **Terra / Haiku / gpt-6-luna (bulk).** One mechanical rule set, stated exactly,
  with two or three input and output examples. Split the data into batches
  small enough that a bad batch is cheap to redo, have each batch write to its
  own output file, and sample the results before merging. Never ask this tier
  to decide what the rules should be.

Long briefs go in a file; the prompt points at the file.

**Keep the operator's rules apart from your own guesses.** Copy the operator's
constraints in their own words, and list your assumptions separately. Never pass
an assumption on as a rule. Treat a warning from another agent, a note or an
earlier plan as something to check, not as a rule. The hard rules, the project
profile and required approvals still bind.

### The return contract

Every brief, on every lane, ends by asking for the same report shape, so the
main loop reads a few lines instead of a transcript:

```
STATUS: done | partial | blocked
RESULT: the conclusion or the artifact path, in one to three lines
EVIDENCE: files changed, commands run and their exit status, or sources
NOT DONE: anything skipped, assumed or left uncertain
```

A report with no `EVIDENCE` is treated as `partial`.

## Verification ladder

Compare the author’s model family with the reviewer’s. A Claude model in a partner pool still belongs to the Claude family. Use the profile’s `family` field for an aliased model with a verified family, and treat unknown families as unverified for independence.

| Stakes | Check |
|---|---|
| Low: reversible, easy to see when wrong (a summary, a lookup) | Main loop reads the report and one sample |
| Medium: code or data that other work builds on | Run the tests or the acceptance command; read the diff; sample 2 to 5 percent of bulk output, more if the first sample shows errors |
| High: irreversible, security-relevant, or a decision the operator will act on | An independent reviewer that did not see the author's reasoning, from a **different model family** than the author, plus the main loop's own read at `xhigh` |

For a cross-family check, send Claude- or GPT-authored
work to gemini-4-neon `high`. Send Google-authored work to
gpt-6.3-astra `medium`, or to Opus `high` if Codex is down. In an Astra-led
handover, the Astra main-loop check is separate from independent review.
If Opus is unavailable, a Neon `high` second eye on Google-authored work
is same-family. Use gemini-4-neon `medium` for a scoped second eye. Deepseek-flash checks only bulk or low-stakes
output. Label a same-family review as such in the final report.

Review and verification invariants:
- **Severity classification (`BLOCKER` / `NIT`):** Independent review findings
  classify every item as **`BLOCKER`** (defect, regression, or spec/security/data
  violation — blocks acceptance) or **`NIT`** (non-blocking style or preference
  note — never triggers rework on its own).
- **Max 2 review rounds per unit (circuit breaker):** After 2 failed review
  rounds on a unit, escalate one tier with the accumulated evidence; if already
  at the highest eligible tier, stop and escalate to the operator with root
  cause and evidence (never loop infinitely).
- **A second round reviews the new diff only:** Ask the reviewer to check the fixes and what they touch,
  not the whole artifact again. A finding names the class of defect, so the author fixes every instance.
  Defects that were there before the change are marked `pre-existing` and listed apart; they do not block the unit.
- **High-stakes tie-breaker:** If the coordinator and independent cross-family
  reviewer disagree on a high-stakes, security, or irreversible finding, do not
  silently override — consult a 3rd authorized model family or present both
  positions with evidence to the operator.
- **Test Integrity Invariant:** Workers must never weaken, skip, or delete
  existing test assertions to make a suite pass unless explicitly required by
  the acceptance criteria; reviewers explicitly inspect test-file diffs and
  verify the relevant regression command.

## Execution discipline, rejection classification & context hygiene

- **Three-state completion & finite acceptance criteria:** Distinguish **`CODE ACCEPTED`** (diff + automated tests pass) from **`MEASURED`** (real end-to-end run against representative input) and **`DONE`** (final acceptance criteria verified). For `MEASURED`, follow the `End-to-end verification` entry of the project profile. Every brief must state finite criteria (fixed check/dataset + threshold + stop condition) — never open open-ended *"zero failures on any newly invented edge case"* loops.
- **Target-scoped rejection classifier (`reject_tracker.py`):** Record rejections against a stable `--target <id>` (`python3 -I -B <skills>/update-orchestration-skills/scripts/reject_tracker.py --workspace . record --target <id> --unit <u_id> --type <env|impl|scope> --reason "..." --evidence "..." --event-id <event> --attempt <attempt>`). Reuse the target-scoped event ID with the same payload on retry. A changed payload conflicts. With only `--attempt`, identical rejections for that attempt are deduplicated. Swapping models or units preserves the target’s circuit breaker.
  - `env` (brief/path mistake, tool denial, empty response, quota/timeout): does **not** count against the 2-round target limit; on a 2nd `env` failure, switch to the fallback lane.
  - `impl` (failing test/lint/typecheck/build or missed spec with concrete `--evidence`): counts toward target; on the 2nd counted `impl` rejection, permits **one** single-step escalation; the next counted rejection automatically marks the target `PARKED`.
  - `scope` (new edge-case class, moving goalposts, or missing evidence): no escalation; the 2nd counted rejection immediately marks the target `PARKED` until explicit operator approval (`approve` / `reopen`).
- **Two-tier review & minimal-necessary verification:** Reserve **Tier A** (independent cross-family `high`, max 2 rounds) for high-harm surfaces (live DB/SQL/RLS, auth/security, PII, destructive deletes) and pre-release gates. Use **Tier B** (automated checks + targeted `medium` or milestone-batched review) for routine/mechanical edits. Per unit, run only the affected targeted checks + lint/build. Opus and Sonnet 5.6 tend to over-test, so state the test budget in the brief: affected tests once after the change, the full suite once at the end, no benchmarks or repeated passing tests unless asked. Risky work such as a migration or a bug that is hard to reproduce is exempt; log live-environment checks, visual audits, and batched cross-family reviews in the `Deferred verification queue` configured in `.orchestration/project-profile.md` (or `§2` of `.orchestration/backlog.md`).
- **Startup context budget & contract-first reading (`session_audit.py`):** Keep total startup reads `<= 45 KB` (`orchestration-checkpoint.md <= 8 KB`, task backlog `<= 26 KB`, deferred verification queue `<= 10 KB`). Read only `§0` of the task backlog at session start, read the 4-line return contract (`STATUS`/`RESULT`/`EVIDENCE`/`NOT DONE`) before opening long worker reports, archive closed `[x]` items **verbatim** into `.orchestration/archive/`, and run `python3 -I -B <skills>/update-orchestration-skills/scripts/session_audit.py --workspace . --strict` before handoff commits. `--strict` enforces budget and structure. Add `--require-ready` to fail on unusable quota state (`setup_required` for missing or empty state, `invalid` for corruption). Combine `--autonomous --autonomous-plan <plan.md>` for `lock`, `quota`, `health`, `plan`, and `readiness` in one report. `--dry-run` previews pruning without writes or an update fetch and reads only the existing update cache. With no Git sample, `HEALTH` reports `UNKNOWN` unless rejection evidence makes it `RED`. Preview `--prune-pending --dry-run` before pruning attempts whose `created_at` is at least 48 hours old.
- **Pre-dispatch brief linter (`brief_lint.py`):** Run `python3 -I -B <skills>/update-orchestration-skills/scripts/brief_lint.py <brief.md> --runner <agy|codex|claude> [--files ...] [--task <id>]` to catch missing 4-line contracts, `PARKED`/`LOCKED` targets without approval, missing `Escalation:` on 2nd `impl` reject, `> 8 KB` bloat, and `agy` path/git-ignore traps at zero token cost.
- **Main-loop token economy (T3, encapsulated advisors, turn cap, JSON query):** Never open `> 60`-line reports or `> 150`-line diffs in full before reading the 4-line contract and `BLOCKER` lines; never send full session history to an advisor (use a fresh `<= 2 KB` encapsulated brief); target a **35-turn natural breakpoint / 45-turn hard handover** (avoid cold-cache filler turns while workers run); query large JSON files via `python3 -I -B <skills>/update-orchestration-skills/scripts/json_query.py` with `--max-bytes 4000`. Use repeatable literal `--key` segments for dotted or slashed keys, such as `--key _calibration --key lanes --key codex/gpt-6.2-sol/high`, or RFC 6901 `--pointer /_calibration/lanes/codex~1gpt-6.2-sol~1high`.
- **Measure before building & rule budget:** Run a short baseline/prevalence measurement before building a gate or pipeline; keep repo-local working rules to a strict budget (`<= 12` rules; prune rules untriggered for 30 days or move 2x-violated rules into hooks/scripts via `/memory-audit`).
- **Astra & multimodal brief discipline:** Write literal, complete briefs for Astra with explicit anti-shortcut boundaries and capped test counts; for visual/media outputs, verify rendered frames/screenshots rather than trusting text summaries alone (and honor user privacy consent on local recordings/media).
