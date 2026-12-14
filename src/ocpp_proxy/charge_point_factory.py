import itertools
import logging
from collections.abc import Iterator
from typing import Any, ClassVar

from .charge_point_base import ChargePointBase
from .charge_point_v16 import ChargePointV16
from .charge_point_v201 import ChargePointV201

_LOGGER = logging.getLogger(__name__)


class ChargePointFactory:
    """Factory for creating the appropriate ChargePoint implementation based on version."""

    @staticmethod
    def create_charge_point(
        cp_id: str,
        connection: Any,
        version: str | None = None,
        manager: Any = None,
        ha_bridge: Any = None,
        event_logger: Any = None,
        auto_detect: bool = True,
    ) -> ChargePointBase:
        """
        Create a ChargePoint instance based on the specified or detected OCPP version.

        Args:
            cp_id: Charge Point ID
            connection: WebSocket connection
            version: OCPP version ('1.6' or '2.0.1'). If None, will attempt auto-detection.
            manager: Backend manager instance
            ha_bridge: Home Assistant bridge instance
            event_logger: Event logger instance
            auto_detect: Whether to attempt version auto-detection

        Returns:
            ChargePointBase instance for the appropriate OCPP version

        Raises:
            ValueError: If version is unsupported or auto-detection fails
        """

        # If no version specified and auto-detect is enabled, try to detect version
        if version is None and auto_detect:
            version = ChargePointFactory._detect_version(connection)

        # Default to 1.6 if no version could be determined
        if version is None:
            version = "1.6"
            _LOGGER.warning(f"Could not determine OCPP version for {cp_id}, defaulting to 1.6")

        # Normalize version string
        version = version.strip()

        if version == "1.6":
            _LOGGER.info(f"Creating OCPP 1.6 ChargePoint for {cp_id}")
            return ChargePointV16(cp_id, connection, manager, ha_bridge, event_logger)
        if version == "2.0.1":
            _LOGGER.info(f"Creating OCPP 2.0.1 ChargePoint for {cp_id}")
            return ChargePointV201(cp_id, connection, manager, ha_bridge, event_logger)
        raise ValueError(f"Unsupported OCPP version: {version}")

    # Ordered (needle, version) patterns per detection source. First match wins,
    # so more specific needles must come before broader ones.
    _SUBPROTOCOL_PATTERNS: ClassVar[tuple[tuple[str, str], ...]] = (
        ("ocpp1.6", "1.6"),
        ("ocpp2.0.1", "2.0.1"),
        ("ocpp2.0", "2.0.1"),
    )

    _GENERIC_PATTERNS: ClassVar[tuple[tuple[str, str], ...]] = (
        ("1.6", "1.6"),
        ("2.0.1", "2.0.1"),
        ("2.0", "2.0.1"),
    )

    _PATH_PATTERNS: ClassVar[tuple[tuple[str, str], ...]] = (
        ("v1.6", "1.6"),
        ("ocpp16", "1.6"),
        ("1.6", "1.6"),
        ("v2.0.1", "2.0.1"),
        ("ocpp201", "2.0.1"),
        ("2.0.1", "2.0.1"),
        ("v2.0", "2.0.1"),
        ("ocpp20", "2.0.1"),
    )

    @staticmethod
    def _match_version(hint: Any, patterns: tuple[tuple[str, str], ...]) -> str | None:
        """Map a free-form version hint to a supported version, if it matches one."""
        if not hint:
            return None
        lowered = hint.lower()
        for needle, version in patterns:
            if needle in lowered:
                return version
        return None

    @classmethod
    def _detection_hints(cls, connection: Any) -> Iterator[tuple[Any, tuple[tuple[str, str], ...]]]:
        """Yield (hint, patterns) pairs from a connection, in priority order."""
        yield getattr(connection, "subprotocol", None), cls._SUBPROTOCOL_PATTERNS

        headers = getattr(connection, "headers", None) or {}
        yield headers.get("Sec-WebSocket-Protocol", ""), cls._GENERIC_PATTERNS
        yield (
            headers.get("X-OCPP-Version") or headers.get("OCPP-Version") or "",
            (cls._GENERIC_PATTERNS),
        )

        yield getattr(connection, "path", None), cls._PATH_PATTERNS

        query = getattr(connection, "query", None) or {}
        yield query.get("version") or query.get("ocpp_version") or "", cls._GENERIC_PATTERNS

        request = getattr(connection, "request", None)
        if request is not None:
            request_query = getattr(request, "query", None) or {}
            yield (
                request_query.get("version") or request_query.get("ocpp_version") or "",
                cls._GENERIC_PATTERNS,
            )

    @classmethod
    def _detect_version(cls, connection: Any) -> str | None:
        """
        Attempt to detect the OCPP version from a WebSocket connection.

        Detection methods, in priority order:
        1. WebSocket subprotocol
        2. Connection headers (standard and custom)
        3. URL path
        4. Query parameters (direct and on the underlying request)

        Returns None when no hint matches; callers decide the fallback.
        """
        try:
            for hint, patterns in cls._detection_hints(connection):
                version = cls._match_version(hint, patterns)
                if version:
                    _LOGGER.debug("Detected OCPP %s from hint %r", version, hint)
                    return version
            _LOGGER.debug("No OCPP version indicators found in connection")
        except Exception as e:
            _LOGGER.debug("Error during version detection: %s", e)

        return None

    @staticmethod
    def get_supported_versions() -> list[str]:
        """Return list of supported OCPP versions."""
        return ["1.6", "2.0.1"]

    # WebSocket subprotocols announced by OCPP charge points, per version.
    _SUBPROTOCOLS: ClassVar[dict[str, tuple[str, ...]]] = {
        "1.6": ("ocpp1.6", "ocpp1.6j"),
        "2.0.1": ("ocpp2.0.1", "ocpp2.0.1j"),
    }

    @classmethod
    def get_supported_subprotocols(cls) -> tuple[str, ...]:
        """Return the WebSocket subprotocols this proxy is willing to speak."""
        return tuple(itertools.chain.from_iterable(cls._SUBPROTOCOLS.values()))

    @classmethod
    def version_from_subprotocol(cls, subprotocol: str | None) -> str | None:
        """Map a negotiated WebSocket subprotocol onto an OCPP version."""
        if not subprotocol:
            return None
        for version, candidates in cls._SUBPROTOCOLS.items():
            if subprotocol in candidates:
                return version
        return None

    @staticmethod
    def is_version_supported(version: str) -> bool:
        """Check if a given OCPP version is supported."""
        return version in ChargePointFactory.get_supported_versions()


class OCPPServiceFactory:
    """Factory for creating OCPP service clients for outbound connections."""

    @staticmethod
    def create_service_client(
        service_id: str, connection: Any, version: str, manager: Any = None
    ) -> ChargePointBase:
        """
        Create an OCPP service client for outbound connections.

        Args:
            service_id: Service identifier
            connection: WebSocket connection
            version: OCPP version ('1.6' or '2.0.1')
            manager: Backend manager instance

        Returns:
            ChargePointBase instance configured as service client
        """
        # Service clients reuse the same ChargePoint classes but act as a charge
        # point towards the upstream CSMS, so they also carry service_id.
        if version == "1.6":
            return ChargePointV16(service_id, connection, manager, service_id=service_id)
        if version == "2.0.1":
            return ChargePointV201(service_id, connection, manager, service_id=service_id)
        raise ValueError(f"Unsupported OCPP version for service client: {version}")
