import datetime
import logging
from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

from aiohttp import WSMsgType, web

_LOGGER = logging.getLogger(__name__)


class WebSocketDisconnectError(Exception):
    """Raised when the peer closed the connection while awaiting a frame."""


class AioHttpWebSocketAdapter:
    """Present an aiohttp WebSocketResponse with the websockets-style API.

    The ocpp library drives a connection through ``await connection.recv()``
    returning raw text frames, while aiohttp yields WSMessage objects. Without
    this adapter every received frame would be handed to ``route_message`` as a
    WSMessage and rejected as invalid OCPP.
    """

    def __init__(self, ws: web.WebSocketResponse) -> None:
        self._ws = ws

    async def recv(self) -> str | bytes:
        msg = await self._ws.receive()
        if msg.type == WSMsgType.TEXT:
            return str(msg.data)
        if msg.type == WSMsgType.BINARY:
            return bytes(msg.data)
        raise WebSocketDisconnectError(f"connection closed: {msg.type}")

    async def send(self, data: str) -> None:
        await self._ws.send_str(data)

    def __getattr__(self, name: str) -> Any:
        # Everything else (close(), __aenter__, etc.) falls through to aiohttp.
        return getattr(self._ws, name)


class ChargePointBase(ABC):
    """
    Abstract base class for OCPP ChargePoint implementations.
    Provides version-agnostic interface for both OCPP 1.6 and 2.0.1.
    """

    # Declared for the type checker only. Concrete subclasses also inherit the
    # ocpp ChargePoint mixin, and naming these in the class body would shadow
    # the mixin's real implementations through the MRO.
    if TYPE_CHECKING:
        _connection: Any

        def route_message(self, raw_msg: str | bytes) -> Any: ...

    def __init__(
        self,
        cp_id: str,
        connection: Any,
        manager: Any = None,
        ha_bridge: Any = None,
        event_logger: Any = None,
        service_id: str | None = None,
    ) -> None:
        self.cp_id = cp_id
        # Set when this instance fronts an outbound OCPP service rather than an
        # inbound charger, so logs and the status API can name the service.
        self.service_id = service_id or cp_id
        self.authenticated = False
        # Events we deliberately did not forward, by reason. Dropping an event is
        # the safe choice, but it means energy a provider never gets billed for,
        # so it has to be countable rather than only logged once at warning
        # level. See OCPPServiceManager.get_service_status().
        self.forwarding_drops: dict[str, int] = {}
        self.connection = connection
        self.manager = manager
        self.ha_bridge = ha_bridge
        self.event_logger = event_logger
        # Track ongoing sessions: tx_id -> start info
        self._sessions: dict[int, dict[str, Any]] = {}
        self._tx_counter = 0

    @property
    @abstractmethod
    def ocpp_version(self) -> str:
        """Return the OCPP version this implementation supports."""

    def _record_drop(self, reason: str, detail: str, *args: Any) -> None:
        """Count and report an event we chose not to forward upstream.

        Deliberately logs at ERROR level with a running count: the alternative,
        sending an id the service never issued, would corrupt billing for that
        session, so the gap is the correct behaviour. The count is what makes it
        visible that the gap is actually happening.
        """
        total = self.forwarding_drops.get(reason, 0) + 1
        self.forwarding_drops[reason] = total
        _LOGGER.error(
            "Unbilled-risk drop for service %s: %s (running count %d; %s)",
            self.service_id,
            detail % args if args else detail,
            total,
            reason,
        )

    @property
    def connected(self) -> bool:
        """Whether the underlying socket is currently open.

        OCPPServiceManager gated event broadcasting on ``client.connected`` and
        get_service_status() reported it, but nothing ever defined the
        attribute, so both silently saw every service as disconnected.
        """
        connection = self.connection
        if connection is None:
            return False
        # websockets >= 13 exposes an enum; aiohttp (and our adapter, which
        # proxies unknown attributes to the response) exposes .closed.
        state = getattr(connection, "state", None)
        if state is not None:
            return getattr(state, "name", str(state)) == "OPEN"
        closed = getattr(connection, "closed", None)
        if closed is not None:
            return not closed
        return True

    @abstractmethod
    async def forward_event_to_service(self, event: dict[str, Any]) -> None:
        """Re-publish a charger event to an upstream OCPP service.

        Only meaningful for instances created by OCPPServiceFactory; the
        version-specific payload shapes live with the version classes.
        """

    @abstractmethod
    async def start(self) -> None:
        """Start the ChargePoint and handle incoming messages."""

    @abstractmethod
    async def send_remote_start_transaction(self, connector_id: int, id_tag: str) -> bool:
        """Send RemoteStartTransaction command to charger."""

    @abstractmethod
    async def send_remote_stop_transaction(self, transaction_id: int) -> bool:
        """Send RemoteStopTransaction command to charger."""

    def _get_next_transaction_id(self) -> int:
        """Get the next transaction ID."""
        self._tx_counter += 1
        return self._tx_counter

    def _store_session(
        self, tx_id: int, connector_id: int, id_tag: str, timestamp: str, meter_start: int
    ) -> None:
        """Store session start information."""
        self._sessions[tx_id] = {
            "connector_id": connector_id,
            "id_tag": id_tag,
            "start_time": timestamp,
            "start_meter": meter_start,
        }

    def _finalize_session(
        self, tx_id: int, meter_stop: int, timestamp: str
    ) -> dict[str, Any] | None:
        """Finalize session and log usage."""
        info = self._sessions.pop(tx_id, None)
        if info and self.event_logger:
            # Parse timestamps
            try:
                t0 = datetime.datetime.fromisoformat(info["start_time"])
                t1 = datetime.datetime.fromisoformat(timestamp)
                duration = (t1 - t0).total_seconds()
            except Exception as e:
                _LOGGER.debug(f"Failed to parse session timestamps: {e}")
                duration = 0.0
            # Energy in kWh (meter values are Wh)
            energy = (meter_stop - info.get("start_meter", 0)) / 1000.0
            # Revenue calculation placeholder
            revenue = 0.0
            # Determine backend owner
            backend_id = getattr(self.manager, "control_owner", None) if self.manager else ""
            self.event_logger.log_session(backend_id, duration, energy, revenue)
        return info

    async def _broadcast_event(self, event: dict[str, Any]) -> None:
        """Broadcast event to all subscribers."""
        if self.manager:
            await self.manager.broadcast_event(event)

    async def _send_notification(self, title: str, message: str) -> None:
        """Send notification via Home Assistant."""
        if self.ha_bridge:
            await self.ha_bridge.send_notification(title, message)

    def _handle_charger_fault(self, status: str, error_code: str) -> None:
        """Handle charger fault conditions."""
        if status.lower() in ("faulted", "unavailable") and self.manager:
            self.manager.release_control()

    async def serve_as_csms(self) -> None:
        """Act as the CSMS for a charger that connected to us.

        Reads OCPP frames until the peer disconnects and routes them to the
        @on handlers, which supply the CALLERROR/CALLRESULT replies. No
        BootNotification is sent: in this direction the charger is the charge
        point and the one doing the booting.
        """
        while True:
            try:
                message = await self._connection.recv()
            except (ConnectionResetError, WebSocketDisconnectError):
                _LOGGER.info("Charger %s disconnected", self.cp_id)
                return
            await self.route_message(message)
