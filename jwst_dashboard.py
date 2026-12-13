#!/usr/bin/env python3
"""
James Webb Space Telescope (JWST) - Flight Telemetry Dashboard v1.1.0
Visor 3D interactivo (rotación libre + zoom) de la órbita de halo en L2
mediante proyección perspectiva nativa en QPainter y JPL Horizons API (-170).
"""

import sys
import math
import re
import datetime
import requests

from PyQt6.QtCore import Qt, QThread, pyqtSignal, QTimer, QPointF
from PyQt6.QtGui import QPainter, QPen, QBrush, QColor, QFont, QIcon
from PyQt6.QtWidgets import (
    QApplication, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QFrame, QGridLayout, QProgressBar, QSizePolicy, QPushButton
)
from PyQt6.QtSvgWidgets import QSvgWidget

# Constantes físicas (Sistema Sol - Tierra+Luna)
C_KMS = 299792.458
FACTOR_HILL_L2 = 0.0100357
RADIO_ENROLAMIENTO_HALO_KM = 850000.0
JWST_HORIZONS_ID = "-170"
VENTANA_TRAZA_DIAS = 180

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
# Utilidad matemática: Proyección 3D al marco sinódico rotante en L2
# ----------------------------------------------------------------------
def proyectar_sinodico_l2_3d(vec_obj, vec_sol):
    """
    Convierte vectores geocéntricos ICRF a coordenadas 3D (rx, ry, rz) en km
    centradas en el punto matemático L2:
      - rx: eje radial antisolar (+ espacio profundo, - hacia Tierra/Sol)
      - ry: eje transversal eclíptico (+ dirección progrado terrestre)
      - rz: eje normal al plano eclíptico (+ polo norte eclíptico)
    """
    x, y, z = vec_obj[:3]
    sx, sy, sz = vec_sol[:3]

    d_sol = math.sqrt(sx**2 + sy**2 + sz**2)
    # Vector unitario antisolar u_x
    ux_x, ux_y, ux_z = -sx / d_sol, -sy / d_sol, -sz / d_sol

    # Polo norte eclíptico aproximado en ICRF (oblicuidad eps = 23.4392911 deg)
    eps = math.radians(23.4392911)
    pole_x, pole_y, pole_z = 0.0, -math.sin(eps), math.cos(eps)

    # Vector unitario transversal u_y = pole x u_x
    uy_x = pole_y * ux_z - pole_z * ux_y
    uy_y = pole_z * ux_x - pole_x * ux_z
    uy_z = pole_x * ux_y - pole_y * ux_x
    norm_uy = math.sqrt(uy_x**2 + uy_y**2 + uy_z**2)
    uy_x, uy_y, uy_z = uy_x / norm_uy, uy_y / norm_uy, uy_z / norm_uy

    # Vector unitario vertical ortogonal u_z = u_x x u_y
    uz_x = ux_y * uy_z - ux_z * uy_y
    uz_y = ux_z * uy_x - ux_x * uy_z
    uz_z = ux_x * uy_y - ux_y * uy_x

    # Posición geocéntrica del punto matemático L2
    r_l2 = d_sol * FACTOR_HILL_L2
    l2_x, l2_y, l2_z = ux_x * r_l2, ux_y * r_l2, ux_z * r_l2

    # Vector relativo respecto a L2
    dx, dy, dz = x - l2_x, y - l2_y, z - l2_z

    rx_l2 = dx * ux_x + dy * ux_y + dz * ux_z
    ry_l2 = dx * uy_x + dy * uy_y + dz * uy_z
    rz_l2 = dx * uz_x + dy * uz_y + dz * uz_z
    dist_3d = math.sqrt(dx**2 + dy**2 + dz**2)

    return rx_l2, ry_l2, rz_l2, dist_3d, r_l2


# ----------------------------------------------------------------------
# Hilo de fondo: Consulta asíncrona a JPL Horizons (JWST + Roman opcional)
# ----------------------------------------------------------------------
class TelemetriaWorker(QThread):
    datos_actualizados = pyqtSignal(dict)
    error_ocurrido = pyqtSignal(str)

    def __init__(self, incluir_roman=False):
        super().__init__()
        self.incluir_roman = incluir_roman

    def _parsear_bloques_horizons(self, texto):
        match = re.search(r"\$\$SOE(.*?)\$\$EOE", texto, re.DOTALL)
        if not match:
            return []

        lineas = match.group(1).strip().splitlines()
        resultados = []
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

            live_roman, hist_roman = [], []
            if self.incluir_roman:
                live_roman = self._consultar_horizons("Roman Space Telescope", inicio_live, fin_live, "'1m'")
                inicio_hist_r = (ahora - datetime.timedelta(days=90)).strftime("%Y-%m-%d 00:00")
                hist_roman = self._consultar_horizons("Roman Space Telescope", inicio_hist_r, fin_hist, "'1d'")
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

        rx_now, ry_now, rz_now, dist_real_l2, r_l2_tierra = proyectar_sinodico_l2_3d(vec_j, vec_s)
        elongacion_pct = min(100.0, (dist_real_l2 / RADIO_ENROLAMIENTO_HALO_KM) * 100.0)

        traza_jwst = []
        n_puntos = min(len(hist_jwst), len(hist_sol))
        for i in range(n_puntos):
            px, py, pz, _, _ = proyectar_sinodico_l2_3d(hist_jwst[i], hist_sol[i])
            traza_jwst.append((px, py, pz))
        traza_jwst.append((rx_now, ry_now, rz_now))

        traza_roman = []
        pos_roman = None
        if self.incluir_roman and live_roman:
            rrx, rry, rrz, _, _ = proyectar_sinodico_l2_3d(live_roman[0], vec_s)
            pos_roman = (rrx, rry, rrz)
            n_r = min(len(hist_roman), len(hist_sol))
            for i in range(n_r - 1, -1, -1):
                px, py, pz, _, _ = proyectar_sinodico_l2_3d(
                    hist_roman[len(hist_roman) - 1 - i],
                    hist_sol[len(hist_sol) - 1 - i]
                )
                traza_roman.append((px, py, pz))
            traza_roman.append(pos_roman)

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
            "traza_jwst": traza_jwst,
            "pos_jwst": (rx_now, ry_now, rz_now),
            "traza_roman": traza_roman,
            "pos_roman": pos_roman
        }
        self.datos_actualizados.emit(metricas)


# ----------------------------------------------------------------------
# Lienzo 3D Nativo con QPainter: Rotación libre y Zoom alrededor de L2
# ----------------------------------------------------------------------
class HaloOrbit3DCanvas(QWidget):
    def __init__(self):
        super().__init__()
        self.traza_jwst = []
        self.pos_jwst = None
        self.traza_roman = []
        self.pos_roman = None

        # Cámara 3D (ángulos en grados y factor de zoom)
        self.yaw = -38.0
        self.pitch = 26.0
        self.zoom = 1.0
        self.ultimo_raton = None

        self.setMinimumHeight(270)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def reset_camara(self):
        self.yaw = -38.0
        self.pitch = 26.0
        self.zoom = 1.0
        self.update()

    def set_vista_preset(self, yaw, pitch):
        self.yaw = yaw
        self.pitch = pitch
        self.update()

    def actualizar_datos_3d(self, traza_jwst, pos_jwst, traza_roman=None, pos_roman=None):
        self.traza_jwst = traza_jwst
        self.pos_jwst = pos_jwst
        self.traza_roman = traza_roman or []
        self.pos_roman = pos_roman
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.ultimo_raton = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self.ultimo_raton is not None:
            delta = event.position() - self.ultimo_raton
            self.yaw += delta.x() * 0.45
            self.pitch = max(-89.0, min(89.0, self.pitch + delta.y() * 0.45))
            self.ultimo_raton = event.position()
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.ultimo_raton = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)

    def mouseDoubleClickEvent(self, event):
        self.reset_camara()

    def wheelEvent(self, event):
        paso = 1.12 if event.angleDelta().y() > 0 else (1.0 / 1.12)
        self.zoom = max(0.35, min(4.5, self.zoom * paso))
        self.update()

    def _proyectar_3d(self, x_km, y_km, z_km, cx, cy, escala_base):
        """Aplica rotación Euler (Yaw Z, Pitch X) y perspectiva suave."""
        rad_y = math.radians(self.yaw)
        rad_p = math.radians(self.pitch)

        # Rotación alrededor del eje Z (Yaw)
        x1 = x_km * math.cos(rad_y) - y_km * math.sin(rad_y)
        y1 = x_km * math.sin(rad_y) + y_km * math.cos(rad_y)
        z1 = z_km

        # Rotación alrededor del eje X (Pitch)
        y2 = y1 * math.cos(rad_p) - z1 * math.sin(rad_p)
        z2 = y1 * math.sin(rad_p) + z1 * math.cos(rad_p)

        # Perspectiva leve (distancia focal virtual = 4,500,000 km)
        dist_cam = 4500000.0
        persp = dist_cam / max(800000.0, dist_cam + y2)

        sx = cx + x1 * escala_base * self.zoom * persp
        sy = cy - z2 * escala_base * self.zoom * persp
        return QPointF(sx, sy), y2

    def _dibujar_traza_3d(self, painter, traza, color_rgb, cx, cy, escala):
        if len(traza) < 2:
            return
        total = len(traza) - 1
        r, g, b = color_rgb
        for i in range(total):
            p1, _ = self._proyectar_3d(*traza[i], cx, cy, escala)
            p2, _ = self._proyectar_3d(*traza[i + 1], cx, cy, escala)
            alpha = int(40 + 215 * (i / total))
            pen = QPen(QColor(r, g, b, alpha), 2.1)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawLine(p1, p2)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        w, h = self.width(), self.height()
        painter.fillRect(0, 0, w, h, QColor("#0d121c"))
        painter.setPen(QPen(QColor("#1a2333"), 1))
        painter.drawRoundedRect(0, 0, w - 1, h - 1, 4, 4)

        cx, cy = w * 0.50, h * 0.52
        escala = min(w, h) / 2100000.0

        # 1. Rejilla eclíptica 3D (plano Z = 0)
        painter.setPen(QPen(QColor("#182234"), 1))
        paso_grid = 250000.0
        max_grid = 750000.0
        g = -max_grid
        while g <= max_grid:
            p_a, _ = self._proyectar_3d(g, -max_grid, 0.0, cx, cy, escala)
            p_b, _ = self._proyectar_3d(g, max_grid, 0.0, cx, cy, escala)
            painter.drawLine(p_a, p_b)

            p_c, _ = self._proyectar_3d(-max_grid, g, 0.0, cx, cy, escala)
            p_d, _ = self._proyectar_3d(max_grid, g, 0.0, cx, cy, escala)
            painter.drawLine(p_c, p_d)
            g += paso_grid

        # 2. Ejes 3D principales (X antisolar, Y progrado, Z norte eclíptico)
        font_axis = QFont("Consolas", 8)
        painter.setFont(font_axis)

        ejes = [
            ((-850000, 0, 0), (850000, 0, 0), "#2e405e", "+X (ANTISOLAR)"),
            ((0, -850000, 0), (0, 850000, 0), "#2e405e", "+Y (PROGRADO)"),
            ((0, 0, -500000), (0, 0, 550000), "#3b4f73", "+Z (NORTE ECLÍPTICO)")
        ]
        for p_ini, p_fin, col, etiqueta in ejes:
            s_ini, _ = self._proyectar_3d(*p_ini, cx, cy, escala)
            s_fin, _ = self._proyectar_3d(*p_fin, cx, cy, escala)
            painter.setPen(QPen(QColor(col), 1.2))
            painter.drawLine(s_ini, s_fin)
            painter.setPen(QColor("#6a7d9c"))
            painter.drawText(int(s_fin.x() + 5), int(s_fin.y() + 3), etiqueta)

        # 3. Marcador del Punto L2 matemático en el origen (0, 0, 0)
        p_l2, _ = self._proyectar_3d(0, 0, 0, cx, cy, escala)
        painter.setPen(QPen(QColor("#ffab40"), 1.6))
        painter.drawLine(int(p_l2.x() - 5), int(p_l2.y() - 5), int(p_l2.x() + 5), int(p_l2.y() + 5))
        painter.drawLine(int(p_l2.x() - 5), int(p_l2.y() + 5), int(p_l2.x() + 5), int(p_l2.y() - 5))
        painter.setPen(QColor("#ffab40"))
        painter.drawText(int(p_l2.x() + 8), int(p_l2.y() + 12), "L2")

        # 4. Traza 3D del Roman (si el modo conjunto está activo)
        if self.traza_roman:
            self._dibujar_traza_3d(painter, self.traza_roman, (0, 210, 255), cx, cy, escala)
            if self.pos_roman is not None:
                pr_now, _ = self._proyectar_3d(*self.pos_roman, cx, cy, escala)
                p_proj_r, _ = self._proyectar_3d(self.pos_roman[0], self.pos_roman[1], 0.0, cx, cy, escala)
                painter.setPen(QPen(QColor(0, 210, 255, 90), 1, Qt.PenStyle.DashLine))
                painter.drawLine(pr_now, p_proj_r)

                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QBrush(QColor(0, 210, 255, 65)))
                painter.drawEllipse(pr_now, 9.0, 9.0)
                painter.setBrush(QBrush(QColor("#00d2ff")))
                painter.setPen(QPen(QColor("#ffffff"), 1.1))
                painter.drawEllipse(pr_now, 4.0, 4.0)

                rx, ry, rz = self.pos_roman
                painter.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
                painter.setPen(QColor("#00d2ff"))
                painter.drawText(
                    int(pr_now.x() + 10),
                    int(pr_now.y() + 12),
                    f"ROMAN ({rx / 1000:+.0f}k, {ry / 1000:+.0f}k, {rz / 1000:+.0f}k)"
                )

        # 5. Traza 3D del JWST
        self._dibujar_traza_3d(painter, self.traza_jwst, (245, 176, 65), cx, cy, escala)
        if self.pos_jwst is not None:
            pj_now, _ = self._proyectar_3d(*self.pos_jwst, cx, cy, escala)
            # Línea vertical de caída al plano eclíptico Z=0 para dar profundidad 3D
            p_proj_j, _ = self._proyectar_3d(self.pos_jwst[0], self.pos_jwst[1], 0.0, cx, cy, escala)
            painter.setPen(QPen(QColor(245, 176, 65, 95), 1, Qt.PenStyle.DashLine))
            painter.drawLine(pj_now, p_proj_j)

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(QColor(0, 230, 118, 55)))
            painter.drawEllipse(pj_now, 10.0, 10.0)
            painter.setBrush(QBrush(QColor("#00e676")))
            painter.setPen(QPen(QColor("#ffffff"), 1.2))
            painter.drawEllipse(pj_now, 4.5, 4.5)

            rx, ry, rz = self.pos_jwst
            painter.setFont(QFont("Consolas", 8, QFont.Weight.Bold))
            painter.setPen(QColor("#00e676"))
            painter.drawText(
                int(pj_now.x() + 10),
                int(pj_now.y() - 5),
                f"JWST ({rx / 1000:+.0f}k, {ry / 1000:+.0f}k, {rz / 1000:+.0f}k)"
            )

        # 6. HUD superior e instrucciones de cámara
        painter.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        painter.setPen(QColor("#5c6b84"))
        titulo_hud = f"PROYECCIÓN SINÓDICA 3D EN L2 ({VENTANA_TRAZA_DIAS} DÍAS)"
        if self.traza_roman:
            titulo_hud += " — MODO CONJUNTO JWST + ROMAN"
        painter.drawText(14, 20, titulo_hud)

        painter.setFont(QFont("Consolas", 8))
        painter.setPen(QColor("#6a7d9c"))
        painter.drawText(
            14, h - 10,
            f"CÁMARA 3D | Yaw: {self.yaw:.0f}°  Pitch: {self.pitch:.0f}°  Zoom: {self.zoom:.2f}x  "
            f"[Arrastrar: Rotar | Rueda: Zoom | Doble clic: Reset]"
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
        self.setWindowTitle("JAMES WEBB SPACE TELESCOPE - 3D FLIGHT TELEMETRY")
        self.setWindowIcon(QIcon("/home/alphaser/Proyectos/James Webb Space Telescope/jwst_icon.svg"))
        self.resize(940, 780)
        self.worker = None
        self.modo_conjunto_roman = False

        self.init_ui()
        self.aplicar_estilos()
        self.iniciar_actualizacion()

    def init_ui(self):
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(20, 16, 20, 16)
        root_layout.setSpacing(10)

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
        lbl_subtitle = QLabel("3D SYNODIC HALO TELEMETRY | LAGRANGE POINT L2")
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

        # 2. Barra de Estado Orbital + Controles de Vista 3D
        controls_row = QHBoxLayout()
        controls_row.setSpacing(6)

        self.btn_roman = QPushButton("+ Superponer Roman (NRST)")
        self.btn_roman.setCheckable(True)
        self.btn_roman.clicked.connect(self.alternar_roman)

        btn_iso = QPushButton("Vista 3D")
        btn_iso.clicked.connect(lambda: self.halo_canvas.set_vista_preset(-38.0, 26.0))

        btn_top = QPushButton("Plano X-Y")
        btn_top.clicked.connect(lambda: self.halo_canvas.set_vista_preset(0.0, 89.0))

        btn_side = QPushButton("Perfil X-Z")
        btn_side.clicked.connect(lambda: self.halo_canvas.set_vista_preset(0.0, 0.0))

        for b in (self.btn_roman, btn_iso, btn_top, btn_side):
            b.setObjectName("CamBtn")
            controls_row.addWidget(b)

        controls_row.addStretch()
        root_layout.addLayout(controls_row)

        # 3. Barra de Progreso de Elongación Halo
        self.prog_bar = QProgressBar()
        self.prog_bar.setRange(0, 100)
        self.prog_bar.setValue(0)
        self.prog_bar.setTextVisible(True)
        self.prog_bar.setFormat("Sincronizando estado orbital...")
        root_layout.addWidget(self.prog_bar)

        # 4. Grilla de Métricas Principales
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

        # 5. Visualizador 3D Interactivo de la Órbita de Halo en L2
        self.halo_canvas = HaloOrbit3DCanvas()
        root_layout.addWidget(self.halo_canvas, stretch=1)

        # 6. Marco de Vectores Cartesianos de Estado
        vector_frame = QFrame()
        vector_frame.setObjectName("VectorFrame")
        vec_layout = QVBoxLayout(vector_frame)
        vec_layout.setContentsMargins(14, 8, 14, 8)
        vec_layout.setSpacing(4)

        lbl_vectores = QLabel("VECTORES DE ESTADO JWST (ICRF / J2000 - ORIGEN: CENTRO TERRESTRE)")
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

        # 7. Barra Inferior de Estado
        footer_layout = QHBoxLayout()
        self.lbl_status = QLabel("● ENLACE ESTABLE - DATOS EN VIVO JPL HORIZONS")
        self.lbl_status.setObjectName("StatusOk")
        self.lbl_timestamp = QLabel("UTC: Sincronizando...")
        self.lbl_timestamp.setObjectName("StatusTime")

        footer_layout.addWidget(self.lbl_status)
        footer_layout.addStretch()
        footer_layout.addWidget(self.lbl_timestamp)
        root_layout.addLayout(footer_layout)

    def alternar_roman(self, checked):
        self.modo_conjunto_roman = checked
        self.btn_roman.setText("✓ Roman (NRST) Superpuesto" if checked else "+ Superponer Roman (NRST)")
        self.iniciar_actualizacion()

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
            #CamBtn {
                background-color: #121824;
                color: #9fb0cc;
                border: 1px solid #233047;
                border-radius: 4px;
                padding: 4px 10px;
                font-size: 10px;
                font-weight: 600;
            }
            #CamBtn:hover {
                border-color: #f5b041;
                color: #ffffff;
            }
            #CamBtn:checked {
                background-color: #102a38;
                border-color: #00d2ff;
                color: #00d2ff;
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
                height: 16px;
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
        self.lbl_status.setText("● CONSULTANDO EFEMÉRIDES EN JPL HORIZONS...")
        self.worker = TelemetriaWorker(incluir_roman=self.modo_conjunto_roman)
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

        self.halo_canvas.actualizar_datos_3d(
            data["traza_jwst"], data["pos_jwst"],
            data["traza_roman"], data["pos_roman"]
        )

        self.lbl_pos_x.setText(f"X: {data['x']}")
        self.lbl_pos_y.setText(f"Y: {data['y']}")
        self.lbl_pos_z.setText(f"Z: {data['z']}")
        self.lbl_vel_x.setText(f"VX: {data['vx']}")
        self.lbl_vel_y.setText(f"VY: {data['vy']}")
        self.lbl_vel_z.setText(f"VZ: {data['vz']}")

        self.lbl_timestamp.setText(f"UTC: {data['utc']}")
        self.lbl_status.setText("● TELEMETRÍA 3D SINCRONIZADA CON JPL HORIZONS")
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
