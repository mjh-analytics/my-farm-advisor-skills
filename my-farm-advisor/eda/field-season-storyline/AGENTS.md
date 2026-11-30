# Local Instructions

## Purpose

Aligned NDVI + weather dashboard for one field-year at a time. See `GUIDE.md`.

## Safe edit scope

Edit this folder only unless asked for a broader change. Read inputs only from `data-pipeline`,
never modify them, and write outputs to the runtime or `--out`.

## Rules for agents

- Ask the user which field they want if they have not named one. Never add a default field.
- No field ids, grower names or state names in code. Captions must be computed from the data.
- Captions must not claim that weather caused an NDVI change.
- A new or changed threshold goes in `RULES` and in the GUIDE table.

## Local validation

Run `./scripts/validate.sh` from the repository root. After code changes, run `--all-years` for
every field in `--list` into a temporary `--out`; fields with cloudy or missing scenes exercise
paths a clean field does not.
