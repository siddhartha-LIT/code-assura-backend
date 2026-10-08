$ErrorActionPreference = "Stop"

$BaseUrl = "http://localhost:8000"

Write-Host "Checking backend..."
$health = Invoke-RestMethod -Uri "$BaseUrl/health" -Method Get
Write-Host "Backend:" $health.status


# ---------------------------------------------------------
# USE THE PROJECT WE ALREADY CREATED
# ---------------------------------------------------------

$projectId = "3e75ee2a-23bf-4c4f-b39c-d16c720ee6ef"

Write-Host "Using Project:" $projectId


# ---------------------------------------------------------
# 1. CREATE PIPELINE
# ---------------------------------------------------------

$pipelineBody = @{
    name        = "Python Backend DEV Pipeline"
    description = "SDLC DEV V1 pipeline"
} | ConvertTo-Json

$pipeline = Invoke-RestMethod `
    -Uri "$BaseUrl/api/v1/projects/$projectId/pipelines" `
    -Method Post `
    -ContentType "application/json" `
    -Body $pipelineBody

$pipelineId = $pipeline.id

Write-Host "Pipeline created:" $pipelineId


# ---------------------------------------------------------
# 2. PIPELINE CONFIGURATION
# ---------------------------------------------------------

$configuration = @{
    stages = @(

        @{
            id         = "source"
            name       = "SOURCE"
            order      = 1
            depends_on = @()
            steps      = @(
                @{
                    id         = "source_checkout"
                    name       = "Source Checkout"
                    order      = 1
                    depends_on = @()
                    operation  = @{
                        type = "command"
                        argv = @(
                            "python",
                            "-c",
                            "print('SOURCE stage completed')"
                        )
                    }
                }
            )
        },

        @{
            id         = "validate"
            name       = "VALIDATE"
            order      = 2
            depends_on = @("source")
            steps      = @(
                @{
                    id         = "validate_code"
                    name       = "Validate"
                    order      = 1
                    depends_on = @()
                    operation  = @{
                        type = "command"
                        argv = @(
                            "python",
                            "-c",
                            "print('VALIDATE stage completed')"
                        )
                    }
                }
            )
        },

        @{
            id         = "prepare"
            name       = "PREPARE"
            order      = 3
            depends_on = @("validate")
            steps      = @(
                @{
                    id         = "prepare_dependencies"
                    name       = "Prepare Dependencies"
                    order      = 1
                    depends_on = @()
                    operation  = @{
                        type = "command"
                        argv = @(
                            "python",
                            "-c",
                            "print('PREPARE stage completed')"
                        )
                    }
                }
            )
        },

        @{
            id         = "test"
            name       = "TEST"
            order      = 4
            depends_on = @("prepare")
            steps      = @(
                @{
                    id         = "run_tests"
                    name       = "Run Tests"
                    order      = 1
                    depends_on = @()
                    operation  = @{
                        type = "command"
                        argv = @(
                            "python",
                            "-c",
                            "print('TEST stage completed')"
                        )
                    }
                }
            )
        },

        @{
            id         = "security"
            name       = "SECURITY"
            order      = 5
            depends_on = @("test")
            steps      = @(
                @{
                    id         = "security_scan"
                    name       = "Security Scan"
                    order      = 1
                    depends_on = @()
                    operation  = @{
                        type = "command"
                        argv = @(
                            "python",
                            "-c",
                            "print('SECURITY stage completed')"
                        )
                    }
                }
            )
        },

        @{
            id         = "build_artifact"
            name       = "BUILD_ARTIFACT"
            order      = 6
            depends_on = @("security")
            steps      = @(
                @{
                    id         = "build_container"
                    name       = "Build Artifact"
                    order      = 1
                    depends_on = @()
                    operation  = @{
                        type = "command"
                        argv = @(
                            "python",
                            "-c",
                            "print('BUILD_ARTIFACT stage completed')"
                        )
                    }
                }
            )
        },

        @{
            id         = "publish"
            name       = "PUBLISH"
            order      = 7
            depends_on = @("build_artifact")
            steps      = @(
                @{
                    id         = "publish_artifact"
                    name       = "Publish"
                    order      = 1
                    depends_on = @()
                    operation  = @{
                        type = "command"
                        argv = @(
                            "python",
                            "-c",
                            "print('PUBLISH stage completed')"
                        )
                    }
                }
            )
        },

        @{
            id         = "deploy_dev"
            name       = "DEPLOY_DEV"
            order      = 8
            depends_on = @("publish")
            steps      = @(
                @{
                    id         = "deploy_dev_app"
                    name       = "Deploy DEV"
                    order      = 1
                    depends_on = @()
                    operation  = @{
                        type = "command"
                        argv = @(
                            "python",
                            "-c",
                            "print('DEPLOY_DEV stage completed')"
                        )
                    }
                }
            )
        }
    )
}


# ---------------------------------------------------------
# 3. CREATE CONFIG VERSION
# ---------------------------------------------------------

$configBody = @{
    definition_mode = "STANDARD_TEMPLATE"
    schema_version  = "1"
    configuration   = $configuration
} | ConvertTo-Json -Depth 30

$config = Invoke-RestMethod `
    -Uri "$BaseUrl/api/v1/pipelines/$pipelineId/config-versions" `
    -Method Post `
    -ContentType "application/json" `
    -Body $configBody

$configVersionId = $config.id

Write-Host "Config version created:" $configVersionId


# ---------------------------------------------------------
# 4. CREATE RUN
# ---------------------------------------------------------

$runBody = @{
    config_version_id = $configVersionId
    source_branch     = "sid-dev"
    trigger_type      = "manual"
    triggered_by      = "seed-test"
} | ConvertTo-Json

$run = Invoke-RestMethod `
    -Uri "$BaseUrl/api/v1/pipelines/$pipelineId/runs" `
    -Method Post `
    -ContentType "application/json" `
    -Body $runBody

$runId = $run.id

Write-Host ""
Write-Host "============================================"
Write-Host "SEED SUCCESS"
Write-Host "============================================"
Write-Host "Project ID:      $projectId"
Write-Host "Pipeline ID:     $pipelineId"
Write-Host "Config Version:  $configVersionId"
Write-Host "Run ID:          $runId"
Write-Host "============================================"


# ---------------------------------------------------------
# 5. VERIFY STAGES
# ---------------------------------------------------------

Write-Host ""
Write-Host "Checking stages..."

$stages = Invoke-RestMethod `
    -Uri "$BaseUrl/api/v1/runs/$runId/stages" `
    -Method Get

$stages | ConvertTo-Json -Depth 20