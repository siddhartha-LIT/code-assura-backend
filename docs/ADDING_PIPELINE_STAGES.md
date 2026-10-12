# Adding Pipeline Groups, Stages and Steps

This is the implementation playbook for extending the backend-owned pipeline.
Use it whenever a new validation, build, test, scan, packaging or deployment
operation must be added.

The current Python pipeline is defined in:

```text
app/templates/python-pipeline.yaml
```

Changes affect only newly created runs. Existing runs keep their original
immutable configuration and will never gain newly added stages.

## 1. Understand the hierarchy

```text
Pipeline
  -> Group       Example: TEST
     -> Stage    Example: Unit Tests & Coverage
        -> Step Example: Pytest with Coverage
```

In YAML:

```yaml
groups:
  - name: test
    display_name: TEST
    stages:
      - name: unit_tests_coverage
        display_name: Unit Tests & Coverage
        steps:
          - name: pytest_coverage
            display_name: Pytest with Coverage
            image: "python:${config.runtime_version}-slim"
            run: [.sdlc/venv/bin/pytest]
```

Use `name` as a stable machine identifier and `display_name` as the label shown
in the frontend. Machine identifiers must be unique in their scope and use
lowercase letters, numbers and underscores.

## 2. Choose the correct change type

```text
What do you need?
  |
  |-- Run a command in a container
  |     -> Edit python-pipeline.yaml and tests
  |
  |-- Add a new pipeline section
  |     -> Add a group, update group dependencies, and update tests
  |
  |-- Perform a privileged/platform operation
  |     -> Add a built-in action, register it, allow it, and test it
  |
  |-- Add a user-configurable value
  |     -> Update frontend, schema, domain, persistence, resolver context
  |
  |-- Produce a downloadable report
        -> Write below .sdlc and extend the artifact allowlist
```

## 3. Add a normal Docker-command stage

Most new stages need changes only to the YAML and tests.

Example: add integration tests to the existing `test` group:

```yaml
  - name: test
    display_name: TEST
    depends_on: [build]
    stages:
      # Existing TEST stages remain here.

      - name: integration_tests
        display_name: Integration Tests
        depends_on: [unit_tests_coverage]
        steps:
          - name: run_integration_tests
            display_name: Run Integration Tests
            image: "python:${config.runtime_version}-slim"
            run:
              - .sdlc/venv/bin/python
              - -m
              - pytest
              - tests/integration
            timeout_seconds: 900
```

Rules:

- Stage dependencies refer to stages within the same group.
- Step dependencies refer to steps within the same stage.
- `run` is an argv list, not a shell command.
- Do not use `&&`, pipes, redirects, `$()` or other shell syntax.
- The run workspace is mounted at `/workspace`.
- `working_directory`, when supplied, must remain inside the workspace.

## 4. Add a new group

Example: introduce `QUALITY` between TEST and SECURITY:

```yaml
  - name: quality
    display_name: QUALITY
    depends_on: [test]
    stages:
      - name: quality_gate
        display_name: Quality Gate
        steps:
          - name: evaluate_quality
            display_name: Evaluate Quality
            image: busybox:1.37
            run: [printf, "Quality gate completed\n"]
```

Update the following group so the overall dependency chain remains correct:

```yaml
  - name: security
    display_name: SECURITY
    depends_on: [quality]
```

The new flow becomes:

```text
SOURCE -> VALIDATE -> BUILD -> TEST -> QUALITY -> SECURITY -> PACKAGE -> DEV
```

The frontend reads resolved groups dynamically, so a normal new group, stage
or step does not require frontend code changes.

## 5. Add a step to an existing stage

```yaml
- name: unit_tests_coverage
  display_name: Unit Tests & Coverage
  steps:
    - name: pytest_coverage
      display_name: Pytest with Coverage
      image: "python:${config.runtime_version}-slim"
      run: [.sdlc/venv/bin/pytest, --cov=.]
      continue_on_error: true

    - name: validate_test_report
      display_name: Validate Test Report
      depends_on: [pytest_coverage]
      image: busybox:1.37
      run: [test, -f, .sdlc/junit.xml]
```

The second step runs after `pytest_coverage`. A dependency that failed with
`continue_on_error: true` is treated as completed for scheduling purposes.

## 6. Decide the failure policy

Strict behavior is the default:

```yaml
continue_on_error: false
```

When a strict step fails, its stage and run fail and dependent work is blocked.

For an informational quality check:

```yaml
continue_on_error: true
```

The step remains visibly `FAILED`, including its stdout, stderr and exit code,
but downstream execution continues. Do not use this for checkout, compilation,
image build, publication or deployment prerequisites.

## 7. Add file conditions

Run only when required files exist:

```yaml
if_files_all: [requirements.txt]
```

Run only when files are absent:

```yaml
if_files_none: [requirements.txt, pyproject.toml]
```

Combine both conditions when selecting one mutually exclusive implementation:

```yaml
if_files_all: [pyproject.toml]
if_files_none: [requirements.txt]
```

Conditions are evaluated against the checked-out repository workspace. Use
safe repository-relative paths only.

## 8. Use pipeline variables

### Configuration variables

Configuration variables are resolved while the immutable definition is
published:

```text
${config.runtime_version}
${config.dockerfile_directory}
${config.docker_build_context}
${config.dockerfile_path}
${config.coverage_threshold}
```

If a new `${config.some_value}` is required, add its value to the dictionary
passed to `publish_yaml()` in `app/services/local_pipeline_service.py`:

```python
config = self._configs.publish_yaml(
    pipeline_id,
    source,
    {
        "runtime_version": component.language_version,
        "some_value": value,
    },
)
```

The resolver rejects unavailable or unsupported interpolation.

### Runtime variables

These are resolved by the execution engine:

```text
${run.id}
${run.pipeline_id}
${run.repository}
${run.branch}
${run.commit_sha}
${run.trigger_type}
${run.triggered_by}
${run.commit_author}
${run.commit_message}
${run.commit_timestamp}
${run.pull_request_number}
```

### Action outputs

Registered actions can publish values consumed by later steps:

```text
${outputs.image_reference}
${outputs.image_digest}
${outputs.revision_name}
```

A consumer must execute after the action that produces its value.

## 9. Add a built-in platform action

Use a built-in action when an operation needs host tooling, secrets, Docker or
cloud access that should not be expressed as an ordinary container command.

### 9.1 Reference it in YAML

```yaml
- name: publish_release
  display_name: Publish Release
  uses: release.publish@1
  with:
    channel: stable
```

### 9.2 Implement it

Add the handler to `app/services/execution/actions.py`:

```python
class ReleasePublishAction:
    async def execute(
        self,
        action,
        run: PipelineRun,
        workspace: Path,
    ) -> CommandExecutionResult:
        started_at = datetime.now(UTC)
        channel = str(action.input_values().get("channel", "stable"))

        # Perform the controlled operation without shell interpolation.

        return CommandExecutionResult(
            stdout=f"Published to {channel}\n",
            stderr="",
            exit_code=0,
            started_at=started_at,
            finished_at=datetime.now(UTC),
            outputs=(("release_id", "generated-id"),),
        )
```

Use argument arrays and `asyncio.create_subprocess_exec()` for processes. Never
construct a shell command from input values.

### 9.3 Register it

In `app/core/container.py`:

```python
actions.register("release.publish@1", ReleasePublishAction(...))
```

### 9.4 Allow it in the backend-owned template

Add it to `supported_actions` in
`app/services/local_pipeline_service.py`:

```python
supported_actions = {
    "source.checkout@1",
    "container.build@1",
    "registry.publish@1",
    "azure.container-app.deploy@1",
    "release.publish@1",
}
```

Without registration, execution rejects the action. Without the allowlist
entry, local-run preparation rejects the template before creating a run.

### 9.5 Add environment settings when necessary

Update all relevant locations:

```text
app/core/config.py
.env.example
docker-compose.yml
app/core/container.py
```

Secrets belong in environment configuration or a secret manager, never in the
pipeline YAML or logs.

## 10. Add a downloadable report

Write reports beneath `.sdlc`:

```yaml
run: [some-scanner, --output, .sdlc/new-report.json]
```

Then extend the explicit report allowlist in:

```text
app/services/artifact_service.py
```

Add tests for discovery, media type, viewing, downloading and traversal
rejection. A frontend change is also needed if the report must appear in a new
artifact UI; the backend endpoints alone do not create that presentation.

## 11. Add a new persisted configuration field

Use this only when a value must be selected by the user and stored. The change
can span the complete stack:

```text
Frontend form
  -> frontend API type
  -> backend Pydantic schema
  -> domain PipelineComponent
  -> SQLAlchemy model
  -> Alembic migration
  -> CRUD mapping
  -> application service
  -> LocalPipelineRunService config context
  -> pipeline YAML interpolation
```

Likely files:

```text
Frontend:
  src/api/types.ts
  src/pages/DevOps/PipelineConfiguration/PipelineConfiguration.tsx

Backend:
  app/schemas/ci_pipeline.py
  app/domain/pipelines/components.py
  app/models/component.py
  app/crud/crud_component.py
  app/services/component_service.py
  app/services/local_pipeline_service.py
  alembic/versions/<new_migration>.py
```

If the value is a fixed platform policy, keep it in the backend rather than
adding a frontend field and database column.

## 12. Extending the YAML language itself

Supported step keys are validated in `app/services/pipeline_yaml.py`:

```text
name, display_name, depends_on, image, run, uses, with,
working_directory, timeout_seconds, mount_docker_socket,
continue_on_error, if_files_all, if_files_none
```

When adding a new YAML property:

1. Add it to the allowed keys.
2. Validate its type and safe values.
3. Add it to the appropriate immutable domain model.
4. Include it in resolved-definition serialization/deserialization.
5. Make the execution engine implement its behavior.
6. Add successful and failing resolver tests.
7. Add execution tests proving it is honored.

Never accept a property that the engine silently ignores.

## 13. Required tests

For YAML topology, update:

```text
tests/unit/test_pipeline_yaml.py
```

Cover:

- Group, stage and step presence.
- Stable names and display names.
- Ordering and dependency edges.
- Images and argv values.
- Failure policy and file conditions.
- Configuration interpolation.
- Rejection of malformed or unsafe input.

For scheduling or failure behavior, update:

```text
tests/task3/test_execution_engine.py
```

Cover execution order, blocking, tolerated failures, conditional skipping and
output propagation.

For a new action, add a focused unit test similar to:

```text
tests/unit/test_container_build_action.py
```

## 14. Verify and roll out

Backend checks:

```powershell
python -m pytest -q
ruff check .
ruff format --check .
```

Rebuild/restart the backend because the template is copied into its image:

```powershell
docker compose up --build -d
Invoke-RestMethod http://localhost:8000/health
```

Run frontend checks only when frontend code changed:

```powershell
npm run lint
npm run build
```

Create a new run through **Run Pipeline**. Verify its resolved definition:

```powershell
$run = Invoke-RestMethod http://localhost:8000/api/v1/runs/<new-run-id>
$definition = Invoke-RestMethod `
  "http://localhost:8000/api/v1/pipeline-config-versions/$($run.config_version_id)/resolved-definition"
$definition.groups | Select-Object order, name
$run.stages | Select-Object order, name, status
```

Do not validate a template change by reopening an old run.

## 15. Change-impact checklist

| Desired change | Files normally modified |
| --- | --- |
| Add Docker-command stage or step | `python-pipeline.yaml`, YAML tests |
| Add a new group | `python-pipeline.yaml`, dependency assertions and tests |
| Change failure behavior | YAML and execution tests |
| Use an existing built-in action | YAML and tests |
| Create a built-in action | YAML, `actions.py`, `container.py`, `local_pipeline_service.py`, tests |
| Add an environment setting | `config.py`, `.env.example`, `docker-compose.yml`, consumer wiring |
| Add a resolution variable | `local_pipeline_service.py`, YAML and tests |
| Add a persisted component field | Frontend, schema, domain, model, CRUD, service and migration |
| Add a downloadable report | YAML, `artifact_service.py`, tests and optionally frontend |
| Change display text only | The relevant `display_name` in YAML |
| Render a normal new backend stage | Usually no frontend change |
| Modify an existing run | Not supported; create a new run |

## 16. Pull-request checklist

- [ ] Stable identifiers are unique and use lowercase underscores.
- [ ] Group, stage and step dependencies point to existing identifiers.
- [ ] The dependency graph is acyclic.
- [ ] Commands use argv lists and do not invoke a shell.
- [ ] Inputs and paths cannot escape the run workspace.
- [ ] Failure policy is intentionally strict or non-blocking.
- [ ] Secrets are not present in YAML, command arguments or logs.
- [ ] Required environment settings are documented.
- [ ] New outputs are produced before they are consumed.
- [ ] New artifacts are explicitly allowlisted.
- [ ] Resolver and execution tests cover the behavior.
- [ ] Backend checks pass.
- [ ] A newly created run displays the expected topology in the frontend.
