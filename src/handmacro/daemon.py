"""Main loop: camera -> MediaPipe -> gestures / head pointer -> actions."""

import json
import logging
import os
import socket
import subprocess
import threading
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import cv2
import mediapipe as mp
from mediapipe.tasks.python import BaseOptions
from mediapipe.tasks.python import vision

from . import cheatsheet, config, hands, hypr, nose
from .finger import FingerMouse
from .pointer import AnchoredPointer
from .vmouse import VirtualMouse
from .web import Panel

log = logging.getLogger(__name__)

DATA_DIR = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "handmacro"
MODEL_URLS = {
    "hand_landmarker.task": "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task",
    "face_landmarker.task": "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/latest/face_landmarker.task",
}
SOCKET_PATH = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "handmacro.sock"
SYSTEM_PYTHON = "/usr/bin/python3"
LAYER_SHELL_LIB = "/usr/lib/libgtk4-layer-shell.so"


def model_path(name: str) -> str:
    path = DATA_DIR / "models" / name
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        log.info("baixando modelo %s", name)
        urllib.request.urlretrieve(MODEL_URLS[name], path)
    return str(path)


def notify(text: str) -> None:
    subprocess.Popen(["notify-send", "-a", "HandMacro", "-t", "1500", "HandMacro", text],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Camera:
    """Grabs frames on a thread and keeps only the newest one, so processing never lags behind."""

    def __init__(self, cfg: dict):
        self.cap = cv2.VideoCapture(cfg["device"], cv2.CAP_V4L2)
        self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, cfg["width"])
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, cfg["height"])
        self.cap.set(cv2.CAP_PROP_FPS, cfg["fps"])
        self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        if not self.cap.isOpened():
            raise RuntimeError(f"não consegui abrir a câmera {cfg['device']}")
        self.mirror = cfg["mirror"]
        self.frame = None
        self.seq = 0
        self.lock = threading.Lock()
        self.running = True
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def _loop(self):
        while self.running:
            ok, frame = self.cap.read()
            if not ok:
                time.sleep(0.05)
                continue
            if self.mirror:
                frame = cv2.flip(frame, 1)
            with self.lock:
                self.frame = frame
                self.seq += 1

    def latest(self, after_seq: int):
        with self.lock:
            return (self.frame, self.seq) if self.seq != after_seq else (None, after_seq)

    def close(self):
        self.running = False
        self.thread.join(timeout=1)
        self.cap.release()


class Overlay:
    def __init__(self):
        self.proc = None
        self.last = None
        if not Path(LAYER_SHELL_LIB).exists():
            log.warning("gtk4-layer-shell não encontrado; overlay desativado")
            return
        env = dict(os.environ, LD_PRELOAD=LAYER_SHELL_LIB)
        self.proc = subprocess.Popen([SYSTEM_PYTHON, str(Path(__file__).with_name("overlay.py"))],
                                     stdin=subprocess.PIPE, env=env, text=True)

    def send(self, **msg):
        if not self.proc or self.proc.poll() is not None:
            return
        line = json.dumps(msg)
        if line == self.last and "flash" not in msg:
            return
        self.last = line
        try:
            self.proc.stdin.write(line + "\n")
            self.proc.stdin.flush()
        except BrokenPipeError:
            self.proc = None

    def close(self):
        if self.proc:
            self.proc.stdin.close()
            self.proc.wait(timeout=2)

@dataclass
class Hand:
    label: str     # "Left"/"Right" from MediaPipe, used to keep one tracker per hand
    image: list    # normalized image landmarks
    world: list    # 3D world landmarks
    pose: str | None
    center: tuple[float, float]
    palm: float


MODE_NAMES = {"gestures": "Gestos", "pointer": "Ponteiro pelo nariz", "finger": "Mouse pelo dedo"}


class Daemon:
    def __init__(self, cfg: dict, modes: set[str], preview: bool, dry_run: bool):
        self.cfg = cfg
        self.modes = set(modes)  # subset of MODE_NAMES; "pointer" and "finger" are exclusive
        self.preview = preview
        self.dry_run = dry_run
        self.live = cfg["live"]["enabled"]
        self.running = True
        self.camera = None
        self.hand_model = None
        self.face_model = None
        self.mouse = VirtualMouse()
        self.overlay = Overlay()
        self.head = None
        self.finger = None
        self.dwell = nose.Dwell(cfg["pointer"]["dwell"])
        self.expressions = nose.Expressions(cfg["pointer"]["expression"], cfg["pointer"]["expressions"])
        self.pending: list[str] = []  # commands from the control socket, run on the main thread
        self.pending_lock = threading.Lock()
        self.last_event = ""
        self.head_angles = None
        self.trackers: dict[str, hands.GestureTracker] = {}
        self.paused = False  # gestures paused by the two-palms gesture (camera keeps watching)
        self.two_palms_since = None
        self.two_palms_fired = False
        self.two_palms_cooldown = 0.0
        self.finger_label = None
        self.last_processed = 0.0
        self.panel = Panel(self, cfg["web"]["port"]) if cfg["web"]["enabled"] else None
        self.fps = 0.0
        g = cfg["gestures"]
        if g["standby_on_start"] and not self.modes:
            self.modes.add("gestures")
            self.paused = True

    # ---- actions -------------------------------------------------------------------------

    def run_action(self, action: str, label: str = "") -> None:
        log.info("%s -> %s", label or "ação", action)
        if self.dry_run:
            return
        if action.startswith("hypr:"):
            hypr.dispatch(action[5:].strip())
        elif action.startswith("sh:"):
            subprocess.Popen(action[3:].strip(), shell=True, start_new_session=True)
        elif action == "click":
            self.mouse.click("left")
        elif action == "right_click":
            self.mouse.click("right")
        elif action == "middle_click":
            self.mouse.click("middle")
        elif action == "double_click":
            self.mouse.click("left", count=2)
        elif action == "scroll_up":
            self.mouse.scroll(3)
        elif action == "scroll_down":
            self.mouse.scroll(-3)
        elif action == "toggle_dwell":
            on = self.dwell.toggle()
            self.overlay.send(dwell=on, flash="clique por permanência " + ("ligado" if on else "pausado"))
        elif action == "center_cursor":
            x0, y0, x1, y1 = hypr.desktop_bounds()
            hypr.move_cursor((x0 + x1) // 2, (y0 + y1) // 2)
            if self.head:
                self.head.reset()
        elif action.startswith("toggle_") and action[7:] in MODE_NAMES:
            self.toggle(action[7:])
        else:
            log.warning("ação desconhecida: %s", action)

    def toggle(self, mode: str, on: bool | None = None) -> None:
        on = (mode not in self.modes) if on is None else on
        if on == (mode in self.modes):
            return
        if on:
            self.modes.add(mode)
            if mode == "gestures":
                self.paused = False
            # nose and finger both drive the cursor: only one at a time
            other = {"pointer": "finger", "finger": "pointer"}.get(mode)
            if other in self.modes:
                self.toggle(other, False)
            if mode in ("pointer", "finger"):
                self.mouse.ensure()
                for p in (self.head, self.finger and self.finger.pointer):
                    if p:
                        p.reset()
        else:
            self.modes.discard(mode)
            if mode == "pointer":
                self.overlay.send(cursor=None)
        notify(MODE_NAMES[mode] + (" ligado" if on else " desligado"))

    def status(self) -> str:
        return json.dumps({"modes": sorted(self.modes), "paused": self.paused, "dwell": self.dwell.enabled,
                           "live": self.live, "camera": self.camera is not None})

    # ---- control socket ------------------------------------------------------------------

    def _serve(self):
        SOCKET_PATH.unlink(missing_ok=True)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(SOCKET_PATH))
        srv.listen()
        while self.running:
            conn, _ = srv.accept()
            with conn:
                cmd = conn.recv(1024).decode().strip()
                if cmd == "status":
                    conn.sendall(self.status().encode())
                    continue
                with self.pending_lock:
                    self.pending.append(cmd)
                conn.sendall(b"ok")

    def command(self, cmd: str) -> None:
        """Queue a command for the main loop (safe from other threads)."""
        with self.pending_lock:
            self.pending.append(cmd)

    def reload_config(self) -> None:
        """Apply the config file again without closing the camera (used by the panel)."""
        enabled = self.dwell.enabled
        self.cfg = config.load()
        self.dwell = nose.Dwell(self.cfg["pointer"]["dwell"])
        self.dwell.enabled = enabled
        self.expressions = nose.Expressions(self.cfg["pointer"]["expression"], self.cfg["pointer"]["expressions"])
        self.trackers = {}
        if self.camera:
            self._build_pointers()
        log.info("configuração recarregada")

    def _handle(self, cmd: str) -> None:
        match cmd.split():
            case ["reload"]:
                self.reload_config()
            case ["test", state]:
                self.dry_run = state == "on"
                self.overlay.send(flash="modo teste: gestos não executam ações" if self.dry_run else "modo teste desligado")
            case ["toggle", mode] if mode in MODE_NAMES:
                self.toggle(mode)
            case ["off"]:
                for mode in list(self.modes):
                    self.toggle(mode, False)
            case ["dwell"]:
                self.run_action("toggle_dwell")
            case ["center"]:
                self.run_action("center_cursor")
            case ["live"]:
                self.live = not self.live
                if not self.live:
                    self.overlay.send(live=None)
            case ["quit"]:
                self.running = False
            case _:
                log.warning("comando desconhecido: %s", cmd)

    # ---- main loop -----------------------------------------------------------------------

    def _open(self):
        try:
            self.camera = Camera(self.cfg["camera"])
        except RuntimeError as exc:
            log.error("%s", exc)
            notify(str(exc))
            self.modes.clear()
            return
        g = self.cfg["gestures"]
        self.hand_model = vision.HandLandmarker.create_from_options(vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=model_path("hand_landmarker.task")),
            running_mode=vision.RunningMode.VIDEO, num_hands=2,
            min_hand_detection_confidence=g["min_confidence"],
            min_hand_presence_confidence=g["min_confidence"],
            min_tracking_confidence=0.5))
        self.face_model = vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=model_path("face_landmarker.task")),
            running_mode=vision.RunningMode.VIDEO, num_faces=1,
            output_face_blendshapes=True, output_facial_transformation_matrixes=True))
        cam = self.cfg["camera"]
        self.aspect = cam["height"] / cam["width"]
        self.trackers = {}
        self._build_pointers()
        self.t0 = time.monotonic()
        log.info("câmera aberta")

    def _build_pointers(self):
        bounds = self.bounds = hypr.desktop_bounds()
        p = self.cfg["pointer"]
        self.head = AnchoredPointer(p["gain_x"] * (-1 if p["invert_x"] else 1),
                                    -p["gain_y"] * (-1 if p["invert_y"] else 1),  # pitch up -> cursor up
                                    p["min_cutoff"], p["beta"], p["deadzone_px"], bounds)
        self.finger = FingerMouse(self.cfg["finger"], bounds)

    def _close(self):
        self.camera.close()
        self.hand_model.close()
        self.face_model.close()
        self.camera = self.hand_model = self.face_model = None
        self.overlay.send(cursor=None, live=None)
        if self.preview:
            cv2.destroyAllWindows()
        log.info("câmera fechada")

    def run(self):
        threading.Thread(target=self._serve, daemon=True).start()
        if self.panel:
            self.panel.start()
        seq = 0
        fps, fps_t, fps_n = 0.0, time.monotonic(), 0
        try:
            while self.running:
                with self.pending_lock:
                    cmds, self.pending = self.pending, []
                for cmd in cmds:
                    self._handle(cmd)

                watching = bool(self.panel and self.panel.telemetry.viewers)  # panel open: keep the camera on
                if (self.modes or watching) and not self.camera:
                    self._open()
                elif not (self.modes or watching) and self.camera:
                    self._close()
                if not self.camera:
                    time.sleep(0.1)
                    continue

                frame, new_seq = self.camera.latest(seq)
                if frame is None:
                    time.sleep(0.003)
                    continue
                seq = new_seq
                t = time.monotonic()
                if self.modes == {"gestures"} and self.paused and not watching:
                    # standby: only waiting for the two-palms gesture, so look a few times a second
                    if t - self.last_processed < 1 / self.cfg["gestures"]["standby_fps"]:
                        time.sleep(0.01)
                        continue
                self.last_processed = t
                ts = int((t - self.t0) * 1000)
                image = mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
                h, w = frame.shape[:2]

                use_hand = bool(self.modes & {"gestures", "finger"}) or watching
                use_face = "pointer" in self.modes or watching
                hand_res = self.hand_model.detect_for_video(image, ts) if use_hand else None
                face_res = self.face_model.detect_for_video(image, ts) if use_face else None
                seen = self._hands(hand_res)
                if "gestures" in self.modes:
                    self._gestures(t, seen)
                if "finger" in self.modes:
                    self._finger(t, seen)
                if "pointer" in self.modes:
                    self._pointer(t, face_res)
                if self.live:
                    self._send_live(seen, face_res)

                fps_n += 1
                if t - fps_t >= 1.0:
                    fps, fps_t, fps_n = fps_n / (t - fps_t), t, 0
                    self.fps = fps
                if watching:
                    self._publish(frame, seen, face_res)
                if self.preview:
                    self._draw_preview(frame, seen, face_res, fps)
        finally:
            if self.camera:
                self._close()
            self.overlay.close()
            self.mouse.close()
            if self.panel:
                self.panel.stop()
            SOCKET_PATH.unlink(missing_ok=True)

    def _hands(self, res) -> list[Hand]:
        if not res or not res.hand_landmarks:
            return []
        out = []
        for i, (image, world) in enumerate(zip(res.hand_landmarks, res.hand_world_landmarks)):
            label = res.handedness[i][0].category_name if res.handedness else str(i)
            if any(h.label == label for h in out):
                label += str(i)
            out.append(Hand(label, image, world, hands.classify(world, image),
                            hands.palm_center(image, self.aspect), hands.palm_length(image, self.aspect)))
        return out

    def _gestures(self, t, seen: list[Hand]):
        g = self.cfg["gestures"]
        bindings = g["bindings"]

        # Both hands open towards the camera ("stop"): pause/resume gestures.
        if g["two_palms"]:
            if len(seen) == 2 and all(h.pose == "open_palm" for h in seen):
                self.two_palms_since = self.two_palms_since or t
                if (not self.two_palms_fired and t - self.two_palms_since >= g["two_palms_hold"]
                        and t >= self.two_palms_cooldown):
                    self.two_palms_fired = True
                    self.two_palms_cooldown = t + 2.0  # a flickering detection must not toggle back
                    self.paused = not self.paused
                    log.info("duas mãos -> gestos %s", "pausados" if self.paused else "ativos")
                    self.overlay.send(flash="gestos pausados · duas mãos para voltar" if self.paused else "gestos ativos")
                return
            self.two_palms_since = None
            self.two_palms_fired = False
        if self.paused:
            return

        # One hand in "pinch" (coxinha) grabs the window; the other hand's swipe moves it.
        grab = next((h for h in seen if h.pose == "pinch"), None) if len(seen) == 2 else None
        for h in seen:
            tracker = self.trackers.setdefault(h.label, hands.GestureTracker(g, bindings))
            if h is grab:
                tracker.update(t, None)
                continue
            event = tracker.update(t, h.pose, h.center, h.palm, any_swipe=grab is not None)
            if not event:
                continue
            if grab is not None:
                direction = event.rsplit("_", 1)[1]
                if "_swipe_" in event and direction in ("left", "right"):
                    event = f"grab_swipe_{direction}"
                if event not in bindings:
                    continue
            if "finger" in self.modes and event in ("gun_fire", "point_hold", "gun_hold"):
                continue  # pointing is the finger mouse: it moves/clicks by itself
            self._fire(event, h, tracker.trail)
        for label, tracker in self.trackers.items():
            if all(h.label != label for h in seen):
                tracker.update(t, None)

    def _fire(self, event: str, hand: Hand, trail):
        self.last_event = event
        action = self.cfg["gestures"]["bindings"][event]
        if self.cfg["gestures"]["notify"] or self.dry_run:
            self.overlay.send(gesture={
                "label": hands.event_label(event),
                "action": ("teste: " if self.dry_run else "") + action.removeprefix("hypr:").removeprefix("sh:").strip(),
                "hand": [[round(p.x, 4), round(p.y * self.aspect, 4)] for p in hand.image],
                "trail": [[round(x, 4), round(y, 4)] for x, y in trail],
                "swipe": "_swipe_" in event,
            })
        if self.panel:
            self.panel.telemetry.event(event=event, label=hands.event_label(event), action=action,
                                       action_label=cheatsheet.describe_action(action), test=self.dry_run)
        self.run_action(action, event)

    def _finger(self, t, seen: list[Hand]):
        # Drive with the hand that is pointing/scrolling; stick to the same hand while it is visible.
        active = [h for h in seen if h.pose in ("point", "gun", "peace")]
        hand = next((h for h in active if h.label == self.finger_label), active[0] if active else None)
        if hand is None:
            hand = next((h for h in seen if h.label == self.finger_label), None)
        self.finger_label = hand.label if hand else None
        cursor = hypr.cursor_pos()
        move, click_at, scroll = self.finger.update(t, hand.pose if hand else None, hand.image if hand else None,
                                                    hand.world if hand else None, self.aspect, cursor)
        if self.dry_run:
            return
        if move:
            hypr.move_cursor(*move)
        if click_at:
            hypr.move_cursor(*click_at)
            self.finger.pointer.reset()  # the click moved the cursor back: re-anchor
            self.run_action("click", "dedo: polegar")
        if scroll:
            self.mouse.scroll_smooth(scroll)

    def _pointer(self, t, res):
        if not res or not res.face_landmarks or not res.facial_transformation_matrixes:
            self.head_angles = None
            return
        yaw, pitch = self.head_angles = nose.head_angles(res.facial_transformation_matrixes[0])
        cursor = hypr.cursor_pos()
        target = self.head.update(t, yaw, pitch, cursor)
        if target and not self.dry_run:
            hypr.move_cursor(*target)
            cursor = target
        click, progress = self.dwell.update(t, cursor)
        self.overlay.send(cursor=list(cursor), progress=round(progress, 2), dwell=self.dwell.enabled)
        if click:
            if self.dry_run:
                self.overlay.send(flash="clique (teste)")
            self.run_action("click", "dwell")
        if res.face_blendshapes:
            for name in self.expressions.update(t, res.face_blendshapes[0]):
                self.run_action(self.cfg["pointer"]["expressions"][name], name)

    def _publish(self, frame, seen: list[Hand], face_res):
        """Per-frame state for the control panel."""
        hand_rows = []
        for h in seen:
            tracker = self.trackers.get(h.label)
            hand_rows.append({
                "label": h.label, "pose": h.pose, "pose_label": hands.POSE_LABELS.get(h.pose, "?") if h.pose else "?",
                "pts": [[round(p.x, 4), round(p.y, 4)] for p in h.image], "palm": round(h.palm, 4),
                "center": [round(h.center[0], 4), round(h.center[1], 4)],
                "armed": tracker.armed if tracker else None,
                "along": round(tracker.along, 2) if tracker else 0.0,
            })
        face = None
        if face_res and face_res.face_landmarks and face_res.facial_transformation_matrixes:
            n = face_res.face_landmarks[0][nose.NOSE_TIP]
            yaw, pitch = nose.head_angles(face_res.facial_transformation_matrixes[0])
            face = {"nose": [round(n.x, 4), round(n.y, 4)], "yaw": round(yaw, 2), "pitch": round(pitch, 2)}
        try:
            cursor = hypr.cursor_pos()
        except OSError:
            cursor = None
        self.panel.telemetry.publish({
            "fps": round(self.fps, 1), "modes": sorted(self.modes), "paused": self.paused, "dry_run": self.dry_run,
            "aspect": self.aspect, "hands": hand_rows, "face": face, "cursor": cursor, "bounds": self.bounds,
            "finger": self.finger.mode if "finger" in self.modes else None,
            "swipe_distance": self.cfg["gestures"]["swipe_distance"],
        }, frame)

    def _send_live(self, seen: list[Hand], face_res):
        live = {"aspect": self.aspect, "modes": sorted(self.modes), "paused": self.paused,
                "hands": [[[round(p.x, 3), round(p.y, 3)] for p in h.image] for h in seen],
                "poses": [hands.POSE_LABELS.get(h.pose, "?") if h.pose else "?" for h in seen]}
        if "finger" in self.modes and self.finger.mode:
            live["finger"] = self.finger.mode
            live["finger_hand"] = next((i for i, h in enumerate(seen) if h.label == self.finger_label), None)
        if face_res and face_res.face_landmarks:
            n = face_res.face_landmarks[0][nose.NOSE_TIP]
            live["nose"] = [round(n.x, 3), round(n.y, 3)]
        self.overlay.send(live=live)

    def _draw_preview(self, frame, seen: list[Hand], face_res, fps):
        h, w = frame.shape[:2]
        for lm in (hand.image for hand in seen):
            for conn in vision.HandLandmarksConnections.HAND_CONNECTIONS:
                a, b = lm[conn.start], lm[conn.end]
                cv2.line(frame, (int(a.x * w), int(a.y * h)), (int(b.x * w), int(b.y * h)), (230, 230, 230), 2)
            for p in lm:
                cv2.circle(frame, (int(p.x * w), int(p.y * h)), 3, (40, 40, 40), -1)
        lines = [f"{fps:4.1f} fps   modos: {', '.join(sorted(self.modes)) or '-'}   dwell={'on' if self.dwell.enabled else 'off'}",
                 f"pose: {' + '.join(h.pose or '?' for h in seen) or '-'}   ultimo: {self.last_event or '-'}"
                 + ("   (pausado)" if self.paused else "")]
        if face_res and face_res.face_landmarks:
            n = face_res.face_landmarks[0][nose.NOSE_TIP]
            cv2.circle(frame, (int(n.x * w), int(n.y * h)), 7, (255, 255, 255), -1)
            if self.head_angles:
                lines.append(f"cabeca: yaw {self.head_angles[0]:+.1f}  pitch {self.head_angles[1]:+.1f} graus")
        for i, text in enumerate(lines):
            cv2.putText(frame, text, (16, 36 + 34 * i), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 0), 4)
            cv2.putText(frame, text, (16, 36 + 34 * i), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2)
        cv2.imshow("HandMacro", frame)
        key = cv2.waitKey(1) & 0xFF
        if key in (ord("q"), 27):
            self.running = False
        elif key == ord("c"):
            self.run_action("center_cursor")
        elif key == ord("d"):
            self.run_action("toggle_dwell")
