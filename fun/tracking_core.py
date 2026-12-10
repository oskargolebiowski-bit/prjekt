from collections import deque
import json
import math
import os
import urllib.request

import mediapipe as mp
from mediapipe.tasks import python
from mediapipe.tasks.python import vision
import numpy as np
import pyautogui

pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0
screen_w, screen_h = pyautogui.size()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = os.path.join(BASE_DIR, "face_landmarker.task")
CALIB_FILE = os.path.join(BASE_DIR, "eye_calibration_v8.json")
BACKUP_FILE = os.path.join(BASE_DIR, "backup_vision_cursor.json")
LEGACY_CALIB_FILES = [
    os.path.join(BASE_DIR, "eye_calibration_v7.json"),
    os.path.join(BASE_DIR, "eye_calibration_v6.json"),
]

FREEZE_THRESH = 0.175
OPEN_THRESH = 0.185
CLICK_COOLDOWN = 0.55
LESSON_PLAN_URL = "https://kropka.infotech.edu.pl/journal/?tab=plan"


def create_face_detector():
    if not os.path.exists(MODEL_PATH):
        print("Pobieranie modelu śledzenia twarzy...")
        url = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task"
        urllib.request.urlretrieve(url, MODEL_PATH)

    base_options = python.BaseOptions(model_asset_path=MODEL_PATH)
    options = vision.FaceLandmarkerOptions(
        base_options=base_options,
        running_mode=vision.RunningMode.VIDEO,
        num_faces=1,
        min_face_detection_confidence=0.70,
        min_face_presence_confidence=0.70,
        min_tracking_confidence=0.78,
        output_facial_transformation_matrixes=True,
    )
    return vision.FaceLandmarker.create_from_options(options)


class FacePoseStabilizer:
    """Szybka 3-klatkowa mediana + tłumik mikrodrgań 3D bez opóźnienia ruchu."""

    def __init__(self):
        self.yaw = None
        self.pitch = None
        self.roll = None
        self.cx = None
        self.cy = None
        self.nose_x = None
        self.nose_y = None
        self.stability_score = 1.0
        self._buf_yaw = deque(maxlen=3)
        self._buf_pitch = deque(maxlen=3)
        self._buf_roll = deque(maxlen=3)
        self._buf_cx = deque(maxlen=3)
        self._buf_cy = deque(maxlen=3)
        self._buf_nx = deque(maxlen=3)
        self._buf_ny = deque(maxlen=3)

    def reset(self):
        self.yaw = None
        self.pitch = None
        self.roll = None
        self.cx = None
        self.cy = None
        self.nose_x = None
        self.nose_y = None
        self.stability_score = 1.0
        self._buf_yaw.clear()
        self._buf_pitch.clear()
        self._buf_roll.clear()
        self._buf_cx.clear()
        self._buf_cy.clear()
        self._buf_nx.clear()
        self._buf_ny.clear()

    @staticmethod
    def _med(buf):
        s = sorted(buf)
        return s[len(s) // 2]

    @staticmethod
    def _soft_gate_step(
        raw_val, prev_val, deadband, max_jump, min_alpha, max_alpha, scale_ref
    ):
        delta = raw_val - prev_val
        if abs(delta) > max_jump:
            delta = math.copysign(max_jump, delta)

        abs_d = abs(delta)
        if abs_d <= deadband:
            return prev_val, 0.0

        eff_delta = math.copysign(abs_d - deadband, delta)
        motion_ratio = min(1.0, (abs_d - deadband) / scale_ref)
        alpha = min_alpha + (max_alpha - min_alpha) * (motion_ratio ** 1.35)
        return prev_val + alpha * eff_delta, abs_d

    def update(
        self,
        raw_yaw,
        raw_pitch,
        raw_roll,
        raw_cx,
        raw_cy,
        raw_nx,
        raw_ny,
        smoothing_slider=0.65,
    ):
        self._buf_yaw.append(raw_yaw)
        self._buf_pitch.append(raw_pitch)
        self._buf_roll.append(raw_roll)
        self._buf_cx.append(raw_cx)
        self._buf_cy.append(raw_cy)
        self._buf_nx.append(raw_nx)
        self._buf_ny.append(raw_ny)

        m_yaw = self._med(self._buf_yaw)
        m_pitch = self._med(self._buf_pitch)
        m_roll = self._med(self._buf_roll)
        m_cx = self._med(self._buf_cx)
        m_cy = self._med(self._buf_cy)
        m_nx = self._med(self._buf_nx)
        m_ny = self._med(self._buf_ny)

        if self.yaw is None:
            self.yaw = m_yaw
            self.pitch = m_pitch
            self.roll = m_roll
            self.cx = m_cx
            self.cy = m_cy
            self.nose_x = m_nx
            self.nose_y = m_ny
            self.stability_score = 1.0
            return (
                self.yaw,
                self.pitch,
                self.roll,
                (self.cx, self.cy),
                (self.nose_x, self.nose_y),
                1.0,
            )

        s_mult = 0.55 + float(smoothing_slider) * 0.95
        ang_deadband = 0.0032 * s_mult
        pos_deadband = 0.0016 * s_mult

        self.yaw, dyaw = self._soft_gate_step(
            m_yaw, self.yaw, ang_deadband, 0.075, 0.14, 0.82, 0.035
        )
        self.pitch, dpitch = self._soft_gate_step(
            m_pitch, self.pitch, ang_deadband, 0.075, 0.14, 0.82, 0.034
        )
        self.roll, _ = self._soft_gate_step(
            m_roll, self.roll, 0.007, 0.09, 0.15, 0.65, 0.07
        )
        self.cx, dcx = self._soft_gate_step(
            m_cx, self.cx, pos_deadband, 0.035, 0.16, 0.84, 0.022
        )
        self.cy, dcy = self._soft_gate_step(
            m_cy, self.cy, pos_deadband, 0.035, 0.16, 0.84, 0.022
        )
        self.nose_x, _ = self._soft_gate_step(
            m_nx, self.nose_x, pos_deadband * 0.7, 0.035, 0.25, 0.88, 0.020
        )
        self.nose_y, _ = self._soft_gate_step(
            m_ny, self.nose_y, pos_deadband * 0.7, 0.035, 0.25, 0.88, 0.020
        )

        inst_motion = min(1.0, (dyaw + dpitch) * 28.0 + (dcx + dcy) * 42.0)
        inst_stab = 1.0 - inst_motion
        self.stability_score = self.stability_score * 0.82 + inst_stab * 0.18

        return (
            self.yaw,
            self.pitch,
            self.roll,
            (self.cx, self.cy),
            (self.nose_x, self.nose_y),
            self.stability_score,
        )


class SmartGazeFilter:
    """Responsywny filtr 1-Euro z wykrywaniem fiksacji i brakiem przestrzeliwania."""

    def __init__(self, smoothing=0.65):
        self.x_prev = None
        self.y_prev = None
        self.dx_prev = 0.0
        self.dy_prev = 0.0
        self.speed_prev = 0.0
        self.t_prev = None
        self.fixation_start = None
        self.is_fixating = False
        self.set_smoothing(smoothing)

    def set_smoothing(self, smoothing):
        s = max(0.10, min(1.00, smoothing))
        self.min_cutoff = 0.12 + (1.0 - s) * 0.95
        self.beta = 0.005 + (1.0 - s) * 0.038

    def reset(self):
        self.x_prev = None
        self.y_prev = None
        self.dx_prev = 0.0
        self.dy_prev = 0.0
        self.speed_prev = 0.0
        self.t_prev = None
        self.fixation_start = None
        self.is_fixating = False

    def sync_position(self, x, y, now=None):
        self.x_prev = float(x)
        self.y_prev = float(y)
        self.dx_prev = 0.0
        self.dy_prev = 0.0
        self.speed_prev = 0.0
        self.fixation_start = now
        self.is_fixating = True
        if now is not None:
            self.t_prev = now

    @staticmethod
    def _alpha(cutoff, dt):
        tau = 1.0 / (2.0 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def update(self, raw_x, raw_y, t, extra_damping=1.0):
        if self.t_prev is None or self.x_prev is None:
            self.x_prev, self.y_prev = raw_x, raw_y
            self.t_prev = t
            return raw_x, raw_y, False

        dt = max(1e-4, min(0.10, t - self.t_prev))
        self.t_prev = t

        vx = (raw_x - self.x_prev) / dt
        vy = (raw_y - self.y_prev) / dt
        a_d = self._alpha(1.25, dt)
        self.dx_prev = a_d * vx + (1.0 - a_d) * self.dx_prev
        self.dy_prev = a_d * vy + (1.0 - a_d) * self.dy_prev

        speed = math.hypot(self.dx_prev, self.dy_prev)
        accel = (speed - self.speed_prev) / dt
        self.speed_prev = speed

        enter_thresh = 230.0
        exit_thresh = 340.0
        if not self.is_fixating:
            if speed < enter_thresh:
                if self.fixation_start is None:
                    self.fixation_start = t
                elif (t - self.fixation_start) > 0.065:
                    self.is_fixating = True
            else:
                self.fixation_start = None
        else:
            if speed > exit_thresh:
                self.is_fixating = False
                self.fixation_start = None

        brake_scale = 0.65 if accel < -750.0 else 1.0
        fix_scale = 0.28 if self.is_fixating else 1.35
        eff_cutoff = (
            self.min_cutoff * fix_scale * brake_scale * extra_damping
            + self.beta * speed
        )
        a = self._alpha(max(0.03, eff_cutoff), dt)

        fx = a * raw_x + (1.0 - a) * self.x_prev
        fy = a * raw_y + (1.0 - a) * self.y_prev

        step_dx = fx - self.x_prev
        step_dy = fy - self.y_prev
        step_dist = math.hypot(step_dx, step_dy)
        max_step_px = max(48.0, 3400.0 * dt)
        if step_dist > max_step_px:
            scale = max_step_px / step_dist
            fx = self.x_prev + step_dx * scale
            fy = self.y_prev + step_dy * scale

        self.x_prev, self.y_prev = fx, fy
        return fx, fy, self.is_fixating


class ScreenFixationLock:
    """Kotwica fiksacji 0 DRGAŃ w rdzeniu + płynne odklejanie przy ruchu głowy."""

    def __init__(self):
        self.locked = False
        self.anchor_x = None
        self.anchor_y = None
        self.hold_start = None

    def reset(self):
        self.locked = False
        self.anchor_x = None
        self.anchor_y = None
        self.hold_start = None

    def sync_position(self, x, y, now=None):
        self.anchor_x = float(x)
        self.anchor_y = float(y)
        self.locked = True
        self.hold_start = now

    def process(
        self,
        target_x,
        target_y,
        curr_x,
        curr_y,
        is_fixating,
        deadzone_px,
        now,
        anchor_strength=1.20,
    ):
        if self.anchor_x is None:
            self.anchor_x, self.anchor_y = curr_x, curr_y

        base_r = max(16.0, deadzone_px * 1.95)
        outer_r = base_r * max(0.4, min(2.2, float(anchor_strength)))
        inner_r = outer_r * 0.62
        dist_anchor = math.hypot(
            target_x - self.anchor_x, target_y - self.anchor_y
        )

        if is_fixating and dist_anchor < outer_r:
            self.locked = True
            if self.hold_start is None:
                self.hold_start = now

            if dist_anchor <= inner_r:
                # 0 DRGAŃ w centrum kotwicy
                creep = 0.0
            else:
                ring_ratio = (dist_anchor - inner_r) / max(1.0, outer_r - inner_r)
                creep = 0.05 + 0.14 * ring_ratio

            if creep > 0.0:
                self.anchor_x += (target_x - self.anchor_x) * creep
                self.anchor_y += (target_y - self.anchor_y) * creep
            return self.anchor_x, self.anchor_y, True

        self.locked = False
        self.hold_start = None
        release_alpha = 0.68 if dist_anchor < outer_r * 1.8 else 0.88
        new_x = self.anchor_x + (target_x - self.anchor_x) * release_alpha
        new_y = self.anchor_y + (target_y - self.anchor_y) * release_alpha
        self.anchor_x, self.anchor_y = new_x, new_y
        return new_x, new_y, False


DEFAULT_SETTINGS = {
    "sens_x": 1.05,
    "sens_y": 1.05,
    "precision_curve": 1.25,
    "smoothing": 0.65,
    "deadzone": 16,
    "wink_time": 0.20,
    "dwell_time": 1.15,
    "close_thresh": 0.145,
    "scroll_speed": 120,
    "auto_learn": True,
    "wink_click": True,
    "voice_click": True,
    "dwell_click": False,
    "edge_scroll": False,
    "beep_enabled": True,
    "tts_enabled": True,
    "tts_clicks": True,
    "tts_rate": 2,
    "tts_volume": 95,
    "fullscreen": False,
    "privacy_mode": False,
    "auto_pause_no_face": False,
    "mouse_override": True,
    "mouse_override_delay": 1.20,
    "safe_edges": False,
    "edge_margin": 20,
    "invert_x": False,
    "click_sound": True,
    "anchor_strength": 1.20,
    "plan_url": LESSON_PLAN_URL,
}


class AdaptiveGazeMapper:
    """Wielomianowy model 2D z odpornym samouczeniem (IRLS) i krzywą precyzji."""

    def __init__(self):
        self.profiles = {}
        self.settings = dict(DEFAULT_SETTINGS)
        self.anchor_samples = {}
        self.learned_samples = deque(maxlen=70)
        self.reset_to_defaults("FACE")
        self._load_all()

    def reset_to_defaults(self, mode="FACE"):
        self.wx = np.zeros(10, dtype=np.float64)
        self.wy = np.zeros(10, dtype=np.float64)
        self.wx[0] = 0.5
        self.wy[0] = 0.5
        self.wx[1] = 2.05
        self.wy[2] = 2.95

        self.offset_x = 0.0
        self.offset_y = 0.0
        self.anchor_samples = {}
        self.learned_samples.clear()
        self.is_calibrated = False

    @staticmethod
    def _features(gx, gy):
        gx2 = gx * gx
        gy2 = gy * gy
        return np.array(
            [
                1.0,
                gx,
                gy,
                gx2,
                gx * gy,
                gy2,
                gx2 * gx,
                gx2 * gy,
                gx * gy2,
                gy2 * gy,
            ],
            dtype=np.float64,
        )

    def _eval_raw(self, gx, gy):
        feat = self._features(gx, gy)
        return float(np.dot(self.wx, feat)), float(np.dot(self.wy, feat))

    def _solve_robust_model(self):
        X_rows, tx_list, ty_list, base_w = [], [], [], []

        for (nx, ny), (gx, gy) in self.anchor_samples.items():
            X_rows.append(self._features(gx, gy))
            tx_list.append(nx)
            ty_list.append(ny)
            base_w.append(3.5)

        for nx, ny, gx, gy in self.learned_samples:
            X_rows.append(self._features(gx, gy))
            tx_list.append(nx)
            ty_list.append(ny)
            base_w.append(1.0)

        if len(X_rows) < 3:
            return

        X = np.vstack(X_rows)
        tx = np.array(tx_list, dtype=np.float64)
        ty = np.array(ty_list, dtype=np.float64)
        w = np.array(base_w, dtype=np.float64)

        n_anchors = len(self.anchor_samples)
        total_pts = len(X_rows)
        if n_anchors < 7 and total_pts < 12:
            reg_quad, reg_cubic = 1e-1, 1e5
        elif n_anchors < 12 and total_pts < 20:
            reg_quad, reg_cubic = 5e-4, 1e5
        elif n_anchors < 18:
            reg_quad, reg_cubic = 1e-4, 2e-2
        else:
            reg_quad, reg_cubic = 5e-5, 2e-3

        reg_diag = np.diag([
            1e-8,
            1e-6,
            1e-6,
            reg_quad,
            reg_quad,
            reg_quad,
            reg_cubic,
            reg_cubic,
            reg_cubic,
            reg_cubic,
        ])

        curr_w = w.copy()
        for _ in range(3):
            XtW = X.T * curr_w
            XtWX = XtW @ X + reg_diag
            self.wx = np.linalg.lstsq(XtWX, XtW @ tx, rcond=None)[0]
            self.wy = np.linalg.lstsq(XtWX, XtW @ ty, rcond=None)[0]

            err_x = tx - (X @ self.wx)
            err_y = ty - (X @ self.wy)
            err = np.hypot(err_x, err_y)
            huber = np.where(err < 0.08, 1.0, 0.08 / np.maximum(err, 1e-5))
            curr_w = w * huber

        self.is_calibrated = True

    def fit(self, samples_dict, mode="FACE"):
        self.offset_x = 0.0
        self.offset_y = 0.0
        self.anchor_samples = {
            (float(k[0]), float(k[1])): [float(v[0]), float(v[1])]
            for k, v in samples_dict.items()
        }
        self.learned_samples.clear()
        self._solve_robust_model()
        self._store_profile("FACE")
        self.save_all()

    def clear_learned(self, mode="FACE"):
        self.learned_samples.clear()
        if self.anchor_samples:
            self._solve_robust_model()
            self._store_profile("FACE")
        else:
            self.reset_to_defaults("FACE")
        self.save_all()

    def learn_from_interaction(
        self, target_nx, target_ny, raw_gx, raw_gy, mode="FACE"
    ):
        adj_gx = raw_gx + self.offset_x
        adj_gy = raw_gy + self.offset_y

        pred_nx, pred_ny = self._eval_raw(adj_gx, adj_gy)
        err = math.hypot(target_nx - pred_nx, target_ny - pred_ny)
        if err > 0.32:
            return False

        if not self.anchor_samples:
            self.anchor_samples[(0.5, 0.5)] = [adj_gx, adj_gy]

        self.learned_samples.append((target_nx, target_ny, adj_gx, adj_gy))
        self._solve_robust_model()
        self._store_profile("FACE")
        return True

    def _store_profile(self, mode="FACE"):
        self.profiles["FACE"] = {
            "wx": self.wx.tolist(),
            "wy": self.wy.tolist(),
            "offset_x": self.offset_x,
            "offset_y": self.offset_y,
            "anchors": [
                [k[0], k[1], v[0], v[1]] for k, v in self.anchor_samples.items()
            ],
            "learned": [list(item) for item in self.learned_samples],
        }

    def activate_mode(self, mode="FACE"):
        if "FACE" in self.profiles:
            p = self.profiles["FACE"]
            self.wx = np.array(p["wx"], dtype=np.float64)
            self.wy = np.array(p["wy"], dtype=np.float64)
            self.offset_x = float(p.get("offset_x", 0.0))
            self.offset_y = float(p.get("offset_y", 0.0))
            self.anchor_samples = {
                (float(a[0]), float(a[1])): [float(a[2]), float(a[3])]
                for a in p.get("anchors", [])
            }
            self.learned_samples = deque(
                [tuple(x) for x in p.get("learned", [])], maxlen=70
            )
            self.is_calibrated = True
            return True
        self.reset_to_defaults("FACE")
        return False

    def recenter(self, current_gx, current_gy, mode="FACE"):
        if not self.is_calibrated:
            self.wx[0] = 0.5 - self.wx[1] * current_gx
            self.wy[0] = 0.5 - self.wy[2] * current_gy
            return

        ox, oy = self.offset_x, self.offset_y
        eps = 1e-4
        for _ in range(15):
            px, py = self._eval_raw(current_gx + ox, current_gy + oy)
            err_x = 0.5 - px
            err_y = 0.5 - py
            if abs(err_x) < 1e-4 and abs(err_y) < 1e-4:
                break

            px_dx, py_dx = self._eval_raw(current_gx + ox + eps, current_gy + oy)
            px_dy, py_dy = self._eval_raw(current_gx + ox, current_gy + oy + eps)

            j11 = (px_dx - px) / eps
            j12 = (px_dy - px) / eps
            j21 = (py_dx - py) / eps
            j22 = (py_dy - py) / eps
            det = j11 * j22 - j12 * j21

            if abs(det) > 1e-6:
                ox += 0.8 * (j22 * err_x - j12 * err_y) / det
                oy += 0.8 * (-j21 * err_x + j11 * err_y) / det
            else:
                ox += err_x / max(0.5, abs(self.wx[1]))
                oy += err_y / max(0.5, abs(self.wy[2]))

        self.offset_x = ox
        self.offset_y = oy
        self._store_profile("FACE")

    def save_all(self, target_path=None):
        path = target_path or CALIB_FILE
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "version": 8,
                        "profiles": {"FACE": self.profiles["FACE"]}
                        if "FACE" in self.profiles
                        else {},
                        "settings": self.settings,
                    },
                    f,
                    indent=2,
                )
            return True
        except OSError:
            return False

    def _load_all(self):
        candidates = [CALIB_FILE] + LEGACY_CALIB_FILES
        path_to_load = next((p for p in candidates if os.path.exists(p)), None)
        if not path_to_load:
            return
        try:
            with open(path_to_load, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("version") in (6, 7, 8):
                if isinstance(data.get("profiles"), dict) and "FACE" in data["profiles"]:
                    self.profiles = {"FACE": data["profiles"]["FACE"]}
                if isinstance(data.get("settings"), dict):
                    self.settings.update(data["settings"])
        except (OSError, ValueError, KeyError):
            pass

    @staticmethod
    def _apply_precision_curve(delta, curve):
        if curve <= 1.01:
            return delta
        ad = abs(delta)
        if ad < 1e-6:
            return 0.0
        norm = min(1.5, ad / 0.5)
        shaped = (norm ** curve) * 0.5
        return math.copysign(shaped, delta)

    def map_to_screen(self, gx, gy):
        raw_nx, raw_ny = self._eval_raw(gx + self.offset_x, gy + self.offset_y)
        curve = max(1.0, min(2.1, float(self.settings.get("precision_curve", 1.25))))
        dx = self._apply_precision_curve(raw_nx - 0.5, curve) * self.settings["sens_x"]
        if self.settings.get("invert_x", False):
            dx = -dx
        dy = self._apply_precision_curve(raw_ny - 0.5, curve) * self.settings["sens_y"]
        norm_x = max(0.0, min(1.0, 0.5 + dx))
        norm_y = max(0.0, min(1.0, 0.5 + dy))
        sx, sy = norm_x * screen_w, norm_y * screen_h
        if self.settings.get("safe_edges", False):
            margin = float(self.settings.get("edge_margin", 20))
            sx = max(margin, min(screen_w - margin, sx))
            sy = max(margin, min(screen_h - margin, sy))
        return sx, sy


def generate_calibration_points(level):
    m = 0.06
    hi = 1.0 - m

    if level == 1:
        return [
            (0.50, 0.50, "Środek ekranu"),
            (m, m, "Lewy górny róg"),
            (hi, hi, "Prawy dolny róg"),
        ]
    if level == 2:
        return [
            (0.50, 0.50, "Środek ekranu"),
            (m, m, "Lewy górny róg"),
            (hi, m, "Prawy górny róg"),
            (hi, hi, "Prawy dolny róg"),
            (m, hi, "Lewy dolny róg"),
        ]
    if level == 3:
        return [
            (0.50, 0.50, "Środek ekranu"),
            (m, m, "Lewy górny róg"),
            (0.50, m, "Środek góra"),
            (hi, m, "Prawy górny róg"),
            (hi, hi, "Prawy dolny róg"),
            (0.50, hi, "Środek dół"),
            (m, hi, "Lewy dolny róg"),
        ]

    grid_shapes = {
        4: (3, 3),
        5: (4, 3),
        6: (5, 3),
        7: (4, 4),
        8: (5, 4),
        9: (5, 5),
    }
    cols, rows = grid_shapes.get(level, (3, 3))
    xs = [round(float(v), 4) for v in np.linspace(m, hi, cols)]
    ys = [round(float(v), 4) for v in np.linspace(m, hi, rows)]

    pts = [(0.50, 0.50, "Środek ekranu")]
    for r_idx, y in enumerate(ys):
        row_xs = xs if r_idx % 2 == 0 else list(reversed(xs))
        for x in row_xs:
            if abs(x - 0.50) < 0.01 and abs(y - 0.50) < 0.01:
                continue
            pts.append((x, y, f"Siatka {cols}x{rows}"))
    return pts


FACE_OVAL_IDS = [
    10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288,
    397, 365, 379, 378, 400, 377, 152, 148, 176, 149, 150, 136,
    172, 58, 132, 93, 234, 127, 162, 21, 54, 103, 67, 109,
]

RIGID_CRANIAL_IDS = [10, 151, 9, 168, 6, 197, 234, 454, 127, 356]


def avg_landmarks(landmarks, indices):
    x = sum(landmarks[i].x for i in indices) / len(indices)
    y = sum(landmarks[i].y for i in indices) / len(indices)
    return x, y


def measure_eye_openness(landmarks, corner_a_ids, corner_b_ids, top_ids, bottom_ids):
    ax, ay = avg_landmarks(landmarks, corner_a_ids)
    bx, by = avg_landmarks(landmarks, corner_b_ids)
    tx, ty = avg_landmarks(landmarks, top_ids)
    botx, boty = avg_landmarks(landmarks, bottom_ids)

    if ax <= bx:
        lx, ly, rx, ry = ax, ay, bx, by
    else:
        lx, ly, rx, ry = bx, by, ax, ay

    dx, dy = rx - lx, ry - ly
    eye_width = math.hypot(dx, dy)
    if eye_width < 0.005:
        return None

    ux, uy = dx / eye_width, dy / eye_width
    vx, vy = -uy, ux
    lid_dx, lid_dy = botx - tx, boty - ty
    return abs(lid_dx * vx + lid_dy * vy) / eye_width


def extract_iris_info(landmarks):
    """Pobiera pozycję obu źrenic (468, 473) oraz znormalizowane wychylenie spojrzenia."""
    has_irises = len(landmarks) >= 478
    if has_irises:
        l_iris = (landmarks[468].x, landmarks[468].y)
        r_iris = (landmarks[473].x, landmarks[473].y)
    else:
        l_iris = avg_landmarks(landmarks, [33, 133, 159, 145])
        r_iris = avg_landmarks(landmarks, [362, 263, 386, 374])

    # Znormalizowana pozycja źrenic względem kącików oczu (wspomaga celowanie brzegami)
    def _eye_ratio(iris_pt, outer_id, inner_id, top_id, bot_id):
        ox, oy = landmarks[outer_id].x, landmarks[outer_id].y
        ix, iy = landmarks[inner_id].x, landmarks[inner_id].y
        ew = max(1e-5, math.hypot(ix - ox, iy - oy))
        cx, cy = (ox + ix) * 0.5, (oy + iy) * 0.5
        rx = (iris_pt[0] - cx) / ew
        ty = landmarks[top_id].y
        by = landmarks[bot_id].y
        eh = max(1e-5, abs(by - ty))
        ry = (iris_pt[1] - (ty + by) * 0.5) / eh
        return rx, ry

    lrx, lry = _eye_ratio(l_iris, 33, 133, 159, 145)
    rrx, rry = _eye_ratio(r_iris, 263, 362, 386, 374)
    iris_gx = max(-0.45, min(0.45, (lrx + rrx) * 0.5))
    iris_gy = max(-0.45, min(0.45, (lry + rry) * 0.5))
    return l_iris, r_iris, iris_gx, iris_gy


mapper = AdaptiveGazeMapper()
gaze_filter = SmartGazeFilter(smoothing=mapper.settings["smoothing"])
face_stabilizer = FacePoseStabilizer()
fixation_lock = ScreenFixationLock()


def extract_head_and_face_3d(results, landmarks):
    # Punkt zakotwiczenia wektora na grzbiecie/czubku nosa (jak na podglądzie 3D)
    raw_nose_pt = avg_landmarks(landmarks, [6, 197, 195, 1])

    oval_pts = [(landmarks[i].x, landmarks[i].y) for i in FACE_OVAL_IDS]
    cranial_cx, cranial_cy = avg_landmarks(landmarks, RIGID_CRANIAL_IDS)

    face_bbox = (
        min(p[0] for p in oval_pts),
        min(p[1] for p in oval_pts),
        max(p[0] for p in oval_pts),
        max(p[1] for p in oval_pts),
    )

    lx, ly = landmarks[234].x, landmarks[234].y
    rx, ry = landmarks[454].x, landmarks[454].y
    tx, ty = landmarks[10].x, landmarks[10].y
    bx, by = landmarks[152].x, landmarks[152].y
    face_w = max(1e-5, math.hypot(rx - lx, ry - ly))
    face_h = max(1e-5, math.hypot(bx - tx, by - ty))
    nose_tip = (landmarks[1].x, landmarks[1].y)
    geom_yaw = (nose_tip[0] - (lx + rx) / 2.0) / face_w
    geom_pitch = (nose_tip[1] - (tx + bx) / 2.0) / face_h
    geom_roll = math.atan2(ry - ly, max(1e-5, rx - lx))

    if (
        hasattr(results, "facial_transformation_matrixes")
        and results.facial_transformation_matrixes
    ):
        mat = results.facial_transformation_matrixes[0]
        r02 = float(mat[0, 2])
        r12 = float(mat[1, 2])
        r22 = float(mat[2, 2])
        r10 = float(mat[1, 0])
        r11 = float(mat[1, 1])
        if math.isfinite(r02) and math.isfinite(r12) and math.isfinite(r22):
            mat_yaw = math.atan2(r02, max(1e-4, abs(r22)))
            mat_pitch = math.atan2(-r12, math.hypot(r02, r22))
            mat_roll = math.atan2(r10, r11)
            raw_yaw = mat_yaw * 0.72 + geom_yaw * 0.28
            raw_pitch = mat_pitch * 0.72 + geom_pitch * 0.28
            raw_roll = mat_roll * 0.72 + geom_roll * 0.28
        else:
            raw_yaw, raw_pitch, raw_roll = geom_yaw, geom_pitch, geom_roll
    else:
        raw_yaw, raw_pitch, raw_roll = geom_yaw, geom_pitch, geom_roll

    yaw, pitch, roll, face_center, nose_pt, stab = face_stabilizer.update(
        raw_yaw,
        raw_pitch,
        raw_roll,
        cranial_cx,
        cranial_cy,
        raw_nose_pt[0],
        raw_nose_pt[1],
        smoothing_slider=mapper.settings.get("smoothing", 0.65),
    )

    cos_r = math.cos(-roll * 0.65)
    sin_r = math.sin(-roll * 0.65)
    aligned_yaw = yaw * cos_r - pitch * sin_r
    aligned_pitch = yaw * sin_r + pitch * cos_r

    return {
        "yaw": aligned_yaw,
        "pitch": aligned_pitch,
        "roll": roll,
        "nose_pt": nose_pt,
        "face_center": face_center,
        "face_bbox": face_bbox,
        "oval_pts": oval_pts,
        "stability": stab,
    }


def extract_combined_gaze(results, landmarks):
    l_open = measure_eye_openness(
        landmarks, [33, 130], [133, 173], [159, 160], [145, 144]
    )
    r_open = measure_eye_openness(
        landmarks, [362, 398], [263, 359], [386, 385], [374, 373]
    )
    if l_open is None or r_open is None:
        return None

    hf = extract_head_and_face_3d(results, landmarks)
    l_iris, r_iris, iris_gx, iris_gy = extract_iris_info(landmarks)
    yaw, pitch = hf["yaw"], hf["pitch"]
    face_shift_x = hf["face_center"][0] - 0.5
    face_shift_y = hf["face_center"][1] - 0.5

    downward_comp = max(0.0, -pitch) * 0.14
    l_open_adj = l_open + downward_comp
    r_open_adj = r_open + downward_comp

    # Zamrażamy wkład źrenic podczas mrugania, żeby kliknięcie nie szarpało kursorem
    eyes_steady = l_open_adj > OPEN_THRESH and r_open_adj > OPEN_THRESH
    eye_contrib_x = (0.14 * iris_gx) if eyes_steady else 0.0
    eye_contrib_y = (0.12 * iris_gy) if eyes_steady else 0.0

    gaze_x = 0.64 * yaw + 0.36 * face_shift_x + eye_contrib_x
    gaze_y = 0.70 * pitch + 0.40 * face_shift_y + eye_contrib_y

    return {
        "gaze_x": gaze_x,
        "gaze_y": gaze_y,
        "l_open": l_open_adj,
        "r_open": r_open_adj,
        "l_iris": l_iris,
        "r_iris": r_iris,
        "nose": hf["nose_pt"],
        "face_center": hf["face_center"],
        "face_bbox": hf["face_bbox"],
        "oval_pts": hf["oval_pts"],
        "yaw": yaw,
        "pitch": pitch,
        "roll": hf["roll"],
        "stability": hf["stability"],
    }