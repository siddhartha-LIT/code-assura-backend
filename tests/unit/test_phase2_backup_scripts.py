from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_backup_script_requires_writer_drain_and_protects_external_files() -> None:
    script = (ROOT / "scripts/backup_dev_database.ps1").read_text()
    assert "WritersStopped" in script
    assert "outside the Git repository" in script
    assert "--format=custom" in script
    assert "--globals-only" in script
    assert "Get-FileHash" in script
    assert "icacls.exe" in script
    assert "OrvionBackups\\devsecops" in script
    assert "pipeline_project_fk" in script
    assert "run_pipeline_fk" in script


def test_restore_script_is_ephemeral_and_keeps_backup() -> None:
    script = (ROOT / "scripts/verify_dev_restore.ps1").read_text()
    assert '"postgres:18"' in script
    assert "RandomNumberGenerator" in script
    assert "--exit-on-error" in script
    assert "orvion.purpose=phase2-restore-verification" in script
    assert "alembic_revision" in script
    assert "foreign_keys" in script
    assert "pipeline_project_fk" in script
    assert "run_pipeline_fk" in script
    assert "Remove-Item" not in script
    assert "POSTGRES_PASSWORD=temporary" not in script
