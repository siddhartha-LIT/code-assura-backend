from argparse import Namespace

import pytest

from scripts.provision_identity import parse_args, validate_args


def test_command_defaults_to_organization_only_dry_run() -> None:
    args = parse_args([])
    issuer, project_ids = validate_args(args)

    assert args.apply is False
    assert args.organization_name == "Orvion AI Internal"
    assert issuer is None
    assert project_ids == []


def test_identity_values_must_be_supplied_together() -> None:
    args = parse_args(["--oidc-issuer", "https://issuer.example"])

    with pytest.raises(ValueError, match="supplied together"):
        validate_args(args)


def test_apply_requires_verified_identity_and_change_id() -> None:
    args: Namespace = parse_args(["--apply"])

    with pytest.raises(ValueError, match="requires verified OIDC"):
        validate_args(args)


def test_explicit_project_ids_are_validated_and_deduplicated() -> None:
    project_id = "b12e5d0b-d534-44ec-9d69-432f238c3056"
    args = parse_args(["--project-id", project_id, "--project-id", project_id])

    with pytest.raises(ValueError, match="duplicate project approval"):
        validate_args(args)


def test_apply_accepts_explicit_verified_identity_role_and_change() -> None:
    args = parse_args(
        [
            "--apply",
            "--oidc-issuer",
            "https://login.example/tenant/",
            "--oidc-subject",
            "provider-stable-subject",
            "--role",
            "organization_owner",
            "--change-id",
            "CHANGE-123",
        ]
    )

    issuer, projects = validate_args(args)

    assert issuer == "https://login.example/tenant"
    assert projects == []
