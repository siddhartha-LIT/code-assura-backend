# Backend-owned pipeline YAML requirements

Reviewed 2 December 2026. Pipeline templates live in `app/templates/python-pipeline.yaml` and `app/templates/react-pipeline.yaml`. Application repositories supply source and a configured Dockerfile/context where required; they do not need a trusted platform pipeline YAML file.

A pipeline configuration is validated, versioned and resolved by the backend. New runs capture an immutable definition and exact commit SHA; later template edits do not mutate existing runs. Authorized configuration changes still pass server validation, permission checks and a new version. A custom stage must declare bounded image/argv or a registered platform action, dependencies, conditions, outputs and an explicit failure policy. Shell evaluation, path traversal, credentials in YAML, and unsafe action names are rejected by the current resolver/executor contracts.

For a new group, stage, step or action, follow [adding pipeline stages](../ADDING_PIPELINE_STAGES.md). Test schema validation, dependency ordering, failure propagation, secret handling, runner capability and persisted run rendering. Check both Python and React templates when changing shared behavior. An advanced arbitrary YAML editor or user-repository workflow must not be assumed from the presence of backend templates.

See [current source and Azure DEV status](../CURRENT_STATUS.md) for the deployment boundary.
