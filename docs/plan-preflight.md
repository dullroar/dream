# Plan preflight

The plan preflight checker finds faults in a plan before an agent runs it. It reads the plan files only. It makes no network call.

## Run it on one plan

```bash
python3 scripts/plan_preflight.py plans/<plan>
```

Replace `<plan>` with the name of the plan folder.

## Run it on all plans

```bash
python3 scripts/plan_preflight.py --all
```

CI runs this command in the `context` workflow (`.github/workflows/context.yml`). A fault in any plan fails the job.

## Read the result

The checker prints each fault with the file that has it. Fix the plan file and run the command again. Do not change the checker to make a plan pass.

## Source

`scripts/plan_preflight.py` and its tests are exact copies from the template. Do not edit them here. The pinned revision is in `plans/adopt-plan-preflight/reference/target.json`.
