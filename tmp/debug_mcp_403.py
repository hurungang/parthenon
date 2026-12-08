import asyncio, os, sys
os.environ["DATABASE_URL"] = "postgresql+asyncpg://parthenon:parthenon@localhost:5432/parthenon_test"
os.environ["ENVIRONMENT"] = "test"
sys.path.insert(0, "backend")
from unittest.mock import AsyncMock, MagicMock, patch
from datetime import datetime, timezone
import uuid

from httpx import AsyncClient, ASGITransport
from app.main import create_app
from app.db.session import get_db
from app.middleware.auth import JWTAuthMiddleware
from tests.api.v1.test_mcp_hub_api import _server_id, _bypass_auth, _mock_permission_allow


async def main():
    server_id = _server_id()
    now = datetime.now(timezone.utc)
    call_count = [0]

    def _make_execute_result():
        call_count[0] += 1
        result = MagicMock()
        if call_count[0] == 1:
            result.scalar_one_or_none = MagicMock(return_value=MagicMock())
        else:
            result.scalar_one_or_none = MagicMock(return_value=None)
        result.scalars = MagicMock(return_value=MagicMock(all=MagicMock(return_value=[])))
        return result

    mock_db = AsyncMock()
    mock_db.execute = AsyncMock(side_effect=lambda *a, **kw: _make_execute_result())
    mock_db.add = MagicMock()
    mock_db.flush = AsyncMock()
    mock_db.delete = AsyncMock()
    mock_db.get = AsyncMock(return_value=None)

    def _populate_server(s):
        s.id = server_id
        s.oauth_config = None
        s.last_synced_at = None
        s.created_at = now
        s.updated_at = now
        s.status = "active"

    mock_db.refresh = AsyncMock(side_effect=lambda s: _populate_server(s))

    async def db_dep():
        yield mock_db

    app = create_app()
    app.dependency_overrides[get_db] = db_dep
    payload = {"name": "oauth-server", "slug": "oauth-server", "base_url": "http://mcp.oauth.example.com"}
    with _bypass_auth(), _mock_permission_allow():
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post("/api/v1/mcp/servers", json=payload)
    print("STATUS", resp.status_code)
    print("BODY", resp.text[:1000])
    print("execute calls", call_count[0])

asyncio.run(main())
