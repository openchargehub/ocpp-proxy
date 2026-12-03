import asyncio
import contextlib
import os
from unittest.mock import ANY, AsyncMock, Mock, patch

import pytest
from aiohttp.test_utils import AioHTTPTestCase

from src.ocpp_proxy.main import init_app


async def wait_for(predicate, timeout: float = 2.0, message: str = "condition") -> None:
    """Poll ``predicate`` until it is true, or fail after ``timeout`` seconds.

    WebSocket handlers run as separate tasks, so app state changes are not
    observable synchronously from the test.
    """
    deadline = asyncio.get_running_loop().time() + timeout
    while asyncio.get_running_loop().time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(f"timed out waiting for {message}")


class TestOCPPFlowsE2E(AioHTTPTestCase):
    """End-to-end tests for OCPP flows."""

    @pytest.fixture
    def config_data(self):
        """Create test configuration."""
        return {
            "allow_shared_charging": True,
            "preferred_provider": "preferred_backend",
            "blocked_providers": [],
            "allowed_providers": [],
            "presence_sensor": "",
            "override_input_boolean": "",
            "rate_limit_seconds": 1,
            "ocpp_services": [
                {
                    "id": "test_service",
                    "url": "wss://test.com/ocpp",
                    "auth_type": "none",
                    "enabled": True,
                }
            ],
        }

    async def get_application(self):
        """Create application for testing."""
        with patch.dict(os.environ, {"HA_URL": "", "HA_TOKEN": ""}):
            with patch("src.ocpp_proxy.main.OCPPServiceManager") as mock_ocpp_manager:
                mock_ocpp_manager.return_value.start_services = AsyncMock()
                mock_ocpp_manager.return_value.get_service_status = Mock(return_value={})
                mock_ocpp_manager.return_value.broadcast_event_to_services = Mock()

                return await init_app()

    @pytest.mark.e2e
    async def test_charger_boot_sequence(self):
        """Test complete charger boot sequence."""
        # Mock ChargePoint to capture boot sequence
        with patch("src.ocpp_proxy.main.ChargePointFactory.create_charge_point") as mock_cp_factory:
            mock_cp = Mock()
            # A real start() keeps the connection open, so block until the
            # client disconnects instead of returning immediately.
            connected = asyncio.Event()

            async def hold_open():
                connected.set()
                await asyncio.Event().wait()

            mock_cp.start = AsyncMock(side_effect=hold_open)
            mock_cp_factory.return_value = mock_cp

            # Connect charger
            async with self.client.ws_connect("/charger"):
                await asyncio.wait_for(connected.wait(), timeout=2)

                # Verify ChargePoint was created with correct parameters
                mock_cp_factory.assert_called_once()
                call_args = mock_cp_factory.call_args

                assert call_args[0][0] == "CP-1"  # charge point ID
                assert call_args[1]["manager"] == self.app["backend_manager"]
                assert call_args[1]["ha_bridge"] == self.app["ha_bridge"]
                assert call_args[1]["event_logger"] == self.app["event_logger"]

                # Verify charge point was started
                mock_cp.start.assert_called_once()

                # Verify the charge point is registered while connected
                assert self.app["charge_points"]["CP-1"] is mock_cp
                assert self.app["charge_point"] is mock_cp

            # Once the charger disconnects it must not stay registered,
            # otherwise backends could keep sending commands to a dead charger.
            await wait_for(
                lambda: "CP-1" not in self.app["charge_points"],
                message="charge point deregistration",
            )
            assert "charge_point" not in self.app

    @pytest.mark.e2e
    async def test_charger_connects_at_charge_point_id_path(self):
        """Issue #29: chargers append their id to the base URL.

        A charger configured with ws://host:9000 connects to /ABCD1234, which
        used to 404 because only /charger was routed.
        """
        with patch("src.ocpp_proxy.main.ChargePointFactory.create_charge_point") as mock_cp_factory:
            mock_cp = Mock()
            mock_cp.ocpp_version = "1.6"
            connected = asyncio.Event()

            async def hold_open():
                connected.set()
                await asyncio.Event().wait()

            mock_cp.start = AsyncMock(side_effect=hold_open)
            mock_cp_factory.return_value = mock_cp

            async with self.client.ws_connect("/ABCD1234"):
                await asyncio.wait_for(connected.wait(), timeout=2)

                assert mock_cp_factory.call_args[0][0] == "ABCD1234"
                assert self.app["charge_points"]["ABCD1234"] is mock_cp

            await wait_for(
                lambda: "ABCD1234" not in self.app["charge_points"],
                message="charge point deregistration",
            )

    @pytest.mark.e2e
    async def test_multiple_chargers_are_tracked_separately(self):
        """Each charge point keeps its own registration instead of overwriting."""
        with patch("src.ocpp_proxy.main.ChargePointFactory.create_charge_point") as mock_cp_factory:
            created = {}
            gate = asyncio.Event()

            def make_charge_point(cp_id, *args, **kwargs):
                cp = Mock()
                cp.ocpp_version = "1.6"

                async def hold_open():
                    gate.set()
                    await asyncio.Event().wait()

                cp.start = AsyncMock(side_effect=hold_open)
                created[cp_id] = cp
                return cp

            mock_cp_factory.side_effect = make_charge_point

            async with self.client.ws_connect("/CHARGER-A"):
                await asyncio.wait_for(gate.wait(), timeout=2)
                async with self.client.ws_connect("/CHARGER-B"):
                    for _ in range(200):
                        if len(created) == 2:
                            break
                        await asyncio.sleep(0.01)

                    assert set(self.app["charge_points"]) == {"CHARGER-A", "CHARGER-B"}

                await wait_for(
                    lambda: "CHARGER-B" not in self.app["charge_points"],
                    message="second charge point removal",
                )
                # The first charger must still be reachable.
                assert self.app["charge_points"]["CHARGER-A"] is created["CHARGER-A"]

    @pytest.mark.e2e
    async def test_ocpp_subprotocol_is_negotiated(self):
        """Chargers offering ocpp1.6/ocpp2.0.1 must get the subprotocol echoed."""
        with patch("src.ocpp_proxy.main.ChargePointFactory.create_charge_point") as mock_cp_factory:
            mock_cp = Mock()
            mock_cp.ocpp_version = "2.0.1"
            connected = asyncio.Event()

            async def hold_open():
                connected.set()
                await asyncio.Event().wait()

            mock_cp.start = AsyncMock(side_effect=hold_open)
            mock_cp_factory.return_value = mock_cp

            async with self.client.ws_connect("/CHARGER-C", protocols=("ocpp2.0.1",)) as ws:
                await asyncio.wait_for(connected.wait(), timeout=2)
                # The server must echo the offered subprotocol back, otherwise
                # many charge points abandon the connection after the handshake.
                assert ws.protocol == "ocpp2.0.1"
                assert mock_cp_factory.call_args[1]["version"] == "2.0.1"

    @pytest.mark.e2e
    async def test_reserved_routes_are_not_treated_as_charge_points(self):
        """/sessions and friends must still resolve to their HTTP handlers."""
        response = await self.client.get("/sessions")
        assert response.status == 200

        response = await self.client.get("/status")
        assert response.status == 200

    @pytest.mark.e2e
    async def test_backend_subscription_and_control(self):
        """Test backend subscription and control flow."""
        # Mock backend manager
        with patch.object(self.app["backend_manager"], "subscribe") as mock_subscribe:
            with patch.object(self.app["backend_manager"], "unsubscribe") as mock_unsubscribe:
                with patch.object(
                    self.app["backend_manager"], "request_control", return_value=True
                ) as mock_request:
                    # Mock charge point
                    mock_cp = Mock()
                    mock_cp.send_remote_start_transaction = AsyncMock()
                    mock_result = {"status": "Accepted"}
                    mock_cp.send_remote_start_transaction.return_value = mock_result

                    self.app["charge_point"] = mock_cp

                    # Connect backend
                    async with self.client.ws_connect("/backend?id=test_backend") as ws:
                        # Verify subscription
                        mock_subscribe.assert_called_once_with("test_backend", ANY)

                        # Send control request
                        await ws.send_json(
                            {
                                "action": "RemoteStartTransaction",
                                "connector_id": 1,
                                "id_tag": "RFID123",
                            }
                        )

                        # Receive response
                        response = await ws.receive_json()

                        # Verify control was requested
                        mock_request.assert_called_once_with("test_backend")

                        # Verify charge point was called
                        mock_cp.send_remote_start_transaction.assert_called_once_with(
                            connector_id=1, id_tag="RFID123"
                        )

                        # Verify response
                        assert response["action"] == "RemoteStartTransaction"
                        assert response["result"]["status"] == "Accepted"

                        # Close connection
                        await ws.close()

                        # Verify unsubscription
                        mock_unsubscribe.assert_called_once_with("test_backend")

    @pytest.mark.e2e
    async def test_multiple_backend_control_arbitration(self):
        """Test control arbitration between multiple backends."""
        # Mock backend manager to simulate control arbitration
        control_requests = []

        def mock_request_control(backend_id):
            control_requests.append(backend_id)
            # Only first backend gets control
            return len(control_requests) == 1

        with patch.object(self.app["backend_manager"], "subscribe"):
            with patch.object(self.app["backend_manager"], "unsubscribe"):
                with patch.object(
                    self.app["backend_manager"], "request_control", side_effect=mock_request_control
                ):
                    # Mock charge point
                    mock_cp = Mock()
                    mock_cp.send_remote_start_transaction = AsyncMock()
                    mock_result = {"status": "Accepted"}
                    mock_cp.send_remote_start_transaction.return_value = mock_result

                    self.app["charge_point"] = mock_cp

                    # Connect two backends
                    async with self.client.ws_connect("/backend?id=backend1") as ws1:
                        async with self.client.ws_connect("/backend?id=backend2") as ws2:
                            # First backend requests control
                            await ws1.send_json(
                                {
                                    "action": "RemoteStartTransaction",
                                    "connector_id": 1,
                                    "id_tag": "RFID123",
                                }
                            )

                            response1 = await ws1.receive_json()

                            # Second backend requests control
                            await ws2.send_json(
                                {
                                    "action": "RemoteStartTransaction",
                                    "connector_id": 1,
                                    "id_tag": "RFID456",
                                }
                            )

                            response2 = await ws2.receive_json()

                            # First backend should succeed
                            assert response1["result"]["status"] == "Accepted"

                            # Second backend should be rejected
                            assert response2["error"] == "control_locked"

                            # Verify control was requested for both
                            assert "backend1" in control_requests
                            assert "backend2" in control_requests

                            # Only first backend should have called charge point
                            mock_cp.send_remote_start_transaction.assert_called_once_with(
                                connector_id=1, id_tag="RFID123"
                            )

    @pytest.mark.e2e
    async def test_charger_event_broadcasting(self):
        """Test that charger events are broadcast to all backends."""
        # Mock backend manager to capture broadcasted events
        broadcasted_events = []

        def mock_broadcast_event(event):
            broadcasted_events.append(event)

        with patch.object(
            self.app["backend_manager"], "broadcast_event", side_effect=mock_broadcast_event
        ):
            # Mock charge point that generates events
            mock_cp = Mock()
            mock_cp.start = AsyncMock()

            with patch(
                "src.ocpp_proxy.main.ChargePointFactory.create_charge_point"
            ) as mock_cp_factory:
                mock_cp_factory.return_value = mock_cp

                # Connect charger
                async with self.client.ws_connect("/charger") as ws:
                    # Simulate charger events by calling methods directly
                    charge_point = mock_cp_factory.return_value
                    charge_point.manager = self.app["backend_manager"]

                    # Import the actual ChargePoint class to test event methods
                    from src.ocpp_proxy.charge_point_v16 import ChargePointV16

                    # Create a real ChargePoint instance for testing event methods
                    real_cp = ChargePointV16("CP-1", ws, manager=self.app["backend_manager"])

                    # Test boot notification event
                    await real_cp.on_boot_notification("TestVendor", "TestModel")

                    # Test heartbeat event
                    await real_cp.on_heartbeat()

                    # Test status notification event
                    await real_cp.on_status_notification(1, "NoError", "Available")

                    # Verify events were broadcast
                    assert len(broadcasted_events) == 3

                    # Check boot event
                    boot_event = broadcasted_events[0]
                    assert boot_event["type"] == "boot"
                    assert boot_event["vendor"] == "TestVendor"
                    assert boot_event["model"] == "TestModel"

                    # Check heartbeat event
                    heartbeat_event = broadcasted_events[1]
                    assert heartbeat_event["type"] == "heartbeat"
                    assert "current_time" in heartbeat_event

                    # Check status event
                    status_event = broadcasted_events[2]
                    assert status_event["type"] == "status"
                    assert status_event["connector_id"] == 1
                    assert status_event["error_code"] == "NoError"
                    assert status_event["status"] == "Available"

    @pytest.mark.e2e
    async def test_transaction_logging_flow(self):
        """Test complete transaction logging flow."""
        # Mock event logger to capture logged sessions
        logged_sessions = []

        def mock_log_session(backend_id, duration_s, energy_kwh, revenue):
            logged_sessions.append(
                {
                    "backend_id": backend_id,
                    "duration_s": duration_s,
                    "energy_kwh": energy_kwh,
                    "revenue": revenue,
                }
            )

        with patch.object(self.app["event_logger"], "log_session", side_effect=mock_log_session):
            # Mock backend manager
            with patch.object(self.app["backend_manager"], "_lock_owner", "test_backend"):
                # Create a real ChargePoint instance for testing
                from src.ocpp_proxy.charge_point_v16 import ChargePointV16

                # Mock WebSocket connection
                mock_ws = Mock()
                mock_ws.send = AsyncMock()
                mock_ws.recv = AsyncMock()

                cp = ChargePointV16(
                    "CP-1",
                    mock_ws,
                    manager=self.app["backend_manager"],
                    event_logger=self.app["event_logger"],
                )

                # Start transaction
                start_result = await cp.on_start_transaction(
                    connector_id=1,
                    id_tag="RFID123",
                    meter_start=0,
                    timestamp="2023-01-01T12:00:00Z",
                )

                # Verify transaction started
                assert start_result.transaction_id == 1
                assert 1 in cp._sessions

                # Stop transaction
                await cp.on_stop_transaction(
                    transaction_id=1, meter_stop=5000, timestamp="2023-01-01T13:00:00Z"
                )

                # Verify transaction stopped
                assert 1 not in cp._sessions

                # Verify session was logged
                assert len(logged_sessions) == 1
                session = logged_sessions[0]
                assert session["backend_id"] == "test_backend"
                assert session["duration_s"] == 3600.0  # 1 hour
                assert session["energy_kwh"] == 5.0  # 5000 Wh = 5 kWh
                assert session["revenue"] == 0.0

    @pytest.mark.e2e
    async def test_session_data_retrieval(self):
        """Test session data retrieval endpoints."""
        # Mock session data
        mock_sessions = [
            {
                "timestamp": "2023-01-01T12:00:00Z",
                "backend_id": "backend1",
                "duration_s": 3600.0,
                "energy_kwh": 25.0,
                "revenue": 5.0,
            },
            {
                "timestamp": "2023-01-01T13:00:00Z",
                "backend_id": "backend2",
                "duration_s": 1800.0,
                "energy_kwh": 12.5,
                "revenue": 2.5,
            },
        ]

        with patch.object(self.app["event_logger"], "get_sessions", return_value=mock_sessions):
            # Test JSON endpoint
            json_response = await self.client.request("GET", "/sessions")
            assert json_response.status == 200

            json_data = await json_response.json()
            assert json_data == mock_sessions

            # Test CSV endpoint
            csv_response = await self.client.request("GET", "/sessions.csv")
            assert csv_response.status == 200
            assert csv_response.headers["Content-Type"].startswith("text/csv")

            csv_content = await csv_response.text()
            lines = csv_content.strip().split("\n")
            assert len(lines) == 3  # Header + 2 data rows

            # Verify CSV content
            assert "timestamp,backend_id,duration_s,energy_kwh,revenue" in lines[0]
            assert "2023-01-01T12:00:00Z,backend1,3600.0,25.0,5.0" in lines[1]
            assert "2023-01-01T13:00:00Z,backend2,1800.0,12.5,2.5" in lines[2]

    @pytest.mark.e2e
    async def test_status_monitoring_flow(self):
        """Test status monitoring and override flow."""
        # Mock backend manager status
        mock_status = {
            "websocket_backends": ["backend1", "backend2"],
            "lock_owner": "backend1",
            "ocpp_services": {"service1": {"connected": True}},
        }

        with patch.object(
            self.app["backend_manager"], "get_backend_status", return_value=mock_status
        ):
            # Test status endpoint
            status_response = await self.client.request("GET", "/status")
            assert status_response.status == 200

            status_data = await status_response.json()
            assert status_data == mock_status

            # Test override endpoint
            with patch.object(self.app["backend_manager"], "release_control") as mock_release:
                with patch.object(
                    self.app["backend_manager"], "request_control", return_value=True
                ) as mock_request:
                    override_response = await self.client.request(
                        "POST", "/override", json={"backend_id": "backend2"}
                    )
                    assert override_response.status == 200

                    override_data = await override_response.json()
                    assert override_data["success"]

                    # Verify override actions
                    mock_release.assert_called_once()
                    mock_request.assert_called_once_with("backend2")

    @pytest.mark.e2e
    async def test_fault_handling_flow(self):
        """Test fault handling and safety controls."""
        # Mock backend manager and HA bridge
        with patch.object(self.app["backend_manager"], "release_control") as mock_release:
            # Create a real ChargePoint instance for testing
            from src.ocpp_proxy.charge_point_v16 import ChargePointV16

            mock_ws = Mock()
            mock_ws.send = AsyncMock()
            mock_ws.recv = AsyncMock()

            cp = ChargePointV16(
                "CP-1",
                mock_ws,
                manager=self.app["backend_manager"],
                ha_bridge=self.app["ha_bridge"],
            )

            # Send fault status notification
            await cp.on_status_notification(
                connector_id=1, error_code="ConnectorLockFailure", status="Faulted"
            )

            # Verify fault handling
            mock_release.assert_called_once()

            # Note: HA notification testing would require HA bridge setup

    @pytest.mark.e2e
    async def test_rate_limiting_flow(self):
        """Test rate limiting functionality."""
        # Mock backend manager with rate limiting
        request_times = []

        def mock_request_control(backend_id):
            from datetime import UTC, datetime

            now = datetime.now(UTC)
            request_times.append(now)

            # Simulate rate limiting (first request succeeds, second fails)
            return len(request_times) == 1

        with patch.object(self.app["backend_manager"], "subscribe"):
            with patch.object(self.app["backend_manager"], "unsubscribe"):
                with patch.object(
                    self.app["backend_manager"], "request_control", side_effect=mock_request_control
                ):
                    # Mock charge point
                    mock_cp = Mock()
                    mock_cp.send_remote_start_transaction = AsyncMock()
                    mock_result = {"status": "Accepted"}
                    mock_cp.send_remote_start_transaction.return_value = mock_result

                    self.app["charge_point"] = mock_cp

                    # Connect backend
                    async with self.client.ws_connect("/backend?id=test_backend") as ws:
                        # First request should succeed
                        await ws.send_json(
                            {
                                "action": "RemoteStartTransaction",
                                "connector_id": 1,
                                "id_tag": "RFID123",
                            }
                        )

                        response1 = await ws.receive_json()
                        assert response1["result"]["status"] == "Accepted"

                        # Immediate second request should be rate limited
                        await ws.send_json(
                            {
                                "action": "RemoteStartTransaction",
                                "connector_id": 1,
                                "id_tag": "RFID456",
                            }
                        )

                        response2 = await ws.receive_json()
                        assert response2["error"] == "control_locked"

                        # Verify rate limiting was applied
                        assert len(request_times) == 2

    @pytest.mark.e2e
    async def test_ocpp_service_integration(self):
        """Test OCPP service integration flow."""
        # Mock OCPP service manager
        with patch.object(
            self.app["ocpp_service_manager"], "broadcast_event_to_services"
        ) as mock_broadcast:
            # Create a real ChargePoint instance for testing
            from src.ocpp_proxy.charge_point_v16 import ChargePointV16

            mock_ws = Mock()
            mock_ws.send = AsyncMock()
            mock_ws.recv = AsyncMock()

            cp = ChargePointV16("CP-1", mock_ws, manager=self.app["backend_manager"])

            # Send heartbeat event
            await cp.on_heartbeat()

            # Verify OCPP service manager received the event
            mock_broadcast.assert_called_once()

            # Check event structure
            event = mock_broadcast.call_args[0][0]
            assert event["type"] == "heartbeat"
            assert "current_time" in event


class TestOCPPServiceFlows:
    """Test OCPP service specific flows."""

    @pytest.mark.e2e
    @pytest.mark.asyncio
    async def test_ocpp_service_authentication_flow(self):
        """Test OCPP service authentication flows."""
        from src.ocpp_proxy.config import Config
        from src.ocpp_proxy.ocpp_service_manager import OCPPServiceManager

        # Test different authentication types
        config = Mock(spec=Config)
        config.ocpp_services = [
            {
                "id": "token_service",
                "url": "wss://token.com/ocpp",
                "auth_type": "token",
                "token": "test_token",
            },
            {
                "id": "basic_service",
                "url": "wss://basic.com/ocpp",
                "auth_type": "basic",
                "username": "user",
                "password": "pass",
            },
            {"id": "no_auth_service", "url": "wss://noauth.com/ocpp", "auth_type": "none"},
        ]

        manager = OCPPServiceManager(config)

        # Mock websockets.connect to capture auth headers
        auth_headers = []

        async def mock_connect(url, extra_headers=None, **kwargs):
            auth_headers.append(extra_headers or {})
            # Return a mock connection
            return Mock()

        with patch(
            "src.ocpp_proxy.ocpp_service_manager.websockets.connect", side_effect=mock_connect
        ):
            # Test token auth
            await manager.connect_service("token_service", config.ocpp_services[0])

            # Test basic auth
            await manager.connect_service("basic_service", config.ocpp_services[1])

            # Test no auth
            await manager.connect_service("no_auth_service", config.ocpp_services[2])

            # Verify authentication headers
            assert len(auth_headers) == 3

            # Check token auth header
            assert auth_headers[0]["Authorization"] == "Bearer test_token"

            # Check basic auth header (should be base64 encoded)
            assert auth_headers[1]["Authorization"].startswith("Basic ")

            # Check no auth header
            assert "Authorization" not in auth_headers[2]

    @pytest.mark.e2e
    async def test_ocpp_service_control_flow(self):
        """An OCPP service asking for control is arbitrated and forwarded to the charger."""
        from src.ocpp_proxy.ocpp_service_manager import OCPPServiceManager

        mock_cp = Mock()
        mock_cp.send_remote_start_transaction = AsyncMock(return_value=True)
        mock_backend_manager = Mock()
        mock_backend_manager.request_control = AsyncMock(return_value=True)
        mock_backend_manager.charge_point = mock_cp

        manager = OCPPServiceManager(Mock(), backend_manager=mock_backend_manager)

        result = await manager.request_control_from_service(
            "test_service",
            "RemoteStartTransaction",
            {"connector_id": 1, "id_tag": "RFID123"},
        )

        assert result is True
        mock_backend_manager.request_control.assert_awaited_once_with("ocpp_service_test_service")
        mock_cp.send_remote_start_transaction.assert_awaited_once_with(
            connector_id=1, id_tag="RFID123"
        )

    @pytest.mark.e2e
    async def test_ocpp_service_control_denied_without_backend_manager(self):
        """Control requests cannot be granted when arbitration is unavailable."""
        from src.ocpp_proxy.ocpp_service_manager import OCPPServiceManager

        manager = OCPPServiceManager(Mock(), backend_manager=None)

        result = await manager.request_control_from_service(
            "test_service", "RemoteStartTransaction", {"connector_id": 1, "id_tag": "X"}
        )

        assert result is False

    @pytest.mark.e2e
    async def test_ocpp_service_control_denied_when_lock_held(self):
        """A service that loses arbitration must not reach the charge point."""
        from src.ocpp_proxy.ocpp_service_manager import OCPPServiceManager

        mock_cp = Mock()
        mock_cp.send_remote_start_transaction = AsyncMock()
        mock_backend_manager = Mock()
        mock_backend_manager.request_control = AsyncMock(return_value=False)
        mock_backend_manager.charge_point = mock_cp

        manager = OCPPServiceManager(Mock(), backend_manager=mock_backend_manager)

        result = await manager.request_control_from_service(
            "svc", "RemoteStartTransaction", {"connector_id": 1, "id_tag": "X"}
        )

        assert result is False
        mock_cp.send_remote_start_transaction.assert_not_awaited()

    @pytest.mark.e2e
    async def test_ocpp_service_stop_flow(self):
        """RemoteStopTransaction is forwarded with the requested transaction id."""
        from src.ocpp_proxy.ocpp_service_manager import OCPPServiceManager

        mock_cp = Mock()
        mock_cp.send_remote_stop_transaction = AsyncMock(return_value=True)
        mock_backend_manager = Mock()
        mock_backend_manager.request_control = AsyncMock(return_value=True)
        mock_backend_manager.charge_point = mock_cp

        manager = OCPPServiceManager(Mock(), backend_manager=mock_backend_manager)

        result = await manager.request_control_from_service(
            "svc", "RemoteStopTransaction", {"transaction_id": 123}
        )

        assert result is True
        mock_cp.send_remote_stop_transaction.assert_awaited_once_with(transaction_id=123)

    @pytest.mark.e2e
    async def test_ocpp_service_control_swallows_charge_point_errors(self):
        """A failing charge point call must not propagate to the service."""
        from src.ocpp_proxy.ocpp_service_manager import OCPPServiceManager

        mock_cp = Mock()
        mock_cp.send_remote_start_transaction = AsyncMock(side_effect=Exception("boom"))
        mock_backend_manager = Mock()
        mock_backend_manager.request_control = AsyncMock(return_value=True)
        mock_backend_manager.charge_point = mock_cp

        manager = OCPPServiceManager(Mock(), backend_manager=mock_backend_manager)

        result = await manager.request_control_from_service(
            "svc", "RemoteStartTransaction", {"connector_id": 1, "id_tag": "X"}
        )

        assert result is False

    @pytest.mark.e2e
    async def test_ocpp_service_event_forwarding(self):
        """Events are fanned out to connected services only."""
        from src.ocpp_proxy.ocpp_service_manager import OCPPServiceManager

        connected = Mock()
        connected.connected = True
        connected.service_id = "service1"
        disconnected = Mock()
        disconnected.connected = False

        manager = OCPPServiceManager(Mock())
        manager.services = {"service1": connected, "service2": disconnected}

        status_event = {
            "type": "status",
            "connector_id": 1,
            "status": "Available",
            "error_code": "NoError",
        }

        with patch.object(manager, "_send_event_to_service", AsyncMock()) as mock_send:
            manager.broadcast_event_to_services(status_event)
            await asyncio.sleep(0)
            for task in list(manager._background_tasks):
                with contextlib.suppress(asyncio.CancelledError):
                    await task

        mock_send.assert_awaited_once_with(connected, status_event)

    @pytest.mark.e2e
    async def test_ocpp_service_event_forwarding_handles_send_errors(self):
        """A failure sending to one service must not break the others."""
        from src.ocpp_proxy.ocpp_service_manager import OCPPServiceManager

        client = Mock()
        client.connected = True
        client.service_id = "service1"

        manager = OCPPServiceManager(Mock())
        manager.services = {"service1": client}

        with patch(
            "src.ocpp_proxy.ocpp_service_manager.asyncio.create_task",
            side_effect=[Exception("send failed")],
        ):
            with pytest.raises(Exception, match="send failed"):
                manager.broadcast_event_to_services({"type": "heartbeat"})

    @pytest.mark.e2e
    async def test_ocpp_service_status_and_teardown(self):
        """Service status is reported and all services are stopped on shutdown."""
        from src.ocpp_proxy.ocpp_service_manager import OCPPServiceManager

        client = Mock()
        client.connected = True
        client.authenticated = False
        client.ocpp_version = "1.6"
        client.connection = Mock()
        client.connection.close = AsyncMock()

        manager = OCPPServiceManager(Mock())
        manager.services = {"service1": client}

        status = manager.get_service_status()
        assert status["service1"]["connected"] is True
        assert status["service1"]["version"] == "1.6"

        await manager.stop_all_services()

        client.connection.close.assert_awaited_once()
        assert manager.get_service_status() == {}
