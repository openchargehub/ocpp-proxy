import asyncio
from unittest.mock import AsyncMock, Mock, patch

import pytest
import pytest_asyncio
from aiohttp import ClientError, ClientSession, ClientWebSocketResponse, web

from src.ocpp_proxy.ha_bridge import HABridge


class TestHABridge:
    """Unit tests for HABridge class."""

    @pytest.fixture
    def ha_bridge(self):
        """Create an HABridge instance for testing."""
        return HABridge("http://homeassistant.local:8123", "test_token")

    @pytest_asyncio.fixture
    async def ha_bridge_with_session(self):
        """Create an HABridge instance with initialized session for testing."""
        bridge = HABridge("http://homeassistant.local:8123", "test_token")
        # Force session creation for testing
        bridge._session = ClientSession()
        yield bridge
        # Cleanup
        if bridge._session:
            await bridge._session.close()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_initialization(self, ha_bridge):
        """Test HABridge initialization."""
        assert ha_bridge._url == "http://homeassistant.local:8123"
        assert ha_bridge._token == "test_token"
        assert ha_bridge._session is None  # Session is created lazily
        assert ha_bridge._ws is None

        # Test lazy session creation
        session = await ha_bridge._ensure_session()
        assert session is not None
        assert ha_bridge._session is session

    @pytest.mark.unit
    def test_initialization_url_strip(self):
        """Test HABridge initialization with trailing slash in URL."""
        ha_bridge = HABridge("http://homeassistant.local:8123/", "test_token")
        assert ha_bridge._url == "http://homeassistant.local:8123"

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_connect_success(self, ha_bridge_with_session):
        """Test successful WebSocket connection to Home Assistant."""
        # Mock WebSocket connection
        mock_ws = Mock(spec=ClientWebSocketResponse)
        mock_ws.receive_json = AsyncMock()
        mock_ws.send_json = AsyncMock()

        # Mock the connection sequence
        mock_ws.receive_json.side_effect = [
            {"type": "auth_required"},  # First response
            {"type": "auth_ok"},  # Second response after auth
        ]

        with patch.object(
            ha_bridge_with_session, "_ensure_session", return_value=ha_bridge_with_session._session
        ):
            with patch.object(
                ha_bridge_with_session._session,
                "ws_connect",
                new_callable=AsyncMock,
                return_value=mock_ws,
            ):
                await ha_bridge_with_session.connect()

            # Should set WebSocket
            assert ha_bridge_with_session._ws == mock_ws

            # Should send auth message
            mock_ws.send_json.assert_called_once_with(
                {"type": "auth", "access_token": "test_token"}
            )

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_connect_auth_failed(self, ha_bridge_with_session):
        """Test WebSocket connection with authentication failure."""
        # Mock WebSocket connection
        mock_ws = Mock(spec=ClientWebSocketResponse)
        mock_ws.receive_json = AsyncMock()
        mock_ws.send_json = AsyncMock()

        # Mock failed auth sequence
        mock_ws.receive_json.side_effect = [
            {"type": "auth_required"},
            {"type": "auth_invalid", "message": "Invalid access token"},
        ]

        with (
            patch.object(
                ha_bridge_with_session,
                "_ensure_session",
                return_value=ha_bridge_with_session._session,
            ),
            patch.object(
                ha_bridge_with_session._session,
                "ws_connect",
                new_callable=AsyncMock,
                return_value=mock_ws,
            ),
            pytest.raises(RuntimeError, match="Home Assistant authentication failed"),
        ):
            await ha_bridge_with_session.connect()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_connect_with_correct_headers(self, ha_bridge_with_session):
        """Test WebSocket connection includes correct headers."""
        mock_ws = Mock(spec=ClientWebSocketResponse)
        mock_ws.receive_json = AsyncMock()
        mock_ws.send_json = AsyncMock()

        mock_ws.receive_json.side_effect = [{"type": "auth_required"}, {"type": "auth_ok"}]

        with (
            patch.object(
                ha_bridge_with_session,
                "_ensure_session",
                return_value=ha_bridge_with_session._session,
            ),
            patch.object(
                ha_bridge_with_session._session,
                "ws_connect",
                new_callable=AsyncMock,
                return_value=mock_ws,
            ) as mock_connect,
        ):
            await ha_bridge_with_session.connect()

            # Should connect with correct URL and headers
            mock_connect.assert_called_once_with(
                "http://homeassistant.local:8123/api/websocket",
                headers={"Authorization": "Bearer test_token"},
            )

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_close_with_websocket(self, ha_bridge):
        """Test closing HABridge with active WebSocket."""
        # Mock WebSocket
        mock_ws = Mock(spec=ClientWebSocketResponse)
        mock_ws.close = AsyncMock()
        ha_bridge._ws = mock_ws

        # Mock session
        ha_bridge._session = Mock()
        ha_bridge._session.close = AsyncMock()

        await ha_bridge.close()

        # Should close WebSocket and session
        mock_ws.close.assert_called_once()
        ha_bridge._session.close.assert_called_once()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_close_without_websocket(self, ha_bridge):
        """Test closing HABridge without WebSocket."""
        # Mock session
        ha_bridge._session = Mock()
        ha_bridge._session.close = AsyncMock()

        await ha_bridge.close()

        # Should close session only
        ha_bridge._session.close.assert_called_once()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_websocket_connection_url_construction(self, ha_bridge):
        """Test WebSocket URL construction."""
        mock_ws = Mock(spec=ClientWebSocketResponse)
        mock_ws.receive_json = AsyncMock()
        mock_ws.send_json = AsyncMock()

        mock_ws.receive_json.side_effect = [{"type": "auth_required"}, {"type": "auth_ok"}]

        # Mock session and ensure_session method
        mock_session = Mock()
        mock_session.ws_connect = AsyncMock(return_value=mock_ws)

        with patch.object(ha_bridge, "_ensure_session", return_value=mock_session):
            await ha_bridge.connect()

            # Should construct correct WebSocket URL
            expected_url = "http://homeassistant.local:8123/api/websocket"
            mock_session.ws_connect.assert_called_once_with(
                expected_url, headers={"Authorization": "Bearer test_token"}
            )

    @pytest.mark.unit
    def test_url_construction_with_different_schemes(self):
        """Test URL construction with different schemes."""
        # Test HTTPS
        ha_bridge_https = HABridge("https://homeassistant.local:8123", "token")
        assert ha_bridge_https._url == "https://homeassistant.local:8123"

        # Test with path
        ha_bridge_path = HABridge("http://homeassistant.local:8123/path", "token")
        assert ha_bridge_path._url == "http://homeassistant.local:8123/path"


class TestHABridgeAgainstRealServer:
    """HABridge HTTP behaviour exercised against a live aiohttp server.

    These replace 12 tests that used aioresponses. That library builds
    aiohttp.ClientResponse by hand, and aiohttp 3.14 made stream_writer a
    required keyword-only argument, so it cannot work with aiohttp >= 3.14 at
    all (still true of aioresponses 0.7.9, the latest release).

    Running a real server is strictly better coverage: it validates the actual
    request line, headers and JSON bodies through the real client stack rather
    than asserting on what a mock was told to return.
    """

    @pytest.fixture
    async def ha_server(self):
        """A Home Assistant API shaped server that records what it received."""

        class Recorder:
            def __init__(self):
                self.requests = []
                # per-path (status, payload); default 200 {"ok": True}
                self.responses = {}

            def route(self, path, status=200, payload=None):
                self.responses[path] = (status, payload if payload is not None else {"ok": True})

        rec = Recorder()

        async def handler(request):
            body = None
            if request.method == "POST":
                body = await request.json()
            rec.requests.append(
                {
                    "method": request.method,
                    "path": request.path,
                    "auth": request.headers.get("Authorization"),
                    "json": body,
                }
            )
            status, payload = rec.responses.get(request.path, (200, {"ok": True}))
            return web.json_response(payload, status=status)

        app = web.Application()
        app.router.add_route("*", "/api/{tail:.*}", handler)

        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        rec.base_url = f"http://127.0.0.1:{port}"
        try:
            yield rec
        finally:
            await runner.cleanup()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_get_state_success(self, ha_server):
        ha_server.route(
            "/api/states/sensor.battery",
            200,
            {"state": "42", "attributes": {"unit_of_measurement": "%"}},
        )
        bridge = HABridge(ha_server.base_url, "test_token")
        try:
            result = await bridge.get_state("sensor.battery")
            assert result["state"] == "42"
            assert result["attributes"]["unit_of_measurement"] == "%"
            req = ha_server.requests[-1]
            assert req["method"] == "GET"
            assert req["auth"] == "Bearer test_token"
        finally:
            await bridge.close()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_get_state_various_entity_types(self, ha_server):
        bridge = HABridge(ha_server.base_url, "test_token")
        try:
            for entity, state in [
                ("binary_sensor.presence", "on"),
                ("input_boolean.override", "off"),
                ("climate.living_room", "21.5"),
            ]:
                ha_server.route(f"/api/states/{entity}", 200, {"state": state})
                assert (await bridge.get_state(entity))["state"] == state
            assert [r["path"] for r in ha_server.requests] == [
                f"/api/states/{e}"
                for e in ("binary_sensor.presence", "input_boolean.override", "climate.living_room")
            ]
        finally:
            await bridge.close()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_get_state_with_attributes(self, ha_server):
        payload = {
            "entity_id": "device_tracker.phone",
            "state": "home",
            "attributes": {"source_type": "gps", "battery": 88},
        }
        ha_server.route("/api/states/device_tracker.phone", 200, payload)
        bridge = HABridge(ha_server.base_url, "test_token")
        try:
            result = await bridge.get_state("device_tracker.phone")
            assert result == payload
        finally:
            await bridge.close()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_get_state_not_found_returns_body(self, ha_server):
        """A missing entity yields HA's error document, not an exception."""
        ha_server.route("/api/states/sensor.missing", 404, {"message": "Entity not found"})
        bridge = HABridge(ha_server.base_url, "test_token")
        try:
            result = await bridge.get_state("sensor.missing")
            assert result == {"message": "Entity not found"}
        finally:
            await bridge.close()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_get_state_error_handling_when_server_gone(self, ha_server):
        """Connection failure must surface rather than return empty state."""
        bridge = HABridge(ha_server.base_url, "test_token")
        await bridge.close()  # nothing listens after the fixture tears down
        dead = HABridge("http://127.0.0.1:1", "test_token")
        try:
            with pytest.raises(ClientError):
                await dead.get_state("sensor.any")
        finally:
            await dead.close()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_send_notification_success(self, ha_server):
        ha_server.route("/api/services/persistent_notification/create", 200, {"success": True})
        bridge = HABridge(ha_server.base_url, "test_token")
        try:
            result = await bridge.send_notification("Charging started", "Provider: octopus")
            assert result == {"success": True}
            req = ha_server.requests[-1]
            assert req["method"] == "POST"
            assert req["json"] == {"title": "Charging started", "message": "Provider: octopus"}
            assert req["auth"] == "Bearer test_token"
        finally:
            await bridge.close()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_send_notification_with_special_characters(self, ha_server):
        bridge = HABridge(ha_server.base_url, "test_token")
        title = "Charging ⚡ 100%"
        message = "kWh=5.25 & provider=octopus/go\nline2"
        try:
            await bridge.send_notification(title, message)
            sent = ha_server.requests[-1]["json"]
            # round-trips through real JSON rather than a mock echo
            assert sent["title"] == title
            assert sent["message"] == message
        finally:
            await bridge.close()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_send_notification_empty_strings(self, ha_server):
        bridge = HABridge(ha_server.base_url, "test_token")
        try:
            await bridge.send_notification("", "")
            assert ha_server.requests[-1]["json"] == {"title": "", "message": ""}
        finally:
            await bridge.close()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_send_notification_error_handling(self, ha_server):
        ha_server.route("/api/services/persistent_notification/create", 500, {"error": "boom"})
        bridge = HABridge(ha_server.base_url, "test_token")
        try:
            # current behaviour returns the body regardless of status; assert it
            # rather than silently changing semantics
            result = await bridge.send_notification("t", "m")
            assert result == {"error": "boom"}
        finally:
            await bridge.close()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_concurrent_requests(self, ha_server):
        for i in range(5):
            ha_server.route(f"/api/states/sensor.{i}", 200, {"state": str(i)})
        bridge = HABridge(ha_server.base_url, "test_token")
        try:
            results = await asyncio.gather(*(bridge.get_state(f"sensor.{i}") for i in range(5)))
            assert [r["state"] for r in results] == ["0", "1", "2", "3", "4"]
            assert len(ha_server.requests) == 5
        finally:
            await bridge.close()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_session_reuse(self, ha_server):
        bridge = HABridge(ha_server.base_url, "test_token")
        try:
            first = await bridge._ensure_session()
            await bridge.get_state("sensor.a")
            await bridge.send_notification("t", "m")
            assert bridge._session is first  # not recreated per call
            assert len(ha_server.requests) == 2
        finally:
            await bridge.close()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_auth_token_in_requests(self, ha_server):
        bridge = HABridge(ha_server.base_url, "s3cr3t-token")
        try:
            await bridge.get_state("sensor.test")
            await bridge.send_notification("Test", "Message")
            assert ha_server.requests, "no requests recorded"
            assert all(r["auth"] == "Bearer s3cr3t-token" for r in ha_server.requests)
        finally:
            await bridge.close()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_url_is_stripped_before_joining(self):
        """A trailing slash must not produce //api/states."""
        bridge = HABridge("http://127.0.0.1:1/", "t")
        assert bridge._url == "http://127.0.0.1:1"
        await bridge.close()
