#!/usr/bin/env python3
import datetime
import math
import re
import requests

C_KMS = 299792.458
FACTOR_HILL_L2 = 0.0100357
JWST_HORIZONS_ID = "-170"


def consultar_vector(command_id, inicio, fin):
    url = "[https://ssd.jpl.nasa.gov/api/horizons.api](https://ssd.jpl.nasa.gov/api/horizons.api)"
    params = {
        "format": "json",
        "COMMAND": f"'{command_id}'",
        "OBJ_DATA": "NO",
        "MAKE_EPHEM": "YES",
        "EPHEM_TYPE": "VECTORS",
        "CENTER": "'500@399'",
        "START_TIME": f"'{inicio}'",
        "STOP_TIME": f"'{fin}'",
        "STEP_SIZE": "'1m'",
        "VEC_TABLE": "'2'",
        "REF_SYSTEM": "'ICRF'",
        "OUT_UNITS": "'KM-S'"
    }
    r = requests.get(url, params=params, timeout=15)
    r.raise_for_status()
    texto = r.json().get("result", "")

    match = re.search(r"\$\$SOE(.*?)\$\$EOE", texto, re.DOTALL)
    if not match:
        return None

    bloque = "\n".join(match.group(1).strip().splitlines()[:4])
    campos = {}
    for eje in ("X", "Y", "Z", "VX", "VY", "VZ"):
        m = re.search(rf"\b{eje}\s*=\s*([+-]?\d+\.?\d*E?[+-]?\d*)", bloque)
        if not m:
            return None
        campos[eje] = float(m.group(1))
    return campos


def obtener_telemetria_jwst():
    ahora = datetime.datetime.now(datetime.timezone.utc)
    inicio = ahora.strftime("%Y-%m-%d %H:%M")
    fin = (ahora + datetime.timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M")

    try:
        jwst = consultar_vector(JWST_HORIZONS_ID, inicio, fin)
        sol = consultar_vector("10", inicio, fin)
    except Exception as e:
        print(f"Error de conexión con JPL Horizons: {e}")
        return

    if not jwst or not sol:
        print("No se pudieron extraer los vectores de estado desde JPL Horizons.")
        return

    x, y, z = jwst["X"], jwst["Y"], jwst["Z"]
    vx, vy, vz = jwst["VX"], jwst["VY"], jwst["VZ"]
    sx, sy, sz = sol["X"], sol["Y"], sol["Z"]

    d_tierra = math.sqrt(x**2 + y**2 + z**2)
    v_tierra = math.sqrt(vx**2 + vy**2 + vz**2)
    owlt = d_tierra / C_KMS

    # Posición instantánea de L2
    d_sol = math.sqrt(sx**2 + sy**2 + sz**2)
    r_l2 = d_sol * FACTOR_HILL_L2
    l2_x = (-sx / d_sol) * r_l2
    l2_y = (-sy / d_sol) * r_l2
    l2_z = (-sz / d_sol) * r_l2

    dist_real_l2 = math.sqrt((x - l2_x)**2 + (y - l2_y)**2 + (z - l2_z)**2)

    print("=" * 68)
    print(f" TELEMETRÍA JAMES WEBB SPACE TELESCOPE (JPL -170) | UTC: {inicio}")
    print("=" * 68)
    print(f" Distancia a la Tierra : {d_tierra:,.2f} km")
    print(f" Velocidad geocéntrica : {v_tierra:,.4f} km/s ({v_tierra * 3600:,.1f} km/h)")
    print(f" Distancia real a L2   : {dist_real_l2:,.2f} km (Centro L2 a {r_l2:,.0f} km)")
    print(f" Retardo de señal (OWLT): {owlt:.3f} s")
    print("-" * 68)
    print(f" Vector Posición (km)  : X={x:,.1f} | Y={y:,.1f} | Z={z:,.1f}")
    print(f" Vector Vel. (km/s)    : VX={vx:.3f} | VY={vy:.3f} | VZ={vz:.3f}")
    print("=" * 68)


if __name__ == "__main__":
    obtener_telemetria_jwst()
