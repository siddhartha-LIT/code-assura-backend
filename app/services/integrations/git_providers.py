from urllib.parse import urlparse

import httpx

from app.core.exceptions import GitProviderUnavailableError
from app.domain.repositories.models import GitProvider
from app.services.ports import ValidatedRepository


class HttpGitProviderValidator:
    """Validates repository access against the GitHub / Bitbucket REST APIs."""

    def __init__(self, client: httpx.Client) -> None:
        # A shared client keeps TLS connections to the provider alive.
        self._client = client

    def validate(
        self,
        provider: GitProvider,
        repository_url: str,
        username: str,
        pat_token: str,
    ) -> ValidatedRepository:
        parsed = urlparse(repository_url)
        expected_host = {
            GitProvider.GITHUB: "github.com",
            GitProvider.BITBUCKET: "bitbucket.org",
        }[provider]
        if (
            parsed.scheme != "https"
            or parsed.hostname != expected_host
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "Repository URL must be a valid HTTPS URL for the selected provider"
            )

        path_parts = [part for part in parsed.path.strip("/").split("/") if part]
        if len(path_parts) != 2:
            raise ValueError(
                "Repository URL must include the account/workspace and repository"
            )
        path_parts[1] = path_parts[1].removesuffix(".git")
        if not all(part and part not in {".", ".."} for part in path_parts):
            raise ValueError("Repository URL path is invalid")

        if provider is GitProvider.GITHUB:
            api_url = f"https://api.github.com/repos/{path_parts[0]}/{path_parts[1]}"
            headers = {
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {pat_token}",
                "X-GitHub-Api-Version": "2022-11-28",
            }
            auth = None
        else:
            api_url = (
                "https://api.bitbucket.org/2.0/repositories/"
                f"{path_parts[0]}/{path_parts[1]}"
            )
            headers = {"Accept": "application/json"}
            auth = httpx.BasicAuth(username, pat_token)

        try:
            response = self._client.get(
                api_url,
                headers=headers,
                auth=auth,
                follow_redirects=False,
            )
        except httpx.TimeoutException as exc:
            raise GitProviderUnavailableError(
                "Git provider did not respond in time"
            ) from exc
        except httpx.RequestError as exc:
            raise GitProviderUnavailableError(
                "Could not connect to the Git provider"
            ) from exc

        if response.status_code in {401, 403, 404}:
            raise ValueError("Credentials are invalid or cannot access this repository")
        if response.status_code == 429 or response.status_code >= 500:
            raise GitProviderUnavailableError("Git provider is temporarily unavailable")
        if response.status_code != 200:
            raise ValueError("Git provider could not validate this repository")

        data = response.json()
        if provider is GitProvider.GITHUB:
            return ValidatedRepository(
                external_id=str(data["id"]),
                full_name=data["full_name"],
                default_branch=data.get("default_branch") or "",
                description=data.get("description") or "",
            )

        mainbranch = data.get("mainbranch") or {}
        return ValidatedRepository(
            external_id=data["uuid"],
            full_name=data["full_name"],
            default_branch=mainbranch.get("name") or "",
            description=data.get("description") or "",
        )
