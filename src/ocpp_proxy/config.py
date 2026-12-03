import logging
import os
from typing import Any

import yaml

_LOGGER = logging.getLogger(__name__)

# Home Assistant's supervisor writes add-on options as JSON to
# /data/options.json; /data/options.yaml is only used by standalone setups.
# YAML is a superset of JSON, so both parse with safe_load.
CONFIG_CANDIDATES = (
    "/data/options.json",
    "/data/options.yaml",
    # docker-compose mounts ./config into /data, which yields this path
    "/data/config.yaml",
)


class Config:
    """
    Load configuration from Home Assistant add-on options or standalone YAML file.
    """

    _cfg: dict[str, Any]

    def __init__(self, path: str | None = None):
        default_path = os.getenv("ADDON_CONFIG_FILE")
        raw: list[str | None] = [path] if path else [default_path, *CONFIG_CANDIDATES]
        # de-duplicate while preserving priority
        candidates: list[str] = list(dict.fromkeys(p for p in raw if p))
        config_path = next((c for c in candidates if os.path.isfile(c)), None)
        if config_path is None:
            self._cfg = {}
            _LOGGER.warning(
                "No configuration file found (looked in %s); using defaults",
                ", ".join(c for c in candidates if c),
            )
            return
        try:
            with open(config_path) as f:
                self._cfg = yaml.safe_load(f) or {}
        except FileNotFoundError:
            self._cfg = {}
        _LOGGER.info("Loaded configuration from %s", config_path)

    @property
    def allow_shared_charging(self) -> bool:
        """Return whether shared charging is allowed."""
        return bool(self._cfg.get("allow_shared_charging", False))

    @property
    def preferred_provider(self) -> str:
        """Return the preferred provider ID."""
        return str(self._cfg.get("preferred_provider", ""))

    @property
    def blocked_providers(self) -> list[str]:
        """Return list of provider IDs that are always blocked."""
        # Support both old and new terminology for backward compatibility
        value = self._cfg.get("blocked_providers", self._cfg.get("disallowed_providers", []))
        return list(value) if value is not None else []

    @property
    def allowed_providers(self) -> list[str]:
        """Return allowlist of provider IDs; empty means no restrictions."""
        value = self._cfg.get("allowed_providers", [])
        return list(value) if value is not None else []

    # Backward compatibility properties
    @property
    def disallowed_providers(self) -> list[str]:
        """Return list of provider IDs that are always blocked.

        (deprecated: use blocked_providers)
        """
        return self.blocked_providers

    @property
    def presence_sensor(self) -> str:
        """HA entity_id of presence sensor used to block charging when home."""
        return str(self._cfg.get("presence_sensor", ""))

    @property
    def override_input_boolean(self) -> str:
        """HA entity_id of input_boolean to allow shared charging override."""
        return str(self._cfg.get("override_input_boolean", ""))

    @property
    def rate_limit_seconds(self) -> int:
        """Minimum seconds between remote-control requests per backend."""
        return int(self._cfg.get("rate_limit_seconds", 10))

    @property
    def ocpp_services(self) -> list[dict[str, str]]:
        """Return list of OCPP service configurations for outbound connections."""
        value = self._cfg.get("ocpp_services", [])
        return list(value) if value is not None else []

    @property
    def ocpp_version(self) -> str:
        """Return OCPP version to use (1.6 or 2.0.1)."""
        return str(self._cfg.get("ocpp_version", "1.6"))

    @property
    def auto_detect_ocpp_version(self) -> bool:
        """Return whether to auto-detect OCPP version from incoming connections."""
        return bool(self._cfg.get("auto_detect_ocpp_version", True))
