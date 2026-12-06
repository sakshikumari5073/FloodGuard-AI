
import os
import sqlite3
import random
import csv
import io

from flask import Flask, jsonify, make_response, render_template
from flask_cors import CORS
from datetime import datetime, timezone

app = Flask(
    __name__,
    template_folder="../templates",
    static_folder="../static"
)

CORS(app)

# Database path
DB_PATH = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", "floodguard.db")
)

# Initial virtual sensor data
sensor_data = {
    "water_level": 65,
    "rainfall": "Heavy",
    "temperature": 28,
    "humidity": 75,
    "source": "Demo"
}


# Database connection
def get_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


# Initialize database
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


# Consistent water-level risk calculation
def calculate_risk(level, rainfall="Low", humidity=0):

    if level >= 70:
        return "HIGH"

    elif level >= 40:
        return "MEDIUM"

    else:
        return "LOW"


# Alert messages
def get_alert_message(risk):

    if risk == "HIGH":
        return "High flood risk detected. Follow official safety advisories."

    elif risk == "MEDIUM":
        return "Water level is elevated. Stay alert and keep monitoring."

    else:
        return "Current demo reading is in the low-risk range."


# Save reading
def record_reading(level, risk):

    conn = get_connection()

    conn.execute(
        "INSERT INTO readings (timestamp, water_level, risk) VALUES (?, ?, ?)",
        (
            datetime.now(timezone.utc).isoformat(),
            level,
            risk
        )
    )

    conn.commit()
    conn.close()


# Save alert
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


# Initialize database
initialize_database()


# Home page
@app.route("/")
def home():
    return render_template("index.html")


# Dashboard
@app.route("/dashboard")
def dashboard():
    return render_template("dashboard.html")


# Monitoring page
@app.route("/monitoring")
def monitoring():
    return render_template("monitoring.html")


# Current sensor data
@app.route("/api/data")
def get_data():

    risk = calculate_risk(sensor_data["water_level"])

    return jsonify({
        **sensor_data,
        "risk": risk,
        "message": get_alert_message(risk)
    })


# Update water level manually
@app.route("/api/update/<int:level>")
def update_data(level):

    if level < 0 or level > 100:
        return jsonify({"error": "Invalid water level"}), 400

    sensor_data["water_level"] = level

    risk = calculate_risk(level)

    record_reading(level, risk)
    record_alert(level, risk)

    return jsonify({
        **sensor_data,
        "risk": risk,
        "message": get_alert_message(risk)
    })


# Virtual IoT simulator
@app.route("/api/simulate")
def simulate_sensor():

    level = random.randint(20, 95)
    rainfall = random.choice(["Low", "Moderate", "Heavy"])
    temperature = random.randint(22, 38)
    humidity = random.randint(40, 95)

    sensor_data["water_level"] = level
    sensor_data["rainfall"] = rainfall
    sensor_data["temperature"] = temperature
    sensor_data["humidity"] = humidity
    sensor_data["source"] = "Virtual IoT Simulator"

    risk = calculate_risk(level)

    record_reading(level, risk)
    record_alert(level, risk)

    return jsonify({
        **sensor_data,
        "risk": risk,
        "message": get_alert_message(risk)
    })


# Reading history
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

    records = [dict(row) for row in reversed(rows)]

    return jsonify({
        "total_records": total,
        "records": records
    })


# Alert history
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


# Export readings as CSV
@app.route("/api/export")
def export_data():

    connection = get_connection()
    cursor = connection.cursor()

    cursor.execute("""
        SELECT water_level, risk, timestamp
        FROM readings
        ORDER BY id DESC
    """)

    readings = cursor.fetchall()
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


# Run Flask application
if __name__ == "__main__":

    app.run(
        host="127.0.0.1",
        port=5000,
        debug=True
    )
