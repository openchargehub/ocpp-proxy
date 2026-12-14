import asyncio
import contextlib
import datetime
import logging
from typing import Any

from ocpp.routing import on
from ocpp.v16 import ChargePoint as OCPPChargePoint
from ocpp.v16 import call, call_result, datatypes
from ocpp.v16.enums import (
    AuthorizationStatus,
    ChargePointErrorCode,
    ChargePointStatus,
    RegistrationStatus,
    RemoteStartStopStatus,
)

from .charge_point_base import ChargePointBase

_LOGGER = logging.getLogger(__name__)


class ChargePointV16(ChargePointBase, OCPPChargePoint):
    """
    Manage OCPP 1.6 JSON WebSocket interactions with the EV charger.
    """

    def __init__(
        self,
        cp_id: str,
        connection: Any,
        manager: Any = None,
        ha_bridge: Any = None,
        event_logger: Any = None,
        service_id: str | None = None,
    ) -> None:
        ChargePointBase.__init__(
            self, cp_id, connection, manager, ha_bridge, event_logger, service_id
        )
        OCPPChargePoint.__init__(self, cp_id, connection)
        # OCPP 1.6 StartTransaction returns the CSMS's own transaction id, which
        # differs from the one the charger gave us. To stay invisible upstream we
        # must replay that id on MeterValues and StopTransaction.
        self._upstream_tx_ids: dict[int, int] = {}

    @property
    def ocpp_version(self) -> str:
        """Return the OCPP version this implementation supports."""
        return "1.6"

    # The parent declares NoReturn because its loop is unbounded; ours
    # ends when the peer disconnects.
    async def start(self) -> None:  # type: ignore[override]
        """Act as a charge point towards an external CSMS.

        Used for outbound OCPP service connections. Sends BootNotification and
        then keeps routing incoming frames, so remote control requests from the
        service are actually handled instead of sitting unread in the socket.
        """
        # The reader must already be running before call() is issued:
        # ChargePoint.call() sends, then waits on _response_queue, which only
        # route_message feeds. Awaiting the boot call with no reader parked
        # deadlocks for _response_timeout (30s) and raises TimeoutError.
        reader = asyncio.create_task(self.serve_as_csms())
        try:
            response = await self.call(
                call.BootNotification(
                    charge_point_vendor="OCPPProxy",
                    charge_point_model="EVProxy",
                )
            )
            self.authenticated = response.status == RegistrationStatus.accepted
            await reader
        finally:
            if not reader.done():
                reader.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await reader

    async def send_remote_start_transaction(self, connector_id: int, id_tag: str) -> bool:
        """Send RemoteStartTransaction command to charger."""
        try:
            response = await self.call(
                call.RemoteStartTransaction(id_tag=id_tag, connector_id=connector_id)
            )
        except Exception:
            _LOGGER.exception("Failed to send RemoteStartTransaction to charger")
            return False
        else:
            return bool(response.status == RemoteStartStopStatus.accepted)

    async def send_remote_stop_transaction(self, transaction_id: int) -> bool:
        """Send RemoteStopTransaction command to charger."""
        try:
            response = await self.call(call.RemoteStopTransaction(transaction_id=transaction_id))
        except Exception:
            _LOGGER.exception("Failed to send RemoteStopTransaction to charger")
            return False
        else:
            return bool(response.status == RemoteStartStopStatus.accepted)

    @staticmethod
    def _as_enum(enum_cls: Any, value: Any) -> Any:
        """Coerce a charger-supplied string into an OCPP enum, or None.

        Values arrive as raw text from whatever the charger reported and the
        typed constructors reject anything outside the enumeration. Returning
        None lets the caller drop just that event: substituting a plausible
        status such as "available" would report a false state upstream, which is
        worse than a missing update.
        """
        try:
            return enum_cls(value)
        except ValueError:
            return None

    @staticmethod
    def _normalise_meter_values(values: list[Any]) -> list[Any]:
        """Coerce sampledValue.value to a string, as the OCPP 1.6 schema demands.

        SampledValue.value is typed xs:string in 1.6, but plenty of charge points
        emit a JSON number. Forwarding verbatim makes the whole MeterValues
        message fail validation upstream, so every reading from that charger is
        silently lost.
        """
        normalised = []
        for meter_value in values:
            if not isinstance(meter_value, dict):
                normalised.append(meter_value)
                continue
            sampled = meter_value.get("sampledValue")
            if not isinstance(sampled, list):
                normalised.append(meter_value)
                continue
            fixed_samples = []
            for sample in sampled:
                if isinstance(sample, dict) and "value" in sample:
                    value = sample["value"]
                    if not isinstance(value, str):
                        sample = {**sample, "value": str(value)}
                fixed_samples.append(sample)
            normalised.append({**meter_value, "sampledValue": fixed_samples})
        return normalised

    async def _forward_meter_values(self, event: dict[str, Any]) -> None:
        charger_tx = event.get("transaction_id")
        transaction_id = None
        if charger_tx is not None:
            transaction_id = self._upstream_tx_ids.get(int(charger_tx))
            if transaction_id is None:
                # Omit rather than guess: transaction_id is optional on
                # MeterValues, whereas an id the CSMS never issued would be a
                # hard error or would silently attribute energy to another
                # session.
                _LOGGER.debug(
                    "MeterValues for charger transaction %s has no upstream id yet "
                    "for %s; forwarding without transaction_id",
                    charger_tx,
                    self.service_id,
                )
        await self.call(
            call.MeterValues(
                connector_id=event["connector_id"],
                meter_value=self._normalise_meter_values(event["values"]),
                transaction_id=transaction_id,
            )
        )

    async def _forward_transaction_started(self, event: dict[str, Any]) -> None:
        response = await self.call(
            call.StartTransaction(
                connector_id=event["connector_id"],
                id_tag=event["id_tag"],
                meter_start=event["meter_start"],
                timestamp=event["timestamp"],
            )
        )
        upstream_tx = getattr(response, "transaction_id", None)
        if upstream_tx is None:
            # Without an upstream id the matching StopTransaction cannot be
            # forwarded correctly later, so make the gap visible now.
            _LOGGER.warning(
                "Upstream %s returned no transactionId for charger transaction %s; "
                "the matching StopTransaction will be skipped",
                self.service_id,
                event["transaction_id"],
            )
            return
        self._upstream_tx_ids[int(event["transaction_id"])] = int(upstream_tx)
        _LOGGER.debug(
            "Mapped charger transaction %s to upstream %s for %s",
            event["transaction_id"],
            upstream_tx,
            self.service_id,
        )

    async def _forward_transaction_stopped(self, event: dict[str, Any]) -> None:
        charger_tx = int(event["transaction_id"])
        # pop: a long lived connection must not accumulate finished sessions
        upstream_tx = self._upstream_tx_ids.pop(charger_tx, None)
        if upstream_tx is None:
            _LOGGER.warning(
                "Skipping StopTransaction for charger transaction %s on %s: no "
                "upstream transaction id was recorded, and sending an id the "
                "service never issued would corrupt reconciliation",
                charger_tx,
                self.service_id,
            )
            return
        await self.call(
            call.StopTransaction(
                meter_stop=event["meter_stop"],
                timestamp=event["timestamp"],
                transaction_id=upstream_tx,
            )
        )

    async def forward_event_to_service(self, event: dict[str, Any]) -> None:
        """Re-publish a charger event upstream as an OCPP 1.6 message."""
        event_type = event.get("type")

        if event_type == "boot":
            # start() already booted this connection; replaying the charger's
            # BootNotification would be a second, unrelated boot.
            return

        if event_type == "heartbeat":
            await self.call(call.Heartbeat())
        elif event_type == "status":
            _err = self._as_enum(ChargePointErrorCode, event.get("error_code") or "NoError")
            _status = self._as_enum(ChargePointStatus, event["status"])
            if _err is None or _status is None:
                _LOGGER.warning(
                    "Skipping status forward for %s: value outside OCPP 1.6 enum "
                    "(status=%r error_code=%r)",
                    self.service_id,
                    event["status"],
                    event.get("error_code"),
                )
                return
            await self.call(
                call.StatusNotification(
                    connector_id=event["connector_id"],
                    error_code=_err,
                    status=_status,
                    timestamp=event["timestamp"],
                )
            )
        elif event_type == "meter":
            await self._forward_meter_values(event)
        elif event_type == "transaction_started":
            await self._forward_transaction_started(event)
        elif event_type == "transaction_stopped":
            await self._forward_transaction_stopped(event)
        else:
            _LOGGER.debug("Ignoring unknown event type for service: %s", event_type)

    @on("BootNotification")
    async def on_boot_notification(
        self,
        charge_point_vendor: str,
        charge_point_model: str,
        **kwargs: Any,
    ) -> call_result.BootNotification:
        """Handle BootNotification request from charger."""
        event = {
            "type": "boot",
            "vendor": charge_point_vendor,
            "model": charge_point_model,
        }
        await self._broadcast_event(event)
        # Respond to charger
        return call_result.BootNotification(
            current_time=datetime.datetime.now(datetime.UTC).isoformat(),
            interval=10,
            status=RegistrationStatus.accepted,
        )

    @on("Heartbeat")
    async def on_heartbeat(self) -> call_result.Heartbeat:
        """Respond to Heartbeat request and notify subscribers."""
        now = datetime.datetime.now(datetime.UTC).isoformat()
        event = {"type": "heartbeat", "current_time": now}
        await self._broadcast_event(event)
        return call_result.Heartbeat(current_time=now)

    @on("StatusNotification")
    async def on_status_notification(
        self, connector_id: int, error_code: str, status: str, **kwargs: Any
    ) -> call_result.StatusNotification:
        """Handle StatusNotification, broadcast and enforce safety on faults."""
        event = {
            "type": "status",
            "connector_id": connector_id,
            "error_code": error_code,
            "status": status,
        }
        await self._broadcast_event(event)

        # If charger faults or is unavailable, revoke control and alert
        self._handle_charger_fault(status, error_code)
        if status.lower() in ("faulted", "unavailable"):
            await self._send_notification("Charger Fault", f"Status={status}, Error={error_code}")
        return call_result.StatusNotification()

    @on("MeterValues")
    async def on_meter_values(
        self, connector_id: int, meter_value: list[Any], **kwargs: Any
    ) -> call_result.MeterValues:
        """Handle MeterValues and broadcast meter readings."""
        event = {
            "type": "meter",
            "connector_id": connector_id,
            "values": meter_value,
        }
        await self._broadcast_event(event)
        return call_result.MeterValues()

    @on("StartTransaction")
    async def on_start_transaction(
        self,
        connector_id: int,
        id_tag: str,
        meter_start: int,
        timestamp: str,
        **kwargs: Any,
    ) -> call_result.StartTransaction:
        """Handle transaction start: record session and broadcast."""
        # Assign a new transaction ID
        tx_id = self._get_next_transaction_id()
        # Store session start info
        self._store_session(tx_id, connector_id, id_tag, timestamp, meter_start)
        # Notify subscribers
        await self._broadcast_event(
            {
                "type": "transaction_started",
                "transaction_id": tx_id,
                "connector_id": connector_id,
                "id_tag": id_tag,
                "meter_start": meter_start,
                "timestamp": timestamp,
            }
        )
        # Accept start request
        return call_result.StartTransaction(
            transaction_id=tx_id,
            id_tag_info=datatypes.IdTagInfo(status=AuthorizationStatus.accepted),
        )

    @on("StopTransaction")
    async def on_stop_transaction(
        self,
        transaction_id: int,
        meter_stop: int,
        timestamp: str,
        **kwargs: Any,
    ) -> call_result.StopTransaction:
        """Handle transaction stop: finalize session, log usage, and broadcast."""
        # Broadcast stop event
        await self._broadcast_event(
            {
                "type": "transaction_stopped",
                "transaction_id": transaction_id,
                "meter_stop": meter_stop,
                "timestamp": timestamp,
            }
        )
        # Compute and log session if we have start info
        info = self._finalize_session(transaction_id, meter_stop, timestamp)
        if info:
            # Parse timestamps
            try:
                t0 = datetime.datetime.fromisoformat(info["start_time"])
                t1 = datetime.datetime.fromisoformat(timestamp)
                duration = (t1 - t0).total_seconds()
            except Exception:
                duration = 0.0
            # Energy in kWh (meter values are Wh)
            energy = (meter_stop - info.get("start_meter", 0)) / 1000.0
            # Determine backend owner
            backend_id = self.manager.control_owner if self.manager else ""
            await self._send_notification(
                "Charging session ended",
                f"Provider={backend_id}, kWh={energy:.2f}, duration={duration:.0f}s",
            )
        # Accept stop request
        return call_result.StopTransaction(
            id_tag_info=datatypes.IdTagInfo(status=AuthorizationStatus.accepted)
        )
