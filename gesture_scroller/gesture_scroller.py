"""
Gesture Scroller
================
Controla el scroll del ordenador con gestos de la mano usando la webcam.

>>> 100% OFFLINE <<<
Este programa NO realiza ninguna conexion a internet. Toda la deteccion de
la mano ocurre localmente en tu CPU/GPU usando el modelo 'hand_landmarker.task'
que ya esta guardado en disco. Los frames de tu camara nunca salen de tu
ordenador: viven solo en la memoria del proceso mientras se ejecuta.
Puedes correrlo con el WiFi apagado y funciona igual.

IMPORTANTE: los dedos deben estar ESTIRADOS (rectos). Un dedo doblado o
curvado NO cuenta. En pantalla los dedos estirados se ven en VERDE y los
doblados en gris, para que quede claro que gesto se esta detectando.

Para hacer scroll hay que ACTIVAR primero abriendo la mano. En cuanto
cierras el puno (o se pierde la mano) se DESACTIVA y hay que volver a abrir
la mano para reactivarlo. En pantalla se ve ACTIVADO (verde) / BLOQUEADO
(rojo).

Flujo del scroll (el pulgar se ignora, su deteccion es poco fiable):
    1) ABRE LA MANO (4 dedos rectos)     -> activa (arma)
    2) deja SOLO el INDICE, quieto       -> scroll hacia ABAJO
       o deja INDICE + MEDIO             -> scroll hacia ARRIBA
    3) cierra el puno                    -> desactiva (repite desde el paso 1)

Gesto independiente (NO necesita armar):
    - Dibujar '>' con el INDICE          -> siguiente cancion (multimedia)
      (mueve el dedo para dibujar; quieto = scroll).

Controles:
    - Tecla 'q' o ESC en la ventana de video -> salir

Requiere: opencv-python, mediapipe (Tasks API), pyautogui
Necesita el modelo 'hand_landmarker.task' en la misma carpeta.
"""

import os
import time
from collections import deque

import cv2
import mediapipe as mp
from mediapipe.tasks import python as mp_python
from mediapipe.tasks.python import vision
import pyautogui

# ---------------------------------------------------------------------------
# Configuracion
# ---------------------------------------------------------------------------
SCROLL_AMOUNT = 120        # magnitud de cada "click" de scroll
SCROLL_INTERVAL = 0.08     # segundos minimos entre scrolls (controla la velocidad)
CAMERA_INDEX = 0           # 0 = webcam por defecto
MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "hand_landmarker.task")

# --- Gesto de dibujar ">" (siguiente cancion) ---
STILL_THRESHOLD = 0.015    # movimiento por frame por debajo del cual el dedo
                           # se considera "quieto" (entonces scrollea). Si lo
                           # superas, se entiende que estas DIBUJANDO.
TRAIL_SECONDS = 1.3        # cuanto tiempo se recuerda el trazo del dedo (seg)
GESTURE_COOLDOWN = 1.0     # espera minima entre dos ">" para no repetir
MIN_H_SPAN = 0.10          # anchura minima del trazo (fraccion del frame)
MIN_V_SPAN = 0.05          # altura minima del trazo (fraccion del frame)

# Un dedo se considera ESTIRADO (recto) solo si sus falanges estan casi
# alineadas. Se mide como (distancia punta->nudillo) / (largo total de las
# falanges): ~1.0 = recto, mas bajo = doblado. Sube el valor para exigir
# dedos mas rectos; bajalo si te cuesta que los reconozca.
STRAIGHT_RATIO = 0.85

# Frames seguidos que un gesto debe mantenerse para considerarse "estable".
# Evita que al plegar la mano (abierta -> solo indice) se cuele un gesto de
# 2 dedos de forma fugaz. A ~26 fps, 3 frames son ~0.11 s.
STABLE_FRAMES = 3

# pyautogui.scroll: valores positivos = arriba, negativos = abajo
pyautogui.FAILSAFE = False

# Indices de las puntas y articulaciones de cada dedo (segun MediaPipe)
FINGER_TIPS = [4, 8, 12, 16, 20]   # pulgar, indice, medio, anular, menique
FINGER_PIPS = [3, 6, 10, 14, 18]   # articulacion intermedia

# Articulaciones de los 4 dedos (sin pulgar): (MCP nudillo, PIP, DIP, TIP punta)
FINGER_JOINTS = [
    (5, 6, 7, 8),      # indice
    (9, 10, 11, 12),   # medio
    (13, 14, 15, 16),  # anular
    (17, 18, 19, 20),  # menique
]

# Conexiones entre landmarks para dibujar el esqueleto de la mano
HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),            # pulgar
    (0, 5), (5, 6), (6, 7), (7, 8),            # indice
    (5, 9), (9, 10), (10, 11), (11, 12),       # medio
    (9, 13), (13, 14), (14, 15), (15, 16),     # anular
    (13, 17), (17, 18), (18, 19), (19, 20),    # menique
    (0, 17),                                    # palma
]


def _dist(a, b):
    """Distancia euclidea 2D entre dos landmarks (coordenadas normalizadas)."""
    return ((a.x - b.x) ** 2 + (a.y - b.y) ** 2) ** 0.5


def finger_states(landmarks):
    """Devuelve que dedos estan ESTIRADOS: [indice, medio, anular, menique].

    El pulgar se ignora a proposito (su deteccion es poco fiable).

    Un dedo cuenta como estirado solo si esta RECTO (falanges alineadas) y
    apuntando hacia arriba. Si esta doblado/curvado, NO cuenta.
    """
    states = []
    for mcp, pip, dip, tip in FINGER_JOINTS:
        m, p, d, t = landmarks[mcp], landmarks[pip], landmarks[dip], landmarks[tip]
        # Largo total recorrido por las falanges.
        seg_len = _dist(m, p) + _dist(p, d) + _dist(d, t)
        # Rectitud: distancia directa punta->nudillo respecto al largo total.
        straightness = _dist(m, t) / seg_len if seg_len > 0 else 0.0
        # Apunta hacia arriba: la punta esta por encima del nudillo.
        pointing_up = t.y < m.y
        states.append(straightness >= STRAIGHT_RATIO and pointing_up)
    return states


def detect_chevron_right(trail):
    """Detecta si el trazo del dedo dibuja el simbolo '>'.

    'trail' es una lista de puntos (x, y) normalizados, del mas antiguo al
    mas nuevo. El simbolo '>' tiene el VERTICE (punta) en el lado derecho:
    el dedo va hacia la derecha y luego vuelve a la izquierda, con el punto
    mas a la derecha situado hacia la mitad del trazo. Inicio y fin quedan
    ambos a la izquierda del vertice.
    """
    if len(trail) < 8:
        return False

    xs = [p[0] for p in trail]
    ys = [p[1] for p in trail]
    h_span = max(xs) - min(xs)
    v_span = max(ys) - min(ys)

    # El trazo debe tener tamano suficiente (si no, es jitter estando quieto).
    if h_span < MIN_H_SPAN or v_span < MIN_V_SPAN:
        return False

    # Vertice = punto mas a la derecha.
    tip_idx = xs.index(max(xs))

    # El vertice debe estar en la zona central del trazo (es un punto de giro),
    # no al principio ni al final.
    if tip_idx < len(trail) * 0.2 or tip_idx > len(trail) * 0.8:
        return False

    # Inicio y fin deben estar claramente a la izquierda del vertice (las dos
    # "patas" del simbolo '>').
    left_limit = max(xs) - h_span * 0.5
    if xs[0] > left_limit or xs[-1] > left_limit:
        return False

    return True


def draw_hand(frame, landmarks, states):
    """Dibuja la mano coloreando cada dedo segun este ESTIRADO o no.

    Verde = dedo estirado (cuenta).  Gris = doblado (no cuenta).
    El pulgar y la palma se dibujan en gris (no participan).
    """
    h, w = frame.shape[:2]
    pts = [(int(lm.x * w), int(lm.y * h)) for lm in landmarks]

    GREEN = (0, 220, 0)
    GRAY = (150, 150, 150)

    # Pulgar y palma (no participan) en gris.
    for a, b in [(0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 9),
                 (9, 13), (13, 17), (0, 17)]:
        cv2.line(frame, pts[a], pts[b], GRAY, 2)

    # Cada dedo: verde si esta estirado, gris si esta doblado.
    for is_up, (mcp, pip, dip, tip) in zip(states, FINGER_JOINTS):
        color = GREEN if is_up else GRAY
        thick = 4 if is_up else 2
        for a, b in [(mcp, pip), (pip, dip), (dip, tip)]:
            cv2.line(frame, pts[a], pts[b], color, thick)
        # Resaltar la punta de los dedos estirados.
        if is_up:
            cv2.circle(frame, pts[tip], 9, GREEN, -1)
            cv2.circle(frame, pts[tip], 9, (255, 255, 255), 2)

    # Nudillos como puntos pequenos.
    for (x, y) in pts:
        cv2.circle(frame, (x, y), 3, (0, 0, 255), -1)


def main():
    if not os.path.exists(MODEL_PATH):
        print(f"ERROR: no se encontro el modelo '{MODEL_PATH}'.")
        print("Coloca el archivo 'hand_landmarker.task' en esta misma carpeta.")
        return

    base_options = mp_python.BaseOptions(model_asset_path=MODEL_PATH)
    options = vision.HandLandmarkerOptions(
        base_options=base_options,
        running_mode=vision.RunningMode.VIDEO,
        num_hands=1,
        min_hand_detection_confidence=0.7,
        min_hand_presence_confidence=0.6,
        min_tracking_confidence=0.6,
    )
    landmarker = vision.HandLandmarker.create_from_options(options)

    cap = cv2.VideoCapture(CAMERA_INDEX)
    if not cap.isOpened():
        print("ERROR: No se pudo abrir la camara. Verifica que este conectada "
              "y que ningun otro programa la este usando.")
        return

    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)

    last_scroll_time = 0.0
    last_gesture_time = 0.0
    trail = deque()  # trazo reciente de la yema del indice: (x, y, t)

    armed = False    # hay que ABRIR LA MANO para activar el scroll
    raw_prev = None  # ultimo gesto en bruto (para medir estabilidad)
    stable_count = 0

    print("Gesture Scroller en marcha. Pulsa 'q' o ESC en la ventana para salir.")
    print("  ABRE LA MANO         -> activa (arma) el scroll")
    print("  luego solo INDICE quieto -> scroll ABAJO")
    print("  luego INDICE + MEDIO     -> scroll ARRIBA")
    print("  al cerrar el puno    -> se desactiva (reabre la mano)")
    print("  dibuja '>' con INDICE -> siguiente cancion (no necesita armar)")

    while True:
        ok, frame = cap.read()
        if not ok:
            print("ADVERTENCIA: no se recibio imagen de la camara.")
            break

        # Efecto espejo para que sea mas natural
        frame = cv2.flip(frame, 1)
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        timestamp_ms = int(time.time() * 1000)
        result = landmarker.detect_for_video(mp_image, timestamp_ms)

        gesture_text = "Sin mano"
        action_text = ""
        now = time.time()

        # --- Clasificar el gesto en bruto de este frame ---
        if result.hand_landmarks:
            landmarks = result.hand_landmarks[0]
            states = finger_states(landmarks)
            index, middle, ring, pinky = states
            num_fingers = sum(states)
            draw_hand(frame, landmarks, states)

            names = ["IND", "MED", "ANU", "MEN"]
            up = [n for n, s in zip(names, states) if s]
            gesture_text = "Estirados: " + (" ".join(up) if up else "ninguno")

            if num_fingers == 4:
                raw = "OPEN"
            elif index and not middle and not ring and not pinky:
                raw = "INDEX"
            elif index and middle and not ring and not pinky:
                raw = "INDEX_MIDDLE"
            elif num_fingers == 0:
                raw = "FIST"
            else:
                raw = "OTHER"
        else:
            raw = "NONE"

        # --- Estabilidad: el gesto debe mantenerse varios frames ---
        if raw == raw_prev:
            stable_count += 1
        else:
            raw_prev = raw
            stable_count = 1
        stable = stable_count >= STABLE_FRAMES

        # --- Armado: ABRIR LA MANO activa; puno / mano perdida desactiva ---
        if stable and raw == "OPEN":
            armed = True
        elif stable and raw in ("FIST", "NONE"):
            armed = False

        # --- Acciones segun el gesto ---
        if raw == "INDEX":
            # El trazo del indice se registra siempre (dibujar '>' no necesita
            # armar, tal y como se pidio).
            tip = landmarks[8]
            trail.append((tip.x, tip.y, now))
            while trail and now - trail[0][2] > TRAIL_SECONDS:
                trail.popleft()

            speed = 0.0
            if len(trail) >= 2:
                speed = ((trail[-1][0] - trail[-2][0]) ** 2 +
                         (trail[-1][1] - trail[-2][1]) ** 2) ** 0.5

            if (now - last_gesture_time >= GESTURE_COOLDOWN and
                    detect_chevron_right(trail)):
                pyautogui.press("nexttrack")
                last_gesture_time = now
                trail.clear()
                action_text = "> SIGUIENTE CANCION"
            elif not armed:
                action_text = "BLOQUEADO: abre la mano"
            elif stable and speed < STILL_THRESHOLD:
                action_text = "SCROLL ABAJO"
                if now - last_scroll_time >= SCROLL_INTERVAL:
                    pyautogui.scroll(-SCROLL_AMOUNT)
                    last_scroll_time = now
            else:
                action_text = "dibujando... (haz '>')"
        elif raw == "INDEX_MIDDLE":
            trail.clear()
            if not armed:
                action_text = "BLOQUEADO: abre la mano"
            elif stable:
                action_text = "SCROLL ARRIBA"
                if now - last_scroll_time >= SCROLL_INTERVAL:
                    pyautogui.scroll(SCROLL_AMOUNT)
                    last_scroll_time = now
        elif raw == "OPEN":
            trail.clear()
            action_text = "MANO ABIERTA (activado)"
        else:
            # FIST / OTHER / NONE: no hace scroll.
            trail.clear()

        # Dibujar el trazo del dedo (para ver el simbolo que estas haciendo)
        if len(trail) >= 2:
            h, w = frame.shape[:2]
            pts = [(int(x * w), int(y * h)) for (x, y, _) in trail]
            for i in range(1, len(pts)):
                cv2.line(frame, pts[i - 1], pts[i], (255, 0, 255), 3)

        # Indicador de estado ARMADO (esquina superior derecha)
        h, w = frame.shape[:2]
        if armed:
            estado, est_color = "ACTIVADO", (0, 220, 0)
        else:
            estado, est_color = "BLOQUEADO (abre la mano)", (0, 0, 255)
        (ew, eh), _ = cv2.getTextSize(estado, cv2.FONT_HERSHEY_SIMPLEX, 0.7, 2)
        cv2.rectangle(frame, (w - ew - 20, 10), (w - 5, 10 + eh + 16),
                      est_color, -1)
        cv2.putText(frame, estado, (w - ew - 12, 10 + eh + 6),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)

        # Overlay: que dedos estan estirados
        cv2.putText(frame, gesture_text, (10, 35),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 220, 0), 2)

        # Banner grande con la accion en curso (se ve claro el gesto)
        if action_text:
            color = (0, 0, 255) if "BLOQUEADO" in action_text else \
                    (0, 200, 255) if "ABAJO" in action_text else \
                    (255, 200, 0) if "ARRIBA" in action_text else \
                    (255, 0, 255) if "SIGUIENTE" in action_text else \
                    (0, 165, 255) if "dibujando" in action_text else (200, 200, 200)
            h, w = frame.shape[:2]
            (tw, th), _ = cv2.getTextSize(action_text,
                                          cv2.FONT_HERSHEY_SIMPLEX, 1.1, 3)
            x0, y0 = 10, 55
            # Fondo semitransparente para que el texto resalte
            overlay = frame.copy()
            cv2.rectangle(overlay, (x0 - 6, y0),
                          (x0 + tw + 12, y0 + th + 24), (0, 0, 0), -1)
            cv2.addWeighted(overlay, 0.5, frame, 0.5, 0, frame)
            cv2.putText(frame, action_text, (x0, y0 + th + 8),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.1, color, 3)

        cv2.imshow("Gesture Scroller (q/ESC para salir)", frame)

        key = cv2.waitKey(1) & 0xFF
        if key == ord("q") or key == 27:  # 'q' o ESC
            break

    cap.release()
    cv2.destroyAllWindows()
    landmarker.close()
    print("Gesture Scroller detenido.")


if __name__ == "__main__":
    main()
