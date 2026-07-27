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

Gestos (el pulgar se ignora a proposito, su deteccion es poco fiable):
    - Mano abierta (4 dedos)         -> estado neutro / listo (no hace nada)
    - Solo el INDICE, QUIETO         -> scroll hacia ABAJO
    - INDICE + MEDIO                 -> scroll hacia ARRIBA
    - Dibujar '>' con el INDICE      -> siguiente cancion (multimedia)
      (mueve el dedo para dibujar; quieto = scroll. No hace falta abrir
       la mano antes: el gesto se detecta directamente por el trazo.)

Nota: el scroll SOLO responde al indice (y al indice+medio). Si arriba
queda otro dedo distinto (menique, anular, medio solo...), no hace nada.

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

# pyautogui.scroll: valores positivos = arriba, negativos = abajo
pyautogui.FAILSAFE = False

# Indices de las puntas y articulaciones de cada dedo (segun MediaPipe)
FINGER_TIPS = [4, 8, 12, 16, 20]   # pulgar, indice, medio, anular, menique
FINGER_PIPS = [3, 6, 10, 14, 18]   # articulacion intermedia

# Conexiones entre landmarks para dibujar el esqueleto de la mano
HAND_CONNECTIONS = [
    (0, 1), (1, 2), (2, 3), (3, 4),            # pulgar
    (0, 5), (5, 6), (6, 7), (7, 8),            # indice
    (5, 9), (9, 10), (10, 11), (11, 12),       # medio
    (9, 13), (13, 14), (14, 15), (15, 16),     # anular
    (13, 17), (17, 18), (18, 19), (19, 20),    # menique
    (0, 17),                                    # palma
]


def finger_states(landmarks):
    """Devuelve que dedos estan levantados: [indice, medio, anular, menique].

    El pulgar se ignora a proposito porque su deteccion es poco fiable
    (se mueve lateralmente y se pliega cruzando la palma).

    Un dedo se considera levantado cuando su PUNTA esta por encima (menor Y)
    de su articulacion intermedia.
    """
    states = []
    for tip, pip in zip(FINGER_TIPS[1:], FINGER_PIPS[1:]):
        states.append(landmarks[tip].y < landmarks[pip].y)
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


def draw_hand(frame, landmarks):
    """Dibuja el esqueleto de la mano sobre el frame (BGR)."""
    h, w = frame.shape[:2]
    pts = [(int(lm.x * w), int(lm.y * h)) for lm in landmarks]
    for a, b in HAND_CONNECTIONS:
        cv2.line(frame, pts[a], pts[b], (0, 255, 0), 2)
    for (x, y) in pts:
        cv2.circle(frame, (x, y), 4, (0, 0, 255), -1)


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

    print("Gesture Scroller en marcha. Pulsa 'q' o ESC en la ventana para salir.")
    print("  solo INDICE quieto   -> scroll ABAJO")
    print("  INDICE + MEDIO       -> scroll ARRIBA")
    print("  dibuja '>' con INDICE -> siguiente cancion")
    print("  mano abierta         -> neutro")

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

        if result.hand_landmarks:
            landmarks = result.hand_landmarks[0]
            label = result.handedness[0][0].category_name

            index, middle, ring, pinky = finger_states(landmarks)
            num_fingers = sum([index, middle, ring, pinky])
            draw_hand(frame, landmarks)

            gesture_text = f"Dedos: {num_fingers}"
            now = time.time()

            # Solo el INDICE arriba (los demas abajo).
            only_index = index and not middle and not ring and not pinky
            # INDICE + MEDIO arriba (los demas abajo).
            index_and_middle = index and middle and not ring and not pinky

            if only_index:
                # Registrar la posicion de la yema del indice (landmark 8).
                tip = landmarks[8]
                trail.append((tip.x, tip.y, now))
                # Olvidar los puntos mas viejos que TRAIL_SECONDS.
                while trail and now - trail[0][2] > TRAIL_SECONDS:
                    trail.popleft()

                # Velocidad del dedo entre los dos ultimos frames.
                speed = 0.0
                if len(trail) >= 2:
                    speed = ((trail[-1][0] - trail[-2][0]) ** 2 +
                             (trail[-1][1] - trail[-2][1]) ** 2) ** 0.5

                if (now - last_gesture_time >= GESTURE_COOLDOWN and
                        detect_chevron_right(trail)):
                    # Se ha dibujado un '>': siguiente cancion.
                    pyautogui.press("nexttrack")
                    last_gesture_time = now
                    trail.clear()
                    action_text = "> SIGUIENTE CANCION"
                elif speed < STILL_THRESHOLD:
                    # Dedo quieto -> scroll abajo.
                    action_text = "SCROLL ABAJO"
                    if now - last_scroll_time >= SCROLL_INTERVAL:
                        pyautogui.scroll(-SCROLL_AMOUNT)
                        last_scroll_time = now
                else:
                    # Dedo en movimiento -> se asume que estas dibujando.
                    action_text = "dibujando... (haz '>')"
            elif index_and_middle:
                trail.clear()
                action_text = "SCROLL ARRIBA"
                if now - last_scroll_time >= SCROLL_INTERVAL:
                    pyautogui.scroll(SCROLL_AMOUNT)
                    last_scroll_time = now
            elif num_fingers >= 4:
                trail.clear()
                action_text = "NEUTRO (mano abierta)"
            else:
                # Cualquier otra combinacion (menique solo, medio solo, etc.)
                # no hace nada.
                trail.clear()
        else:
            trail.clear()

        # Dibujar el trazo del dedo (para ver el simbolo que estas haciendo)
        if len(trail) >= 2:
            h, w = frame.shape[:2]
            pts = [(int(x * w), int(y * h)) for (x, y, _) in trail]
            for i in range(1, len(pts)):
                cv2.line(frame, pts[i - 1], pts[i], (255, 0, 255), 3)

        # Overlay de informacion
        cv2.putText(frame, gesture_text, (10, 40),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 0), 2)
        if action_text:
            color = (0, 200, 255) if "ABAJO" in action_text else \
                    (255, 200, 0) if "ARRIBA" in action_text else \
                    (255, 0, 255) if "SIGUIENTE" in action_text else (200, 200, 200)
            cv2.putText(frame, action_text, (10, 80),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.0, color, 2)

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
