# Adding pipeline groups, stages and steps

Reviewed against backend-owned templates and the resolver/executor on 2 December 2026. This guide applies to **new runs**; persisted runs keep their immutable resolved definition.

## Locate the change

- Python template: `app/templates/python-pipeline.yaml`.
- React template: `app/templates/react-pipeline.yaml`.
- Validation/resolution: `app/services/pipeline_yaml.py` and related pipeline configuration services.
- Execution and actions: `app/services/execution/` and action registry code.
- API rendering: `app/api/v1/runs.py`, run schemas and persisted models.

Inspect both templates for shared behavior. An application repository does not supply trusted platform pipeline YAML. Keep the exact source SHA, immutable digest, tenant/permission checks and capability gates intact.

## Add a normal command step

1. Choose the group, stage and dependency placement. Give the new step stable identifiers and a display name.
2. Use an approved image and argv array. Do not introduce shell evaluation, absolute host paths, traversal or inline secrets.
3. Declare file conditions, input variables and output references through the existing YAML schema. Set `continue_on_error` explicitly: a tolerated failure remains FAILED and visible; strict failure blocks dependent work.
4. Update tests for graph validation, conditions, output resolution, failure propagation, persistence and run-response rendering.
5. Resolve a new configuration and run it with a capable worker. Verify stage/step state and cursor logs; old runs must remain unchanged.

## Add a platform action

Implement and register the action in the execution service with a bounded input/output contract, authorization and resource checks, redaction, timeout/cancellation behavior and idempotency where it performs external writes. Reference only the registered name/version in backend-owned YAML. Add focused positive, denial and retry tests. For Azure writes, require exact approved resource binding and immutable digest evidence.

## Rollout

Run `python -m pytest -q`, `ruff check .`, and `ruff format --check .` in the project environment. Build a matching backend image, deploy it with the required migrations/configuration, then create a **new** run. The CodeAssura Azure DEV app deployment observed on 2 December 2026 does not establish that the new template or a pipeline worker is live; match the image to the source commit first. See [current status](CURRENT_STATUS.md) and [local pipeline implementation](LOCAL_PIPELINE_IMPLEMENTATION.md).
