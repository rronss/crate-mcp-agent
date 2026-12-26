"""CrateClient against the fake Crate: signing in, signing in again, and failing without looping."""
import httpx
import pytest

from crate_mcp.client import CrateClient, CrateError

from .fake_crate import USERNAME

pytestmark = pytest.mark.anyio


async def test_signs_in_on_first_use_and_only_once(crate, crate_client):
    assert crate.requests == []  # creating the client contacts nobody

    await crate_client.request("GET", "/api/items")
    await crate_client.request("GET", "/api/items")

    assert crate.sign_ins == 1


async def test_expired_token_means_one_new_sign_in_and_one_retry(crate, crate_client):
    await crate_client.request("GET", "/api/items")
    crate.expire_token()

    items = await crate_client.request("GET", "/api/items")

    assert len(items) == 3
    assert crate.sign_ins == 2


async def test_a_401_that_stays_does_not_loop():
    sign_ins = 0

    def always_401(request):
        nonlocal sign_ins
        if request.url.path == "/api/auth/login":
            sign_ins += 1
            return httpx.Response(200, json={"access_token": "t"})
        return httpx.Response(401, json={"detail": "Not signed in"})

    client = CrateClient("http://crate.test", "u", "p", transport=httpx.MockTransport(always_401))

    with pytest.raises(CrateError, match="Not signed in"):
        await client.request("GET", "/api/items")
    assert sign_ins == 2  # the first one and one retry, then it gives up


async def test_refused_sign_in_is_not_tried_again(crate):
    client = CrateClient("http://crate.test", USERNAME, "wrong-password", transport=crate.transport)

    for _ in range(3):
        with pytest.raises(CrateError, match="Wrong sign-in details"):
            await client.request("GET", "/api/items")

    assert crate.sign_ins == 1  # Crate locks an account after 5 wrong passwords, so one is all it gets


async def test_timeout_becomes_a_plain_error():
    def too_slow(request):
        raise httpx.ReadTimeout("slow", request=request)

    client = CrateClient("http://crate.test", "u", "p", transport=httpx.MockTransport(too_slow))

    with pytest.raises(CrateError, match="did not answer in time"):
        await client.request("GET", "/api/items")


async def test_every_request_has_a_timeout(crate_client):
    timeout = crate_client._http.timeout
    assert None not in (timeout.connect, timeout.read, timeout.write, timeout.pool)


async def test_crates_reason_is_passed_on(crate, crate_client):
    crate.private_skus.add("KB-02")

    with pytest.raises(CrateError, match="The stock of this item is private"):
        await crate_client.request("POST", "/api/items/2/movements", json={"change": 1})
