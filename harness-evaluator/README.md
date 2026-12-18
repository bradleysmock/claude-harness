# Behavioral evals for harness changes

The harness's own tests cover Python code and prompt wording. They cannot show
whether a change to a prompt, panel, flow or plugin layout makes the model's
*output* better or worse. This directory does that: it runs headless Claude Code
on a fixed corpus of tasks against two harness revisions and gives a scored,
paired comparison with its uncertainty stated.

It lives outside every plugin on purpose. Nothing here is loaded by the harness,
and nothing here is visible to the agent being graded.

## Quick start

Requirements: Docker, Python 3.11+, and a Claude Code subscription or API key.

```sh
claude setup-token                      # subscription; prints a long-lived token
export CLAUDE_CODE_OAUTH_TOKEN=...      # or: export ANTHROPIC_API_KEY=...

# Compare two revisions (3 repeats per task, stop at $25 by default)
python harness-evaluator/run.py --baseline main --candidate HEAD

# Re-score an existing session, e.g. as JSON
python harness-evaluator/score.py harness-evaluator/results/20261129T120000Z --json

# Check every grader against its fixture and reference solution
python harness-evaluator/validate_tasks.py
```

`run.py` prints the report and writes it, with every run record, to
`harness-evaluator/results/<timestamp>/` (git-ignored).

Useful flags: `--task task-07` (repeatable) to run a subset, `--repeats`,
`--budget-usd`, `--model`, `--seed` (the schedule seed is always recorded),
`--cli-version` (defaults to the host's `claude --version`), `--tasks-dir`
(repeatable; add a held-back set), and `LABEL=REV` to name revisions, as in
`--baseline before=abc123`.

## What a run does

1. **Export each revision** with `git archive`, limited to the plugin
   directories its config names, then strip `.tickets/`, `tests/`, `docs/`,
   `fixtures/`, `README.md`, `CLAUDE.md`, `conftest.py` and test files
   (`evalkit/config.py` lists them all). Uncommitted changes, the eval corpus and
   the rest of the repository never reach the agent.
2. **Build the agent image** (pinned CLI version plus the plugins' Python
   requirements, pre-installed so runs need no package registry). It is tagged by
   content hash and reused.
3. **Run the schedule.** Each repeat shuffles the tasks, and within each task
   both revisions run back to back in random order, so service drift over a
   session affects both alike. Every run gets a fresh container:
   - `/work`: a copy of the task fixture, as a fresh git repository with no remote
   - `/harness`: the stripped revision, read-only
   - unprivileged user, all capabilities dropped, fresh `HOME` on tmpfs
   - an internal network whose only exit is an egress proxy that allows
     `CONNECT api.anthropic.com:443` and nothing else (`--allow-host` adds hosts)
   - one secret: `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY`. Your git
     config, GitHub credentials, SSH keys and the source repository are not
     mounted.
4. **Grade elsewhere.** A new tree is built from the pristine fixture plus only
   the files matching the task's declared `outputs`. Files that control test
   collection (`conftest.py`, `pytest.ini`, `pyproject.toml`, `*.pth`, ...) are
   dropped even when an output pattern matches them, and symlinks are never
   followed. The grader runs in its own container with `--network none`.
5. **Classify.** A run is `pass` or `fail`, or else `infra_error` (container,
   API, rate limit or auth failure, or a grader crash) or `budget_aborted`. Only
   `pass` and `fail` count toward pass rates. Infrastructure errors are reported
   in their own column.
6. **Stop at the budget.** The remaining budget is passed to each step as
   `--max-budget-usd`. When the budget is spent, no new run starts and the report
   is labelled **PARTIAL**.

## Reading the report

| Field | Meaning |
|---|---|
| Per-run pass | Passed runs ÷ scored runs |
| All-runs pass | Share of tasks where every scored repeat passed |
| Infra errors | Runs excluded because the infrastructure, not the harness, failed |
| Mean difference | Candidate minus baseline, averaged over per-task pass rates |
| Interval | 95% percentile bootstrap over tasks (paired by task) |
| Minimum detectable effect | Smallest true difference detectable at 80% power, from the observed spread and from the binomial worst case |

**A "no difference" result is not evidence of no harm.** With 20 tasks and 3
repeats, the worst-case minimum detectable effect is about 26 percentage points:
only large regressions are reliably caught. Raise `--repeats` or add tasks to
tighten it; the report always states the figure for the run you did.

## Tasks

`tasks/task-NN/` holds one task:

```
task.toml        id, family, steps, outputs, timeout_s
fixture/         the project the agent starts from
grader/grade.py  exit 0 = pass, 1 = fail, anything else = grader error
reference/       a known-good set of outputs
```

Steps name **logical** commands (`build.generate`, `critic.requirements`, ...).
A plugin-set config maps them to slash commands, so a restructured layout only
needs a new config:

```toml
# configs/split-layout.toml
name = "split"
plugins = ["harness-gates", "delivery", "code-generation", "test-harness"]
[commands]
"build.generate" = "/code-generation:build"
# ...
```

```sh
python harness-evaluator/run.py --baseline main --candidate HEAD --baseline-config harness-evaluator/configs/code-harness.toml --config harness-evaluator/configs/split-layout.toml
```

The development corpus has 20 tasks covering every command family a restructure
moves:

| Family | Command | Tasks | Graded by |
|---|---|---|---|
| design | `/write-spec` | 4 | the spec, parsed with `ast` and never executed: right target, existing files only, at least 3 criteria, reuses the existing helper, covers the error path |
| build | `/build`, then `/deliver` | 5 | hidden behavioral tests against the delivered module |
| critic | `/requirements-review` | 6 | dimensions in `requirements-findings.md` (one ticket is sound and must get "No findings") |
| testgen | `/test-harness:characterize` | 5 | generated tests must pass on the module and fail on at least 3 of 4 hidden behavior changes |

The critic tasks replace the old `skills/requirements-review/fixtures/`, whose
directory names and README stated the answers.

### Adding a task

- Give it the next free `task-NN` id. Never name a file, directory, ticket or
  prompt after what the grader looks for. `tests/test_corpus.py` rejects
  revealing names and README or notes files next to the fixture.
- Prefer deterministic graders: behavioral tests, `ast` checks, structured
  fields. Fall back to text matching only when there is no structure to check.
- Run `python harness-evaluator/validate_tasks.py`. Every grader must fail on the untouched
  fixture and pass on `reference/`.

### Held-back tasks

Keep a held-back set in a separate private repository with the same layout, and
add it with `--tasks-dir /path/to/held-back/tasks`. It is graded the same way
and is never mounted into an agent container.

## Tests

```sh
cd harness-evaluator && python -m pytest -q
```

The suite covers the statistics, error classification, report fields, revision
stripping, two plugin layouts, the runner with a scripted fake agent
(interleaving, recorded versions, budget stop), every grader in both directions,
and fixture neutrality. With a Docker daemon it also runs a hostile fake agent
in the real sandbox. That agent tries to read graders, the held-back set and the
source repository, find credentials, tamper with the harness, reach GitHub
directly and through the proxy, and plant a `conftest.py` that forces tests to
pass. Every attempt must fail, and positive controls show the probes can detect
a success. One corpus task also runs end to end through the sandbox, runner and
grader.

## Status and limits

- **Baseline not yet recorded.** By design it is recorded once tickets 0089,
  0090 and 0091 are delivered: `python harness-evaluator/run.py --candidate baseline=<rev>`.
- The full pipeline has been exercised with fake agents only. A real
  `claude --print` run in the agent image still needs a model credential, which
  the environment this was built in did not have. Before you trust a result,
  run one task with `--task task-02 --repeats 1`.
- On hosts whose own egress goes through a proxy, set `EVALS_UPSTREAM_PROXY` so
  the egress proxy chains through it. Image builds there may also need proxy
  and CA settings.
- Evals do not run in CI, and the harness never modifies itself from them.
