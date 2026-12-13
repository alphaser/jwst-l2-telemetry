# James Webb Space Telescope (JWST) — L2 Telemetry Dashboard

Real-time flight telemetry and interactive 3D synodic halo orbit visualizer for NASA's **James Webb Space Telescope (JWST)** at the Sun–Earth **L2 Lagrange point**, powered directly by the **NASA/JPL Horizons API**.

![JWST L2 Telemetry Dashboard](assets/dashboard_jwst_l2_halo_3d_1.png)

## Features

- **Live JPL Horizons Ephemeris (`ICRF / J2000`):** Fetches real-time geocentric state vectors ($X, Y, Z, V_X, V_Y, V_Z$) every 60 seconds without blocking the UI (`QThread`).
- **True Mathematical L2 Distance:** Computes the instantaneous antisolar L2 position from the Sun–Earth Hill sphere factor rather than relying on a fixed $1.5\times 10^6\text{ km}$ approximation.
- **2D Synodic Halo Orbit Plotter (`QPainter`):** Projects the last 180 days of trajectory into a rotating Sun–Earth–L2 synodic frame, stripping out Earth's annual solar revolution to display the true halo loop geometry.
- **CLI Companion (`jwst_tracker.py`):** Lightweight terminal telemetry printout for headless environments or quick checks.

## Visual Gallery

| Dual Mode: JWST + Roman (Isometric 3D) | Dual Mode: Lateral Saddle Profile |
| :---: | :---: |
| ![Dual 3D Isometric](assets/dashboard_jwst_l2_halo_3d_1.png) | ![Dual 3D Lateral](assets/dashboard_jwst_l2_halo_3d_2.png) |

| JWST 3D Inclined Halo Loop | Classic 2D Ecliptic Projection (v1.0.0) |
| :---: | :---: |
| ![JWST 3D Loop](assets/dashboard_jwst_l2_halo_3d_3.png) | ![JWST 2D Projection](assets/dashboard_jwst_l2_halo.png) |

## Project Structure

```text
jwst-l2-telemetry/
├── assets/
│   └── dashboard_jwst_l2_halo.png
├── jwst_dashboard.py
├── jwst_tracker.py
├── jwst_icon.svg
└── README.md
```

## Requirements

- Python 3.10+
- `PyQt6`
- `requests`

On Debian/Ubuntu-based distributions, install dependencies natively via `apt` or inside a virtual environment:

```bash
# Option A: System packages (Debian / Ubuntu)
sudo apt install python3-pyqt6 python3-requests

# Option B: Virtual environment
python3 -m venv .venv
source .venv/bin/activate
pip install PyQt6 requests
```

## Usage

Launch the graphical telemetry dashboard:

```bash
python3 jwst_dashboard.py
```

Or run the terminal telemetry script:

```bash
python3 jwst_tracker.py
```

## Telemetry Source

All ephemeris data is retrieved in real time from [NASA JPL Horizons](https://ssd.jpl.nasa.gov/horizons/) using geocentric state vectors (`CENTER='500@399'`, `REF_SYSTEM='ICRF'`, `OUT_UNITS='KM-S'`).

## License

MIT License — feel free to fork, adapt for other L2 missions (such as Roman or Euclid), and share.

