from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.crud.crud_project import SqlProjectRepository
from app.db.base import Base
from app.domain.projects.models import Project
from app.models.identity import OrganizationModel
from app.models.project import ProjectModel


def test_sql_project_queries_filter_tenant_and_legacy_rows() -> None:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        execution_options={
            "schema_translate_map": {"identity": None, "oltp": None}
        },
    )
    Base.metadata.create_all(
        engine, tables=[OrganizationModel.__table__, ProjectModel.__table__]
    )
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    organization_a, organization_b = uuid4(), uuid4()
    with factory() as database:
        database.add_all(
            [
                OrganizationModel(
                    id=organization_a,
                    slug="tenant-a",
                    display_name="Tenant A",
                    status="active",
                ),
                OrganizationModel(
                    id=organization_b,
                    slug="tenant-b",
                    display_name="Tenant B",
                    status="active",
                ),
            ]
        )
        database.commit()
        repository = SqlProjectRepository(database)
        project_a = Project(name="A", organization_id=organization_a)
        project_b = Project(name="B", organization_id=organization_b)
        legacy = Project(name="Legacy")
        for project in (project_a, project_b, legacy):
            repository.add(project)

        items, total = repository.list_for_organization(organization_a, 0, 25)
        assert tuple(item.id for item in items) == (project_a.id,)
        assert total == 1
        assert (
            repository.get_for_organization(project_b.id, organization_a) is None
        )
        assert repository.get_for_organization(legacy.id, organization_a) is None
        assert repository.exists_name_for_organization(organization_a, "a")
        assert not repository.exists_name_for_organization(organization_a, "b")
