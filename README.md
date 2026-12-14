# OCPP Proxy - Multi-Version EV Charger Sharing

A secure, lightweight OCPP proxy server designed as a Home Assistant add-on that enables intelligent EV charger sharing. Supports both **OCPP 1.6** and **OCPP 2.0.1** protocols with automatic version detection.

The proxy sits between a single EV charger and multiple backend services (energy providers, fleet management, charging networks), allowing multiple third-party services to use spare charger capacity while keeping the homeowner in full control.

## ✨ Key Features

### 🔌 **Multi-Protocol Support**
- **OCPP 1.6** and **OCPP 2.0.1** support with automatic version detection
- WebSocket subprotocol negotiation and header-based version detection
- Unified API across both protocol versions

### 🏠 **Homeowner Control**
- User maintains full control and can override any backend at any time
- Smart arbitration with configurable rules and preferences
- Home Assistant integration for monitoring and manual overrides

### ⚡ **Intelligent Sharing**
- Single charger connection supports multiple backend subscribers
- Multiple chargers can connect at once, each tracked by its charge point id
- Real-time event broadcasting to all connected services
- Automatic control arbitration with safety-first design

### 🔗 **Dual Connection Types**
- **WebSocket Backends**: Traditional services connect to the proxy
- **OCPP Service Clients**: Proxy connects outbound to OCPP services
- Both types compete for control using the same arbitration rules

### 🛡️ **Safety & Security**
- Automatic safety controls prevent conflicts and handle charger faults
- Rate limiting and provider filtering (allowlist/blocklist support)
- Charger fault detection automatically revokes backend control

### 📊 **Monitoring & Analytics**
- Session tracking with SQLite persistence
- Revenue tracking for different providers
- CSV export functionality via REST API
- Real-time status monitoring via Home Assistant

## 🚀 Installation

### Home Assistant Add-on (Recommended)

This repository is a **Home Assistant add-on repository** (not an integration),
so it is installed from the Supervisor's add-on store — HACS is not required.

1. In Home Assistant, go to **Settings → Devices & Services → Add-ons** (or
   **Settings → Add-ons → Add-on Store**)
2. Open **⋮ → Repositories**
3. Add `https://github.com/openchargehub/ocpp-proxy` and reload
4. Select **OCPP Proxy** and install it
5. Open the **Configuration** tab and set your options
6. Start the add-on

> If you use HACS, you can add this repository there to keep track of updates,
> but the add-on itself still installs from the add-on store.

**Connecting your charger:** point it at `ws://<homeassistant.local>:9000`.
Most OCPP charge clients append their charge point identity to that base URL,
so a charger with id `ABCD1234` connects to `ws://<host>:9000/ABCD1234` and that
id is used automatically. `ws://<host>:9000/charger` also works if your charger
lets you set a full path.

### Standalone (Docker Compose)
```yaml
version: '3'
services:
  ocpp_proxy:
    build: .
    environment:
      - HA_URL=http://homeassistant.local:8123
      - HA_TOKEN=YOUR_LONG_LIVED_ACCESS_TOKEN
    ports:
      - '9000:9000'
    volumes:
      - ./config:/data
```

### Development Setup
```bash
# Install dependencies
pip install -r requirements.txt

# Run tests
make test

# Start development server
make run
```

## ⚙️ Configuration

### Basic Configuration (YAML)
```yaml
# OCPP Protocol Settings
ocpp_version: "1.6"              # Default version (1.6 or 2.0.1)
auto_detect_ocpp_version: true   # Auto-detect from connection

# Sharing Control
allow_shared_charging: true
preferred_provider: "energy_provider_1"
rate_limit_seconds: 10

# Home Assistant Integration
presence_sensor: "binary_sensor.someone_home"
override_input_boolean: "input_boolean.charger_override"

# Provider Management
allowed_providers: ["provider1", "provider2"]  # Optional allowlist
blocked_providers: ["spammer"]                 # Optional blocklist

# OCPP Services (Outbound Connections)
ocpp_services:
  - id: "energy_provider"
    url: "ws://provider.com/ocpp"
    version: "1.6"
    auth_type: "basic"
    username: "user"
    password: "pass"
    enabled: true
  
  - id: "fleet_service"
    url: "wss://fleet.com/ocpp/cp001"
    version: "2.0.1"
    auth_type: "token"
    token: "bearer_token_here"
    enabled: true
```

### Version Detection
The proxy automatically detects OCPP versions through:
- WebSocket subprotocol (`ocpp1.6`, `ocpp2.0.1`)
- HTTP headers (`Sec-WebSocket-Protocol`, `X-OCPP-Version`)
- URL query parameters (`?version=2.0.1`)
- URL path patterns (`/charger/v2.0.1`)

## 🔌 API Endpoints

### WebSocket Endpoints
- **`/<charge_point_id>`** - EV charger connection (CSMS role)
  - This is what chargers use when configured with just the base URL, since
    they append their charge point identity themselves
  - Negotiates OCPP via the `ocpp1.6` / `ocpp2.0.1` WebSocket subprotocol,
    then falls back to URL and query hints
  - Multiple chargers can connect at the same time
- **`/charger`** - same handler, for chargers configured with an explicit path
  - Uses `CP-1` unless an id is given via `?id=` or `?chargePointId=`
  - Supports query parameters: `?version=2.0.1`
- **`/backend?id=backend_id`** - Backend service connections
  - Custom protocol for control requests and event subscriptions

### REST API
- **`GET /`** - Web interface with endpoint documentation
- **`GET /sessions`** - Charging sessions as JSON
- **`GET /sessions.csv`** - Charging sessions as CSV
- **`GET /status`** - Backend status, current control owner, and per-service
  `dropped_events` / `unbilled_risk` counters (see Upstream Event Forwarding)
- **`POST /override`** - Manual control override

## 🏗️ Architecture

### Core Components

```
src/ocpp_proxy/
├── main.py                    # Application entry point & HTTP server
├── charge_point_base.py       # Abstract base for version-agnostic interface
├── charge_point_v16.py        # OCPP 1.6 implementation
├── charge_point_v201.py       # OCPP 2.0.1 implementation
├── charge_point_factory.py    # Version-specific instantiation
├── backend_manager.py         # Multi-backend control arbitration
├── ocpp_service_manager.py    # Outbound OCPP service connections
├── config.py                  # Configuration management
├── ha_bridge.py              # Home Assistant API integration
└── logger.py                 # Session tracking & persistence
```

### Protocol Differences Handled
- **OCPP 1.6**: `RemoteStartTransaction`, `StartTransaction`/`StopTransaction`
- **OCPP 2.0.1**: `RequestStartTransaction`, `TransactionEvent` (Started/Ended)
- Automatic message format conversion and enum handling

### Control Flow
1. **Connection**: Charger connects → Version detected → Appropriate handler created
2. **Registration**: Multiple backends subscribe to events and request control
3. **Arbitration**: Smart control arbitration based on rules and preferences
4. **Safety**: Automatic fault handling and user override capabilities

## 🧪 Testing

```bash
# Run all tests
make test

# Run specific test types
make test-unit         # Unit tests only
make test-integration  # Integration tests only
make test-e2e         # End-to-end tests only

# Coverage reporting
make test-coverage     # Generate HTML coverage report
```

Test coverage requirement: **85% minimum**

## 🔧 Development Commands

```bash
# Development
make run              # Start development server
make clean           # Clean temporary files

# Testing
make test            # Run full test suite
make test-quick      # Quick unit tests only

# Quality
make lint            # Code linting (when configured)
make format          # Code formatting (when configured)

# Docker
make docker-build    # Build Docker image
make docker-run      # Run in container
```

## 📊 Use Cases

### Primary Scenario
Homeowner with EV charger wants to:
- Allow energy providers to use spare capacity during off-peak rates
- Let fleet services use charger for delivery vehicles during work hours
- Provide public access through charging networks when on vacation
- Maintain full control with Home Assistant automation

### Example Integrations
- **Energy Providers**: Smart charging during cheap electricity periods
- **Fleet Management**: Scheduled charging for commercial vehicles  
- **Charging Networks**: Revenue sharing through public access
- **Home Automation**: Presence-based blocking and smart overrides

## 🛡️ Safety Features

- **Fault Handling**: Charger faults immediately revoke all backend control
- **Conflict Prevention**: Only one backend can control charger simultaneously
- **User Override**: Always possible via Home Assistant interface
- **Rate Limiting**: Prevents spam requests from backends
- **Provider Filtering**: Allowlist/blocklist support for security

## 🔁 Upstream Event Forwarding

Charger events are re-published to every configured OCPP service as real OCPP
messages (Heartbeat, StatusNotification, MeterValues, and session start/stop).
For OCPP 1.6 the proxy keeps a per-service transaction id map so that
`MeterValues` and `StopTransaction` carry the id **the service issued**, not the
one the charger used — the provider should not be able to tell there is a proxy
in the middle.

**Known, accepted trade-off.** If the proxy cannot map a session to an
upstream id — most likely because that service reconnected mid-session, and
there is no automatic reconnect yet — it **drops the event rather than guess**.
Forwarding an id the service never issued would corrupt that session's billing,
which is worse than a visible gap. Consequences:

- the dropped event is logged at `ERROR` with a running count, and
- `/status` reports it per service as `dropped_events` (by reason) and
  `unbilled_risk` (total).

If `unbilled_risk` is non-zero for a provider, energy was charged that the
provider has not been told about. Restarting the add-on clears the counters but
not the unbilled sessions, so treat it as a signal to reconcile manually.

## 📈 Future Roadmap

### OCPP 2.1 Support (2025 H2)
- Bidirectional charging (V2G) support
- Distributed Energy Resource (DER) control
- Enhanced payment integration
- Battery swapping support

### Planned Features
- Advanced pricing APIs
- Enhanced authentication mechanisms
- Real-time analytics dashboard

## 👤 Author & Maintenance

**Matthew Gall** — <me@matthewgall.dev> · GitHub [@matthewgall](https://github.com/matthewgall)

Maintained under the `openchargehub` organisation, with the add-on published to
the Home Assistant add-on store from this repository.

## 📄 License

Released under the [MIT License](LICENSE) — Copyright (c) 2025-2026 Matthew Gall.

## 🤝 Contributing

Contributions welcome! Please:
1. Run tests: `make test`
2. Follow existing code style
3. Add tests for new features
4. Update documentation

## 🔗 Links

- [OCPP 1.6 Specification](https://openchargealliance.org/protocols/ocpp-16/)
- [OCPP 2.0.1 Specification](https://openchargealliance.org/protocols/ocpp-201/)
- [Home Assistant Add-on Development](https://developers.home-assistant.io/docs/add-ons/)