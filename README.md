# FloodGuard AI

FloodGuard AI is a web-based flood monitoring prototype with a Node.js backend, virtual sensor simulator, telemetry views, and a SQLite database.

## Requirements

- Node.js 22.13 or newer (uses the built-in `node:sqlite` module)
- `npm` (included with Node.js)

## Run locally

```bash
npm start
```

Open [http://localhost:3000](http://localhost:3000). To use another port, set the `PORT` environment variable.

The backend uses only Node.js built-ins for its core functionality. `npm install` optionally installs `web-push` to enable push delivery when VAPID keys are configured:

```bash
npm install
```

Set `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY`, and optionally `VAPID_SUBJECT` to configure Web Push. The private key can alternatively be placed at `backend/private_key.pem`.

## Features

- Virtual water-level, rainfall, temperature, and humidity readings
- LOW, MEDIUM, and HIGH demo-risk classification
- Dashboard, monitoring, history, alerts, and CSV export APIs
- Bihar telemetry station directory, observation history, and data-quality report
- Open-Meteo weather and geocoding integration
- SQLite persistence in `floodguard.db`
- Optional Web Push subscriptions and notifications

## Risk thresholds

| Water level | Risk |
|---|---|
| 0–39 cm | LOW |
| 40–69 cm | MEDIUM |
| 70–100 cm | HIGH |

This is an educational prototype using virtual sensor simulation and external weather-model data. It is not a validated flood forecasting or emergency warning system.
