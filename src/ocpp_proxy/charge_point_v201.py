import asyncio
import contextlib
import datetime
import logging
from typing import Any

from ocpp.routing import on
from ocpp.v201 import ChargePoint as OCPPChargePoint
from ocpp.v201 import call, call_result, datatypes
from ocpp.v201.enums import (
    AuthorizationStatusEnumType,
    BootReasonEnumType,
    IdTokenEnumType,
    RegistrationStatusEnumType,
    RequestStartStopStatusEnumType,
)

from .charge_point_base import ChargePointBase

_LOGGER = logging.getLogger(__name__)


class ChargePointV201(ChargePointBase, OCPPChargePoint):
    """
    Manage OCPP 2.0.1 JSON WebSocket interactions with the EV charger.
    """

    def __init__(
        self,
        cp_id: str,
        connection: Any,
        manager: Any = None,
        ha_bridge: Any = None,
        event_logger: Any = None,
    ) -> None:
        ChargePointBase.__init__(self, cp_id, connection, manager, ha_bridge, event_logger)
        OCPPChargePoint.__init__(self, cp_id, connection)

    @property
    def ocpp_version(self) -> str:
        """Return the OCPP version this implementation supports."""
        return "2.0.1"

    # The parent declares NoReturn because its loop is unbounded; ours
    # ends when the peer disconnects.
    async def start(self) -> None:  # type: ignore[override]
        """Act as a charge point towards an external CSMS (outbound services)."""
        # See ChargePointV16.start(): call() needs a concurrent reader or it
        # deadlocks waiting for a response nothing is routing.
        reader = asyncio.create_task(self.serve_as_csms())
        try:
            await self.call(
                call.BootNotification(
                    charging_station=datatypes.ChargingStationType(
                        vendor_name="OCPPProxy", model="EVProxy"
                    ),
                    reason=BootReasonEnumType.power_up,
                )
            )
            await reader
        finally:
            if not reader.done():
                reader.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await reader

    async def send_remote_start_transaction(self, connector_id: int, id_tag: str) -> bool:
        """Send RequestStartTransaction command to charger."""
        try:
            response = await self.call(
                call.RequestStartTransaction(
                    id_token=datatypes.IdTokenType(id_token=id_tag, type=IdTokenEnumType.local),
                    remote_start_id=self._get_next_transaction_id(),
                    evse_id=connector_id,
                )
            )
        except Exception:
            _LOGGER.exception("Failed to send RequestStartTransaction to charger")
            return False
        else:
            return bool(response.status == RequestStartStopStatusEnumType.accepted)

    async def send_remote_stop_transaction(self, transaction_id: int) -> bool:
        """Send RequestStopTransaction command to charger."""
        try:
            # OCPP 2.0.1 identifies transactions with strings.
            response = await self.call(
                call.RequestStopTransaction(transaction_id=str(transaction_id))
            )
        except Exception:
            _LOGGER.exception("Failed to send RequestStopTransaction to charger")
            return False
        else:
            return bool(response.status == RequestStartStopStatusEnumType.accepted)

    @on("BootNotification")
    async def on_boot_notification(
        self, charging_station: dict[str, Any], reason: str, **kwargs: Any
    ) -> call_result.BootNotification:
        """Handle BootNotification request from charger."""
        event = {
            "type": "boot",
            "vendor": charging_station.get("vendor_name", ""),
            "model": charging_station.get("model", ""),
            "reason": reason,
        }
        await self._broadcast_event(event)
        # Respond to charger
        return call_result.BootNotification(
            current_time=datetime.datetime.now(datetime.UTC).isoformat(),
            interval=10,
            status=RegistrationStatusEnumType.accepted,
        )

    @on("Heartbeat")
    async def on_heartbeat(self, **kwargs: Any) -> call_result.Heartbeat:
        """Respond to Heartbeat request and notify subscribers."""
        now = datetime.datetime.now(datetime.UTC).isoformat()
        event = {"type": "heartbeat", "current_time": now}
        await self._broadcast_event(event)
        return call_result.Heartbeat(current_time=now)

    @on("StatusNotification")
    async def on_status_notification(
        self,
        timestamp: str,
        connector_status: str,
        evse_id: int,
        connector_id: int,
        **kwargs: Any,
    ) -> call_result.StatusNotification:
        """Handle StatusNotification, broadcast and enforce safety on faults."""
        event = {
            "type": "status",
            "connector_id": connector_id,
            "evse_id": evse_id,
            "status": connector_status,
            "timestamp": timestamp,
        }
        await self._broadcast_event(event)

        # If charger faults or is unavailable, revoke control and alert
        self._handle_charger_fault(connector_status, "N/A")
        if connector_status.lower() in ("faulted", "unavailable"):
            await self._send_notification(
                "Charger Fault",
                f"Status={connector_status}, EVSE={evse_id}, Connector={connector_id}",
            )
        return call_result.StatusNotification()

    @on("MeterValues")
    async def on_meter_values(
        self, evse_id: int, meter_value: list[Any], **kwargs: Any
    ) -> call_result.MeterValues:
        """Handle MeterValues and broadcast meter readings."""
        event = {
            "type": "meter",
            "evse_id": evse_id,
            "values": meter_value,
        }
        await self._broadcast_event(event)
        return call_result.MeterValues()

    @on("TransactionEvent")
    async def on_transaction_event(
        self,
        event_type: str,
        timestamp: str,
        trigger_reason: str,
        seq_no: int,
        transaction_info: dict[str, Any],
        **kwargs: Any,
    ) -> call_result.TransactionEvent:
        """Handle TransactionEvent for both start and stop transactions."""
        tx_id = transaction_info.get("transaction_id")

        if event_type == "Started":
            # Handle transaction start
            evse_id = kwargs.get("evse", {}).get("id", 1)
            id_token = kwargs.get("id_token", {}).get("id_token", "")
            meter_start = (
                kwargs.get("meter_value", [{}])[0].get("sampled_value", [{}])[0].get("value", 0)
            )

            # Store session start info
            if tx_id is not None:
                self._store_session(tx_id, evse_id, id_token, timestamp, int(meter_start))

            # Notify subscribers
            await self._broadcast_event(
                {
                    "type": "transaction_started",
                    "transaction_id": tx_id,
                    "connector_id": evse_id,
                    "id_tag": id_token,
                    "meter_start": meter_start,
                    "timestamp": timestamp,
                }
            )

            # Accept start request
            return call_result.TransactionEvent(
                id_token_info=datatypes.IdTokenInfoType(status=AuthorizationStatusEnumType.accepted)
            )

        if event_type == "Ended":
            # Handle transaction stop
            meter_stop = (
                kwargs.get("meter_value", [{}])[0].get("sampled_value", [{}])[0].get("value", 0)
            )

            # Broadcast stop event
            await self._broadcast_event(
                {
                    "type": "transaction_stopped",
                    "transaction_id": tx_id,
                    "meter_stop": meter_stop,
                    "timestamp": timestamp,
                }
            )

            # Compute and log session if we have start info
            if tx_id is not None:
                info = self._finalize_session(tx_id, int(meter_stop), timestamp)
            else:
                info = None
            if info:
                # Parse timestamps
                try:
                    t0 = datetime.datetime.fromisoformat(info["start_time"])
                    t1 = datetime.datetime.fromisoformat(timestamp)
                    duration = (t1 - t0).total_seconds()
                except Exception:
                    duration = 0.0
                # Energy in kWh (meter values are Wh)
                energy = (int(meter_stop) - info.get("start_meter", 0)) / 1000.0
                # Determine backend owner
                backend_id = self.manager.control_owner if self.manager else ""
                await self._send_notification(
                    "Charging session ended",
                    (f"Provider={backend_id}, kWh={energy:.2f}, duration={duration:.0f}s"),
                )

            # Accept stop request
            return call_result.TransactionEvent(
                id_token_info=datatypes.IdTokenInfoType(status=AuthorizationStatusEnumType.accepted)
            )

        # For other event types (Updated, etc.), just acknowledge
        return call_result.TransactionEvent()
