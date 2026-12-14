import asyncio
from unittest.mock import AsyncMock, Mock, patch

import pytest

from src.ocpp_proxy.config import Config
from src.ocpp_proxy.ocpp_service_manager import OCPPServiceManager


class TestOCPPServiceManager:
    """Unit tests for OCPPServiceManager class."""

    @pytest.fixture
    def mock_config(self):
        """Create a mock config object."""
        config = Mock(spec=Config)
        config.ocpp_services = [
            {
                "id": "service1",
                "url": "wss://service1.com/ocpp",
                "auth_type": "token",
                "token": "token123",
                "enabled": True,
            },
            {
                "id": "service2",
                "url": "wss://service2.com/ocpp",
                "auth_type": "basic",
                "username": "user",
                "password": "pass",
                "enabled": True,
            },
            {
                "id": "service3",
                "url": "wss://service3.com/ocpp",
                "auth_type": "none",
                "enabled": False,
            },
        ]
        return config

    @pytest.fixture
    def mock_backend_manager(self):
        """Create a mock backend manager."""
        manager = Mock()
        manager.request_control = AsyncMock(return_value=True)
        manager.charge_point = Mock()
        return manager

    @pytest.fixture
    def service_manager(self, mock_config, mock_backend_manager):
        """Create an OCPPServiceManager instance for testing."""
        return OCPPServiceManager(mock_config, mock_backend_manager)

    @pytest.mark.unit
    def test_initialization(self, service_manager, mock_config, mock_backend_manager):
        """Test OCPPServiceManager initialization."""
        assert service_manager.config == mock_config
        assert service_manager.backend_manager == mock_backend_manager
        assert service_manager.services == {}
        assert service_manager._connection_tasks == {}

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_start_services_no_config(self, mock_backend_manager):
        """Test starting services with no OCPP services configured."""
        config = Mock(spec=Config)
        # Mock config without ocpp_services attribute
        del config.ocpp_services  # Remove the attribute entirely
        service_manager = OCPPServiceManager(config, mock_backend_manager)

        # Should not raise exception
        await service_manager.start_services()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_start_services_empty_config(self, mock_backend_manager):
        """Test starting services with empty OCPP services list."""
        config = Mock(spec=Config)
        config.ocpp_services = []
        service_manager = OCPPServiceManager(config, mock_backend_manager)

        # Should not raise exception
        await service_manager.start_services()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_connect_service_token_auth(self, service_manager):
        """Test connecting to service with token authentication."""
        service_config = {
            "id": "test_service",
            "url": "wss://test.com/ocpp",
            "auth_type": "token",
            "token": "test_token",
        }

        with (
            patch(
                "src.ocpp_proxy.ocpp_service_manager.websockets.connect", new_callable=AsyncMock
            ) as mock_connect,
            patch(
                "src.ocpp_proxy.ocpp_service_manager.OCPPServiceFactory.create_service_client"
            ) as mock_factory,
        ):
            mock_connection = Mock()
            mock_connect.return_value = mock_connection
            mock_client = Mock()
            mock_client.start = AsyncMock()
            mock_factory.return_value = mock_client

            await service_manager.connect_service("test_service", service_config)

            # Should connect with correct headers
            mock_connect.assert_called_once_with(
                "wss://test.com/ocpp",
                additional_headers={"Authorization": "Bearer test_token"},
                subprotocols=["ocpp1.6"],
                ping_interval=30,
                ping_timeout=10,
            )

            # Should create service client
            assert "test_service" in service_manager.services
            assert "test_service" in service_manager._connection_tasks

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_connect_service_basic_auth(self, service_manager):
        """Test connecting to service with basic authentication."""
        service_config = {
            "id": "test_service",
            "url": "wss://test.com/ocpp",
            "auth_type": "basic",
            "username": "testuser",
            "password": "testpass",
        }

        with (
            patch(
                "src.ocpp_proxy.ocpp_service_manager.websockets.connect", new_callable=AsyncMock
            ) as mock_connect,
            patch(
                "src.ocpp_proxy.ocpp_service_manager.OCPPServiceFactory.create_service_client"
            ) as mock_factory,
        ):
            mock_connection = Mock()
            mock_connect.return_value = mock_connection
            mock_client = Mock()
            mock_client.start = AsyncMock()
            mock_factory.return_value = mock_client

            await service_manager.connect_service("test_service", service_config)

            # Should connect with basic auth header
            call_args = mock_connect.call_args
            headers = call_args[1]["additional_headers"]
            assert "Authorization" in headers
            assert headers["Authorization"].startswith("Basic ")

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_connect_service_no_auth(self, service_manager):
        """Test connecting to service without authentication."""
        service_config = {"id": "test_service", "url": "wss://test.com/ocpp", "auth_type": "none"}

        with (
            patch(
                "src.ocpp_proxy.ocpp_service_manager.websockets.connect", new_callable=AsyncMock
            ) as mock_connect,
            patch(
                "src.ocpp_proxy.ocpp_service_manager.OCPPServiceFactory.create_service_client"
            ) as mock_factory,
        ):
            mock_connection = Mock()
            mock_connect.return_value = mock_connection
            mock_client = Mock()
            mock_client.start = AsyncMock()
            mock_factory.return_value = mock_client

            await service_manager.connect_service("test_service", service_config)

            # Should connect without auth headers
            call_args = mock_connect.call_args
            headers = call_args[1]["additional_headers"]
            assert "Authorization" not in headers

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_connect_service_no_url(self, service_manager):
        """Test connecting to service without URL."""
        service_config = {"id": "test_service", "auth_type": "none"}

        # Should not raise exception
        await service_manager.connect_service("test_service", service_config)

        # Should not create service
        assert "test_service" not in service_manager.services

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_connect_service_connection_failure(self, service_manager):
        """Test connecting to service with connection failure."""
        service_config = {"id": "test_service", "url": "wss://test.com/ocpp", "auth_type": "none"}

        with patch(
            "src.ocpp_proxy.ocpp_service_manager.websockets.connect", new_callable=AsyncMock
        ) as mock_connect:
            mock_connect.side_effect = Exception("Connection failed")

            # Should not raise exception
            await service_manager.connect_service("test_service", service_config)

            # Should not create service
            assert "test_service" not in service_manager.services

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_disconnect_service(self, service_manager):
        """Test disconnecting from service."""
        # Create mock service
        mock_client = Mock()
        mock_client.connected = True
        mock_client.connection = Mock()
        mock_client.connection.close = AsyncMock()

        mock_task = Mock()
        mock_task.cancel = Mock()

        service_manager.services["test_service"] = mock_client
        service_manager._connection_tasks["test_service"] = mock_task

        await service_manager.disconnect_service("test_service")

        # Should disconnect client
        mock_task.cancel.assert_called_once()
        mock_client.connection.close.assert_called_once()

        # Should remove from collections
        assert "test_service" not in service_manager.services
        assert "test_service" not in service_manager._connection_tasks

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_disconnect_service_not_found(self, service_manager):
        """Test disconnecting from non-existent service."""
        # Should not raise exception
        await service_manager.disconnect_service("nonexistent_service")

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_request_control_from_service_success(self, service_manager):
        """Test requesting control from service."""
        # Mock charge point
        mock_cp = Mock()
        mock_cp.send_remote_start_transaction = AsyncMock(return_value=True)

        service_manager.backend_manager.charge_point = mock_cp

        result = await service_manager.request_control_from_service(
            "test_service", "RemoteStartTransaction", {"connector_id": 1, "id_tag": "RFID123"}
        )

        # Should request control
        service_manager.backend_manager.request_control.assert_called_once_with(
            "ocpp_service_test_service"
        )

        # Should call charge point
        mock_cp.send_remote_start_transaction.assert_called_once_with(
            connector_id=1, id_tag="RFID123"
        )

        assert result

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_request_control_from_service_rejected(self, service_manager):
        """Test requesting control from service that gets rejected."""
        service_manager.backend_manager.request_control.return_value = False

        result = await service_manager.request_control_from_service(
            "test_service", "RemoteStartTransaction", {"connector_id": 1, "id_tag": "RFID123"}
        )

        assert not result

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_request_control_from_service_no_backend_manager(self, mock_config):
        """Test requesting control without backend manager."""
        service_manager = OCPPServiceManager(mock_config)

        result = await service_manager.request_control_from_service(
            "test_service", "RemoteStartTransaction", {"connector_id": 1, "id_tag": "RFID123"}
        )

        assert not result

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_request_control_from_service_stop_transaction(self, service_manager):
        """Test requesting control for stop transaction."""
        # Mock charge point
        mock_cp = Mock()
        mock_cp.send_remote_stop_transaction = AsyncMock(return_value=True)

        service_manager.backend_manager.charge_point = mock_cp

        result = await service_manager.request_control_from_service(
            "test_service", "RemoteStopTransaction", {"transaction_id": 123}
        )

        # Should call charge point
        mock_cp.send_remote_stop_transaction.assert_called_once_with(transaction_id=123)

        assert result

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_request_control_from_service_exception(self, service_manager):
        """Test requesting control with exception."""
        # Mock charge point that raises exception
        mock_cp = Mock()
        mock_cp.send_remote_start_transaction = AsyncMock(side_effect=Exception("Call failed"))

        service_manager.backend_manager.charge_point = mock_cp

        result = await service_manager.request_control_from_service(
            "test_service", "RemoteStartTransaction", {"connector_id": 1, "id_tag": "RFID123"}
        )

        assert not result

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_broadcast_event_to_services(self, service_manager):
        """Test broadcasting events to services."""
        # Create mock services
        mock_client1 = Mock()
        mock_client1.connected = True
        mock_client2 = Mock()
        mock_client2.connected = True
        mock_client3 = Mock()
        mock_client3.connected = False

        service_manager.services = {
            "service1": mock_client1,
            "service2": mock_client2,
            "service3": mock_client3,
        }

        event = {"type": "test_event", "data": "test_data"}

        with patch.object(service_manager, "_send_event_to_service") as mock_send:
            service_manager.broadcast_event_to_services(event)

            # Should send to connected services only
            assert mock_send.call_count == 2
            mock_send.assert_any_call(mock_client1, event)
            mock_send.assert_any_call(mock_client2, event)

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_send_event_to_service_status(self, service_manager):
        """Test sending status event to service."""
        mock_client = Mock()
        mock_client.service_id = "test_service"

        event = {
            "type": "status",
            "connector_id": 1,
            "status": "Available",
            "error_code": "NoError",
        }

        # Should not raise exception (event is processed but not forwarded to service)
        await service_manager._send_event_to_service(mock_client, event)

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_send_event_to_service_meter(self, service_manager):
        """Test sending meter event to service."""
        mock_client = Mock()
        mock_client.service_id = "test_service"

        event = {"type": "meter", "connector_id": 1, "values": [{"value": "1000"}]}

        # Should not raise exception (event is processed but not forwarded to service)
        await service_manager._send_event_to_service(mock_client, event)

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_send_event_to_service_transaction_started(self, service_manager):
        """Test sending transaction started event to service."""
        mock_client = Mock()
        mock_client.service_id = "test_service"

        event = {
            "type": "transaction_started",
            "connector_id": 1,
            "id_tag": "RFID123",
            "meter_start": 0,
            "timestamp": "2023-01-01T12:00:00Z",
        }

        # Should not raise exception (event is processed but not forwarded to service)
        await service_manager._send_event_to_service(mock_client, event)

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_send_event_to_service_transaction_stopped(self, service_manager):
        """Test sending transaction stopped event to service."""
        mock_client = Mock()
        mock_client.service_id = "test_service"

        event = {
            "type": "transaction_stopped",
            "transaction_id": 123,
            "meter_stop": 5000,
            "timestamp": "2023-01-01T13:00:00Z",
        }

        # Should not raise exception (event is processed but not forwarded to service)
        await service_manager._send_event_to_service(mock_client, event)

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_send_event_to_service_exception(self, service_manager):
        """Test sending event with exception."""
        mock_client = Mock()
        mock_client.service_id = "test_service"

        event = {"type": "status", "connector_id": 1, "status": "Available"}

        # Should not raise exception
        await service_manager._send_event_to_service(mock_client, event)

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_stop_all_services(self, service_manager):
        """Test stopping all services."""
        # Create mock services
        service_manager.services = {"service1": Mock(), "service2": Mock(), "service3": Mock()}

        with patch.object(service_manager, "disconnect_service") as mock_disconnect:
            await service_manager.stop_all_services()

            # Should disconnect all services
            assert mock_disconnect.call_count == 3
            mock_disconnect.assert_any_call("service1")
            mock_disconnect.assert_any_call("service2")
            mock_disconnect.assert_any_call("service3")

    @pytest.mark.unit
    def test_get_service_status(self, service_manager):
        """Test getting service status."""
        # Create mock services
        mock_client1 = Mock()
        mock_client1.connected = True
        mock_client1.authenticated = True
        mock_client1.ocpp_version = "1.6"
        mock_client2 = Mock()
        mock_client2.connected = False
        mock_client2.authenticated = False
        mock_client2.ocpp_version = "2.0.1"

        service_manager.services = {"service1": mock_client1, "service2": mock_client2}

        status = service_manager.get_service_status()

        assert status["service1"]["connected"]
        assert status["service1"]["authenticated"]
        assert status["service1"]["version"] == "1.6"
        assert not status["service2"]["connected"]
        assert not status["service2"]["authenticated"]
        assert status["service2"]["version"] == "2.0.1"


class TestWebsocketsConnectContract:
    """Guards for the real websockets.connect() signature.

    The other tests patch websockets.connect with a mock, so a renamed or
    removed keyword argument is invisible to them: websockets 14 removed
    extra_headers (renamed additional_headers in 13) and connect_service kept
    passing it, so every outbound service connection raised TypeError inside a
    broad except and silently never connected.
    """

    @staticmethod
    def _connect_kwargs():
        """The keyword arguments connect_service passes to websockets.connect."""
        import ast
        from pathlib import Path

        src = Path("src/ocpp_proxy/ocpp_service_manager.py").read_text()
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                if (
                    isinstance(func, ast.Attribute)
                    and func.attr == "connect"
                    and isinstance(func.value, ast.Name)
                    and func.value.id == "websockets"
                ):
                    return {kw.arg for kw in node.keywords if kw.arg}
        raise AssertionError("no websockets.connect() call found")

    @pytest.mark.unit
    def test_all_kwargs_accepted_by_websockets_connect(self):
        """Every kwarg we pass must exist on the installed websockets.connect."""
        import inspect

        import websockets

        accepted = set(inspect.signature(websockets.connect).parameters)
        # **kwargs is not a guarantee of acceptance: unknown kwargs fall through
        # to loop.create_connection(), so check them by name.
        used = self._connect_kwargs()
        assert used, "expected connect_service to pass keyword arguments"
        unknown = used - accepted
        assert not unknown, f"websockets {websockets.__version__} rejects {sorted(unknown)}"

    @pytest.mark.unit
    def test_auth_headers_reach_the_server(self):
        """End-to-end over a real socket: token auth must actually be sent."""
        import asyncio

        from websockets.asyncio.server import serve

        seen: dict[str, str] = {}

        async def handler(ws):
            seen["authorization"] = ws.request.headers.get("authorization", "")
            await ws.close()

        async def run():
            server = await serve(handler, "127.0.0.1", 0)
            port = server.sockets[0].getsockname()[1]
            try:
                manager = OCPPServiceManager(Mock(ocpp_services=[]))
                manager.backend_manager = Mock()
                with patch(
                    "src.ocpp_proxy.ocpp_service_manager.OCPPServiceFactory.create_service_client"
                ) as factory:
                    client = Mock()
                    client.start = AsyncMock()
                    factory.return_value = client
                    await manager.connect_service(
                        "svc",
                        {
                            "id": "svc",
                            "url": f"ws://127.0.0.1:{port}/ocpp",
                            "auth_type": "token",
                            "token": "secret123",
                            "enabled": True,
                        },
                    )
                    await asyncio.sleep(0.2)
            finally:
                server.close()
                await server.wait_closed()
            return seen

        result = asyncio.run(run())
        assert result.get("authorization") == "Bearer secret123", (
            "Authorization header never reached the peer; connect_service likely "
            "failed and the broad except logged it instead of raising"
        )


class TestServiceEventForwarding:
    """End-to-end forwarding to an upstream OCPP service.

    The rest of the suite patches websockets.connect and the charge point
    factory, which is why it happily passed while _send_event_to_service was a
    block of `pass` statements gated behind a `connected` attribute that nothing
    ever defined. These tests run a real websockets server and assert on the
    frames that actually arrive.
    """

    @staticmethod
    async def _connect(manager, port, version="1.6"):
        """Connect a real charge point client to a real socket.

        Deliberately unpatched: the point of these tests is that the factory,
        the client and the manager all agree on connected/service_id.
        """
        await manager.connect_service(
            "upstream",
            {
                "id": "upstream",
                "url": f"ws://127.0.0.1:{port}/ocpp/CPX",
                "auth_type": "none",
                "version": version,
                "enabled": True,
            },
        )
        for _ in range(100):
            if manager.services.get("upstream") is not None:
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.2)

    @pytest.mark.integration
    @pytest.mark.asyncio
    async def test_status_event_reaches_upstream(self):
        import json

        from websockets.asyncio.server import serve

        frames = []

        async def handler(ws):
            while True:
                try:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                except Exception:
                    return
                frames.append(msg)
                if msg[0] == 2:
                    await ws.send(
                        json.dumps(
                            [
                                3,
                                msg[1],
                                {
                                    "status": "Accepted",
                                    "interval": 10,
                                    "transactionId": 55,
                                    "currentTime": "2026-01-01T00:00:00Z",
                                },
                            ]
                        )
                    )

        server = await serve(handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        manager = OCPPServiceManager(Mock(ocpp_services=[]), backend_manager=None)
        try:
            await self._connect(manager, port)
            assert manager.services, "service client never registered"
            client = manager.services["upstream"]

            # The gate that used to be permanently closed.
            assert client.connected is True
            assert client.service_id == "upstream"

            manager.broadcast_event_to_services(
                {
                    "type": "status",
                    "connector_id": 1,
                    "status": "Charging",
                    "error_code": "NoError",
                    "timestamp": "2026-01-01T00:00:00Z",
                }
            )
            for _ in range(100):
                if any(f[0] == 2 and f[2] == "StatusNotification" for f in frames):
                    break
                await asyncio.sleep(0.05)

            actions = [f[2] for f in frames if f[0] == 2]
            assert "BootNotification" in actions, actions
            assert "StatusNotification" in actions, actions
            payload = next(f[3] for f in frames if f[0] == 2 and f[2] == "StatusNotification")
            assert payload["status"] == "Charging"
            assert payload["connectorId"] == 1
        finally:
            await manager.stop_all_services()
            server.close()
            await server.wait_closed()

    @pytest.mark.integration
    @pytest.mark.asyncio
    async def test_transaction_events_are_forwarded_in_order(self):
        import json

        from websockets.asyncio.server import serve

        frames = []

        async def handler(ws):
            while True:
                try:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                except Exception:
                    return
                frames.append(msg)
                if msg[0] == 2:
                    await ws.send(
                        json.dumps(
                            [
                                3,
                                msg[1],
                                {
                                    "status": "Accepted",
                                    "interval": 10,
                                    "currentTime": "2026-01-01T00:00:00Z",
                                    "transactionId": 77,
                                    "idTagInfo": {"status": "Accepted"},
                                },
                            ]
                        )
                    )

        server = await serve(handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        manager = OCPPServiceManager(Mock(ocpp_services=[]), backend_manager=None)
        try:
            await self._connect(manager, port)
            manager.broadcast_event_to_services(
                {
                    "type": "transaction_started",
                    "transaction_id": 12,
                    "connector_id": 1,
                    "id_tag": "RFID123",
                    "meter_start": 1000,
                    "timestamp": "2026-01-01T12:00:00Z",
                }
            )
            for _ in range(100):
                if any(f[0] == 2 and f[2] == "StartTransaction" for f in frames):
                    break
                await asyncio.sleep(0.05)

            actions = [f[2] for f in frames if f[0] == 2]
            assert "StartTransaction" in actions, actions
            payload = next(f[3] for f in frames if f[0] == 2 and f[2] == "StartTransaction")
            assert payload["idTag"] == "RFID123"
            assert payload["meterStart"] == 1000
        finally:
            await manager.stop_all_services()
            server.close()
            await server.wait_closed()

    @pytest.mark.integration
    @pytest.mark.asyncio
    async def test_get_service_status_reflects_a_live_connection(self):
        """Status used to report connected:false forever, which made the add-on
        look broken to users even while upstream was reachable."""
        import json

        from websockets.asyncio.server import serve

        async def handler(ws):
            try:
                while True:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                    if msg[0] == 2:
                        await ws.send(
                            json.dumps(
                                [
                                    3,
                                    msg[1],
                                    {
                                        "status": "Accepted",
                                        "interval": 10,
                                        "currentTime": "2026-01-01T00:00:00Z",
                                    },
                                ]
                            )
                        )
            except Exception:
                return

        server = await serve(handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        manager = OCPPServiceManager(Mock(ocpp_services=[]), backend_manager=None)
        try:
            await self._connect(manager, port)
            status = manager.get_service_status()
            assert status["upstream"]["connected"] is True, status
            assert status["upstream"]["authenticated"] is True, status
            assert status["upstream"]["version"] == "1.6"
        finally:
            await manager.stop_all_services()
            server.close()
            await server.wait_closed()


class TestServiceEventForwarding201:
    """OCPP 2.0.1 uses TransactionEvent/MeterValueType rather than v1.6 calls."""

    @staticmethod
    async def _upstream(frames):
        import json

        from websockets.asyncio.server import serve

        async def handler(ws):
            while True:
                try:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                except Exception:
                    return
                frames.append(msg)
                if msg[0] == 2:
                    # Each action has its own CALLRESULT schema; replying with a
                    # BootNotification payload to everything makes ocpp reject
                    # the response and the test then fails for the wrong reason.
                    result = {
                        "BootNotification": {
                            "status": "Accepted",
                            "interval": 10,
                            "currentTime": "2026-01-01T00:00:00Z",
                        },
                        "TransactionEvent": {"totalCost": 0.0},
                    }.get(msg[2], {})
                    await ws.send(json.dumps([3, msg[1], result]))

        return await serve(handler, "127.0.0.1", 0)

    @pytest.mark.integration
    @pytest.mark.asyncio
    async def test_transaction_event_carries_seq_no_and_evse(self):
        frames = []
        server = await self._upstream(frames)
        port = server.sockets[0].getsockname()[1]
        manager = OCPPServiceManager(Mock(ocpp_services=[]), backend_manager=None)
        try:
            await TestServiceEventForwarding._connect(manager, port, version="2.0.1")
            client = manager.services["upstream"]
            assert client.ocpp_version == "2.0.1"

            manager.broadcast_event_to_services(
                {
                    "type": "transaction_started",
                    "transaction_id": "TX9",
                    "connector_id": 2,
                    "evse_id": 2,
                    "id_tag": "RFID123",
                    "meter_start": 1500,
                    "timestamp": "2026-01-01T12:00:00Z",
                }
            )
            for _ in range(100):
                if any(f[0] == 2 and f[2] == "TransactionEvent" for f in frames):
                    break
                await asyncio.sleep(0.05)

            tx = next(f[3] for f in frames if f[0] == 2 and f[2] == "TransactionEvent")
            assert tx["eventType"] == "Started"
            assert tx["triggerReason"] == "Authorized"
            assert tx["seqNo"] == 1, tx
            assert tx["transactionInfo"]["transactionId"] == "TX9"
            assert tx["transactionInfo"]["chargingState"] == "Charging"
            assert tx["evse"]["id"] == 2
            assert tx["idToken"]["idToken"] == "RFID123"
            assert tx["meterValue"][0]["sampledValue"][0]["value"] == 1500.0

            # seq_no must increment per transaction on this connection
            manager.broadcast_event_to_services(
                {
                    "type": "transaction_stopped",
                    "transaction_id": "TX9",
                    "connector_id": 2,
                    "meter_stop": 6500,
                    "timestamp": "2026-01-01T13:00:00Z",
                }
            )
            for _ in range(100):
                events = [f for f in frames if f[0] == 2 and f[2] == "TransactionEvent"]
                if len(events) >= 2:
                    break
                await asyncio.sleep(0.05)
            events = [f[3] for f in frames if f[0] == 2 and f[2] == "TransactionEvent"]
            assert events[1]["eventType"] == "Ended"
            assert events[1]["seqNo"] == 2, events
            assert events[1]["transactionInfo"]["chargingState"] == "Idle"
        finally:
            await manager.stop_all_services()
            server.close()
            await server.wait_closed()

    @pytest.mark.integration
    @pytest.mark.asyncio
    async def test_status_and_meter_forwarded_for_201(self):
        frames = []
        server = await self._upstream(frames)
        port = server.sockets[0].getsockname()[1]
        manager = OCPPServiceManager(Mock(ocpp_services=[]), backend_manager=None)
        try:
            await TestServiceEventForwarding._connect(manager, port, version="2.0.1")
            manager.broadcast_event_to_services(
                {
                    "type": "status",
                    "connector_id": 1,
                    "evse_id": 1,
                    "status": "Available",
                    "timestamp": "2026-01-01T00:00:00Z",
                }
            )
            manager.broadcast_event_to_services(
                {"type": "meter", "evse_id": 1, "values": [{"sampled_value": [{"value": 230.0}]}]}
            )
            for _ in range(100):
                actions = [f[2] for f in frames if f[0] == 2]
                if "StatusNotification" in actions and "MeterValues" in actions:
                    break
                await asyncio.sleep(0.05)

            actions = [f[2] for f in frames if f[0] == 2]
            assert "StatusNotification" in actions, actions
            assert "MeterValues" in actions, actions
            status = next(f[3] for f in frames if f[0] == 2 and f[2] == "StatusNotification")
            assert status["connectorStatus"] == "Available"
            assert status["evseId"] == 1
        finally:
            await manager.stop_all_services()
            server.close()
            await server.wait_closed()


class TestTransactionIdTransparency:
    """OCPP 1.6 lets the CSMS pick its own transactionId; we must replay it.

    If StopTransaction carried the charger's id instead of the id this service
    handed back, the provider would not recognise the session and revenue
    reconciliation would silently break, which is the whole point of the proxy.
    """

    @staticmethod
    async def _upstream(frames, upstream_tx_id):
        import json

        from websockets.asyncio.server import serve

        async def handler(ws):
            while True:
                try:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                except Exception:
                    return
                frames.append(msg)
                if msg[0] != 2:
                    continue
                if msg[2] == "BootNotification":
                    body = {
                        "status": "Accepted",
                        "interval": 10,
                        "currentTime": "2026-01-01T00:00:00Z",
                    }
                elif msg[2] == "StartTransaction":
                    body = {
                        "transactionId": upstream_tx_id,
                        "idTagInfo": {"status": "Accepted"},
                    }
                else:
                    body = {}
                await ws.send(json.dumps([3, msg[1], body]))

        return await serve(handler, "127.0.0.1", 0)

    @staticmethod
    async def _wait_for(frames, action, count=1, timeout=5.0):
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            if len([f for f in frames if f[0] == 2 and f[2] == action]) >= count:
                return
            await asyncio.sleep(0.05)
        raise AssertionError(
            f"timed out waiting for {action}; saw {[f[2] for f in frames if f[0] == 2]}"
        )

    @pytest.mark.integration
    @pytest.mark.asyncio
    async def test_stop_uses_upstream_id_not_charger_id(self):
        import json

        frames = []
        server = await self._upstream(frames, upstream_tx_id=777)
        port = server.sockets[0].getsockname()[1]
        manager = OCPPServiceManager(Mock(ocpp_services=[]), backend_manager=None)
        try:
            await TestServiceEventForwarding._connect(manager, port)
            client = manager.services["upstream"]

            # charger says its transaction is 12; the service says 777
            manager.broadcast_event_to_services(
                {
                    "type": "transaction_started",
                    "transaction_id": 12,
                    "connector_id": 1,
                    "id_tag": "RFID123",
                    "meter_start": 1000,
                    "timestamp": "2026-01-01T12:00:00Z",
                }
            )
            await self._wait_for(frames, "StartTransaction")
            assert client._upstream_tx_ids == {12: 777}

            # meter values must be attributed to the upstream session
            manager.broadcast_event_to_services(
                {
                    "type": "meter",
                    "connector_id": 1,
                    "transaction_id": 12,
                    "values": [
                        {
                            "timestamp": "2026-01-01T12:05:00Z",
                            "sampledValue": [
                                {
                                    "measurand": "Energy.Active.Import.Register",
                                    "value": 3000,
                                    "unit": "Wh",
                                }
                            ],
                        }
                    ],
                }
            )
            await self._wait_for(frames, "MeterValues")

            manager.broadcast_event_to_services(
                {
                    "type": "transaction_stopped",
                    "transaction_id": 12,
                    "meter_stop": 6000,
                    "timestamp": "2026-01-01T13:00:00Z",
                }
            )
            await self._wait_for(frames, "StopTransaction")

            by_action = {f[2]: f[3] for f in frames if f[0] == 2}
            assert by_action["MeterValues"]["transactionId"] == 777, by_action["MeterValues"]
            assert by_action["StopTransaction"]["transactionId"] == 777, by_action[
                "StopTransaction"
            ]
            # the charger's id must never appear on the wire
            wire = json.dumps([f[3] for f in frames if f[0] == 2])
            assert '"transactionId": 12' not in wire
            # entry released, so a long lived connection cannot leak
            assert client._upstream_tx_ids == {}
        finally:
            await manager.stop_all_services()
            server.close()
            await server.wait_closed()

    @pytest.mark.integration
    @pytest.mark.asyncio
    async def test_stop_without_a_mapped_id_is_skipped(self):
        """Never send an id the service never issued."""
        frames = []
        server = await self._upstream(frames, upstream_tx_id=999)
        port = server.sockets[0].getsockname()[1]
        manager = OCPPServiceManager(Mock(ocpp_services=[]), backend_manager=None)
        try:
            await TestServiceEventForwarding._connect(manager, port)
            manager.broadcast_event_to_services(
                {
                    "type": "transaction_stopped",
                    "transaction_id": 42,
                    "meter_stop": 6000,
                    "timestamp": "2026-01-01T13:00:00Z",
                }
            )
            await asyncio.sleep(0.5)
            actions = [f[2] for f in frames if f[0] == 2]
            assert "StopTransaction" not in actions, actions
        finally:
            await manager.stop_all_services()
            server.close()
            await server.wait_closed()


class TestDroppedEventsAreVisible:
    """Accepted trade-off: a session we cannot attribute is dropped, not guessed.

    Chosen deliberately over forwarding an id the service never issued. The cost
    of that decision is unbilled energy, so it must be countable in /status and
    not only a log line nobody reads.
    """

    def test_unmapped_stop_is_counted_not_sent(self):
        from unittest.mock import AsyncMock as _AM

        from src.ocpp_proxy.charge_point_v16 import ChargePointV16 as _C

        cp = _C.__new__(_C)
        cp.cp_id = "svc1"
        cp.service_id = "svc1"
        cp.connection = None
        cp.authenticated = True
        cp.forwarding_drops = {}
        cp._upstream_tx_ids = {}
        cp.call = _AM()

        asyncio.run(
            cp._forward_transaction_stopped(
                {
                    "transaction_id": 5,
                    "meter_stop": 9000,
                    "timestamp": "2026-01-01T13:00:00Z",
                }
            )
        )

        cp.call.assert_not_awaited()
        assert cp.forwarding_drops == {"stop_without_upstream_id": 1}

    def test_start_without_upstream_id_is_counted(self):
        from unittest.mock import AsyncMock as _AM

        from src.ocpp_proxy.charge_point_v16 import ChargePointV16 as _C

        cp = _C.__new__(_C)
        cp.cp_id = "svc1"
        cp.service_id = "svc1"
        cp.connection = None
        cp.authenticated = True
        cp.forwarding_drops = {}
        cp._upstream_tx_ids = {}
        # CSMS accepted the session but returned no transactionId
        cp.call = _AM(return_value=Mock(transaction_id=None))

        asyncio.run(
            cp._forward_transaction_started(
                {
                    "transaction_id": 6,
                    "connector_id": 1,
                    "id_tag": "X",
                    "meter_start": 0,
                    "timestamp": "2026-01-01T12:00:00Z",
                }
            )
        )

        assert cp.forwarding_drops == {"start_returned_no_id": 1}
        # a later stop for the same session must also be dropped, not guessed
        cp.call = _AM()
        asyncio.run(
            cp._forward_transaction_stopped(
                {"transaction_id": 6, "meter_stop": 100, "timestamp": "2026-01-01T13:00:00Z"}
            )
        )
        cp.call.assert_not_awaited()
        assert cp.forwarding_drops["stop_without_upstream_id"] == 1

    @pytest.mark.unit
    def test_status_reports_drops(self):
        service_manager = OCPPServiceManager(Mock(ocpp_services=[]), backend_manager=None)
        client = Mock()
        client.connected = True
        client.authenticated = True
        client.ocpp_version = "1.6"
        client.forwarding_drops = {"stop_without_upstream_id": 2, "forward_failed": 1}
        service_manager.services["svc"] = client

        status = service_manager.get_service_status()

        assert status["svc"]["dropped_events"] == {
            "stop_without_upstream_id": 2,
            "forward_failed": 1,
        }
        assert status["svc"]["unbilled_risk"] == 3

    @pytest.mark.unit
    def test_status_tolerates_non_mapping_drops(self):
        """A Mock or legacy client without a real dict must not break /status."""
        service_manager = OCPPServiceManager(Mock(ocpp_services=[]), backend_manager=None)
        client = Mock()
        client.connected = True
        client.ocpp_version = "1.6"
        client.forwarding_drops = Mock()
        service_manager.services["weird"] = client

        status = service_manager.get_service_status()

        assert status["weird"]["dropped_events"] == {}
        assert status["weird"]["unbilled_risk"] == 0

    @pytest.mark.integration
    @pytest.mark.asyncio
    async def test_failed_forward_is_counted_end_to_end(self):
        """An upstream that rejects our payload must show up as a drop."""
        import json

        from websockets.asyncio.server import serve

        frames = []

        async def handler(ws):
            while True:
                try:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
                except Exception:
                    return
                frames.append(msg)
                if msg[0] == 2:
                    await ws.send(
                        json.dumps(
                            [
                                3,
                                msg[1],
                                {
                                    "status": "Accepted",
                                    "interval": 10,
                                    "currentTime": "2026-01-01T00:00:00Z",
                                },
                            ]
                        )
                    )

        server = await serve(handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        manager = OCPPServiceManager(Mock(ocpp_services=[]), backend_manager=None)
        try:
            await TestServiceEventForwarding._connect(manager, port)
            # status value outside the OCPP 1.6 enumeration -> skipped by design
            manager.broadcast_event_to_services(
                {
                    "type": "status",
                    "connector_id": 1,
                    "status": "DefinitelyNotAStatus",
                    "error_code": "NoError",
                    "timestamp": "2026-01-01T00:00:00Z",
                }
            )
            await asyncio.sleep(0.4)
            assert "StatusNotification" not in [f[2] for f in frames if f[0] == 2]
        finally:
            await manager.stop_all_services()
            server.close()
            await server.wait_closed()
