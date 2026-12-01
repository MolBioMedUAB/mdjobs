# Design proposal: `ArrayStage` (SLURM job arrays)

Status: **proposed, not implemented** (2026-12-01). It changes `core/`, so it needs your approval first (CLAUDE.md §2 rule 7, §3.5).

## What it is for
N independent pieces of work followed by one gather step: umbrella windows, τRAMD replicates, repeated SMD pulls.
No current method (`cmd`, `gamd`, `opes`) needs it.

## What exists
`core/stages.py` has `ArrayStage(name, n_tasks, build_call, gather)`, marked `reserved`; the runner refuses it.

## Why the current runner cannot just loop over tasks
- `mdjobs run` holds one lock per job directory (`.mdjobs.lock`), so a second array task would be refused.
- Every process writes the same `state.json` and `commands.log`.
- `submit` submits one script; staging assumes one job owns the results folder.

## Proposed behaviour

### Layout
```
<workdir>/<stage>/task_0001/    # one folder per task: inputs, outputs, state.json, commands.log, lock
<workdir>/<stage>/task_0002/
<workdir>/state.json            # written only by the single-process parts and by `status`-neutral summaries
```
A task writes nothing outside its folder. This removes all concurrent writes.

### Phases
A job with an array stage is submitted as up to three SLURM jobs, chained with `afterok`:

| phase | command | does |
|---|---|---|
| before | `mdjobs run DIR --until <stage>` | stages before the array |
| array | `mdjobs run DIR --task $SLURM_ARRAY_TASK_ID` | one task; `sbatch --array=1-N%M` |
| after | `mdjobs run DIR` | skips what is done, gathers, runs the rest |

Without SLURM, plain `mdjobs run DIR` runs the tasks one after another, so tests and small cases need no array.

### Interface (replaces the reserved fields)
```python
@dataclass
class ArrayStage(Stage):
    name: str
    tasks: Callable[[StageContext], list[str]]                # task ids; may depend on earlier outputs
    stages_for: Callable[[StageContext, str], list[Stage]]    # ordinary stages, run inside the task folder
    gather: Stage | None = None
    max_parallel: int | None = None                           # sbatch --array=...%M
```
A task is a list of ordinary stages, so resume, done markers and wall-time handling work as they do now.

### Exit codes, resume, status
- Each task returns the usual codes (0, 1, 4). A task that finished exits at once on resubmission.
- The "after" phase fails with exit 1 and lists the unfinished tasks if any is incomplete; it never gathers a partial set.
- `submit` resubmits only unfinished task ids.
- `status` shows `done/N`, plus the number failed and running.
- `build` refuses a directory while any array id is queued or running (the ids are recorded as now).

### Staging
Each task stages only its own folder, with its own ownership record. The `before` and `after` phases stage the job
directory, excluding task folders except for the files `gather` declares.

## Core changes this needs
`stages.py` (ArrayStage), `runner.py` (`--task`, `--until`, per-task lock and state), `slurm/submit.py` (array and
dependencies), `slurm/sbatch.py`, `slurm/queue.py` (array ids such as `123_4`), `slurm/staging.py`, `status.py`, `cli.py`.
The `MethodPlugin` interface does not change. Tests: a toy two-window method on the fake SLURM, plus a conformance case.

## Questions for you
1. Is `afterok` right for the "after" phase, or should it be `afterany` so that it always runs and reports what is missing?
2. How many tasks may run at once on your clusters (a default for `%M` in `machines.yaml`)?
3. Must a task be able to use more than one stage (as proposed), or is one engine call per task enough?
4. Should `gather` be allowed to run with some failed windows if you ask for it (`--allow-incomplete`)?
