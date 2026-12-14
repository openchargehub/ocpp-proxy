import asyncio
import contextlib
from unittest.mock import AsyncMock, Mock, PropertyMock

import pytest
from ocpp.v16 import call as v16_call
from ocpp.v16.enums import AuthorizationStatus, RegistrationStatus, RemoteStartStopStatus
from ocpp.v201 import call as v201_call
from ocpp.v201.enums import (
    AuthorizationStatusEnumType,
    BootReasonEnumType,
    RegistrationStatusEnumType,
    RequestStartStopStatusEnumType,
)

from src.ocpp_proxy.charge_point_base import WebSocketDisconnectError
from src.ocpp_proxy.charge_point_factory import ChargePointFactory, OCPPServiceFactory
from src.ocpp_proxy.charge_point_v16 import ChargePointV16
from src.ocpp_proxy.charge_point_v201 import ChargePointV201

CallBootNotification = v16_call.BootNotification
Call201BootNotification = v201_call.BootNotification


class TestChargePoint:
    """Unit tests for ChargePoint class."""

    @pytest.fixture
    def mock_connection(self):
        """Create a mock WebSocket connection."""
        connection = Mock()
        connection.send = AsyncMock()
        connection.recv = AsyncMock()
        return connection

    @pytest.fixture
    def mock_manager(self):
        """Create a mock backend manager."""
        manager = Mock()
        manager.broadcast_event = AsyncMock()
        manager.release_control = Mock()
        manager.control_owner = "test_backend"
        return manager

    @pytest.fixture
    def mock_ha_bridge(self):
        """Create a mock HA bridge."""
        ha_bridge = Mock()
        ha_bridge.send_notification = AsyncMock()
        return ha_bridge

    @pytest.fixture
    def mock_event_logger(self):
        """Create a mock event logger."""
        logger = Mock()
        logger.log_session = Mock()
        return logger

    @pytest.fixture
    def charge_point_v16(self, mock_connection, mock_manager, mock_ha_bridge, mock_event_logger):
        """Create a ChargePoint V1.6 instance for testing."""
        return ChargePointV16(
            "CP-1", mock_connection, mock_manager, mock_ha_bridge, mock_event_logger
        )

    @pytest.fixture
    def charge_point_v201(self, mock_connection, mock_manager, mock_ha_bridge, mock_event_logger):
        """Create a ChargePoint V2.0.1 instance for testing."""
        return ChargePointV201(
            "CP-1",
            mock_connection,
            manager=mock_manager,
            ha_bridge=mock_ha_bridge,
            event_logger=mock_event_logger,
        )

    @pytest.fixture
    def charge_point(self, mock_connection, mock_manager, mock_ha_bridge, mock_event_logger):
        """Create a ChargePoint V1.6 instance for testing (generic fixture)."""
        return ChargePointV16(
            "CP-1", mock_connection, mock_manager, mock_ha_bridge, mock_event_logger
        )

    @pytest.mark.unit
    def test_initialization_v16(
        self, charge_point_v16, mock_connection, mock_manager, mock_ha_bridge, mock_event_logger
    ):
        """Test ChargePoint V1.6 initialization."""
        assert charge_point_v16.cp_id == "CP-1"
        assert charge_point_v16.manager == mock_manager
        assert charge_point_v16.ha_bridge == mock_ha_bridge
        assert charge_point_v16.event_logger == mock_event_logger
        assert charge_point_v16._sessions == {}
        assert charge_point_v16._tx_counter == 0
        assert charge_point_v16.ocpp_version == "1.6"

    @pytest.mark.unit
    def test_initialization_v201(
        self, charge_point_v201, mock_connection, mock_manager, mock_ha_bridge, mock_event_logger
    ):
        """Test ChargePoint V2.0.1 initialization."""
        assert charge_point_v201.cp_id == "CP-1"
        assert charge_point_v201.manager == mock_manager
        assert charge_point_v201.ha_bridge == mock_ha_bridge
        assert charge_point_v201.event_logger == mock_event_logger
        assert charge_point_v201._sessions == {}
        assert charge_point_v201._tx_counter == 0
        assert charge_point_v201.ocpp_version == "2.0.1"

    @pytest.mark.unit
    def test_factory_create_v16(
        self, mock_connection, mock_manager, mock_ha_bridge, mock_event_logger
    ):
        """Test factory creates OCPP 1.6 ChargePoint."""
        cp = ChargePointFactory.create_charge_point(
            "CP-1",
            mock_connection,
            version="1.6",
            manager=mock_manager,
            ha_bridge=mock_ha_bridge,
            event_logger=mock_event_logger,
        )
        assert isinstance(cp, ChargePointV16)
        assert cp.ocpp_version == "1.6"

    @pytest.mark.unit
    def test_factory_create_v201(
        self, mock_connection, mock_manager, mock_ha_bridge, mock_event_logger
    ):
        """Test factory creates OCPP 2.0.1 ChargePoint."""
        cp = ChargePointFactory.create_charge_point(
            "CP-1",
            mock_connection,
            version="2.0.1",
            manager=mock_manager,
            ha_bridge=mock_ha_bridge,
            event_logger=mock_event_logger,
        )
        assert isinstance(cp, ChargePointV201)
        assert cp.ocpp_version == "2.0.1"

    @pytest.mark.unit
    def test_factory_unsupported_version(self, mock_connection):
        """Test factory raises error for unsupported version."""
        with pytest.raises(ValueError, match="Unsupported OCPP version"):
            ChargePointFactory.create_charge_point("CP-1", mock_connection, version="3.0")

    @pytest.mark.unit
    def test_factory_default_version(self, mock_connection):
        """Test factory defaults to 1.6 when no version specified."""
        cp = ChargePointFactory.create_charge_point("CP-1", mock_connection, auto_detect=False)
        assert isinstance(cp, ChargePointV16)
        assert cp.ocpp_version == "1.6"

    @pytest.mark.unit
    def test_factory_version_detection(self, mock_connection):
        """Test factory version detection."""
        # Mock connection with subprotocol
        mock_connection.subprotocol = "ocpp1.6"
        cp = ChargePointFactory.create_charge_point("CP-1", mock_connection, auto_detect=True)
        assert isinstance(cp, ChargePointV16)

    @pytest.mark.unit
    def test_factory_supported_versions(self):
        """Test factory returns supported versions."""
        versions = ChargePointFactory.get_supported_versions()
        assert "1.6" in versions
        assert "2.0.1" in versions

    @pytest.mark.unit
    def test_factory_version_supported(self):
        """Test factory version support check."""
        assert ChargePointFactory.is_version_supported("1.6")
        assert ChargePointFactory.is_version_supported("2.0.1")
        assert not ChargePointFactory.is_version_supported("3.0")

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_on_boot_notification_v16(self, charge_point_v16):
        """Test handling BootNotification from charger."""
        result = await charge_point_v16.on_boot_notification(
            charge_point_vendor="TestVendor",
            charge_point_model="TestModel",
            charge_point_serial_number="12345",
        )

        # Should broadcast event
        charge_point_v16.manager.broadcast_event.assert_called_once()
        call_args = charge_point_v16.manager.broadcast_event.call_args[0][0]
        assert call_args["type"] == "boot"
        assert call_args["vendor"] == "TestVendor"
        assert call_args["model"] == "TestModel"

        # Should return accepted status
        assert result.status == RegistrationStatus.accepted
        assert result.interval == 10

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_on_boot_notification_v201(self, charge_point_v201):
        """Test handling BootNotification from charger V2.0.1."""
        result = await charge_point_v201.on_boot_notification(
            charging_station={"vendor_name": "TestVendor", "model": "TestModel"}, reason="PowerUp"
        )

        # Should broadcast event
        charge_point_v201.manager.broadcast_event.assert_called_once()
        call_args = charge_point_v201.manager.broadcast_event.call_args[0][0]
        assert call_args["type"] == "boot"
        assert call_args["vendor"] == "TestVendor"
        assert call_args["model"] == "TestModel"

        # Should return accepted status
        assert result.status == RegistrationStatusEnumType.accepted
        assert result.interval == 10

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_on_boot_notification_no_manager(self, mock_connection):
        """Test BootNotification without manager."""
        charge_point = ChargePointV16("CP-1", mock_connection)

        result = await charge_point.on_boot_notification(
            charge_point_vendor="TestVendor", charge_point_model="TestModel"
        )

        # Should still return accepted status
        assert result.status == RegistrationStatus.accepted

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_on_heartbeat_v16(self, charge_point_v16):
        """Test handling Heartbeat from charger V1.6."""
        result = await charge_point_v16.on_heartbeat()

        # Should broadcast event
        charge_point_v16.manager.broadcast_event.assert_called_once()
        call_args = charge_point_v16.manager.broadcast_event.call_args[0][0]
        assert call_args["type"] == "heartbeat"
        assert "current_time" in call_args

        # Should return current time
        assert result.current_time is not None

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_on_heartbeat_v201(self, charge_point_v201):
        """Test handling Heartbeat from charger V2.0.1."""
        result = await charge_point_v201.on_heartbeat()

        # Should broadcast event
        charge_point_v201.manager.broadcast_event.assert_called_once()
        call_args = charge_point_v201.manager.broadcast_event.call_args[0][0]
        assert call_args["type"] == "heartbeat"
        assert "current_time" in call_args

        # Should return current time
        assert result.current_time is not None

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_on_status_notification_normal_v16(self, charge_point_v16):
        """Test handling normal StatusNotification V1.6."""
        await charge_point_v16.on_status_notification(
            connector_id=1, error_code="NoError", status="Available"
        )

        # Should broadcast event
        charge_point_v16.manager.broadcast_event.assert_called_once()
        call_args = charge_point_v16.manager.broadcast_event.call_args[0][0]
        assert call_args["type"] == "status"
        assert call_args["connector_id"] == 1
        assert call_args["error_code"] == "NoError"
        assert call_args["status"] == "Available"

        # Should not release control or send notification
        charge_point_v16.manager.release_control.assert_not_called()
        charge_point_v16.ha_bridge.send_notification.assert_not_called()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_on_status_notification_faulted(self, charge_point):
        """Test handling faulted StatusNotification."""
        await charge_point.on_status_notification(
            connector_id=1, error_code="ConnectorLockFailure", status="Faulted"
        )

        # Should broadcast event
        charge_point.manager.broadcast_event.assert_called_once()

        # Should release control and send HA notification
        charge_point.manager.release_control.assert_called_once()
        charge_point.ha_bridge.send_notification.assert_called_once()

        # Check notification content
        call_args = charge_point.ha_bridge.send_notification.call_args[0]
        assert call_args[0] == "Charger Fault"
        assert "Status=Faulted" in call_args[1]
        assert "Error=ConnectorLockFailure" in call_args[1]

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_on_status_notification_unavailable(self, charge_point):
        """Test handling unavailable StatusNotification."""
        await charge_point.on_status_notification(
            connector_id=1, error_code="NoError", status="Unavailable"
        )

        # Should release control and send HA notification
        charge_point.manager.release_control.assert_called_once()
        charge_point.ha_bridge.send_notification.assert_called_once()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_on_status_notification_no_ha_bridge(self, mock_connection, mock_manager):
        """Test StatusNotification without HA bridge."""
        charge_point = ChargePointV16("CP-1", mock_connection, manager=mock_manager)

        await charge_point.on_status_notification(
            connector_id=1, error_code="NoError", status="Faulted"
        )

        # Should still release control
        mock_manager.release_control.assert_called_once()

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_on_meter_values(self, charge_point):
        """Test handling MeterValues from charger."""
        meter_values = [
            {
                "timestamp": "2023-01-01T12:00:00Z",
                "sampled_value": [{"value": "1000", "measurand": "Energy.Active.Import.Register"}],
            }
        ]

        await charge_point.on_meter_values(connector_id=1, meter_value=meter_values)

        # Should broadcast event
        charge_point.manager.broadcast_event.assert_called_once()
        call_args = charge_point.manager.broadcast_event.call_args[0][0]
        assert call_args["type"] == "meter"
        assert call_args["connector_id"] == 1
        assert call_args["values"] == meter_values

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_on_start_transaction(self, charge_point):
        """Test handling StartTransaction from charger."""
        result = await charge_point.on_start_transaction(
            connector_id=1, id_tag="RFID123", meter_start=0, timestamp="2023-01-01T12:00:00Z"
        )

        # Should increment transaction counter
        assert charge_point._tx_counter == 1

        # Should store session info
        assert 1 in charge_point._sessions
        session = charge_point._sessions[1]
        assert session["connector_id"] == 1
        assert session["id_tag"] == "RFID123"
        assert session["start_time"] == "2023-01-01T12:00:00Z"
        assert session["start_meter"] == 0

        # Should broadcast event
        charge_point.manager.broadcast_event.assert_called_once()
        call_args = charge_point.manager.broadcast_event.call_args[0][0]
        assert call_args["type"] == "transaction_started"
        assert call_args["transaction_id"] == 1
        assert call_args["connector_id"] == 1
        assert call_args["id_tag"] == "RFID123"

        # Should return accepted status
        assert result.transaction_id == 1
        assert result.id_tag_info.status == AuthorizationStatus.accepted

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_on_start_transaction_multiple(self, charge_point):
        """Test handling multiple StartTransaction calls."""
        # First transaction
        result1 = await charge_point.on_start_transaction(
            connector_id=1, id_tag="RFID123", meter_start=0, timestamp="2023-01-01T12:00:00Z"
        )

        # Second transaction
        result2 = await charge_point.on_start_transaction(
            connector_id=2, id_tag="RFID456", meter_start=100, timestamp="2023-01-01T12:30:00Z"
        )

        assert result1.transaction_id == 1
        assert result2.transaction_id == 2
        assert len(charge_point._sessions) == 2

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_on_stop_transaction(self, charge_point):
        """Test handling StopTransaction from charger."""
        # First start a transaction
        await charge_point.on_start_transaction(
            connector_id=1, id_tag="RFID123", meter_start=0, timestamp="2023-01-01T12:00:00Z"
        )

        # Now stop it
        result = await charge_point.on_stop_transaction(
            transaction_id=1, meter_stop=5000, timestamp="2023-01-01T13:00:00Z"
        )

        # Should broadcast event (called twice: start + stop)
        assert charge_point.manager.broadcast_event.call_count == 2
        call_args = charge_point.manager.broadcast_event.call_args[0][0]
        assert call_args["type"] == "transaction_stopped"
        assert call_args["transaction_id"] == 1
        assert call_args["meter_stop"] == 5000

        # Should log session
        charge_point.event_logger.log_session.assert_called_once()
        log_args = charge_point.event_logger.log_session.call_args[0]
        assert log_args[0] == "test_backend"  # backend_id
        assert log_args[1] == 3600.0  # duration (1 hour)
        assert log_args[2] == 5.0  # energy (5000 Wh = 5 kWh)
        assert log_args[3] == 0.0  # revenue

        # Should send HA notification
        charge_point.ha_bridge.send_notification.assert_called_once()

        # Should remove session
        assert 1 not in charge_point._sessions

        # Should return accepted status
        assert result.id_tag_info.status == AuthorizationStatus.accepted

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_on_stop_transaction_unknown_id(self, charge_point):
        """Test handling StopTransaction for unknown transaction ID."""
        result = await charge_point.on_stop_transaction(
            transaction_id=999, meter_stop=5000, timestamp="2023-01-01T13:00:00Z"
        )

        # Should broadcast event
        charge_point.manager.broadcast_event.assert_called_once()

        # Should not log session (no start info)
        charge_point.event_logger.log_session.assert_not_called()

        # Should still return accepted status
        assert result.id_tag_info.status == AuthorizationStatus.accepted

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_on_stop_transaction_no_manager(self, mock_connection, mock_event_logger):
        """Test StopTransaction without manager."""
        charge_point = ChargePointV16("CP-1", mock_connection, event_logger=mock_event_logger)

        result = await charge_point.on_stop_transaction(
            transaction_id=1, meter_stop=5000, timestamp="2023-01-01T13:00:00Z"
        )

        # Should not try to log session (no backend_id)
        mock_event_logger.log_session.assert_not_called()

        # Should still return accepted status
        assert result.id_tag_info.status == AuthorizationStatus.accepted

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_on_stop_transaction_invalid_timestamps(self, charge_point):
        """Test StopTransaction with invalid timestamp formats."""
        # Start transaction
        await charge_point.on_start_transaction(
            connector_id=1, id_tag="RFID123", meter_start=0, timestamp="invalid_timestamp"
        )

        # Stop transaction
        await charge_point.on_stop_transaction(
            transaction_id=1, meter_stop=5000, timestamp="also_invalid"
        )

        # Should still log session with 0 duration
        charge_point.event_logger.log_session.assert_called_once()
        log_args = charge_point.event_logger.log_session.call_args[0]
        assert log_args[1] == 0.0  # duration should be 0

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_on_stop_transaction_no_event_logger(self, mock_connection, mock_manager):
        """Test StopTransaction without event logger."""
        charge_point = ChargePointV16("CP-1", mock_connection, manager=mock_manager)

        # Start transaction
        await charge_point.on_start_transaction(
            connector_id=1, id_tag="RFID123", meter_start=0, timestamp="2023-01-01T12:00:00Z"
        )

        # Stop transaction
        result = await charge_point.on_stop_transaction(
            transaction_id=1, meter_stop=5000, timestamp="2023-01-01T13:00:00Z"
        )

        # Should still return accepted status
        assert result.id_tag_info.status == AuthorizationStatus.accepted

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_on_stop_transaction_no_ha_bridge(
        self, mock_connection, mock_manager, mock_event_logger
    ):
        """Test StopTransaction without HA bridge."""
        charge_point = ChargePointV16(
            "CP-1", mock_connection, manager=mock_manager, event_logger=mock_event_logger
        )

        # Start transaction
        await charge_point.on_start_transaction(
            connector_id=1, id_tag="RFID123", meter_start=0, timestamp="2023-01-01T12:00:00Z"
        )

        # Stop transaction
        result = await charge_point.on_stop_transaction(
            transaction_id=1, meter_stop=5000, timestamp="2023-01-01T13:00:00Z"
        )

        # Should still log session
        mock_event_logger.log_session.assert_called_once()

        # Should return accepted status
        assert result.id_tag_info.status == AuthorizationStatus.accepted

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_start_method(self, charge_point):
        """As a charge point, start() must send a real BootNotification CALL."""
        boot_response = Mock()
        boot_response.status = RegistrationStatus.accepted
        charge_point.call = AsyncMock(return_value=boot_response)
        charge_point.serve_as_csms = AsyncMock()

        await charge_point.start()

        # Regression: this used to await self.call_boot_notification(), a method
        # the ocpp library does not provide, so start() raised immediately.
        charge_point.call.assert_awaited_once()
        payload = charge_point.call.call_args[0][0]
        assert isinstance(payload, CallBootNotification)
        assert payload.charge_point_vendor == "OCPPProxy"
        assert payload.charge_point_model == "EVProxy"
        charge_point.serve_as_csms.assert_awaited_once()

    @pytest.mark.unit
    def test_transaction_counter_increments(self, charge_point):
        """Test that transaction counter increments correctly."""
        assert charge_point._tx_counter == 0

        # Simulate incrementing counter (this would happen in on_start_transaction)
        charge_point._tx_counter += 1
        assert charge_point._tx_counter == 1

        charge_point._tx_counter += 1
        assert charge_point._tx_counter == 2

    @pytest.mark.unit
    def test_session_storage(self, charge_point):
        """Test session storage and retrieval."""
        session_data = {
            "connector_id": 1,
            "id_tag": "RFID123",
            "start_time": "2023-01-01T12:00:00Z",
            "start_meter": 0,
        }

        # Store session
        charge_point._sessions[1] = session_data

        # Retrieve session
        retrieved = charge_point._sessions[1]
        assert retrieved == session_data

        # Remove session
        del charge_point._sessions[1]
        assert 1 not in charge_point._sessions

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_energy_calculation(self, charge_point):
        """Test energy calculation in stop transaction."""
        # Start transaction
        await charge_point.on_start_transaction(
            connector_id=1,
            id_tag="RFID123",
            meter_start=1000,  # 1000 Wh
            timestamp="2023-01-01T12:00:00Z",
        )

        # Stop transaction
        await charge_point.on_stop_transaction(
            transaction_id=1,
            meter_stop=6000,
            timestamp="2023-01-01T13:00:00Z",  # 6000 Wh
        )

        # Check energy calculation (should be 5 kWh)
        charge_point.event_logger.log_session.assert_called_once()
        log_args = charge_point.event_logger.log_session.call_args[0]
        assert log_args[2] == 5.0  # energy in kWh

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_duration_calculation(self, charge_point):
        """Test duration calculation in stop transaction."""
        # Start transaction
        await charge_point.on_start_transaction(
            connector_id=1, id_tag="RFID123", meter_start=0, timestamp="2023-01-01T12:00:00Z"
        )

        # Stop transaction 30 minutes later
        await charge_point.on_stop_transaction(
            transaction_id=1, meter_stop=1000, timestamp="2023-01-01T12:30:00Z"
        )

        # Check duration calculation (should be 1800 seconds = 30 minutes)
        charge_point.event_logger.log_session.assert_called_once()
        log_args = charge_point.event_logger.log_session.call_args[0]
        assert log_args[1] == 1800.0  # duration in seconds


class TestChargePointV201Handlers:
    """Tests for the OCPP 2.0.1 specific handlers and control commands."""

    @pytest.fixture
    def mock_connection(self):
        connection = Mock()
        connection.send = AsyncMock()
        return connection

    @pytest.fixture
    def mock_manager(self):
        manager = Mock()
        manager.broadcast_event = AsyncMock()
        manager.release_control = Mock()
        manager.control_owner = "test_backend"
        return manager

    @pytest.fixture
    def mock_ha_bridge(self):
        ha_bridge = Mock()
        ha_bridge.send_notification = AsyncMock()
        return ha_bridge

    @pytest.fixture
    def mock_event_logger(self):
        logger = Mock()
        logger.log_session = Mock()
        return logger

    @pytest.fixture
    def cp(self, mock_connection, mock_manager, mock_ha_bridge, mock_event_logger):
        return ChargePointV201(
            "CP-1",
            mock_connection,
            manager=mock_manager,
            ha_bridge=mock_ha_bridge,
            event_logger=mock_event_logger,
        )

    @staticmethod
    def _accepted():
        resp = Mock()
        resp.status = RequestStartStopStatusEnumType.accepted
        return resp

    @pytest.mark.unit
    async def test_remote_start_sends_valid_call(self, cp):
        """Regression: v2.0.1 start previously always failed on missing required fields."""
        cp.call = AsyncMock(return_value=self._accepted())

        assert await cp.send_remote_start_transaction(2, "RFID123") is True

        payload = cp.call.call_args[0][0]
        assert payload.evse_id == 2
        # RequestStartTransaction carries a typed IdToken, not a bare string.
        assert payload.id_token.id_token == "RFID123"
        assert payload.remote_start_id == 1

    @pytest.mark.unit
    async def test_remote_start_honours_rejected_status(self, cp):
        resp = Mock()
        resp.status = RequestStartStopStatusEnumType.rejected
        cp.call = AsyncMock(return_value=resp)

        assert await cp.send_remote_start_transaction(1, "RFID123") is False

    @pytest.mark.unit
    async def test_remote_start_returns_false_on_error(self, cp):
        cp.call = AsyncMock(side_effect=Exception("boom"))

        assert await cp.send_remote_start_transaction(1, "RFID123") is False

    @pytest.mark.unit
    async def test_remote_stop_sends_valid_call(self, cp):
        """v2.0.1 transaction ids are strings and were being omitted entirely."""
        cp.call = AsyncMock(return_value=self._accepted())

        assert await cp.send_remote_stop_transaction(9) is True

        payload = cp.call.call_args[0][0]
        assert payload.transaction_id == "9"

    @pytest.mark.unit
    async def test_remote_stop_honours_rejected_status(self, cp):
        resp = Mock()
        resp.status = RequestStartStopStatusEnumType.rejected
        cp.call = AsyncMock(return_value=resp)

        assert await cp.send_remote_stop_transaction(9) is False

    @pytest.mark.unit
    async def test_remote_stop_returns_false_on_error(self, cp):
        cp.call = AsyncMock(side_effect=Exception("boom"))

        assert await cp.send_remote_stop_transaction(1) is False

    @pytest.mark.unit
    async def test_start_sends_boot_notification(self, cp):
        """start() is the outbound charge-point role and must send a real CALL."""
        cp.call = AsyncMock(return_value=Mock())
        cp.serve_as_csms = AsyncMock()

        await cp.start()

        cp.call.assert_awaited_once()
        payload = cp.call.call_args[0][0]
        assert isinstance(payload, Call201BootNotification)
        cs = payload.charging_station
        assert (cs.vendor_name, cs.model) == ("OCPPProxy", "EVProxy")
        assert payload.reason == BootReasonEnumType.power_up
        cp.serve_as_csms.assert_awaited_once()

    @pytest.mark.unit
    async def test_serve_as_csms_routes_inbound_frames(self, cp):
        """Incoming charger frames must reach route_message."""
        frames = ['[2,"m1","Heartbeat",{}]', '[2,"m2","BootNotification",{}]']

        async def fake_recv():
            if not frames:
                raise WebSocketDisconnectError("closed")
            return frames.pop(0)

        cp._connection = Mock()
        cp._connection.recv = fake_recv
        cp.route_message = AsyncMock()

        await cp.serve_as_csms()

        assert cp.route_message.await_count == 2
        cp.route_message.assert_awaited_with('[2,"m2","BootNotification",{}]')

    @pytest.mark.unit
    async def test_on_transaction_event_started(self, cp):
        """A Started event stores the session and broadcasts it."""
        result = await cp.on_transaction_event(
            event_type="Started",
            timestamp="2023-01-01T12:00:00Z",
            trigger_reason="Authorized",
            seq_no=1,
            transaction_info={"transaction_id": "42"},
            evse={"id": 2},
            id_token={"id_token": "RFID123"},
            meter_value=[{"sampled_value": [{"value": 1000}]}],
        )

        assert result.id_token_info.status == AuthorizationStatusEnumType.accepted
        # OCPP 2.0.1 transaction ids are strings, so sessions are keyed by the
        # exact value the charge point reported.
        assert "42" in cp._sessions
        assert cp._sessions["42"]["id_tag"] == "RFID123"
        assert cp._sessions["42"]["start_meter"] == 1000
        cp.manager.broadcast_event.assert_awaited()
        event = cp.manager.broadcast_event.call_args[0][0]
        assert event["type"] == "transaction_started"
        assert event["transaction_id"] == "42"

    @pytest.mark.unit
    async def test_on_transaction_event_ended_logs_session(self, cp):
        """An Ended event finalizes the session and logs energy/duration."""
        cp._store_session("42", 2, "RFID123", "2023-01-01T12:00:00Z", 1000)

        result = await cp.on_transaction_event(
            event_type="Ended",
            timestamp="2023-01-01T13:00:00Z",
            trigger_reason="DeAuthorized",
            seq_no=2,
            transaction_info={"transaction_id": "42"},
            meter_value=[{"sampled_value": [{"value": 6000}]}],
        )

        assert result.id_token_info.status == AuthorizationStatusEnumType.accepted
        cp.event_logger.log_session.assert_called_once()
        args = cp.event_logger.log_session.call_args[0]
        assert args[1] == 3600.0  # duration seconds
        assert args[2] == 5.0  # kWh
        assert args[0] == "test_backend"

    @pytest.mark.unit
    async def test_on_transaction_event_ended_unknown_transaction(self, cp):
        result = await cp.on_transaction_event(
            event_type="Ended",
            timestamp="2023-01-01T13:00:00Z",
            trigger_reason="DeAuthorized",
            seq_no=1,
            transaction_info={"transaction_id": "999"},
            meter_value=[{"sampled_value": [{"value": 6000}]}],
        )

        assert result.id_token_info.status == AuthorizationStatusEnumType.accepted
        cp.event_logger.log_session.assert_not_called()

    @pytest.mark.unit
    async def test_on_transaction_event_updated_is_acked(self, cp):
        result = await cp.on_transaction_event(
            event_type="Updated",
            timestamp="2023-01-01T12:30:00Z",
            trigger_reason="MeterValueUpdated",
            seq_no=3,
            transaction_info={"transaction_id": "42"},
        )

        assert result.id_token_info is None
        cp.manager.broadcast_event.assert_not_called()

    @pytest.mark.unit
    async def test_on_transaction_event_faulted_revokes_control(self, cp):
        await cp.on_status_notification(
            timestamp="2023-01-01T12:00:00Z",
            connector_status="Faulted",
            evse_id=1,
            connector_id=1,
            error_code="OtherError",
        )

        cp.manager.release_control.assert_called_once()
        cp.ha_bridge.send_notification.assert_awaited_once()

    @pytest.mark.unit
    async def test_on_meter_values_v201(self, cp):
        meter_value = [{"sampled_value": [{"value": 230.0, "measurand": "Voltage"}]}]

        await cp.on_meter_values(evse_id=1, meter_value=meter_value)

        event = cp.manager.broadcast_event.call_args[0][0]
        assert event["type"] == "meter"
        assert event["evse_id"] == 1

    @pytest.mark.unit
    async def test_on_boot_notification_v201_accepts(self, cp):
        result = await cp.on_boot_notification(
            charging_station={"model": "X", "vendor_name": "Y"}, reason="PowerUp"
        )

        assert result.status == RegistrationStatusEnumType.accepted


class TestChargePointV16RemoteCommands:
    """Tests for OCPP 1.6 remote start/stop command construction."""

    @pytest.fixture
    def cp(self):
        connection = Mock()
        connection.send = AsyncMock()
        manager = Mock()
        manager.broadcast_event = AsyncMock()
        manager.release_control = Mock()
        return ChargePointV16("CP-1", connection, manager, Mock(), Mock())

    @staticmethod
    def _accepted():
        resp = Mock()
        resp.status = RemoteStartStopStatus.accepted
        return resp

    @pytest.mark.unit
    async def test_remote_start_sends_valid_call(self, cp):
        cp.call = AsyncMock(return_value=self._accepted())

        assert await cp.send_remote_start_transaction(1, "RFID123") is True

        payload = cp.call.call_args[0][0]
        assert payload.id_tag == "RFID123"
        assert payload.connector_id == 1

    @pytest.mark.unit
    async def test_remote_start_honours_rejected_status(self, cp):
        resp = Mock()
        resp.status = RemoteStartStopStatus.rejected
        cp.call = AsyncMock(return_value=resp)

        assert await cp.send_remote_start_transaction(1, "RFID123") is False

    @pytest.mark.unit
    async def test_remote_stop_sends_valid_call(self, cp):
        cp.call = AsyncMock(return_value=self._accepted())

        assert await cp.send_remote_stop_transaction(7) is True
        assert cp.call.call_args[0][0].transaction_id == 7

    @pytest.mark.unit
    async def test_remote_stop_returns_false_on_error(self, cp):
        cp.call = AsyncMock(side_effect=Exception("boom"))

        assert await cp.send_remote_stop_transaction(7) is False


class TestChargePointVersionDetection:
    """ChargePointFactory should detect the OCPP version from several hints."""

    @staticmethod
    def _bare_connection(**overrides):
        """Connection mock that only exposes the attributes explicitly set."""
        conn = Mock()
        conn.subprotocol = None
        conn.headers = {}
        conn.path = ""
        conn.query = {}
        conn.request = None
        for key, value in overrides.items():
            setattr(conn, key, value)
        return conn

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("subprotocol", "expected"),
        [
            ("ocpp1.6", "1.6"),
            ("ocpp2.0.1", "2.0.1"),
            ("ocpp2.0", "2.0.1"),
        ],
    )
    def test_detect_from_subprotocol(self, subprotocol, expected):
        conn = self._bare_connection(subprotocol=subprotocol)

        assert ChargePointFactory._detect_version(conn) == expected

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("header", "expected"),
        [
            ("ocpp1.6", "1.6"),
            ("ocpp2.0.1", "2.0.1"),
        ],
    )
    def test_detect_from_websocket_protocol_header(self, header, expected):
        conn = self._bare_connection(headers={"Sec-WebSocket-Protocol": header})

        assert ChargePointFactory._detect_version(conn) == expected

    @pytest.mark.unit
    def test_detect_from_custom_version_header(self):
        conn = self._bare_connection(headers={"X-OCPP-Version": "2.0.1"})

        assert ChargePointFactory._detect_version(conn) == "2.0.1"

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("path", "expected"),
        [
            ("/ocpp/v1.6/CP-1", "1.6"),
            ("/ocpp/v2.0.1/CP-1", "2.0.1"),
            ("/ocpp/v2.0/CP-1", "2.0.1"),
        ],
    )
    def test_detect_from_path(self, path, expected):
        conn = self._bare_connection(path=path)

        assert ChargePointFactory._detect_version(conn) == expected

    @pytest.mark.unit
    def test_detect_from_query(self):
        conn = self._bare_connection(query={"version": "1.6"})

        assert ChargePointFactory._detect_version(conn) == "1.6"

    @pytest.mark.unit
    def test_detect_from_request_query(self):
        request = Mock()
        request.query = {"ocpp_version": "2.0.1"}
        conn = self._bare_connection(request=request)

        assert ChargePointFactory._detect_version(conn) == "2.0.1"

    @pytest.mark.unit
    def test_no_hints_returns_none(self):
        conn = self._bare_connection()

        assert ChargePointFactory._detect_version(conn) is None

    @pytest.mark.unit
    def test_detection_error_is_contained(self):
        conn = Mock()
        type(conn).subprotocol = PropertyMock(side_effect=RuntimeError("boom"))

        assert ChargePointFactory._detect_version(conn) is None

    @pytest.mark.unit
    def test_factory_defaults_to_16_when_undetected(self):
        conn = self._bare_connection()

        cp = ChargePointFactory.create_charge_point("CP-1", conn, version=None)

        assert isinstance(cp, ChargePointV16)
        assert cp.ocpp_version == "1.6"

    @pytest.mark.unit
    def test_factory_uses_detected_version(self):
        conn = self._bare_connection(subprotocol="ocpp2.0.1")

        cp = ChargePointFactory.create_charge_point("CP-1", conn, version=None)

        assert isinstance(cp, ChargePointV201)

    @pytest.mark.unit
    def test_factory_respects_disabled_auto_detection(self):
        conn = self._bare_connection(subprotocol="ocpp2.0.1")

        cp = ChargePointFactory.create_charge_point("CP-1", conn, version="1.6", auto_detect=False)

        assert isinstance(cp, ChargePointV16)

    @pytest.mark.unit
    def test_service_factory_creates_v16(self):
        conn = self._bare_connection()
        client = OCPPServiceFactory.create_service_client("SVC-1", conn, "1.6")

        assert isinstance(client, ChargePointV16)
        assert client.cp_id == "SVC-1"

    @pytest.mark.unit
    def test_service_factory_creates_v201(self):
        conn = self._bare_connection()
        client = OCPPServiceFactory.create_service_client("SVC-1", conn, "2.0.1")

        assert isinstance(client, ChargePointV201)

    @pytest.mark.unit
    def test_service_factory_rejects_unsupported(self):
        conn = self._bare_connection()

        with pytest.raises(ValueError, match="Unsupported OCPP version for service client"):
            OCPPServiceFactory.create_service_client("SVC-1", conn, "1.5")


class TestSubprotocolMapping:
    """ChargePointFactory must map WebSocket subprotocols to OCPP versions."""

    @pytest.mark.unit
    def test_supported_subprotocols_cover_both_versions(self):
        supported = ChargePointFactory.get_supported_subprotocols()

        assert "ocpp1.6" in supported
        assert "ocpp2.0.1" in supported

    @pytest.mark.unit
    @pytest.mark.parametrize(
        ("subprotocol", "expected"),
        [
            ("ocpp1.6", "1.6"),
            ("ocpp2.0.1", "2.0.1"),
            (None, None),
            ("", None),
            ("chat", None),
        ],
    )
    def test_version_from_subprotocol(self, subprotocol, expected):
        assert ChargePointFactory.version_from_subprotocol(subprotocol) == expected


class TestOutboundChargePointRole:
    """start() is used for outbound OCPP service connections.

    These run against a real local websockets server. Patching the socket hid
    the failure mode: ChargePoint.call() sends and then waits on a response
    queue that only route_message feeds, so awaiting BootNotification before a
    reader exists blocked for the full 30s _response_timeout and raised
    TimeoutError. Every mocked test passed with that deadlock in place.
    """

    @staticmethod
    async def _boot_against_server(cp_cls, subprotocol, action_expected):
        import time
        from json import dumps, loads

        import websockets
        from websockets.asyncio.server import serve

        received = []

        async def handler(ws):
            while True:
                try:
                    msg = loads(await asyncio.wait_for(ws.recv(), timeout=5))
                except Exception:
                    return
                received.append(msg)
                if msg[0] == 2:
                    await ws.send(
                        dumps(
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
                    if msg[2] == "BootNotification":
                        return

        server = await serve(handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        elapsed = 0.0
        try:
            conn = await websockets.connect(
                f"ws://127.0.0.1:{port}/ocpp/CPX", subprotocols=[subprotocol]
            )
            cp = cp_cls("CPX", conn)
            started = time.monotonic()
            # start() may end via ConnectionClosed once the peer hangs up; the
            # point of this test is how *fast* it gets there.
            with contextlib.suppress(Exception):
                await asyncio.wait_for(cp.start(), timeout=8)
            elapsed = time.monotonic() - started
        finally:
            server.close()
            await server.wait_closed()

        return received, elapsed

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_v16_start_boots_without_deadlock(self):
        received, elapsed = await self._boot_against_server(
            ChargePointV16, "ocpp1.6", "BootNotification"
        )

        assert [m[2] for m in received if m[0] == 2] == ["BootNotification"]
        # Regression guard: the deadlock took the full 30s response timeout.
        assert elapsed < 5, f"start() took {elapsed:.1f}s; BootNotification response not routed"

    @pytest.mark.unit
    @pytest.mark.asyncio
    async def test_v201_start_boots_without_deadlock(self):
        received, elapsed = await self._boot_against_server(
            ChargePointV201, "ocpp2.0.1", "BootNotification"
        )

        assert [m[2] for m in received if m[0] == 2] == ["BootNotification"]
        assert elapsed < 5, f"start() took {elapsed:.1f}s; BootNotification response not routed"
        # The typed datatypes must still serialise to the OCPP 2.0.1 wire shape.
        payload = received[0][3]
        assert payload["chargingStation"]["model"] == "EVProxy"
        assert payload["chargingStation"]["vendorName"] == "OCPPProxy"
        assert payload["reason"] == "PowerUp"
