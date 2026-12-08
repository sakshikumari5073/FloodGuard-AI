import { createServer } from "node:http";
import { readFile, stat } from "node:fs/promises";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { DatabaseSync } from "node:sqlite";

const backendDir = path.dirname(fileURLToPath(import.meta.url));
const projectDir = path.resolve(backendDir, "..");
const templatesDir = path.join(projectDir, "templates");
const staticDir = path.join(projectDir, "static");
const telemetryPath = path.join(projectDir, "bihar_telemetry_clean.csv");
const database = new DatabaseSync(path.join(projectDir, "floodguard.db"));
const port = Number.parseInt(process.env.PORT ?? "3000", 10);
const apiCache = new Map();
const lastWeatherCache = new Map();

const sensorData = {
  water_level: 65,
  rainfall: "Heavy",
  temperature: 28,
  humidity: 75,
  source: "Demo",
};

const mimeTypes = {
  ".css": "text/css; charset=utf-8",
  ".html": "text/html; charset=utf-8",
  ".ico": "image/x-icon",
  ".js": "application/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".png": "image/png",
  ".svg": "image/svg+xml",
};

database.exec(`
  CREATE TABLE IF NOT EXISTS readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT,
    water_level INTEGER,
    risk TEXT
  );
  CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT,
    water_level INTEGER,
    risk TEXT,
    message TEXT
  );
  CREATE TABLE IF NOT EXISTS push_subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    endpoint TEXT UNIQUE NOT NULL,
    subscription TEXT NOT NULL
  );
`);

if (database.prepare("SELECT COUNT(*) AS count FROM readings").get().count === 0) {
  database.prepare(
    "INSERT INTO readings (timestamp, water_level, risk) VALUES (?, ?, ?)",
  ).run(new Date().toISOString(), 65, "MEDIUM");
}

if (database.prepare("SELECT COUNT(*) AS count FROM alerts").get().count === 0) {
  database.prepare(`
    INSERT INTO alerts (timestamp, water_level, risk, message)
    VALUES (?, ?, ?, ?)
  `).run(
    new Date().toISOString(),
    65,
    "MEDIUM",
    "Water level is elevated. Stay alert and keep monitoring.",
  );
}

function calculateRisk(level) {
  if (level >= 70) return "HIGH";
  if (level >= 40) return "MEDIUM";
  return "LOW";
}

function getAlertMessage(risk) {
  if (risk === "HIGH") {
    return "High virtual demo risk detected. Follow official safety advisories.";
  }
  if (risk === "MEDIUM") {
    return "Water level is elevated. Stay alert and keep monitoring.";
  }
  return "Current demo reading is in the low-risk range.";
}

function jsonResponse(response, status, data) {
  response.writeHead(status, { "Content-Type": "application/json; charset=utf-8" });
  response.end(JSON.stringify(data));
}

function textResponse(response, status, body, contentType = "text/plain; charset=utf-8") {
  response.writeHead(status, { "Content-Type": contentType });
  response.end(body);
}

async function serveFile(response, filePath, contentType) {
  try {
    const body = await readFile(filePath);
    response.writeHead(200, {
      "Content-Type": contentType ?? mimeTypes[path.extname(filePath)] ?? "application/octet-stream",
      "Content-Length": body.length,
    });
    response.end(body);
  } catch (error) {
    if (error.code === "ENOENT" || error.code === "EISDIR") {
      textResponse(response, 404, "Not found");
      return;
    }
    throw error;
  }
}

function parseCsv(text) {
  const rows = [];
  let row = [];
  let cell = "";
  let quoted = false;

  for (let index = 0; index < text.length; index += 1) {
    const char = text[index];

    if (quoted) {
      if (char === '"' && text[index + 1] === '"') {
        cell += '"';
        index += 1;
      } else if (char === '"') {
        quoted = false;
      } else {
        cell += char;
      }
    } else if (char === '"') {
      quoted = true;
    } else if (char === ",") {
      row.push(cell);
      cell = "";
    } else if (char === "\n") {
      row.push(cell.replace(/\r$/, ""));
      rows.push(row);
      row = [];
      cell = "";
    } else {
      cell += char;
    }
  }

  if (cell.length > 0 || row.length > 0) {
    row.push(cell.replace(/\r$/, ""));
    rows.push(row);
  }

  if (rows.length === 0) return [];
  const headers = rows.shift().map((header) => header.replace(/^\uFEFF/, ""));
  return rows
    .filter((values) => values.some((value) => value !== ""))
    .map((values) => Object.fromEntries(
      headers.map((header, index) => [header, values[index] ?? ""]),
    ));
}

async function readTelemetryRows() {
  const contents = await readFile(telemetryPath, "utf8");
  return parseCsv(contents);
}

async function fetchJson(url) {
  const now = Date.now();
  const cacheDuration = url.includes("geocoding-api.open-meteo.com")
    ? 24 * 60 * 60 * 1000
    : 60 * 60 * 1000;
  const cached = apiCache.get(url);
  if (cached && now - cached.time < cacheDuration) return cached.data;

  const response = await fetch(url, {
    headers: { "User-Agent": "FloodGuardAI/1.0" },
    signal: AbortSignal.timeout(12_000),
  });
  if (!response.ok) throw new Error(`Open-Meteo returned HTTP ${response.status}`);

  const data = await response.json();
  apiCache.set(url, { time: now, data });
  return data;
}

async function getCityCoordinates(city) {
  const params = new URLSearchParams({
    name: city,
    count: "1",
    language: "en",
    format: "json",
  });
  const result = await fetchJson(
    `https://geocoding-api.open-meteo.com/v1/search?${params}`,
  );
  const place = result.results?.[0];
  if (!place) return null;

  return {
    city: place.name,
    state: place.admin1,
    country: place.country,
    latitude: place.latitude,
    longitude: place.longitude,
    timezone: place.timezone,
  };
}

async function getLiveWeather(latitude, longitude, timezone) {
  const params = new URLSearchParams({
    latitude: String(latitude),
    longitude: String(longitude),
    current: [
      "temperature_2m",
      "relative_humidity_2m",
      "precipitation",
      "rain",
      "weather_code",
      "wind_speed_10m",
    ].join(","),
    timezone: timezone || "Asia/Kolkata",
  });
  const url = `https://api.open-meteo.com/v1/forecast?${params}`;
  const cacheKey = `${latitude},${longitude}`;
  let result;
  let isCached = false;

  try {
    result = await fetchJson(url);
    lastWeatherCache.set(cacheKey, { time: Date.now(), data: result });
  } catch (error) {
    const cached = lastWeatherCache.get(cacheKey);
    if (!cached || Date.now() - cached.time > 24 * 60 * 60 * 1000) throw error;
    result = cached.data;
    isCached = true;
  }

  const current = result.current;
  if (!current) throw new Error("Weather data is unavailable.");

  return {
    temperature: current.temperature_2m,
    humidity: current.relative_humidity_2m,
    precipitation: current.precipitation,
    rainfall: current.rain,
    weather_code: current.weather_code,
    wind_speed: current.wind_speed_10m,
    observation_time: current.time,
    units: result.current_units ?? {},
    is_cached: isCached,
  };
}

async function sendHighPush(level) {
  const publicKey = process.env.VAPID_PUBLIC_KEY?.trim();
  const privateKeyEnv = process.env.VAPID_PRIVATE_KEY?.trim();
  const privateKeyPath = path.join(backendDir, "private_key.pem");
  const privateKey = privateKeyEnv
    || (existsSync(privateKeyPath) ? readFileSync(privateKeyPath, "utf8").trim() : "");
  if (!publicKey || !privateKey) {
    console.warn("Push notification skipped: VAPID keys are not configured.");
    return;
  }

  let webPush;
  try {
    ({ default: webPush } = await import("web-push"));
  } catch (error) {
    if (error.code === "ERR_MODULE_NOT_FOUND") {
      console.warn("Push notification skipped: install the optional web-push package.");
      return;
    }
    throw error;
  }

  webPush.setVapidDetails(
    process.env.VAPID_SUBJECT || "mailto:admin@example.com",
    publicKey,
    privateKey,
  );
  const subscriptions = database.prepare(
    "SELECT id, subscription FROM push_subscriptions",
  ).all();
  const expiredIds = [];

  for (const item of subscriptions) {
    try {
      await webPush.sendNotification(
        JSON.parse(item.subscription),
        JSON.stringify({
          title: "FloodGuard AI — Virtual Demo Alert",
          body: `Virtual water level reached ${level} cm. HIGH demo risk detected. This is not an official flood warning.`,
        }),
      );
    } catch (error) {
      console.warn("Push delivery failed:", error.message);
      if (error.statusCode === 404 || error.statusCode === 410) {
        expiredIds.push(item.id);
      }
    }
  }

  const deleteExpired = database.prepare(
    "DELETE FROM push_subscriptions WHERE id = ?",
  );
  for (const id of expiredIds) deleteExpired.run(id);
}

function recordReading(level, risk) {
  database.prepare(
    "INSERT INTO readings (timestamp, water_level, risk) VALUES (?, ?, ?)",
  ).run(new Date().toISOString(), level, risk);
}

function recordAlert(level, risk) {
  database.prepare(`
    INSERT INTO alerts (timestamp, water_level, risk, message)
    VALUES (?, ?, ?, ?)
  `).run(new Date().toISOString(), level, risk, getAlertMessage(risk));
}

async function readRequestBody(request) {
  const chunks = [];
  let length = 0;
  for await (const chunk of request) {
    length += chunk.length;
    if (length > 1_000_000) {
      const error = new Error("Request body is too large.");
      error.statusCode = 413;
      throw error;
    }
    chunks.push(chunk);
  }
  return JSON.parse(Buffer.concat(chunks).toString("utf8"));
}

async function handleApi(request, response, url) {
  const { pathname, searchParams } = url;

  if (pathname === "/api/data" && request.method === "GET") {
    const risk = calculateRisk(sensorData.water_level);
    jsonResponse(response, 200, { ...sensorData, risk, message: getAlertMessage(risk) });
    return true;
  }

  const updateMatch = pathname.match(/^\/api\/update\/(\d+)$/);
  if (updateMatch && request.method === "GET") {
    const level = Number(updateMatch[1]);
    if (level < 0 || level > 100) {
      jsonResponse(response, 400, { error: "Invalid water level" });
      return true;
    }

    const oldRisk = calculateRisk(sensorData.water_level);
    sensorData.water_level = level;
    const risk = calculateRisk(level);
    recordReading(level, risk);
    recordAlert(level, risk);
    if (risk === "HIGH" && oldRisk !== "HIGH") await sendHighPush(level);
    jsonResponse(response, 200, { ...sensorData, risk, message: getAlertMessage(risk) });
    return true;
  }

  if (pathname === "/api/simulate" && request.method === "GET") {
    const oldRisk = calculateRisk(sensorData.water_level);
    Object.assign(sensorData, {
      water_level: Math.floor(Math.random() * 76) + 20,
      rainfall: ["Low", "Moderate", "Heavy"][Math.floor(Math.random() * 3)],
      temperature: Math.floor(Math.random() * 17) + 22,
      humidity: Math.floor(Math.random() * 56) + 40,
      source: "Virtual IoT Simulator",
    });
    const risk = calculateRisk(sensorData.water_level);
    recordReading(sensorData.water_level, risk);
    recordAlert(sensorData.water_level, risk);
    if (risk === "HIGH" && oldRisk !== "HIGH") {
      await sendHighPush(sensorData.water_level);
    }
    jsonResponse(response, 200, { ...sensorData, risk, message: getAlertMessage(risk) });
    return true;
  }

  if (pathname === "/api/history" && request.method === "GET") {
    const total = database.prepare("SELECT COUNT(*) AS count FROM readings").get().count;
    const records = database.prepare(`
      SELECT timestamp, water_level, risk FROM readings ORDER BY id DESC LIMIT 1000
    `).all().reverse();
    jsonResponse(response, 200, { total_records: total, records });
    return true;
  }

  if (pathname === "/api/alerts" && request.method === "GET") {
    const total = database.prepare("SELECT COUNT(*) AS count FROM alerts").get().count;
    const alerts = database.prepare(`
      SELECT timestamp, water_level, risk, message
      FROM alerts ORDER BY id DESC LIMIT 1000
    `).all();
    jsonResponse(response, 200, { total_alerts: total, alerts });
    return true;
  }

  if (pathname === "/api/export" && request.method === "GET") {
    const readings = database.prepare(`
      SELECT water_level, risk, timestamp FROM readings ORDER BY id DESC
    `).all();
    const escapeCsv = (value) => `"${String(value ?? "").replaceAll('"', '""')}"`;
    const lines = [
      ["Water Level (cm)", "Risk", "Timestamp"].map(escapeCsv).join(","),
      ...readings.map((row) => [
        row.water_level,
        row.risk,
        row.timestamp,
      ].map(escapeCsv).join(",")),
    ];
    response.writeHead(200, {
      "Content-Type": "text/csv; charset=utf-8",
      "Content-Disposition": "attachment; filename=floodguard_readings.csv",
    });
    response.end(lines.join("\r\n"));
    return true;
  }

  if (pathname === "/api/push/public-key" && request.method === "GET") {
    const publicKey = process.env.VAPID_PUBLIC_KEY?.trim();
    if (!publicKey) {
      jsonResponse(response, 503, {
        success: false,
        error: "VAPID public key is not configured.",
      });
    } else {
      jsonResponse(response, 200, { success: true, publicKey });
    }
    return true;
  }

  if (pathname === "/api/push/subscribe" && request.method === "POST") {
    let subscription;
    try {
      subscription = await readRequestBody(request);
    } catch (error) {
      jsonResponse(response, error.statusCode ?? 400, {
        success: false,
        error: error.statusCode ? error.message : "Invalid subscription data.",
      });
      return true;
    }

    if (!subscription || typeof subscription !== "object" || Array.isArray(subscription)) {
      jsonResponse(response, 400, {
        success: false,
        error: "Invalid subscription data.",
      });
      return true;
    }

    const { endpoint, keys } = subscription;
    if (
      typeof endpoint !== "string"
      || !endpoint.startsWith("https://")
      || !keys
      || typeof keys.p256dh !== "string"
      || !keys.p256dh
      || typeof keys.auth !== "string"
      || !keys.auth
    ) {
      jsonResponse(response, 400, {
        success: false,
        error: "Incomplete push subscription.",
      });
      return true;
    }

    database.prepare(`
      INSERT INTO push_subscriptions (endpoint, subscription)
      VALUES (?, ?)
      ON CONFLICT(endpoint) DO UPDATE SET subscription = excluded.subscription
    `).run(endpoint, JSON.stringify(subscription));

    jsonResponse(response, 200, {
      success: true,
      message: "Push subscription saved successfully.",
    });
    return true;
  }

  if (pathname === "/api/telemetry/stations" && request.method === "GET") {
    if (!existsSync(telemetryPath)) {
      jsonResponse(response, 503, {
        success: false,
        error: "bihar_telemetry_clean.csv is missing.",
      });
      return true;
    }

    const records = await readTelemetryRows();
    const stations = new Map();
    for (const record of records) {
      const station = (record.station ?? "").trim();
      if (!station) continue;
      const current = stations.get(station) ?? {
        station,
        district: (record.district ?? "").trim(),
        record_count: 0,
      };
      current.record_count += 1;
      stations.set(station, current);
    }
    const stationList = [...stations.values()].sort(
      (left, right) => left.district.localeCompare(right.district)
        || left.station.localeCompare(right.station),
    );
    jsonResponse(response, 200, {
      success: true,
      total_stations: stationList.length,
      total_districts: new Set(stationList.map((item) => item.district)).size,
      stations: stationList,
    });
    return true;
  }

  if (pathname === "/api/telemetry/history" && request.method === "GET") {
    const stationName = (searchParams.get("station") ?? "").trim();
    if (!stationName) {
      jsonResponse(response, 400, { success: false, error: "Select a station first." });
      return true;
    }
    if (!existsSync(telemetryPath)) {
      jsonResponse(response, 503, {
        success: false,
        error: "bihar_telemetry_clean.csv is missing.",
        hint: "Place bihar_telemetry_clean.csv in the main floodguard project folder.",
      });
      return true;
    }

    const rows = await readTelemetryRows();
    const records = [];
    const seen = new Set();
    for (const row of rows) {
      if ((row.station ?? "").trim() !== stationName) continue;
      const observationTime = (row.observation_time ?? "").trim();
      const waterLevel = (row.water_level_m ?? "").trim();
      const key = JSON.stringify([stationName, observationTime, waterLevel]);
      if (seen.has(key)) continue;
      seen.add(key);
      records.push({
        station: row.station ?? "",
        district: row.district ?? "",
        observation_time: observationTime,
        water_level_m: waterLevel,
        latitude: row.latitude ?? "",
        longitude: row.longitude ?? "",
        river_name: row.river_name ?? "",
        discharge_data_available: row.discharge_data_available ?? "",
      });
    }
    records.sort((left, right) => left.observation_time.localeCompare(right.observation_time));
    if (records.length === 0) {
      jsonResponse(response, 404, {
        success: false,
        error: "No historical records found for this station.",
      });
      return true;
    }

    const requestedLimit = Number.parseInt(searchParams.get("limit") ?? "200", 10);
    const limit = Number.isNaN(requestedLimit)
      ? 200
      : Math.max(10, Math.min(requestedLimit, 1000));
    const latestRows = records.slice(-limit);
    jsonResponse(response, 200, {
      success: true,
      station: stationName,
      district: latestRows.at(-1).district,
      total_records: records.length,
      returned_records: latestRows.length,
      first_observation: records[0].observation_time,
      latest_observation: latestRows.at(-1).observation_time,
      records: latestRows,
      unit: "meter",
      data_type: "Historical telemetry observation",
      risk_status: "Not classified",
      note: "Exact duplicate observations have been filtered. The dataset does not provide station-specific danger levels or river names for these records. Do not interpret readings as official flood warnings or compare them with simulator thresholds.",
    });
    return true;
  }

  if (pathname === "/api/telemetry/quality" && request.method === "GET") {
    if (!existsSync(telemetryPath)) {
      jsonResponse(response, 503, {
        success: false,
        error: "bihar_telemetry_clean.csv is missing.",
      });
      return true;
    }

    const rows = await readTelemetryRows();
    const stationStats = new Map();
    let missingStationRows = 0;
    for (const row of rows) {
      const station = (row.station ?? "").trim();
      if (!station) {
        missingStationRows += 1;
        continue;
      }
      const stats = stationStats.get(station) ?? {
        station,
        district: (row.district ?? "").trim(),
        original_records: 0,
        unique_records: 0,
        duplicate_records: 0,
        missing_timestamps: 0,
        missing_water_levels: 0,
        latest_observation: "",
        seen: new Set(),
      };
      stats.original_records += 1;
      const timestamp = (row.observation_time ?? "").trim();
      const waterLevel = (row.water_level_m ?? "").trim();
      if (!timestamp) stats.missing_timestamps += 1;
      if (!waterLevel) stats.missing_water_levels += 1;
      const duplicateKey = JSON.stringify([station, timestamp, waterLevel]);
      if (stats.seen.has(duplicateKey)) {
        stats.duplicate_records += 1;
      } else {
        stats.seen.add(duplicateKey);
        stats.unique_records += 1;
      }
      if (timestamp > stats.latest_observation) stats.latest_observation = timestamp;
      stationStats.set(station, stats);
    }

    const stations = [...stationStats.values()]
      .map(({ seen, ...stats }) => stats)
      .sort((left, right) => left.district.localeCompare(right.district)
        || left.station.localeCompare(right.station));
    const sum = (field) => stations.reduce((total, item) => total + item[field], 0);
    jsonResponse(response, 200, {
      success: true,
      title: "Bihar Telemetry Data Quality Report",
      total_csv_rows: rows.length,
      total_stations: stations.length,
      total_original_records: sum("original_records"),
      total_unique_records: sum("unique_records"),
      total_duplicate_records: sum("duplicate_records"),
      total_missing_station_rows: missingStationRows,
      total_missing_timestamps: sum("missing_timestamps"),
      total_missing_water_levels: sum("missing_water_levels"),
      stations,
      duplicate_rule: "Same station, observation timestamp and water-level value are counted as exact duplicates. Different timestamps with the same water level are retained.",
      note: "This is a data-quality report, not a flood-risk assessment. Original CSV data is not modified.",
    });
    return true;
  }

  if (pathname === "/api/weather" && request.method === "GET") {
    const city = (searchParams.get("city") ?? "Patna").trim();
    if (!city || city.length > 80) {
      jsonResponse(response, 400, { success: false, error: "Please enter a valid city name." });
      return true;
    }
    try {
      const location = await getCityCoordinates(city);
      if (!location) {
        jsonResponse(response, 404, {
          success: false,
          error: "City not found. Try another Indian city.",
        });
        return true;
      }
      const weather = await getLiveWeather(
        location.latitude,
        location.longitude,
        location.timezone,
      );
      jsonResponse(response, 200, {
        success: true,
        source: weather.is_cached
          ? "Open-Meteo (cached data)"
          : "Open-Meteo Live Weather API",
        location,
        weather,
        data_type: "Weather model data, not a physical sensor reading",
      });
    } catch (error) {
      console.error("Weather API error:", error.message);
      jsonResponse(response, 502, {
        success: false,
        error: "Live weather data is temporarily unavailable.",
      });
    }
    return true;
  }

  return false;
}

async function handleRequest(request, response) {
  response.setHeader("Access-Control-Allow-Origin", "*");
  response.setHeader("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
  response.setHeader("Access-Control-Allow-Headers", "Content-Type");
  if (request.method === "OPTIONS") {
    response.writeHead(204);
    response.end();
    return;
  }

  const url = new URL(request.url, `http://${request.headers.host ?? "localhost"}`);
  if (url.pathname.startsWith("/api/")) {
    if (await handleApi(request, response, url)) return;
    jsonResponse(response, 404, { success: false, error: "Not found." });
    return;
  }

  if (request.method !== "GET" && request.method !== "HEAD") {
    textResponse(response, 405, "Method not allowed");
    return;
  }

  if (url.pathname === "/service-worker.js") {
    const serviceWorkerPath = path.join(staticDir, "service-worker.js");
    if (existsSync(serviceWorkerPath)) {
      response.setHeader("Service-Worker-Allowed", "/");
      await serveFile(response, serviceWorkerPath, "application/javascript; charset=utf-8");
    } else {
      textResponse(response, 404, "Not found");
    }
    return;
  }

  const pages = new Set(["/", "/dashboard", "/monitoring", "/about", "/alerts", "/safety"]);
  if (pages.has(url.pathname)) {
    const pageName = url.pathname === "/" ? "index.html" : `${url.pathname.slice(1)}.html`;
    await serveFile(response, path.join(templatesDir, pageName), "text/html; charset=utf-8");
    return;
  }

  if (url.pathname.startsWith("/static/")) {
    let relativePath;
    try {
      relativePath = decodeURIComponent(url.pathname.slice("/static/".length));
    } catch {
      textResponse(response, 400, "Invalid file path");
      return;
    }
    const targetPath = path.resolve(staticDir, relativePath);
    if (!targetPath.startsWith(`${staticDir}${path.sep}`)) {
      textResponse(response, 403, "Forbidden");
      return;
    }
    const fileInfo = await stat(targetPath).catch(() => null);
    if (!fileInfo?.isFile()) {
      textResponse(response, 404, "Not found");
      return;
    }
    await serveFile(response, targetPath);
    return;
  }

  textResponse(response, 404, "Not found");
}

const server = createServer((request, response) => {
  handleRequest(request, response).catch((error) => {
    console.error("Request failed:", error);
    if (!response.headersSent) {
      jsonResponse(response, 500, { success: false, error: "Internal server error." });
    } else {
      response.destroy(error);
    }
  });
});

server.listen(port, () => {
  console.log(`FloodGuard AI Node backend listening at http://localhost:${port}`);
});
