from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from local_scheduler.api.app import create_app


EXPECTED_PATH_COUNT = 104
EXPECTED_CONTRACT_SHA256 = "76030f6b95f74837ebeb509452a54c6358dbff017335421d283015b374096dfd"
EXPECTED_ROUTE_COUNT = 131
EXPECTED_ROUTE_ORDER_SHA256 = "a9d05cd2b8c34ae58406f98f1a43f84965b9a2c777696292996c887be3f31380"
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


def _public_contract(app) -> dict:
    paths = app.openapi()["paths"]
    return {
        path: {
            method: {
                key: value
                for key, value in operation.items()
                if key in {"parameters", "requestBody", "responses"}
            }
            for method, operation in methods.items()
            if method in HTTP_METHODS
        }
        for path, methods in paths.items()
    }


def _route_order_contract(app) -> list[dict[str, object]]:
    return [
        {
            "path": route.path,
            "methods": sorted(getattr(route, "methods", []) or []),
        }
        for route in app.routes
    ]


class ApiContractTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "scheduler.db"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_public_route_contract_is_stable(self) -> None:
        contract = _public_contract(create_app(self.db_path))
        payload = json.dumps(
            contract,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")

        self.assertEqual(len(contract), EXPECTED_PATH_COUNT)
        self.assertEqual(hashlib.sha256(payload).hexdigest(), EXPECTED_CONTRACT_SHA256)

    def test_route_registration_order_is_stable(self) -> None:
        contract = _route_order_contract(create_app(self.db_path))
        payload = json.dumps(
            contract,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")

        self.assertEqual(len(contract), EXPECTED_ROUTE_COUNT)
        self.assertEqual(hashlib.sha256(payload).hexdigest(), EXPECTED_ROUTE_ORDER_SHA256)

    def test_token_guard_keeps_status_and_error_body(self) -> None:
        client = TestClient(create_app(self.db_path, token="contract-token"))

        unauthorized = client.get("/health")
        self.assertEqual(unauthorized.status_code, 401)
        self.assertEqual(unauthorized.json(), {"detail": "Invalid scheduler API token."})

        authorized = client.get(
            "/health",
            headers={"x-scheduler-token": "contract-token"},
        )
        self.assertEqual(authorized.status_code, 200)
        self.assertTrue(authorized.json()["ok"])


if __name__ == "__main__":
    unittest.main()
