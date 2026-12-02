# YAML requirement update (historical)

> This is an original design instruction, not the current YAML capability
> inventory. See [current status](../CURRENT_STATUS.md) and the backend-owned
> templates in `app/templates/`.

Important design update before implementation.

Do NOT rewrite BACKEND_PHASE1_DESIGN.md from scratch.

Update only the sections affected by this requirement and preserve the rest of the approved design.

NEW REQUIREMENT:

Pipeline YAML is PLATFORM-OWNED but must be customizable by authorized DevOps engineers.

The application repository must still NOT require:

- Jenkinsfile
- pipeline YAML
- GitHub Actions YAML
- Azure Pipelines YAML
- Dockerfile

The platform must support TWO modes:

1. STANDARD TEMPLATE MODE

Default starter templates:

- Python / FastAPI
- React / Node

These provide recommended stages, steps and commands.

2. ADVANCED DEVOPS YAML MODE

Authorized DevOps engineers can customize the platform-owned pipeline definition.

They must be able to control:

- stages
- stage order
- steps
- step order
- commands
- built-in actions
- tools
- tests
- security scans
- variables
- gates
- thresholds
- timeouts
- build options
- package options
- promotion/deployment options

The pipeline engine must NOT hard-code a fixed list of stages.

The existing standard lifecycle:

SOURCE
VALIDATE
BUILD
TEST
SECURITY
PACKAGE
QUALITY_GATE

is the DEFAULT template only.

A DevOps engineer may create something like:

SOURCE
VALIDATE
BUILD
UNIT_TEST
INTEGRATION_TEST
SONARQUBE
SECRET_SCAN
SBOM
TRIVY
PACKAGE
QUALITY_GATE

ARCHITECTURE:

Default Template OR Custom YAML
        ↓
Schema Validation
        ↓
Action / Command Validation
        ↓
Versioned PipelineConfig
        ↓
Immutable Resolved Pipeline Snapshot
        ↓
Pipeline Run
        ↓
Stage
        ↓
Step
        ↓
Runner

Every configuration change must create a new version.

Example:

PipelineConfig v1
PipelineConfig v2
PipelineConfig v3

Each PipelineRun must permanently reference:

- exact PipelineConfig version
- resolved template/action versions
- exact application commit SHA

Changing the YAML later must NOT modify historical runs.

Support:

A. BUILT-IN ACTIONS

Examples:

git.checkout
runtime.setup
cache.restore
security.sast
security.sca
security.sbom
container.build
acr.push
aca.deploy

B. CONTROLLED CUSTOM COMMANDS

Examples:

pytest
ruff check .
alembic check
npm ci
npm test
npm run build

Custom commands execute only inside the isolated runner.

Never execute application commands inside FastAPI.

Custom YAML validation must include:

- schema validation
- duplicate stage IDs
- duplicate step IDs
- invalid dependencies
- missing dependencies
- invalid action names
- required fields
- variable/reference validation
- secret-reference validation
- timeout/resource validation
- configuration permissions
- versioning
- immutable run snapshots
- audit history

For Phase 1:

- Python/FastAPI and React/Node remain the initial DEFAULT templates.
- Flutter remains on hold.
- Do NOT implement the YAML engine yet.
- Only make sure the Phase-1 architecture/domain model can support this capability later.

After updating BACKEND_PHASE1_DESIGN.md:

STOP.

Give me a short summary of exactly which sections changed.
Do not start backend implementation.
