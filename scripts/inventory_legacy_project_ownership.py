"""Read-only project ownership inventory for operator review."""

import argparse
import json

from sqlalchemy import create_engine, text

from app.db.session import DATABASE_URL

INVENTORY_SQL = text(
    """
    SELECT
      p.id AS project_id,
      p.name AS project_name,
      p.organization_id,
      organization.display_name AS organization_name,
      COUNT(DISTINCT pl.id) AS pipeline_count,
      COUNT(DISTINCT pr.id) AS run_count,
      COUNT(DISTINCT repository.id) AS repository_count,
      STRING_AGG(DISTINCT repository.full_name, ', ' ORDER BY repository.full_name)
        AS repositories
    FROM oltp.projects AS p
    LEFT JOIN identity.organizations AS organization
      ON organization.id = p.organization_id
    LEFT JOIN oltp.pipelines AS pl ON pl.project_id = p.id
    LEFT JOIN oltp.pipeline_runs AS pr ON pr.pipeline_id = pl.id
    LEFT JOIN scm.repositories AS repository ON repository.pipeline_id::text = pl.id
    GROUP BY p.id, p.name, p.organization_id, organization.display_name
    ORDER BY p.created_at, p.id
    LIMIT :limit
    """
)


def inventory(limit: int) -> list[dict[str, object]]:
    engine = create_engine(DATABASE_URL)
    with engine.connect() as connection:
        connection.execute(text("SET TRANSACTION READ ONLY"))
        rows = connection.execute(INVENTORY_SQL, {"limit": limit}).mappings()
        return [dict(row) for row in rows]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=1000)
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be positive")
    projects = inventory(args.limit)
    unowned = sum(project["organization_id"] is None for project in projects)
    print(
        json.dumps(
            {
                "project_count": len(projects),
                "unowned_projects": unowned,
                "operator_review_required": unowned > 0,
                "projects": projects,
            },
            default=str,
        )
    )


if __name__ == "__main__":
    main()
