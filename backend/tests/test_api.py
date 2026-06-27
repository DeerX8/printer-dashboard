"""REST contract tests: drives the real FastAPI app (lifespan + a fake printer
from tests/test_config.yaml) via an in-process httpx AsyncClient."""
from httpx import ASGITransport, AsyncClient

from app.main import app


async def test_rest_contract():
    # lifespan_context runs startup (init_db + build manager from FLEET_CONFIG)
    # and shutdown (cancel tasks) around the block.
    async with app.router.lifespan_context(app):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as client:
            # list includes the configured fake printer
            res = await client.get("/api/printers")
            assert res.status_code == 200
            assert "fake1" in [p["printer_id"] for p in res.json()]

            # detail: known -> 200, unknown -> 404
            res = await client.get("/api/printers/fake1")
            assert res.status_code == 200
            assert res.json()["printer_id"] == "fake1"
            assert (await client.get("/api/printers/nope")).status_code == 404

            # control: supported -> 200, unknown printer -> 404
            res = await client.post("/api/printers/fake1/pause")
            assert res.status_code == 200
            assert res.json()["ok"] is True
            assert (await client.post("/api/printers/nope/stop")).status_code == 404

            # health
            assert (await client.get("/api/health")).json() == {"status": "ok"}
