# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Application Purpose

This is an OCPP 1.6 JSON WebSocket proxy server designed as a Home Assistant add-on that enables secure EV charger sharing. The proxy sits between a single EV charger and multiple backend services (like energy providers, fleet management systems, or charging networks), allowing multiple third-party services to use spare charger capacity while keeping the homeowner in full control.

### Key Goals
- **Homeowner Control**: User maintains full control and can override any backend at any time
- **Safety First**: Automatic safety controls prevent conflicts and handle charger faults
- **Revenue Tracking**: Log usage and revenue from different providers
- **Smart Arbitration**: Intelligent control switching based on user-defined rules
- **Home Assistant Integration**: Seamless integration with HA for configuration and monitoring

## Development Commands

### Running the Application
- **Docker Build**: `docker build -t ocpp-proxy .`
- **Docker Compose**: `docker-compose up` (requires HA_URL and HA_TOKEN environment variables)
- **Direct Python**: `poetry run python -m ocpp_proxy.main` (or `make run`)
- **Port**: Application runs on port 9000 by default (configurable via PORT environment variable)

### Dependencies
- Install Python dependencies: `poetry install` (or `make install-dev` for development)
- Main dependencies: `ocpp`, `aiohttp`, `websockets`, `PyYAML`
- Development dependencies: `pytest`, `pytest-asyncio`, `pytest-aiohttp`, `pytest-mock`, `pytest-cov`, `aioresponses`

### Testing and Linting
- **Test Framework**: pytest with async support
- **Coverage**: pytest-cov with 85% minimum coverage requirement
- **Test Types**: Unit, integration, and end-to-end tests
- **Run Tests**: `python run_tests.py` or `make test`
- **Quick Tests**: `make test-unit` (unit tests only)
- **Coverage Report**: `make test-coverage` (generates HTML report)
- **Test Database**: Temporary SQLite databases for testing
- **Linting**: Not yet configured (placeholder in Makefile)

## Architecture Overview

This is an OCPP 1.6 JSON WebSocket proxy server that sits between a single EV charger and multiple backend services, designed as a Home Assistant add-on. The system supports two types of backend connections:

1. **WebSocket Backends**: Traditional backend services that connect to the proxy via WebSocket
2. **OCPP Service Clients**: The proxy acts as an OCPP client connecting outbound to external OCPP services (charging networks, energy providers, etc.)

### Core Components

- **main.py**: Application entry point and aiohttp web server setup
  - Handles WebSocket connections for chargers (`/<charge_point_id>` and `/charger`)
    and backends (`/backend`); charge points are tracked in `app["charge_points"]`
  - Provides REST API endpoints for sessions, status, and control override
  - Serves a simple web interface at `/`

- **charge_point.py**: OCPP 1.6 session management using python-ocpp
  - Handles charger communication (BootNotification, Heartbeat, StatusNotification, MeterValues)
  - Manages transaction lifecycle (StartTransaction, StopTransaction)
  - Broadcasts events to backend subscribers

- **backend_manager.py**: Multi-backend subscription and control arbitration
  - Manages WebSocket connections from multiple backend services
  - Enforces single active control session with smart arbitration
  - Implements rate limiting and policy enforcement

- **config.py**: Configuration management for Home Assistant add-on and standalone modes
  - Loads the first existing file from `$ADDON_CONFIG_FILE`, `/data/options.json`
    (what the HA supervisor writes) then `/data/options.yaml`; warns and uses
    defaults when none is found
  - Supports provider allowlisting/blocklisting, presence sensors, override controls

- **ha_bridge.py**: Home Assistant API integration
  - Handles authentication and state queries via HA REST API
  - Sends persistent notifications for charging events
  - Supports WebSocket connection for real-time updates

- **logger.py**: Session tracking and revenue logging
  - Persists charging sessions to SQLite database
  - Tracks backend usage, duration, energy consumption, and revenue
  - Provides CSV export functionality

- **ocpp_service_manager.py**: Outbound OCPP client connection management
  - Manages connections to external OCPP services as a charge point client
  - Handles authentication (basic, token-based, or none)
  - Forwards charger events to OCPP services and processes control requests
  - Integrates with backend manager for unified control arbitration

### Key Design Patterns

1. **Single Charger, Multiple Backends**: One charger connects as OCPP client, multiple backends subscribe via WebSocket or OCPP service connections
2. **Dual Connection Types**: Supports both inbound WebSocket connections and outbound OCPP service connections
3. **Control Arbitration**: Only one backend can control the charger at a time, with smart preemption rules
4. **Event Broadcasting**: All charger events are broadcast to all connected backends (WebSocket and OCPP services) in real-time
5. **Safety First**: Charger faults automatically revoke control; user override always possible
6. **Home Assistant Integration**: Uses HA entities for policy enforcement and notifications

### Control Arbitration Rules

The system implements sophisticated control arbitration:
- **Idle State**: First provider requesting `RemoteStartTransaction` gains control
- **Active Session**: Control is held until transaction ends or times out (60 seconds)
- **Preferred Provider**: Can preempt other providers if configured
- **User Presence**: Charging blocked if user is home (via HA presence sensor)
- **Manual Override**: User can override any backend via HA dashboard
- **Rate Limiting**: Prevents spam requests (configurable, default 10 seconds)
- **Auto-Release**: Control automatically released on backend disconnect or session timeout

### Safety Controls

- **Fault Handling**: Charger faults (`Faulted`, `Emergency`) immediately revoke control
- **Conflict Prevention**: Only one provider can control charger simultaneously
- **Stale Session Protection**: Auto-release if session isn't started within timeout
- **User Override**: Always possible via Home Assistant interface
- **Provider Filtering**: Allowlist/blocklist support for backend services

### Upstream Event Forwarding Contract

`OCPPServiceManager.broadcast_event_to_services` dispatches to
`ChargePointBase.forward_event_to_service`, which is **version specific**: the
manager stays agnostic about OCPP payload shapes, matching how
`send_remote_start_transaction` already works. Do not move payload construction
back into the manager.

- `boot` is intentionally not replayed - `start()` already booted that
  connection, so forwarding the charger's BootNotification would be a second,
  unrelated boot.
- OCPP 1.6 lets the CSMS return its own `transactionId`; `_upstream_tx_ids` maps
  charger id -> upstream id and it is replayed on `MeterValues` and
  `StopTransaction`. OCPP 2.0.1 needs no map (its `TransactionEvent` response
  carries no transaction id, so the charger's id is already correct upstream).
- OCPP 1.6 types `SampledValue.value` as `xs:string`; many chargers send numbers,
  so `_normalise_meter_values` coerces them or the whole message is rejected
  upstream and the reading is lost.
- **Accepted trade-off:** when a session cannot be mapped (typically an upstream
  reconnect mid-session - there is no automatic reconnect yet), the event is
  **dropped, never guessed**. Forwarding an id the service never issued would
  corrupt billing. Drops increment `forwarding_drops`, log at `ERROR`, and are
  exposed via `get_service_status()` as `dropped_events` / `unbilled_risk`.
  Do not "fix" this by substituting a plausible id.
- These paths must be tested against a **real websockets server**. Patching
  `websockets.connect` and the factory is what let the forwarding no-op survive:
  the old tests set `connected = True` by hand on mocks, while production never
  defined `connected` at all, so the gate never opened.

### Database Schema

SQLite database (`usage_log.db`) with single table:
```sql
CREATE TABLE sessions (
    timestamp TEXT,
    backend_id TEXT,
    duration_s REAL,
    energy_kwh REAL,
    revenue REAL
)
```

### Configuration Options

Configuration loaded from YAML with these key settings:
- `allow_shared_charging`: Global enable/disable for backend sharing
- `preferred_provider`: Backend ID that gets priority for control
- `presence_sensor`: HA entity to block charging when home
- `override_input_boolean`: HA entity for manual override
- `rate_limit_seconds`: Minimum time between control requests per backend
- `ocpp_services`: Array of OCPP service configurations for outbound connections

#### OCPP Service Configuration
Each OCPP service entry supports:
- `id`: Unique identifier for the service
- `url`: WebSocket URL for the OCPP service
- `auth_type`: Authentication method ('none', 'basic', 'token')
- `username`/`password`: Basic authentication credentials
- `token`: Bearer token for token-based authentication
- `enabled`: Whether the service connection is enabled

### WebSocket API

**Charger endpoints** (`/<charge_point_id>`, `/charger`): OCPP JSON WebSocket
protocol. Charge points normally append their identity to the base URL, so
`ws://host:9000/ABCD1234` is the real-world path and must keep working.
The negotiated `ocpp1.6` / `ocpp2.0.1` subprotocol is the strongest version
signal, then URL/query hints, then configured defaults.

**Backend endpoint** (`/backend?id=backend_id`): Custom protocol for backend services
- Receives: `{"action": "RemoteStartTransaction", "connector_id": 1, "id_tag": "user123"}`
- Sends: Events like `{"type": "event", "type": "heartbeat", "current_time": "..."}`

**OCPP Service Connections**: Standard OCPP 1.6 JSON WebSocket protocol
- Proxy acts as charge point client connecting to external OCPP services
- Supports RemoteStartTransaction and RemoteStopTransaction commands from services
- Forwards all charger events (StatusNotification, MeterValues, etc.) to connected services

### Environment Variables

- `HA_URL`: Home Assistant URL for API access
- `HA_TOKEN`: Long-lived access token for HA authentication
- `PORT`: WebSocket server port (default: 9000)
- `LOG_DB_PATH`: SQLite database file path (default: usage_log.db)
- `ADDON_CONFIG_FILE`: Optional explicit config path; when unset the loader
  tries `/data/options.json` then `/data/options.yaml`

### Use Cases

**Primary Use Case**: Homeowner with EV charger wants to:
1. Allow energy providers to use spare capacity when away from home
2. Maintain full control and override capability
3. Track usage and revenue from different providers
4. Integrate with existing Home Assistant smart home setup

**Example Scenarios**:
- Energy provider can start charging when electricity is cheap (off-peak rates)
- Fleet management system can use charger for delivery vehicles during work hours
- Charging network can offer public access when homeowner is on vacation
- Smart home automation can block charging when user is home or override for emergencies

### Implementation Notes

- Built using python-ocpp library for OCPP 1.6 compliance
- Designed for lightweight deployment as Home Assistant add-on
- Can also run standalone via Docker Compose
- SQLite for simple session persistence
- aiohttp for WebSocket and HTTP API
- websockets library for outbound OCPP service connections
- Real-time event broadcasting to all connected backend services (WebSocket and OCPP)
- Unified control arbitration across both connection types
- Future extensibility for pricing APIs and advanced authentication

### Backend Control Flow

1. **WebSocket Backends**: Connect to `/backend?id=backend_id` → Request control → Send actions
2. **OCPP Services**: Proxy connects as client → Service sends RemoteStartTransaction → Proxy arbitrates control
3. **Control Arbitration**: Both backend types compete for single control lock with same rules
4. **Event Broadcasting**: All charger events sent to both WebSocket subscribers and OCPP services

## Testing Infrastructure

### Test Organization
- **Unit Tests**: Test individual components in isolation
- **Integration Tests**: Test component interactions and HTTP/WebSocket endpoints
- **End-to-End Tests**: Test complete OCPP flows and scenarios
- **Fixtures**: Shared test data and mock objects in `tests/conftest.py`

### Test Files Structure
```
tests/
├── conftest.py                 # Shared fixtures and configuration
├── fixtures/                   # Test configuration files
│   ├── test_config.yaml       # Full test configuration
│   └── minimal_config.yaml    # Minimal test configuration
├── test_config.py             # Config class tests
├── test_backend_manager.py    # Backend manager tests
├── test_charge_point.py       # Charge point tests
├── test_ocpp_service_manager.py # OCPP service tests
├── test_ha_bridge.py          # Home Assistant bridge tests
├── test_logger.py             # Event logger tests
├── test_main.py               # Main application integration tests
└── test_e2e_ocpp_flows.py     # End-to-end OCPP flow tests
```

### Test Commands
- `python run_tests.py` - Run all tests with options
- `make test` - Run complete test suite
- `make test-unit` - Run unit tests only
- `make test-integration` - Run integration tests only
- `make test-e2e` - Run end-to-end tests only
- `make test-coverage` - Generate HTML coverage report
- `pytest tests/ -m unit` - Run unit tests with pytest directly
- `pytest tests/ -k "test_specific_function"` - Run specific test

### Test Markers
- `@pytest.mark.unit` - Unit test marker
- `@pytest.mark.integration` - Integration test marker  
- `@pytest.mark.e2e` - End-to-end test marker
- `@pytest.mark.slow` - Slow running test marker

### Coverage Requirements
- Minimum 85% code coverage enforced
- HTML coverage reports generated in `htmlcov/`
- Coverage includes all source files in `src/ocpp_proxy/`

### Mock Objects and Fixtures
- Comprehensive mock objects for all external dependencies
- Temporary databases for testing persistence
- Mock WebSocket connections for testing real-time communication
- Sample test data for various scenarios

### Test Database
- Uses temporary SQLite databases for each test
- Automatic cleanup after test completion
- In-memory databases for fast unit tests
- Populated test databases with sample data available

## Home Assistant Add-on Layout

The repository is an **HA add-on repository**, not an integration:

- `repository.json` at the root marks it as an add-on repository. Keys are
  `name`, `url` and singular `maintainer` (a string) - the supervisor schema uses
  `extra=REMOVE_EXTRA`, so a `maintainers` list is silently dropped and the store
  shows the maintainer as Unknown. Do not keep both `repository.yaml` and
  `repository.json`: the supervisor globs `repository.*` and picks the first
  match with no suffix priority.
- `addons/ocpp-proxy/config.yaml` is the single add-on manifest
- `addons/ocpp-proxy/run.sh` is the container entrypoint

The add-on uses `image: ghcr.io/openchargehub/ocpp-proxy`, which the root
`Dockerfile` publishes via `.github/workflows/docker.yml`. Keep the manifest
`version` and `pyproject.toml` version in step; `hacs.yml` enforces it.

Do not copy `src/` into `addons/ocpp-proxy/`. Add-on schema must use HA's own
syntax (`bool`, `str?`, `int(1,300)`, `list(a|b)`) - JSON Schema (`type:`
nodes) makes the store reject the repository.
