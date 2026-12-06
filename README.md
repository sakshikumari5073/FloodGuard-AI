
# 🌊 FloodGuard AI
### Smart IoT Flood Monitoring and Early Warning System

FloodGuard AI is a web-based flood monitoring prototype designed to monitor water levels and display flood risk categories through an interactive dashboard.

## 🚀 Features

- Real-time updating virtual sensor simulation
- Water level monitoring
- LOW, MEDIUM and HIGH risk classification
- Interactive monitoring dashboard
- Water level history graph
- Alert history
- SQLite database integration
- CSV data export
- Responsive web interface

## 🛠️ Technologies Used

- Python
- Flask
- HTML
- CSS
- JavaScript
- Chart.js
- SQLite

## 📁 Project Structure

```text
FloodGuard-AI/
│
├── backend/
│   └── app.py
│
├── templates/
│   ├── index.html
│   ├── dashboard.html
│   ├── monitoring.html
│   ├── about.html
│   ├── alerts.html
│   └── safety.html
│
├── static/
│   ├── css/
│   │   └── style.css
│   └── js/
│       └── script.js
│
├── .gitignore
└── README.md
```

## ⚙️ Installation and Setup

### 1. Clone the repository

```bash
git clone https://github.com/sakshikumari5073/FloodGuard-AI.git
```

### 2. Open the project folder

```bash
cd FloodGuard-AI
```

### 3. Install dependencies

```bash
pip install flask flask-cors
```

### 4. Run the application

```bash
python backend/app.py
```

### 5. Open in browser

```text
http://127.0.0.1:5000/
```

## 📊 Risk Classification

| Water Level | Risk |
|---|---|
| 0–39 cm | LOW |
| 40–69 cm | MEDIUM |
| 70–100 cm | HIGH |

## ⚠️ Important Note

This project currently uses virtual IoT sensor simulation and rule-based risk classification. It is an educational prototype, not a validated flood forecasting or emergency warning system. Real sensors and official flood data are not yet integrated.

## 👩‍💻 Developer

**Sakshi Kumari**

B.Tech Computer Science and Engineering

Katihar Engineering College

## 📄 License

This project is currently shared for educational and demonstration purposes.
