#!/usr/bin/env python3
"""
James Webb Space Telescope (JWST) - Flight Telemetry Dashboard (Fase L2 + Halo 2D)
Interfaz de telemetría directa vía JPL Horizons API (-170) con cálculo real de punto L2
y trazador sinódico 2D de la órbita de halo mediante QPainter.
"""

import sys
import math
import re
import datetime
import requests

from PyQt6.QtCore import Qt, QThread, pyqtSignal, QTimer, QPointF
from PyQt6.QtGui import QPainter, QPen, QBrush, QColor, QFont
from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QFrame, QGridLayout, QProgressBar, QSizePolicy
)
from PyQt6.QtSvgWidgets import QSvgWidget

# Constantes físicas (Sistema Sol - Tierra+Luna)
C_KMS = 299792.458
FACTOR_HILL_L2 = 0.0100357
RADIO_ENROLAMIENTO_HALO_KM = 850000.0
JWST_HORIZONS_ID = "-170"
VENTANA_TRAZA_DIAS = 180  # Período orbital completo (~6 meses) en L2

# ----------------------------------------------------------------------
# Logotipos vectoriales SVG
# ----------------------------------------------------------------------
SVG_NASA_WORM = """
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 110 30" width="110" height="30">
  <text x="5" y="24" font-family="'Helvetica Neue', 'Arial', sans-serif" font-weight="900" font-size="28" fill="#E03C31" letter-spacing="4">NASA</text>
</svg>
"""

SVG_JWST_INSIGNIA = """
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 130 34" width="130" height="34">
  <polygon points="16,4 23,8 23,16 16,20 9,16 9,8" fill="none" stroke="#f5b041" stroke-width="1.6"/>
  <polygon points="23,16 30,20 30,28 23,32 16,28 16,20" fill="none" stroke="#f5b041" stroke-width="1.6"/>
  <polygon points="9,16 16,20 16,28 9,32 2,28 2,20" fill="none" stroke="#f5b041" stroke-width="1.6"/>
  <circle cx="16" cy="18" r="2.2" fill="#ffffff"/>
  <text x="38" y="16" font-family="'Helvetica Neue', 'Arial', sans-serif" font-weight="800" font-size="12" fill="#ffffff" letter-spacing="1">JWST</text>
  <text x="38" y="27" font-family="'Helvetica Neue', 'Arial', sans-serif" font-weight="400" font-size="9" fill="#f5b041" letter-spacing="2">OBSERVATORY</text>
</svg>
"""


# ----------------------------------------------------------------------
# Utilidad matemática: Proyección al marco sinódico rotante centrado en L2
# ----------------------------------------------------------------------
def proyectar_sinodico_l2(vec_jwst, vec_sol):
    """
    Convierte vectores geocéntricos ICRF (JWST y Sol) a coordenadas 2D (rx, ry)
    en kilómetros centradas en el punto matemático L2:
      - rx: eje radial antisolar (+ lejos de la Tierra, - hacia la Tierra/Sol)
      - ry: eje transversal en el plano eclíptico (+ dirección de traslación terrestre)
    """
    x, y, z = vec_jwst[:3]
    sx, sy, sz = vec_sol[:3]

    d_sol = math.sqrt(sx**2 + sy**2 + sz**2)
    # Vector unitario antisolar u_x (de la Tierra hacia L2)
    ux_x, ux_y, ux_z = -sx / d_sol, -sy / d_sol, -sz / d_sol

    # Polo eclíptico aproximado en ICRF (oblicuidad eps = 23.43929 deg)
    eps = math.radians(23.4392911)
    pole_x, pole_y, pole_z = 0.0, -math.sin(eps), math.cos(eps)

    # Vector unitario transversal u_y = pole x u_x (dirección progrado en la órbita)
    uy_x = pole_y * ux_z - pole_z * ux_y
    uy_y = pole_z * ux_x - pole_x * ux_z
    uy_z = pole_x * ux_y - pole_y * ux_x
    norm_uy = math.sqrt(uy_x**2 + uy_y**2 + uy_z**2)
    uy_x, uy_y, uy_z = uy_x / norm_uy, uy_y / norm_uy, uy_z / norm_uy

    # Posición geocéntrica del punto matemático L2
    r_l2 = d_sol * FACTOR_HILL_L2
    l2_x, l2_y, l2_z = ux_x * r_l2, ux_y * r_l2, ux_z * r_l2

    # Vector relativo del JWST respecto a L2
    dx, dy, dz = x - l2_x, y - l2_y, z - l2_z

    # Proyección ortogonal en (rx, ry)
    rx_l2 = dx * ux_x + dy * ux_y + dz * ux_z
    ry_l2 = dx * uy_x + dy * uy_y + dz * uy_z
    dist_3d = math.sqrt(dx**2 + dy**2 + dz**2)

    return rx_l2, ry_l2, dist_3d, r_l2


# ----------------------------------------------------------------------
# Hilo de fondo: Consulta asíncrona a JPL Horizons (En vivo + Histórico 180d)
# ----------------------------------------------------------------------
class TelemetriaWorker(QThread):
    datos_actualizados = pyqtSignal(dict)
    error_ocurrido = pyqtSignal(str)

    def _parsear_bloques_horizons(self, texto):
        match = re.search(r"\$\$SOE(.*?)\$\$EOE", texto, re.DOTALL)
        if not match:
            return []

        lineas = match.group(1).strip().splitlines()
        resultados = []
        # Cada punto en VEC_TABLE='2' ocupa 3 líneas (fecha, XYZ, VXVYVZ)
        for i in range(0, len(lineas), 3):
            bloque = "\n".join(lineas[i:i + 3])
            rx = re.search(r"X\s*=\s*([+-]?\d+\.?\d*E?[+-]?\d*)", bloque)
            ry = re.search(r"Y\s*=\s*([+-]?\d+\.?\d*E?[+-]?\d*)", bloque)
            rz = re.search(r"Z\s*=\s*([+-]?\d+\.?\d*E?[+-]?\d*)", bloque)
            rvx = re.search(r"VX\s*=\s*([+-]?\d+\.?\d*E?[+-]?\d*)", bloque)
            rvy = re.search(r"VY\s*=\s*([+-]?\d+\.?\d*E?[+-]?\d*)", bloque)
            rvz = re.search(r"VZ\s*=\s*([+-]?\d+\.?\d*E?[+-]?\d*)", bloque)

            if rx and ry and rz and rvx and rvy and rvz:
                resultados.append((
                    float(rx.group(1)), float(ry.group(1)), float(rz.group(1)),
                    float(rvx.group(1)), float(rvy.group(1)), float(rvz.group(1))
                ))
        return resultados

    def _consultar_horizons(self, command_id, inicio, fin, step="'1m'"):
        url = "https://ssd.jpl.nasa.gov/api/horizons.api"
        params = {
            "format": "json",
            "COMMAND": f"'{command_id}'",
            "OBJ_DATA": "NO",
            "MAKE_EPHEM": "YES",
            "EPHEM_TYPE": "VECTORS",
            "CENTER": "'500@399'",
            "START_TIME": f"'{inicio}'",
            "STOP_TIME": f"'{fin}'",
            "STEP_SIZE": step,
            "VEC_TABLE": "'2'",
            "REF_SYSTEM": "'ICRF'",
            "OUT_UNITS": "'KM-S'"
        }
        r = requests.get(url, params=params, timeout=15)
        r.raise_for_status()
        return self._parsear_bloques_horizons(r.json().get("result", ""))

    def run(self):
        ahora = datetime.datetime.now(datetime.timezone.utc)
        inicio_live = ahora.strftime("%Y-%m-%d %H:%M")
        fin_live = (ahora + datetime.timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M")

        inicio_hist = (ahora - datetime.timedelta(days=VENTANA_TRAZA_DIAS)).strftime("%Y-%m-%d 00:00")
        fin_hist = ahora.strftime("%Y-%m-%d 00:00")

        try:
            live_jwst = self._consultar_horizons(JWST_HORIZONS_ID, inicio_live, fin_live, "'1m'")
            live_sol = self._consultar_horizons("10", inicio_live, fin_live, "'1m'")

            hist_jwst = self._consultar_horizons(JWST_HORIZONS_ID, inicio_hist, fin_hist, "'1d'")
            hist_sol = self._consultar_horizons("10", inicio_hist, fin_hist, "'1d'")
        except Exception as e:
            self.error_ocurrido.emit(f"Falla de enlace: {e}")
            return

        if not live_jwst or not live_sol:
            self.error_ocurrido.emit("Error al obtener vectores en vivo desde JPL Horizons")
            return

        vec_j = live_jwst[0]
        vec_s = live_sol[0]
        x, y, z, vx, vy, vz = vec_j

        d_tierra = math.sqrt(x**2 + y**2 + z**2)
        v_tierra = math.sqrt(vx**2 + vy**2 + vz**2)
        owlt = d_tierra / C_KMS

        rx_now, ry_now, dist_real_l2, r_l2_tierra = proyectar_sinodico_l2(vec_j, vec_s)
        elongacion_pct = min(100.0, (dist_real_l2 / RADIO_ENROLAMIENTO_HALO_KM) * 100.0)

        # Construir traza histórica proyectada en el marco sinódico de L2
        traza_halo = []
        n_puntos = min(len(hist_jwst), len(hist_sol))
        for i in range(n_puntos):
            px, py, _, _ = proyectar_sinodico_l2(hist_jwst[i], hist_sol[i])
            traza_halo.append((px, py))
        traza_halo.append((rx_now, ry_now))

        metricas = {
            "utc": inicio_live,
            "dist_tierra": f"{d_tierra:,.1f} km",
            "vel_geoc": f"{v_tierra:.4f} km/s",
            "vel_kmh": f"{v_tierra * 3600:,.1f} km/h",
            "dist_l2": f"{dist_real_l2:,.1f} km",
            "sub_l2": f"Centro L2 a {r_l2_tierra:,.0f} km",
            "owlt": f"{owlt:.3f} s",
            "x": f"{x:,.1f} km",
            "y": f"{y:,.1f} km",
            "z": f"{z:,.1f} km",
            "vx": f"{vx:.3f} km/s",
            "vy": f"{vy:.3f} km/s",
            "vz": f"{vz:.3f} km/s",
            "elongacion": elongacion_pct,
            "traza_halo": traza_halo,
            "pos_sinodica": (rx_now, ry_now)
        }
        self.datos_actualizados.emit(metricas)


# ----------------------------------------------------------------------
# Lienzo 2D Nativo con QPainter: Visualizador de Órbita de Halo en L2
# ----------------------------------------------------------------------
class HaloOrbitCanvas(QWidget):
    def __init__(self):
        super().__init__()
        self.traza = []
        self.pos_actual = None
        self.setMinimumHeight(230)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def actualizar_traza(self, traza, pos_actual):
        self.traza = traza
        self.pos_actual = pos_actual
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w = self.width()
        h = self.height()

        # Fondo y borde del radar orbital
        painter.fillRect(0, 0, w, h, QColor("#0d121c"))
        painter.setPen(QPen(QColor("#1a2333"), 1))
        painter.drawRoundedRect(0, 0, w - 1, h - 1, 4, 4)

        cx = w * 0.52
        cy = h * 0.50

        # Escala automática dinámica basada en el radio máximo (mínimo 850,000 km)
        max_km = 850000.0
        for px, py in self.traza:
            max_km = max(max_km, abs(px) * 1.15, abs(py) * 1.15)

        escala = min((w * 0.42) / max_km, (h * 0.42) / max_km)

        def to_screen(km_x, km_y):
            # +km_x hacia la derecha (antisolar), +km_y hacia arriba (progrado)
            return QPointF(cx + km_x * escala, cy - km_y * escala)

        # 1. Anillos concéntricos de referencia alrededor de L2
        font_grid = QFont("Consolas", 8)
        painter.setFont(font_grid)
        for radio_km in (250000, 500000, 750000):
            r_px = radio_km * escala
            pen_ring = QPen(QColor("#1c273a"), 1, Qt.PenStyle.DashLine)
            painter.setPen(pen_ring)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), r_px, r_px)

            painter.setPen(QColor("#465670"))
            painter.drawText(int(cx + r_px + 4), int(cy - 3), f"{radio_km // 1000}k")

        # 2. Ejes principales del marco sinódico
        painter.setPen(QPen(QColor("#233047"), 1))
        painter.drawLine(14, int(cy), w - 14, int(cy))
        painter.drawLine(int(cx), 14, int(cx), h - 14)

        # Etiquetas direccionales
        painter.setPen(QColor("#6a7d9c"))
        painter.drawText(16, int(cy - 6), "← HACIA TIERRA / SOL")
        painter.drawText(w - 135, int(cy - 6), "ESPACIO PROFUNDO →")
        painter.drawText(int(cx + 6), 22, "+Y (PROGRADO)")

        # Título superior izquierdo del módulo gráfico
        font_title = QFont("Segoe UI", 8, QFont.Weight.Bold)
        painter.setFont(font_title)
        painter.setPen(QColor("#5c6b84"))
        painter.drawText(16, 20, f"PROYECCIÓN SINÓDICA 2D DE ÓRBITA DE HALO (ÚLTIMOS {VENTANA_TRAZA_DIAS} DÍAS)")

        # 3. Marcador del Punto L2 matemático en el origen (cx, cy)
        painter.setPen(QPen(QColor("#ffab40"), 1.5))
        painter.drawLine(int(cx - 5), int(cy - 5), int(cx + 5), int(cy + 5))
        painter.drawLine(int(cx - 5), int(cy + 5), int(cx + 5), int(cy - 5))
        painter.setFont(font_grid)
        painter.setPen(QColor("#ffab40"))
        painter.drawText(int(cx + 8), int(cy + 13), "L2")

        # 4. Traza histórica con degradado dorado (espejo JWST)
        if len(self.traza) > 1:
            total = len(self.traza) - 1
            for i in range(total):
                p1 = to_screen(*self.traza[i])
                p2 = to_screen(*self.traza[i + 1])
                alpha = int(45 + 210 * (i / total))
                pen_traj = QPen(QColor(245, 176, 65, alpha), 2.0)
                pen_traj.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(pen_traj)
                painter.drawLine(p1, p2)

            # Punto de inicio de la ventana orbital
            p_ini = to_screen(*self.traza[0])
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(245, 176, 65, 110)))
            painter.drawEllipse(p_ini, 3.0, 3.0)
            painter.setPen(QColor("#7d6b4d"))
            painter.drawText(int(p_ini.x() + 6), int(p_ini.y() + 4), f"-{VENTANA_TRAZA_DIAS}d")

        # 5. Posición actual del James Webb Space Telescope
        if self.pos_actual is not None:
            p_now = to_screen(*self.pos_actual)

            # Halo exterior luminoso
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(0, 230, 118, 55)))
            painter.drawEllipse(p_now, 10.0, 10.0)

            # Núcleo del telescopio
            painter.setBrush(QBrush(QColor("#00e676")))
            painter.setPen(QPen(QColor("#ffffff"), 1.2))
            painter.drawEllipse(p_now, 4.5, 4.5)

            # Etiqueta con coordenadas relativas a L2
            rx_k, ry_k = self.pos_actual
            painter.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
            painter.setPen(QColor("#00e676"))
            painter.drawText(
                int(p_now.x() + 11),
                int(p_now.y() - 4),
                f"JWST ({rx_k / 1000:+.0f}k, {ry_k / 1000:+.0f}k km)"
            )


# ----------------------------------------------------------------------
# Componente de Tarjeta de Métrica
# ----------------------------------------------------------------------
class MetricaCard(QFrame):
    def __init__(self, titulo, valor_inicial="---", subtitulo=""):
        super().__init__()
        self.setObjectName("MetricaCard")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(2)

        self.lbl_titulo = QLabel(titulo.upper())
        self.lbl_titulo.setObjectName("TituloMetrica")

        self.lbl_valor = QLabel(valor_inicial)
        self.lbl_valor.setObjectName("ValorMetrica")

        layout.addWidget(self.lbl_titulo)
        layout.addWidget(self.lbl_valor)

        if subtitulo:
            self.lbl_sub = QLabel(subtitulo)
            self.lbl_sub.setObjectName("SubtituloMetrica")
            layout.addWidget(self.lbl_sub)
        else:
            self.lbl_sub = None

    def set_valor(self, val, sub=None):
        self.lbl_valor.setText(val)
        if sub and self.lbl_sub:
            self.lbl_sub.setText(sub)


# ----------------------------------------------------------------------
# Ventana Principal del Panel
# ----------------------------------------------------------------------
class JWSTDashboard(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("JAMES WEBB SPACE TELESCOPE - FLIGHT TELEMETRY")
        self.resize(900, 740)
        self.worker = None

        self.init_ui()
        self.aplicar_estilos()
        self.iniciar_actualizacion()

    def init_ui(self):
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(20, 16, 20, 16)
        root_layout.setSpacing(12)

        # 1. Cabecera
        header_frame = QFrame()
        header_frame.setObjectName("HeaderFrame")
        header_layout = QHBoxLayout(header_frame)
        header_layout.setContentsMargins(10, 4, 10, 4)

        logo_nasa = QSvgWidget()
        logo_nasa.load(bytearray(SVG_NASA_WORM, encoding="utf-8"))
        logo_nasa.setFixedSize(110, 32)

        title_box = QVBoxLayout()
        title_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_maintitle = QLabel("JAMES WEBB SPACE TELESCOPE (JWST)")
        lbl_maintitle.setObjectName("HeaderTitle")
        lbl_subtitle = QLabel("MISSION OPERATION DASHBOARD | LAGRANGE POINT L2 HALO ORBIT")
        lbl_subtitle.setObjectName("HeaderSubtitle")
        title_box.addWidget(lbl_maintitle, alignment=Qt.AlignmentFlag.AlignCenter)
        title_box.addWidget(lbl_subtitle, alignment=Qt.AlignmentFlag.AlignCenter)

        logo_jwst = QSvgWidget()
        logo_jwst.load(bytearray(SVG_JWST_INSIGNIA, encoding="utf-8"))
        logo_jwst.setFixedSize(130, 34)

        header_layout.addWidget(logo_nasa)
        header_layout.addStretch()
        header_layout.addLayout(title_box)
        header_layout.addStretch()
        header_layout.addWidget(logo_jwst)
        root_layout.addWidget(header_frame)

        # 2. Barra de Estado Orbital en L2
        progress_box = QVBoxLayout()
        progress_box.setSpacing(4)
        self.lbl_prog = QLabel("ESTADO DE MISIÓN: OPERACIONES CIENTÍFICAS EN ÓRBITA DE HALO L2")
        self.lbl_prog.setObjectName("SubseccionLabel")
        self.prog_bar = QProgressBar()
        self.prog_bar.setRange(0, 100)
        self.prog_bar.setValue(0)
        self.prog_bar.setTextVisible(True)
        self.prog_bar.setFormat("Sincronizando estado orbital...")
        progress_box.addWidget(self.lbl_prog)
        progress_box.addWidget(self.prog_bar)
        root_layout.addLayout(progress_box)

        # 3. Grilla de Métricas Principales
        grid_metrics = QGridLayout()
        grid_metrics.setSpacing(10)

        self.c_dist_tierra = MetricaCard("Distancia a la Tierra", "---", "Vía Centro Geocéntrico ICRF")
        self.c_vel_tierra = MetricaCard("Velocidad Geocéntrica", "---", "---")
        self.c_dist_l2 = MetricaCard("Distancia al Punto L2", "---", "Cálculo vectorial antisolar")
        self.c_owlt = MetricaCard("Retardo de Señal (OWLT)", "---", "One-Way Light Time")

        grid_metrics.addWidget(self.c_dist_tierra, 0, 0)
        grid_metrics.addWidget(self.c_vel_tierra, 0, 1)
        grid_metrics.addWidget(self.c_dist_l2, 0, 2)
        grid_metrics.addWidget(self.c_owlt, 0, 3)
        root_layout.addLayout(grid_metrics)

        # 4. Visualizador 2D de la Órbita de Halo en L2
        self.halo_canvas = HaloOrbitCanvas()
        root_layout.addWidget(self.halo_canvas, stretch=1)

        # 5. Marco de Vectores Cartesianos de Estado
        vector_frame = QFrame()
        vector_frame.setObjectName("VectorFrame")
        vec_layout = QVBoxLayout(vector_frame)
        vec_layout.setContentsMargins(14, 10, 14, 10)
        vec_layout.setSpacing(6)

        lbl_vectores = QLabel("VECTORES DE ESTADO (ICRF / J2000 - ORIGEN: CENTRO TERRESTRE)")
        lbl_vectores.setObjectName("SubseccionLabel")
        vec_layout.addWidget(lbl_vectores)

        vec_data_layout = QHBoxLayout()
        self.lbl_pos_x = QLabel("X: ---")
        self.lbl_pos_y = QLabel("Y: ---")
        self.lbl_pos_z = QLabel("Z: ---")
        self.lbl_vel_x = QLabel("VX: ---")
        self.lbl_vel_y = QLabel("VY: ---")
        self.lbl_vel_z = QLabel("VZ: ---")

        for lbl in (self.lbl_pos_x, self.lbl_pos_y, self.lbl_pos_z,
                    self.lbl_vel_x, self.lbl_vel_y, self.lbl_vel_z):
            lbl.setObjectName("EtiquetaVector")
            vec_data_layout.addWidget(lbl)

        vec_layout.addLayout(vec_data_layout)
        root_layout.addWidget(vector_frame)

        # 6. Barra Inferior de Estado
        footer_layout = QHBoxLayout()
        self.lbl_status = QLabel("● ENLACE ESTABLE - DATOS EN VIVO JPL HORIZONS")
        self.lbl_status.setObjectName("StatusOk")
        self.lbl_timestamp = QLabel("UTC: Sincronizando...")
        self.lbl_timestamp.setObjectName("StatusTime")

        footer_layout.addWidget(self.lbl_status)
        footer_layout.addStretch()
        footer_layout.addWidget(self.lbl_timestamp)
        root_layout.addLayout(footer_layout)

    def aplicar_estilos(self):
        self.setStyleSheet("""
            QWidget {
                background-color: #0b0e14;
                color: #c5cdd9;
                font-family: 'Segoe UI', 'Ubuntu', 'Helvetica Neue', sans-serif;
            }
            #HeaderFrame {
                background-color: #121824;
                border: 1px solid #1f293d;
                border-radius: 6px;
            }
            #HeaderTitle {
                color: #ffffff;
                font-size: 15px;
                font-weight: 700;
                letter-spacing: 1px;
            }
            #HeaderSubtitle {
                color: #f5b041;
                font-size: 10px;
                font-weight: 600;
                letter-spacing: 1px;
            }
            #SubseccionLabel {
                color: #5c6b84;
                font-size: 9px;
                font-weight: 700;
                letter-spacing: 1px;
            }
            QProgressBar {
                border: 1px solid #1f293d;
                border-radius: 4px;
                background-color: #121824;
                text-align: center;
                height: 18px;
                color: #ffffff;
                font-size: 10px;
                font-weight: 600;
            }
            QProgressBar::chunk {
                background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                                                  stop:0 #9a6700, stop:0.5 #d4ac0d, stop:1 #f5b041);
                border-radius: 3px;
            }
            #MetricaCard {
                background-color: #121824;
                border: 1px solid #1b2436;
                border-left: 3px solid #f5b041;
                border-radius: 4px;
            }
            #TituloMetrica {
                color: #7a8ba9;
                font-size: 10px;
                font-weight: 600;
                letter-spacing: 0.5px;
            }
            #ValorMetrica {
                color: #ffffff;
                font-size: 17px;
                font-weight: 700;
                font-family: 'Consolas', 'Ubuntu Mono', 'Monospace';
            }
            #SubtituloMetrica {
                color: #f5b041;
                font-size: 9px;
                font-family: 'Consolas', 'Ubuntu Mono', 'Monospace';
            }
            #VectorFrame {
                background-color: #0f141f;
                border: 1px solid #1a2333;
                border-radius: 4px;
            }
            #EtiquetaVector {
                color: #8fa0bd;
                font-size: 11px;
                font-family: 'Consolas', 'Ubuntu Mono', 'Monospace';
            }
            #StatusOk {
                color: #00e676;
                font-size: 10px;
                font-weight: 600;
            }
            #StatusTime {
                color: #7a8ba9;
                font-size: 10px;
                font-family: 'Consolas', 'Ubuntu Mono', 'Monospace';
            }
        """)

    def iniciar_actualizacion(self):
        if self.worker is not None and self.worker.isRunning():
            return
        self.worker = TelemetriaWorker()
        self.worker.datos_actualizados.connect(self.actualizar_ui)
        self.worker.error_ocurrido.connect(self.mostrar_error)
        self.worker.start()

    def actualizar_ui(self, data):
        self.c_dist_tierra.set_valor(data["dist_tierra"])
        self.c_vel_tierra.set_valor(data["vel_geoc"], f"{data['vel_kmh']}")
        self.c_dist_l2.set_valor(data["dist_l2"], data["sub_l2"])
        self.c_owlt.set_valor(data["owlt"])

        self.prog_bar.setValue(int(data["elongacion"]))
        self.prog_bar.setFormat(
            f"OPERACIONAL EN ÓRBITA DE HALO L2 | Radio orbital actual: {data['dist_l2']} (%p%)"
        )

        self.halo_canvas.actualizar_traza(data["traza_halo"], data["pos_sinodica"])

        self.lbl_pos_x.setText(f"X: {data['x']}")
        self.lbl_pos_y.setText(f"Y: {data['y']}")
        self.lbl_pos_z.setText(f"Z: {data['z']}")
        self.lbl_vel_x.setText(f"VX: {data['vx']}")
        self.lbl_vel_y.setText(f"VY: {data['vy']}")
        self.lbl_vel_z.setText(f"VZ: {data['vz']}")

        self.lbl_timestamp.setText(f"UTC: {data['utc']}")
        self.lbl_status.setText("● TELEMETRÍA SINCRONIZADA CON JPL HORIZONS (-170)")
        self.lbl_status.setStyleSheet("color: #00e676; font-size: 10px; font-weight: 600;")

        QTimer.singleShot(60000, self.iniciar_actualizacion)

    def mostrar_error(self, err_msg):
        self.lbl_status.setText(f"▲ {err_msg}")
        self.lbl_status.setStyleSheet("color: #ff5252; font-size: 10px; font-weight: 600;")
        QTimer.singleShot(15000, self.iniciar_actualizacion)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    dashboard = JWSTDashboard()
    dashboard.show()
    sys.exit(app.exec())
