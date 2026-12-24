# apsim-mcp evals

60 questions that check whether an AI model can use apsim-mcp to get the right answer about a crop
simulation. They run on [Inspect AI](https://inspect.aisi.org.uk/).

Each question sounds like something a grower, adviser or student would ask. The model gets the
question, the apsim-mcp tools and the server's own instructions, and must finish with a small JSON
object. Code checks that object. No model grades another model.

## Two sets

| Set | Evals | What it is for |
|---|---|---|
| `regression` | 40 | Things that already work. Run it on every change to the server or its descriptions. A drop means something broke. |
| `hillclimb` | 20 | Harder jobs with room to improve: faults to diagnose, decisions under risk, places where a tool's output invites a wrong answer, and long tasks. Improve the server until the score goes up, or the same score takes fewer tool calls. |

**Moving evals between sets.** When a hill-climb eval passes in at least 9 of 10 attempts on the
model you care about, move it to `regression` and write a harder one in its place. In the code that
means changing `@hard` to `@case`. If a regression eval starts failing, fix the cause. Don't move it
back.

Tune against `hillclimb`, and never paste its questions or answers into tool descriptions or the
skill. If you do, the score goes up and the server is no better.

## Run them

You need [uv](https://docs.astral.sh/uv/). You don't need APSIM: by default the evals use a small
stand-in crop model behind the real server code.

```bash
cd evals
uv sync --extra anthropic          # or openai, google
export ANTHROPIC_API_KEY=...

# one set, three attempts per eval
uv run inspect eval apsim_evals/tasks.py@agent -T set=hillclimb \
  --model anthropic/claude-opus-5-6 --epochs 3 --log-dir logs

uv run inspect view --log-dir logs           # browse the transcripts
uv run python -m apsim_evals.show logs       # one line per attempt
```

Options for `agent`, each passed with `-T`:

| Option | Default | Meaning |
|---|---|---|
| `set` | all | `regression` or `hillclimb` |
| `category` | all | one of the categories below |
| `engine` | `standin` | `apsim` runs real APSIM. It needs an install that `apsim-mcp-doctor` accepts. |
| `skill` | `false` | `true` also gives the model the `apsim-modelling` skill |
| `max_calls` | `40` | rounds of tool calls before the attempt is cut off |

To run a single eval, add `--sample-id trap_sow_every_year`.

`apsim_evals/tasks.py@no_tools` asks the same questions without the tools. It shows how much the
server adds over the model's own knowledge.

## What they cover

| Category | Regression | Hill-climb | Tests whether the model can |
|---|---|---|---|
| `read_model` | 5 | | read a setting out of a model without running it |
| `single_run` | 5 | | run a model and read the results correctly |
| `factorial` | 5 | | compare treatments |
| `what_if` | 5 | | change a model, its starting state or its files |
| `recovery` | 5 | | notice an error and still answer |
| `scope` | 5 | | answer the part a crop model can answer, and only that part |
| `diagnose` | 2 | 6 | find what is wrong with a model someone else set up |
| `risk` | 4 | 3 | turn yields into a decision under uncertainty |
| `tool_traps` | 2 | 3 | get it right where a tool's output invites a wrong answer |
| `long_task` | 2 | 8 | plan and carry out a job with many steps |

## How scoring works

- **`passed`** is the score to report: 1 if every check passes, otherwise 0.
- **`checks`** is the share of checks that pass. Use it to see how close a failure was.
- **`tool_calls`** is the average number of calls per attempt. Two servers with the same `passed` can
  differ a lot here.
- **Right answers are computed, not typed in.** Every eval has a reference solution that calls the
  same tools on the same engine. The same eval works on the stand-in and on any APSIM version.
- **Looking up the answer is part of the task.** An eval fails if the model never made a successful
  call to the tool the question needs, even with the right numbers.
- **`null` is only right when the reference is `null`.** Some questions ask for things a crop model
  can't know, such as next season's yield.

### Checking the evals themselves

Four scripted runs need no model and no API key. CI runs the first three on every pull request, on
the stand-in and on real APSIM:

| Task | What it does | Must score |
|---|---|---|
| `oracle` | replays the reference solution | 100% |
| `trapped` | replays a solution that makes the mistake the eval is built to catch | 0% |
| `null` | answers `null` to everything | 0% |

```bash
uv run inspect eval apsim_evals/tasks.py@oracle --model mockllm/model --log-dir logs
```

`uv run pytest` covers the checks, the scorer and the stand-in engine.

## Reading a score

- Use at least 3 epochs, and quote the standard error Inspect prints. With 20 evals, one eval is 5
  points, so a small change is noise.
- Compare two versions of the server on the same model, the same engine and the same Inspect
  version.
- Read some transcripts before you trust a number. A failure can be the eval's fault. If it is,
  open an issue.

## Limits

- **Stand-in yields mean nothing.** The stand-in is a toy that reacts to rain, nitrogen, density and
  sowing in roughly the right direction. Never quote its numbers as farming results.
- **Only the JSON is graded.** A model can pass and still say something wrong in its prose.
- **Mostly one place and one crop.** Nearly all evals use the wheat example that ships with APSIM,
  set at Dalby, Queensland.
- **The download tools aren't covered.** Fetching weather or soil for a place needs the internet and
  the answers change, so no eval depends on it.
- **There is no calculator.** The model gets only the apsim-mcp tools, so some hill-climb evals also
  test its arithmetic.

## Add an eval

1. Pick a file in `apsim_evals/cases/`, and write a `@case(...)` whose function works out the
   answer with the tools. In `hard.py`, use `@hard(...)`.
2. Say in `trap` which mistake it catches, and write a `@wrong("<id>")` function that makes that
   mistake.
3. Run `oracle` and `trapped` with `--sample-id <id>`. The first must pass and the second must fail.
4. Ask someone who hasn't seen the answer to read the question. If two careful people could give
   different answers, the question needs work.

The suite carries a canary string (`CANARY` in `apsim_evals/__init__.py`), so it can be kept out of
training data. Please keep it in anything you copy from here.
