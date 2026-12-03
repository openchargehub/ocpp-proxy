import asyncio
import datetime
import logging
from typing import Any

from aiohttp import web

from .config import Config

_LOGGER = logging.getLogger(__name__)


class BackendManager:
    """
    Track subscriber backends and manage single active control lock arbitration.
    """

    def __init__(
        self,
        config: Config,
        ha_bridge: Any = None,
        ocpp_service_manager: Any = None,
    ) -> None:
        # Configuration and HA bridge for enforcing policies
        self.config = config
        self.ha = ha_bridge
        self.ocpp_service_manager = ocpp_service_manager
        # Map backend_id → WS connection for event broadcasting
        self.subscribers: dict[str, web.WebSocketResponse] = {}
        self._lock_owner: str | None = None
        self._lock_timer: asyncio.Task[None] | None = None
        # Rate-limiting timestamps per backend
        self._last_request_time: dict[str, datetime.datetime] = {}
        # Reference to app for charge point access
        self._app: Any = None

    @property
    def control_owner(self) -> str | None:
        """Backend id that currently holds the control lock, if any."""
        return self._lock_owner

    def subscribe(self, backend_id: str, ws: web.WebSocketResponse) -> None:
        """Register a new backend subscriber with its WebSocket connection."""
        self.subscribers[backend_id] = ws

    def unsubscribe(self, backend_id: str) -> None:
        """Remove a backend subscriber and release control if it owned the lock."""
        self.subscribers.pop(backend_id, None)
        if self._lock_owner == backend_id:
            self.release_control()

    async def broadcast_event(self, event: Any) -> None:
        """Forward charger event to all subscribers via WebSocket and OCPP services."""
        # Broadcast to WebSocket subscribers. Each event already carries its own
        # "type" discriminator, so it is forwarded unchanged.
        for ws in list(self.subscribers.values()):
            # best-effort send; a slow or dead backend must not stall the others
            try:
                await ws.send_json(event)
            except Exception as e:
                _LOGGER.debug("Failed to send event to backend: %s", e)
                continue

        # Broadcast to OCPP services
        if self.ocpp_service_manager:
            self.ocpp_service_manager.broadcast_event_to_services(event)

    async def request_control(self, backend_id: str) -> bool:
        """Attempt to acquire or preempt control for a backend, enforcing safety rules."""
        if not await self._check_rate_limit(backend_id):
            return False

        if not await self._check_safety_rules(backend_id):
            return False

        return self._try_acquire_control(backend_id)

    async def _check_rate_limit(self, backend_id: str) -> bool:
        """Check rate limiting for backend requests."""
        now = datetime.datetime.now(datetime.UTC)
        last = self._last_request_time.get(backend_id)
        if last and (now - last).total_seconds() < self.config.rate_limit_seconds:
            return False
        self._last_request_time[backend_id] = now
        return True

    async def _get_ha_state(self, entity_id: str | None) -> str | None:
        """Fetch an HA entity state, or None when unset, unavailable or unreadable.

        Returning None keeps callers fail-safe: an unreachable Home Assistant must
        not block charging.
        """
        if not self.ha or not entity_id:
            return None
        try:
            state = await self.ha.get_state(entity_id)
        except Exception as e:
            _LOGGER.debug("HA state lookup failed for %s: %s", entity_id, e)
            return None
        value = state.get("state")
        return value if isinstance(value, str) else None

    async def _check_safety_rules(self, backend_id: str) -> bool:
        """Check all safety rules and policies."""
        # Global shared-charging toggle
        if not self.config.allow_shared_charging:
            return False

        # HA override boolean (must be ON to allow shared charging)
        override = await self._get_ha_state(self.config.override_input_boolean)
        if override is not None and override != "on":
            return False

        # Presence sensor (block while someone is home)
        presence = await self._get_ha_state(self.config.presence_sensor)
        if presence == "home":
            return False

        return self._provider_is_allowed(backend_id)

    def _provider_is_allowed(self, backend_id: str) -> bool:
        """Apply the provider allow/block lists (OCPP services are exempt)."""
        if backend_id.startswith("ocpp_service_"):
            return True
        if backend_id in self.config.blocked_providers:
            return False
        allowed = self.config.allowed_providers
        return not allowed or backend_id in allowed

    def _try_acquire_control(self, backend_id: str) -> bool:
        """Try to acquire control, handling preemption."""
        # Preferred-provider preemption
        if (
            self._lock_owner
            and backend_id == self.config.preferred_provider
            and backend_id != self._lock_owner
        ):
            self.release_control()

        # Grant if free
        if self._lock_owner is None:
            self._lock_owner = backend_id
            self._start_lock_timer()
            return True
        return False

    def release_control(self) -> None:
        """Release the active control lock."""
        self._lock_owner = None
        if self._lock_timer:
            self._lock_timer.cancel()
            self._lock_timer = None

    def _start_lock_timer(self, timeout: int = 60) -> None:
        """Schedule automatic release if control not used within timeout seconds."""
        if self._lock_timer:
            self._lock_timer.cancel()
        self._lock_timer = asyncio.create_task(self._lock_timeout(timeout))

    async def _lock_timeout(self, timeout: int) -> None:
        await asyncio.sleep(timeout)
        self.release_control()

    @property
    def charge_point(self) -> Any:
        """The currently connected charge point, if the app is initialised."""
        if self._app is None:
            return None
        return self._app.get("charge_point")

    def set_app_reference(self, app: Any) -> None:
        """Set reference to the aiohttp app for charge point access."""
        self._app = app

    def get_backend_status(self) -> dict[str, Any]:
        """Get status of all backends including OCPP services."""
        status: dict[str, Any] = {
            "websocket_backends": list(self.subscribers.keys()),
            "lock_owner": self._lock_owner,
            "ocpp_services": {},
        }

        if self.ocpp_service_manager:
            status["ocpp_services"] = self.ocpp_service_manager.get_service_status()

        return status
