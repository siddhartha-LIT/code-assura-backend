import base64
from datetime import datetime
from urllib.parse import quote, urlencode, urlparse

import httpx

from app.core.exceptions import GitProviderUnavailableError
from app.domain.repositories.models import GitProvider, Repository
from app.services.ports import CommitMetadata, ValidatedRepository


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

    def list_branches(
        self,
        repository: Repository,
        username: str,
        pat_token: str,
    ) -> tuple[str, ...]:
        owner, repo_name = repository.full_name.split("/", 1)
        owner, repo_name = quote(owner, safe=""), quote(repo_name, safe="")
        if repository.provider is GitProvider.GITHUB:
            next_url = (
                f"https://api.github.com/repos/{owner}/{repo_name}/branches"
                "?per_page=100"
            )
            headers = {
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {pat_token}",
                "X-GitHub-Api-Version": "2022-11-28",
            }
            auth = None
            expected_host = "api.github.com"
        else:
            next_url = (
                "https://api.bitbucket.org/2.0/repositories/"
                f"{owner}/{repo_name}/refs/branches?pagelen=100"
            )
            headers = {"Accept": "application/json"}
            auth = httpx.BasicAuth(username, pat_token)
            expected_host = "api.bitbucket.org"

        branches: list[str] = []
        while next_url:
            parsed_next = urlparse(next_url)
            if parsed_next.scheme != "https" or parsed_next.hostname != expected_host:
                raise GitProviderUnavailableError(
                    "Git provider returned an invalid branch page URL"
                )
            try:
                response = self._client.get(
                    next_url,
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

            if response.status_code == 401:
                raise ValueError("Git provider rejected the saved credentials")
            if response.status_code == 403:
                if (
                    repository.provider is GitProvider.GITHUB
                    and response.headers.get("X-RateLimit-Remaining") == "0"
                ):
                    raise GitProviderUnavailableError(
                        "GitHub API rate limit reached; try again later"
                    )
                if repository.provider is GitProvider.GITHUB:
                    raise ValueError(
                        "GitHub denied branch access. Grant the saved token "
                        "Contents: Read permission for this repository"
                    )
                raise ValueError(
                    "Bitbucket denied branch access. Grant the saved account "
                    "repository read permission"
                )
            if response.status_code == 404:
                raise ValueError(
                    "Repository is not available to the saved credentials"
                )
            if response.status_code == 429 or response.status_code >= 500:
                raise GitProviderUnavailableError(
                    "Git provider is temporarily unavailable"
                )
            if response.status_code != 200:
                raise ValueError("Git provider could not list repository branches")

            data = response.json()
            if repository.provider is GitProvider.GITHUB:
                branches.extend(item["name"] for item in data)
                next_url = response.links.get("next", {}).get("url", "")
            else:
                branches.extend(item["name"] for item in data.get("values", []))
                next_url = data.get("next", "")
        return tuple(branches)

    def resolve_branch(
        self,
        repository: Repository,
        branch: str,
        username: str,
        pat_token: str,
    ) -> str:
        owner, repo_name = (
            quote(part, safe="") for part in repository.full_name.split("/", 1)
        )
        branch_path = quote(branch, safe="")
        if repository.provider is GitProvider.GITHUB:
            url = (
                f"https://api.github.com/repos/{owner}/{repo_name}/branches/"
                f"{branch_path}"
            )
            response = self._get(url, self._github_headers(pat_token), None)
            if response.status_code == 404:
                raise ValueError(f"Branch '{branch}' does not exist in the repository")
            self._require_success(response, "resolve the selected branch")
            sha = response.json().get("commit", {}).get("sha")
        else:
            url = (
                "https://api.bitbucket.org/2.0/repositories/"
                f"{owner}/{repo_name}/refs/branches/{branch_path}"
            )
            response = self._get(
                url,
                {"Accept": "application/json"},
                httpx.BasicAuth(username, pat_token),
            )
            if response.status_code == 404:
                raise ValueError(f"Branch '{branch}' does not exist in the repository")
            self._require_success(response, "resolve the selected branch")
            sha = response.json().get("target", {}).get("hash")
        if not isinstance(sha, str) or not sha:
            raise GitProviderUnavailableError("Git provider returned no commit SHA")
        return sha

    def read_file(
        self,
        repository: Repository,
        path: str,
        commit_sha: str,
        username: str,
        pat_token: str,
    ) -> str:
        if path.startswith("/") or ".." in path.replace("\\", "/").split("/"):
            raise ValueError("Repository file path is invalid")
        owner, repo_name = (
            quote(part, safe="") for part in repository.full_name.split("/", 1)
        )
        safe_path = "/".join(quote(part, safe="") for part in path.split("/"))
        if repository.provider is GitProvider.GITHUB:
            query = urlencode({"ref": commit_sha})
            url = (
                f"https://api.github.com/repos/{owner}/{repo_name}/contents/"
                f"{safe_path}?{query}"
            )
            response = self._get(url, self._github_headers(pat_token), None)
            if response.status_code == 404:
                raise ValueError(f"{path} was not found at the selected commit")
            self._require_success(response, f"read {path}")
            data = response.json()
            if data.get("encoding") != "base64" or not isinstance(
                data.get("content"), str
            ):
                raise GitProviderUnavailableError(
                    "GitHub returned an unsupported file payload"
                )
            content = base64.b64decode(data["content"], validate=False)
        else:
            url = (
                "https://api.bitbucket.org/2.0/repositories/"
                f"{owner}/{repo_name}/src/{quote(commit_sha, safe='')}/{safe_path}"
            )
            response = self._get(
                url,
                {"Accept": "text/plain"},
                httpx.BasicAuth(username, pat_token),
            )
            if response.status_code == 404:
                raise ValueError(f"{path} was not found at the selected commit")
            self._require_success(response, f"read {path}")
            content = response.content
        try:
            return content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError(f"{path} must be UTF-8 text") from exc

    def commit_metadata(
        self, repository: Repository, commit_sha: str, username: str, pat_token: str
    ) -> CommitMetadata:
        owner, repo_name = (
            quote(part, safe="") for part in repository.full_name.split("/", 1)
        )
        if repository.provider is GitProvider.GITHUB:
            url = (
                f"https://api.github.com/repos/{owner}/{repo_name}/commits/"
                f"{quote(commit_sha, safe='')}"
            )
            response = self._get(url, self._github_headers(pat_token), None)
            self._require_success(response, "read commit metadata")
            data = response.json()
            commit = data.get("commit", {})
            author = commit.get("author") or {}
            timestamp = author.get("date")
            return CommitMetadata(
                author=str(
                    author.get("name")
                    or (data.get("author") or {}).get("login")
                    or ""
                ),
                message=str(commit.get("message") or ""),
                timestamp=(
                    datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                    if timestamp
                    else None
                ),
            )
        url = (
            "https://api.bitbucket.org/2.0/repositories/"
            f"{owner}/{repo_name}/commit/{quote(commit_sha, safe='')}"
        )
        response = self._get(
            url,
            {"Accept": "application/json"},
            httpx.BasicAuth(username, pat_token),
        )
        self._require_success(response, "read commit metadata")
        data = response.json()
        raw = data.get("date")
        return CommitMetadata(
            author=str((data.get("author") or {}).get("raw") or ""),
            message=str(data.get("message") or ""),
            timestamp=(
                datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if raw
                else None
            ),
        )

    @staticmethod
    def _github_headers(pat_token: str) -> dict[str, str]:
        return {
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {pat_token}",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def _get(
        self, url: str, headers: dict[str, str], auth: httpx.Auth | None
    ) -> httpx.Response:
        try:
            return self._client.get(
                url, headers=headers, auth=auth, follow_redirects=False
            )
        except httpx.TimeoutException as exc:
            raise GitProviderUnavailableError(
                "Git provider did not respond in time"
            ) from exc
        except httpx.RequestError as exc:
            raise GitProviderUnavailableError(
                "Could not connect to the Git provider"
            ) from exc

    @staticmethod
    def _require_success(response: httpx.Response, operation: str) -> None:
        if response.status_code in {401, 403}:
            raise ValueError("Saved credentials cannot access this repository")
        if response.status_code == 429 or response.status_code >= 500:
            raise GitProviderUnavailableError("Git provider is temporarily unavailable")
        if response.status_code != 200:
            raise ValueError(f"Git provider could not {operation}")
