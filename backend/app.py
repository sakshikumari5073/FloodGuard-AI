import time
import os
import sqlite3
import random
import csv
import io
import json

from urllib.request import Request, urlopen
from urllib.parse import urlencode
from urllib.error import URLError, HTTPError
from datetime import datetime, timezone

from flask import (
    Flask, jsonify, make_response, render_template,
    request, send_from_directory
)
from flask_cors import CORS
from pywebpush import webpush, WebPushException


app = Flask(
    __name__,
    template_folder="../templates",
    static_folder="../static"
)

CORS(app)

PROJECT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))

DB_PATH = os.path.join(PROJECT_DIR, "floodguard.db")

TELEMETRY_CSV_PATH = os.path.join(PROJECT_DIR, "bihar_telemetry_clean.csv")
STATION_SUMMARY_CSV_PATH = os.path.join(PROJECT_DIR, "bihar_station_summary.csv")


# -------------------------------
# WEB PUSH CONFIGURATION
# -------------------------------

VAPID_PUBLIC_KEY = os.environ.get("VAPID_PUBLIC_KEY", "").strip()
VAPID_SUBJECT = os.environ.get(
    "VAPID_SUBJECT",
    "mailto:admin@example.com"
)

# Local private key file fallback.
# On Render, configure VAPID_PRIVATE_KEY as a secret environment variable.
VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY", "").strip()

PRIVATE_KEY_PATH = os.path.join(BACKEND_DIR, "private_key.pem")

if not VAPID_PRIVATE_KEY and os.path.exists(PRIVATE_KEY_PATH):
    VAPID_PRIVATE_KEY = PRIVATE_KEY_PATH


sensor_data = {
    "water_level": 65,
    "rainfall": "Heavy",
    "temperature": 28,
    "humidity": 75,
    "source": "Demo"
}


# -------------------------------
# DATABASE CONNECTION
# -------------------------------

def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


# -------------------------------
# INITIALIZE DATABASE
# -------------------------------

def initialize_database():
    conn = get_connection()

    conn.execute("""
        CREATE TABLE IF NOT EXISTS readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT,
            water_level INTEGER,
            risk TEXT
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS alerts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT,
            water_level INTEGER,
            risk TEXT,
            message TEXT
        )
    """)

    conn.execute("""
        CREATE TABLE IF NOT EXISTS push_subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            endpoint TEXT UNIQUE NOT NULL,
            subscription TEXT NOT NULL
        )
    """)

    if conn.execute("SELECT COUNT(*) FROM readings").fetchone()[0] == 0:
        conn.execute(
            "INSERT INTO readings (timestamp, water_level, risk) VALUES (?, ?, ?)",
            (datetime.now(timezone.utc).isoformat(), 65, "MEDIUM")
        )

    if conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == 0:
        conn.execute(
            """INSERT INTO alerts
            (timestamp, water_level, risk, message)
            VALUES (?, ?, ?, ?)""",
            (
                datetime.now(timezone.utc).isoformat(),
                65,
                "MEDIUM",
                "Water level is elevated. Stay alert and keep monitoring."
            )
        )

    conn.commit()
    conn.close()


# -------------------------------
# VIRTUAL SIMULATOR RISK
# -------------------------------

def calculate_risk(level, rainfall="Low", humidity=0):
    if level >= 70:
        return "HIGH"
    elif level >= 40:
        return "MEDIUM"
    return "LOW"


def get_alert_message(risk):
    if risk == "HIGH":
        return "High virtual demo risk detected. Follow official safety advisories."
    elif risk == "MEDIUM":
        return "Water level is elevated. Stay alert and keep monitoring."

    return "Current demo reading is in the low-risk range."


# -------------------------------
# WEB PUSH NOTIFICATIONS
# -------------------------------

def send_high_push(level):

    if not VAPID_PUBLIC_KEY or not VAPID_PRIVATE_KEY:
        app.logger.warning("VAPID keys are not configured.")
        return

    conn = get_connection()

    subscriptions = conn.execute(
        "SELECT id, subscription FROM push_subscriptions"
    ).fetchall()

    conn.close()

    payload = json.dumps({
        "title": "FloodGuard AI — Virtual Demo Alert",
        "body": (
            f"Virtual water level reached {level} cm. "
            "HIGH demo risk detected. This is not an official flood warning."
        )
    })

    expired_ids = []

    for item in subscriptions:
        try:
            subscription_info = json.loads(item["subscription"])

            webpush(
                subscription_info=subscription_info,
                data=payload,
                vapid_private_key=VAPID_PRIVATE_KEY,
                vapid_claims={"sub": VAPID_SUBJECT}
            )

        except WebPushException as error:
            app.logger.warning("Push delivery failed: %s", error)

            response = getattr(error, "response", None)

            if response is not None and response.status_code in (404, 410):
                expired_ids.append(item["id"])

        except Exception:
            app.logger.exception("Unexpected push notification error")

    if expired_ids:
        conn = get_connection()

        conn.executemany(
            "DELETE FROM push_subscriptions WHERE id = ?",
            [(item_id,) for item_id in expired_ids]
        )

        conn.commit()
        conn.close()


# -------------------------------
# PUSH API: PUBLIC KEY
# -------------------------------

@app.route("/api/push/public-key")
def push_public_key():

    if not VAPID_PUBLIC_KEY:
        return jsonify({
            "success": False,
            "error": "VAPID public key is not configured."
        }), 503

    return jsonify({
        "success": True,
        "publicKey": VAPID_PUBLIC_KEY
    })


# -------------------------------
# PUSH API: SAVE SUBSCRIPTION
# -------------------------------

@app.route("/api/push/subscribe", methods=["POST"])
def push_subscribe():

    subscription = request.get_json(silent=True)

    if not isinstance(subscription, dict):
        return jsonify({
            "success": False,
            "error": "Invalid subscription data."
        }), 400

    endpoint = subscription.get("endpoint")
    keys = subscription.get("keys", {})

    if (
        not isinstance(endpoint, str)
        or not endpoint.startswith("https://")
        or not isinstance(keys, dict)
        or not keys.get("p256dh")
        or not keys.get("auth")
    ):
        return jsonify({
            "success": False,
            "error": "Incomplete push subscription."
        }), 400

    conn = get_connection()

    conn.execute("""
        INSERT INTO push_subscriptions (endpoint, subscription)
        VALUES (?, ?)
        ON CONFLICT(endpoint)
        DO UPDATE SET subscription = excluded.subscription
    """, (
        endpoint,
        json.dumps(subscription)
    ))

    conn.commit()
    conn.close()

    return jsonify({
        "success": True,
        "message": "Push subscription saved successfully."
    })


# -------------------------------
# SAVE VIRTUAL READING
# -------------------------------

def record_reading(level, risk):
    conn = get_connection()

    conn.execute(
        "INSERT INTO readings (timestamp, water_level, risk) VALUES (?, ?, ?)",
        (datetime.now(timezone.utc).isoformat(), level, risk)
    )

    conn.commit()
    conn.close()


# -------------------------------
# SAVE VIRTUAL ALERT
# -------------------------------

def record_alert(level, risk):
    conn = get_connection()

    conn.execute(
        """INSERT INTO alerts
        (timestamp, water_level, risk, message)
        VALUES (?, ?, ?, ?)""",
        (
            datetime.now(timezone.utc).isoformat(),
            level,
            risk,
            get_alert_message(risk)
        )
    )

    conn.commit()
    conn.close()


# -------------------------------
# WEATHER API
# -------------------------------

# Cache for successful API responses
API_CACHE = {}

def fetch_json(url):

    now = time.time()

    # Weather cache: 10 minutes
    # Geocoding cache: 24 hours
    cache_duration = (
        86400 if "geocoding-api.open-meteo.com" in url
        else 600
    )

    cached = API_CACHE.get(url)

    if cached and now - cached["time"] < cache_duration:
        return cached["data"]

    req = Request(
        url,
        headers={"User-Agent": "FloodGuardAI/1.0"}
    )

    with urlopen(req, timeout=12) as response:
        data = json.loads(response.read().decode("utf-8"))

    API_CACHE[url] = {
        "time": now,
        "data": data
    }

    return data



def get_city_coordinates(city):
    params = urlencode({
        "name": city,
        "count": 1,
        "language": "en",
        "countryCode": "IN",
        "format": "json"
    })

    url = "https://geocoding-api.open-meteo.com/v1/search?" + params
    result = fetch_json(url)
    places = result.get("results", [])

    if not places:
        return None

    place = places[0]

    return {
        "city": place.get("name"),
        "state": place.get("admin1"),
        "country": place.get("country"),
        "latitude": place.get("latitude"),
        "longitude": place.get("longitude"),
        "timezone": place.get("timezone")
    }


def get_live_weather(latitude, longitude, timezone_name):
    params = urlencode({
        "latitude": latitude,
        "longitude": longitude,
        "current": (
            "temperature_2m,"
            "relative_humidity_2m,"
            "precipitation,"
            "rain,"
            "weather_code,"
            "wind_speed_10m"
        ),
        "timezone": timezone_name or "Asia/Kolkata"
    })

    url = "https://api.open-meteo.com/v1/forecast?" + params
    result = fetch_json(url)
    current = result.get("current")

    if not current:
        raise ValueError("Weather data is unavailable.")

    return {
        "temperature": current.get("temperature_2m"),
        "humidity": current.get("relative_humidity_2m"),
        "precipitation": current.get("precipitation"),
        "rainfall": current.get("rain"),
        "weather_code": current.get("weather_code"),
        "wind_speed": current.get("wind_speed_10m"),
        "observation_time": current.get("time"),
        "units": result.get("current_units", {})
    }


@app.route("/api/weather")
def live_weather():

    city = request.args.get("city", "Patna").strip()

    if not city or len(city) > 80:
        return jsonify({
            "success": False,
            "error": "Please enter a valid city name."
        }), 400

    try:
        location = get_city_coordinates(city)

        if location is None:
            return jsonify({
                "success": False,
                "error": "City not found. Try another Indian city."
            }), 404

        weather = get_live_weather(
            location["latitude"],
            location["longitude"],
            location["timezone"]
        )

        return jsonify({
            "success": True,
            "source": "Open-Meteo Live Weather API",
            "location": location,
            "weather": weather,
            "data_type": "Weather model data, not a physical sensor reading"
        })

    except (HTTPError, URLError, TimeoutError, ValueError, KeyError) as error:
        app.logger.error("Weather API error: %s", error)

        return jsonify({
            "success": False,
            "error": "Live weather data is temporarily unavailable."
        }), 502

    except Exception:
        app.logger.exception("Unexpected weather API error")

        return jsonify({
            "success": False,
            "error": "Unable to retrieve weather data."
        }), 500


# -------------------------------
# BIHAR HISTORICAL TELEMETRY
# -------------------------------

def read_station_summary():

    if not os.path.exists(STATION_SUMMARY_CSV_PATH):
        raise FileNotFoundError("bihar_station_summary.csv is missing.")

    stations = []

    with open(
        STATION_SUMMARY_CSV_PATH,
        "r",
        newline="",
        encoding="utf-8-sig"
    ) as file:

        reader = csv.DictReader(file)

        for row in reader:
            stations.append({
                "district": row.get("district", ""),
                "station": row.get("station", ""),
                "latitude": row.get("latitude", ""),
                "longitude": row.get("longitude", ""),
                "latest_observation": row.get("latest_observation", ""),
                "latest_water_level_m": row.get("latest_water_level_m", ""),
                "river_name": row.get("river_name", ""),
                "discharge_data_available": row.get("discharge_data_available", ""),
                "record_count": int(float(row.get("record_count") or 0)),
                "first_observation": row.get("first_observation", ""),
                "days_behind_dataset_latest": round(
                    float(row.get("days_behind_dataset_latest") or 0), 2
                )
            })

    return sorted(
        stations,
        key=lambda item: (item["district"], item["station"])
    )


@app.route("/api/telemetry/stations")
def telemetry_stations():

    try:
        stations = read_station_summary()

        return jsonify({
            "success": True,
            "data_type": "Historical Bihar Water Department telemetry dataset",
            "total_stations": len(stations),
            "total_districts": len(set(item["district"] for item in stations)),
            "stations": stations,
            "note": (
                "Historical observations from the supplied CSV. "
                "These are not guaranteed to be live readings or official flood-risk levels."
            )
        })

    except FileNotFoundError as error:
        return jsonify({
            "success": False,
            "error": str(error),
            "hint": "Place bihar_station_summary.csv in the main floodgauard project folder."
        }), 503

    except Exception:
        app.logger.exception("Unable to read Bihar station summary")

        return jsonify({
            "success": False,
            "error": "Unable to read Bihar station data."
        }), 500


# -------------------------------
# BIHAR TELEMETRY HISTORY
# EXACT DUPLICATE FILTER
# -------------------------------

@app.route("/api/telemetry/history")
def telemetry_history():

    station_name = request.args.get("station", "").strip()

    if not station_name:
        return jsonify({
            "success": False,
            "error": "Select a station first."
        }), 400

    try:
        if not os.path.exists(TELEMETRY_CSV_PATH):
            return jsonify({
                "success": False,
                "error": "bihar_telemetry_clean.csv is missing.",
                "hint": "Place bihar_telemetry_clean.csv in the main floodgauard project folder."
            }), 503

        matching_rows = []
        seen_records = set()

        with open(
            TELEMETRY_CSV_PATH,
            "r",
            newline="",
            encoding="utf-8-sig"
        ) as file:

            reader = csv.DictReader(file)

            for row in reader:

                if row.get("station", "").strip() != station_name:
                    continue

                observation_time = row.get("observation_time", "").strip()
                water_level = row.get("water_level_m", "").strip()

                duplicate_key = (
                    station_name,
                    observation_time,
                    water_level
                )

                if duplicate_key in seen_records:
                    continue

                seen_records.add(duplicate_key)

                matching_rows.append({
                    "station": row.get("station", ""),
                    "district": row.get("district", ""),
                    "observation_time": observation_time,
                    "water_level_m": water_level,
                    "latitude": row.get("latitude", ""),
                    "longitude": row.get("longitude", ""),
                    "river_name": row.get("river_name", ""),
                    "discharge_data_available": row.get(
                        "discharge_data_available", ""
                    )
                })

        matching_rows.sort(
            key=lambda item: item["observation_time"]
        )

        if not matching_rows:
            return jsonify({
                "success": False,
                "error": "No historical records found for this station."
            }), 404

        try:
            limit = int(request.args.get("limit", "200"))
        except ValueError:
            limit = 200

        limit = max(10, min(limit, 1000))
        latest_rows = matching_rows[-limit:]

        return jsonify({
            "success": True,
            "station": station_name,
            "district": latest_rows[-1]["district"],
            "total_records": len(matching_rows),
            "returned_records": len(latest_rows),
            "first_observation": matching_rows[0]["observation_time"],
            "latest_observation": matching_rows[-1]["observation_time"],
            "records": latest_rows,
            "unit": "meter",
            "data_type": "Historical telemetry observation",
            "risk_status": "Not classified",
            "note": (
                "Exact duplicate observations have been filtered. "
                "The dataset does not provide station-specific danger levels "
                "or river names for these records. Do not interpret readings "
                "as official flood warnings or compare them with simulator thresholds."
            )
        })

    except Exception:
        app.logger.exception("Unable to read Bihar telemetry history")

        return jsonify({
            "success": False,
            "error": "Unable to load historical telemetry records."
        }), 500


# -------------------------------
# ALL STATIONS DATA QUALITY REPORT
# -------------------------------

@app.route("/api/telemetry/quality")
def telemetry_quality():

    if not os.path.exists(TELEMETRY_CSV_PATH):
        return jsonify({
            "success": False,
            "error": "bihar_telemetry_clean.csv is missing."
        }), 503

    try:
        station_stats = {}
        total_csv_rows = 0
        missing_station_rows = 0

        with open(
            TELEMETRY_CSV_PATH,
            "r",
            newline="",
            encoding="utf-8-sig"
        ) as file:

            reader = csv.DictReader(file)

            for row in reader:
                total_csv_rows += 1
                station = row.get("station", "").strip()

                if not station:
                    missing_station_rows += 1
                    continue

                if station not in station_stats:
                    station_stats[station] = {
                        "station": station,
                        "district": row.get("district", "").strip(),
                        "original_records": 0,
                        "unique_records": 0,
                        "duplicate_records": 0,
                        "missing_timestamps": 0,
                        "missing_water_levels": 0,
                        "latest_observation": "",
                        "seen": set()
                    }

                stats = station_stats[station]
                stats["original_records"] += 1

                observation_time = row.get(
                    "observation_time", ""
                ).strip()

                water_level = row.get(
                    "water_level_m", ""
                ).strip()

                if not observation_time:
                    stats["missing_timestamps"] += 1

                if not water_level:
                    stats["missing_water_levels"] += 1

                duplicate_key = (
                    station,
                    observation_time,
                    water_level
                )

                if duplicate_key in stats["seen"]:
                    stats["duplicate_records"] += 1
                else:
                    stats["seen"].add(duplicate_key)
                    stats["unique_records"] += 1

                if observation_time:
                    if observation_time > stats["latest_observation"]:
                        stats["latest_observation"] = observation_time

        stations = []

        for stats in station_stats.values():
            stats.pop("seen", None)
            stations.append(stats)

        stations.sort(
            key=lambda item: (item["district"], item["station"])
        )

        total_original = sum(item["original_records"] for item in stations)
        total_unique = sum(item["unique_records"] for item in stations)
        total_duplicates = sum(item["duplicate_records"] for item in stations)

        total_missing_timestamps = sum(
            item["missing_timestamps"] for item in stations
        )

        total_missing_water_levels = sum(
            item["missing_water_levels"] for item in stations
        )

        return jsonify({
            "success": True,
            "title": "Bihar Telemetry Data Quality Report",
            "total_csv_rows": total_csv_rows,
            "total_stations": len(stations),
            "total_original_records": total_original,
            "total_unique_records": total_unique,
            "total_duplicate_records": total_duplicates,
            "total_missing_station_rows": missing_station_rows,
            "total_missing_timestamps": total_missing_timestamps,
            "total_missing_water_levels": total_missing_water_levels,
            "stations": stations,
            "duplicate_rule": (
                "Same station, observation timestamp and water-level value "
                "are counted as exact duplicates. Different timestamps "
                "with the same water level are retained."
            ),
            "note": (
                "This is a data-quality report, not a flood-risk assessment. "
                "Original CSV data is not modified."
            )
        })

    except Exception:
        app.logger.exception("Telemetry quality check failed")

        return jsonify({
            "success": False,
            "error": "Unable to generate telemetry quality report."
        }), 500


# -------------------------------
# INITIALIZE DATABASE
# -------------------------------

initialize_database()


# -------------------------------
# HOME PAGE
# -------------------------------

@app.route("/")
def home():
    return render_template("index.html")


# -------------------------------
# DASHBOARD
# -------------------------------

@app.route("/dashboard")
def dashboard():
    return render_template("dashboard.html")


# -------------------------------
# MONITORING PAGE
# -------------------------------

@app.route("/monitoring")
def monitoring():
    return render_template("monitoring.html")


# -------------------------------
# SERVICE WORKER
# -------------------------------

@app.route("/service-worker.js")
def service_worker():

    response = make_response(
        send_from_directory(app.static_folder, "service-worker.js")
    )

    response.headers["Service-Worker-Allowed"] = "/"
    response.headers["Content-Type"] = "application/javascript"

    return response


# -------------------------------
# CURRENT VIRTUAL SENSOR DATA
# -------------------------------

@app.route("/api/data")
def get_data():

    risk = calculate_risk(sensor_data["water_level"])

    return jsonify({
        **sensor_data,
        "risk": risk,
        "message": get_alert_message(risk)
    })


# -------------------------------
# MANUAL WATER LEVEL UPDATE
# -------------------------------

@app.route("/api/update/<int:level>")
def update_data(level):

    if level < 0 or level > 100:
        return jsonify({
            "error": "Invalid water level"
        }), 400

    old_risk = calculate_risk(sensor_data["water_level"])

    sensor_data["water_level"] = level

    risk = calculate_risk(level)

    record_reading(level, risk)
    record_alert(level, risk)

    if risk == "HIGH" and old_risk != "HIGH":
        send_high_push(level)

    return jsonify({
        **sensor_data,
        "risk": risk,
        "message": get_alert_message(risk)
    })


# -------------------------------
# VIRTUAL IOT SIMULATOR
# MANUAL TRIGGER ONLY
# -------------------------------

@app.route("/api/simulate")
def simulate_sensor():

    old_risk = calculate_risk(sensor_data["water_level"])

    level = random.randint(20, 95)
    rainfall = random.choice(["Low", "Moderate", "Heavy"])
    temperature = random.randint(22, 38)
    humidity = random.randint(40, 95)

    sensor_data.update({
        "water_level": level,
        "rainfall": rainfall,
        "temperature": temperature,
        "humidity": humidity,
        "source": "Virtual IoT Simulator"
    })

    risk = calculate_risk(level)

    record_reading(level, risk)
    record_alert(level, risk)

    if risk == "HIGH" and old_risk != "HIGH":
        send_high_push(level)

    return jsonify({
        **sensor_data,
        "risk": risk,
        "message": get_alert_message(risk)
    })


# -------------------------------
# VIRTUAL SIMULATOR HISTORY
# -------------------------------

@app.route("/api/history")
def get_history():

    conn = get_connection()

    total = conn.execute(
        "SELECT COUNT(*) FROM readings"
    ).fetchone()[0]

    rows = conn.execute(
        "SELECT timestamp, water_level, risk FROM readings "
        "ORDER BY id DESC LIMIT 1000"
    ).fetchall()

    conn.close()

    return jsonify({
        "total_records": total,
        "records": [dict(row) for row in reversed(rows)]
    })


# -------------------------------
# VIRTUAL SIMULATOR ALERT HISTORY
# -------------------------------

@app.route("/api/alerts")
def get_alerts():

    conn = get_connection()

    total = conn.execute(
        "SELECT COUNT(*) FROM alerts"
    ).fetchone()[0]

    rows = conn.execute(
        "SELECT timestamp, water_level, risk, message FROM alerts "
        "ORDER BY id DESC LIMIT 1000"
    ).fetchall()

    conn.close()

    return jsonify({
        "total_alerts": total,
        "alerts": [dict(row) for row in rows]
    })


# -------------------------------
# EXPORT VIRTUAL SIMULATOR DATA
# -------------------------------

@app.route("/api/export")
def export_data():

    connection = get_connection()

    readings = connection.execute("""
        SELECT water_level, risk, timestamp
        FROM readings
        ORDER BY id DESC
    """).fetchall()

    connection.close()

    output = io.StringIO()
    writer = csv.writer(output)

    writer.writerow([
        "Water Level (cm)",
        "Risk",
        "Timestamp"
    ])

    for reading in readings:
        writer.writerow([
            reading["water_level"],
            reading["risk"],
            reading["timestamp"]
        ])

    response = make_response(output.getvalue())

    response.headers["Content-Disposition"] = (
        "attachment; filename=floodguard_readings.csv"
    )

    response.headers["Content-Type"] = "text/csv"

    return response


# -------------------------------
# RUN FLASK APPLICATION
# -------------------------------

if __name__ == "__main__":
    app.run(
        host="127.0.0.1",
        port=5000,
        debug=True
    )
