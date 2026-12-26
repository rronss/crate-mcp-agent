"""A stand-in for Crate's HTTP API, holding Crate's three sample items in memory.

It follows the rules the real API enforces that matter here: a token is needed, private stock
comes back as null and cannot be moved, and stock never goes below zero.
"""
import json
import re

import httpx

USERNAME = "robot"
PASSWORD = "right-password"


class FakeCrate:
    def __init__(self):
        self.items = [
            self._item(1, "MON-24", "24 inch monitor", 4, 5),
            self._item(2, "KB-02", "Keyboard", 12, 6),
            self._item(3, "CBL-01", "USB-C cable", 40, 10),
        ]
        self.private_skus: set[str] = set()  # stock hidden from the signed-in account
        self.movements: list[dict] = []
        self.token = "token-1"
        self.sign_ins = 0
        self.requests: list[tuple[str, str]] = []  # every (method, path) received
        self.transport = httpx.MockTransport(self.handle)

    @staticmethod
    def _item(item_id, sku, name, quantity, reorder_level):
        return {"id": item_id, "sku": sku, "name": name, "quantity": quantity, "reorder_level": reorder_level,
                "description": f"About the {name}."}

    def expire_token(self):
        """What a 60 minute old token looks like to the client: the next request gets a 401."""
        self.token = "token-" + str(int(self.token.split("-")[1]) + 1)

    def view(self, item: dict) -> dict:
        view = {**item, "low_stock": item["quantity"] <= item["reorder_level"],
                "stock_private": item["sku"] in self.private_skus}
        if view["stock_private"]:
            view.update(quantity=None, reorder_level=None, low_stock=None)
        return view

    def handle(self, request: httpx.Request) -> httpx.Response:
        method, path = request.method, request.url.path
        self.requests.append((method, path))
        if (method, path) == ("POST", "/api/auth/login"):
            self.sign_ins += 1
            body = json.loads(request.content)
            if (body["login"], body["password"]) != (USERNAME, PASSWORD):
                return httpx.Response(401, json={"detail": "Wrong sign-in details"})
            return httpx.Response(200, json={"access_token": self.token, "token_type": "bearer"})
        if request.headers.get("Authorization") != f"Bearer {self.token}":
            return httpx.Response(401, json={"detail": "Not signed in"})
        if (method, path) == ("GET", "/api/items"):
            return httpx.Response(200, json=[self.view(item) for item in self.items])
        if (method, path) == ("GET", "/api/movements"):
            limit = int(request.url.params.get("limit", 50))
            return httpx.Response(200, json=self.movements[::-1][:limit])
        one_item = re.fullmatch(r"/api/items/(\d+)(/movements)?", path)
        item = one_item and next((i for i in self.items if i["id"] == int(one_item.group(1))), None)
        if item is None:
            return httpx.Response(404, json={"detail": "No such item"})
        if method == "GET":
            return httpx.Response(200, json=self.view(item))
        return self.move(item, json.loads(request.content))

    def move(self, item: dict, body: dict) -> httpx.Response:
        if body["change"] == 0:
            return httpx.Response(422, json={"detail": [{"msg": "Value error, change must not be zero"}]})
        if item["sku"] in self.private_skus:
            return httpx.Response(403, json={"detail": "The stock of this item is private"})
        if item["quantity"] + body["change"] < 0:
            return httpx.Response(409, json={"detail": "Not enough stock"})
        item["quantity"] += body["change"]
        self.movements.append({
            "id": len(self.movements) + 1, "item_id": item["id"], "item_name": item["name"],
            "change": body["change"], "note": body.get("note", ""), "user_id": 2, "username": USERNAME,
            "created_at": "2026-01-01T00:00:00",
        })
        return httpx.Response(200, json=self.view(item))

    @property
    def writes(self) -> int:
        """How many requests tried to change something, whether Crate accepted them or not."""
        return sum(1 for method, path in self.requests if method != "GET" and path != "/api/auth/login")
