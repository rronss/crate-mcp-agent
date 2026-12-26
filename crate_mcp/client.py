"""A small HTTP client for Crate's API.

It signs in as one ordinary account and sends that account's token with every request,
so Crate's own permission and privacy rules decide what this project can see and change.
"""
import httpx


class CrateError(Exception):
    """Crate refused or could not be reached. The message is safe to show to the model."""


def _detail(response: httpx.Response) -> str:
    """The reason Crate gave. FastAPI sends it as {"detail": ...}."""
    try:
        detail = response.json()["detail"]
    except (ValueError, KeyError, TypeError):
        return f"HTTP {response.status_code}"
    if isinstance(detail, list):  # a validation error: one entry per rejected field
        return "; ".join(str(entry.get("msg", entry)) for entry in detail)
    return str(detail)


class CrateClient:
    def __init__(
        self,
        base_url: str,
        username: str,
        password: str,
        timeout: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,  # tests pass a fake Crate here
    ):
        self._username = username
        self._password = password
        # The timeout applies to every request, so a hung Crate cannot hang a tool call.
        self._http = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=timeout, transport=transport)
        self._token: str | None = None  # kept in memory only
        self._sign_in_refused: str | None = None

    async def _send(self, method: str, path: str, **kwargs) -> httpx.Response:
        try:
            return await self._http.request(method, path, **kwargs)
        except httpx.TimeoutException:
            raise CrateError("Crate did not answer in time") from None
        except httpx.HTTPError as error:
            raise CrateError(f"Could not reach Crate ({type(error).__name__})") from None

    async def _sign_in(self) -> None:
        # Crate locks an account for 15 minutes after 5 wrong passwords. Once it has refused these
        # details, asking again cannot help, so we stop until the process is restarted with new ones.
        if self._sign_in_refused:
            raise CrateError(self._sign_in_refused)
        response = await self._send(
            "POST", "/api/auth/login", json={"login": self._username, "password": self._password}
        )
        if response.status_code != 200:
            self._sign_in_refused = f"Crate sign-in failed: {_detail(response)}"
            raise CrateError(self._sign_in_refused)
        self._token = response.json()["access_token"]

    async def request(self, method: str, path: str, **kwargs):
        """Send one signed-in request and return the JSON answer."""
        if self._token is None:  # sign in only when the first tool is used
            await self._sign_in()
        response = await self._authorized(method, path, **kwargs)
        if response.status_code == 401:
            # The token ran out (Crate's last 60 minutes). Sign in again once and retry once: no loop.
            self._token = None
            await self._sign_in()
            response = await self._authorized(method, path, **kwargs)
        if response.status_code >= 400:
            raise CrateError(_detail(response))
        return response.json()

    async def _authorized(self, method: str, path: str, **kwargs) -> httpx.Response:
        return await self._send(method, path, headers={"Authorization": f"Bearer {self._token}"}, **kwargs)
