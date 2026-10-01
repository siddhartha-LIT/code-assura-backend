from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

from repository_integration_service.models import GitProvider


class InvalidRepositoryAccess(ValueError):
    pass


class ProviderUnavailable(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ProviderRepository:
    external_id: str
    full_name: str
    default_branch: str
    description: str


class ProviderClient:
    def __init__(self, timeout_seconds: float = 10.0) -> None:
        self._timeout = timeout_seconds

    @staticmethod
    def _repository_path(provider: GitProvider, url: str) -> tuple[str, str]:
        try:
            parsed = urlparse(url)
            port = parsed.port
        except ValueError as exc:
            raise InvalidRepositoryAccess("Repository URL is invalid") from exc
        expected_host = {
            GitProvider.GITHUB: "github.com",
            GitProvider.BITBUCKET: "bitbucket.org",
        }[provider]
        if (
            parsed.scheme != "https"
            or parsed.hostname != expected_host
            or parsed.username is not None
            or parsed.password is not None
            or port is not None
            or parsed.query
            or parsed.fragment
        ):
            raise InvalidRepositoryAccess(
                "Repository URL must use HTTPS and the selected provider's official host"
            )
        parts = [part for part in parsed.path.strip("/").split("/") if part]
        if len(parts) != 2:
            raise InvalidRepositoryAccess(
                "Repository URL must identify one account/workspace and repository"
            )
        parts[1] = parts[1].removesuffix(".git")
        if any(not part or part in {".", ".."} for part in parts):
            raise InvalidRepositoryAccess("Repository URL path is invalid")
        return parts[0], parts[1]

    def validate(
        self,
        provider: GitProvider,
        repository_url: str,
        username: str,
        pat_token: str,
    ) -> ProviderRepository:
        account, repository = self._repository_path(provider, repository_url)
        if provider is GitProvider.GITHUB:
            endpoint = f"https://api.github.com/repos/{account}/{repository}"
            headers = {
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {pat_token}",
                "X-GitHub-Api-Version": "2022-11-28",
            }
            auth = None
        else:
            endpoint = (
                f"https://api.bitbucket.org/2.0/repositories/{account}/{repository}"
            )
            headers = {"Accept": "application/json"}
            auth = httpx.BasicAuth(username, pat_token)

        try:
            response = httpx.get(
                endpoint,
                headers=headers,
                auth=auth,
                timeout=self._timeout,
                follow_redirects=False,
            )
        except httpx.TimeoutException as exc:
            raise ProviderUnavailable("Git provider request timed out") from exc
        except httpx.RequestError as exc:
            raise ProviderUnavailable("Could not connect to Git provider") from exc

        if response.status_code in {401, 403, 404}:
            raise InvalidRepositoryAccess(
                "Credential is invalid or does not have access to this repository"
            )
        if response.status_code == 429 or response.status_code >= 500:
            raise ProviderUnavailable("Git provider is temporarily unavailable")
        if response.status_code != 200:
            raise InvalidRepositoryAccess(
                "Git provider could not validate the repository"
            )

        try:
            data = response.json()
            if provider is GitProvider.GITHUB:
                return ProviderRepository(
                    external_id=str(data["id"]),
                    full_name=str(data["full_name"]),
                    default_branch=str(data.get("default_branch") or ""),
                    description=str(data.get("description") or ""),
                )
            main_branch = data.get("mainbranch") or {}
            return ProviderRepository(
                external_id=str(data["uuid"]),
                full_name=str(data["full_name"]),
                default_branch=str(main_branch.get("name") or ""),
                description=str(data.get("description") or ""),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ProviderUnavailable(
                "Git provider returned an invalid response"
            ) from exc
