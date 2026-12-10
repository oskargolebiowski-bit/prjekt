import json
import os
import threading
import time

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

try:
    import sounddevice as sd
except ImportError:
    sd = None

try:
    from vosk import KaldiRecognizer
except ImportError:
    KaldiRecognizer = None

from tracking_core import (
    face_stabilizer,
    fixation_lock,
    gaze_filter,
    generate_calibration_points,
    mapper,
    screen_h,
    screen_w,
)
from voice_engine import (
    HAS_SD,
    HAS_VOSK,
    VOICE_COMMANDS_DEF,
    apply_mic_gain,
    compute_pcm_rms,
    force_app_mixer_volume,
    play_beep,
    speak_feedback,
    voice_engine,
    voice_store,
)

WIN_NAME = "VisionCursor Studio — Sterowanie Twarzą i Głosem"

CAM_W = 680
CAM_H = 664
PANEL_W = 780
TOP_BAR_H = 56
BOTTOM_BAR_H = 40
TOTAL_W = CAM_W + PANEL_W
TOTAL_H = TOP_BAR_H + CAM_H + BOTTOM_BAR_H

C_BG = (18, 20, 26)
C_PANEL = (26, 29, 38)
C_CARD = (35, 39, 50)
C_CARD_OFF = (25, 27, 34)
C_CARD_ALT = (44, 49, 63)
C_BORDER = (62, 69, 88)
C_ACCENT = (235, 165, 45)
C_GREEN = (95, 205, 85)
C_RED = (75, 85, 235)
C_AMBER = (55, 190, 245)
C_PURPLE = (215, 115, 175)
C_TEXT = (242, 244, 248)
C_MUTED = (158, 166, 184)

# Kolory klasycznego HUD ze starej wersji (BGR)
C_OLD_YELLOW = (28, 218, 245)
C_OLD_CYAN = (238, 202, 32)
C_OLD_GREEN = (128, 224, 62)

TABS = ["STEROWANIE", "KALIBRACJA", "GŁOS (30)", "USTAWIENIA", "SYSTEM"]

_FONT_CACHE = {}


def get_pl_font(size=15, bold=False):
    key = (size, bold)
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    candidates = (
        [
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
            r"C:\Windows\Fonts\calibrib.ttf",
        ]
        if bold
        else [
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
            r"C:\Windows\Fonts\calibri.ttf",
        ]
    )
    font = None
    for path in candidates:
        if os.path.exists(path):
            try:
                font = ImageFont.truetype(path, size=size)
                break
            except OSError:
                pass
    if font is None:
        font = ImageFont.load_default()
    _FONT_CACHE[key] = font
    return font


def _bgr_to_rgb(col):
    return (int(col[2]), int(col[1]), int(col[0]))


class CalibrationWizard:
    """Pełnoekranowy kreator kalibracji wielopunktowej dla śledzenia twarzy (poziomy 1..9)."""

    def __init__(self, level):
        self.level = max(1, min(9, int(level)))
        self.points = generate_calibration_points(self.level)
        self.idx = 0
        self.samples = {}
        self.curr_buf = []
        self.point_start = time.perf_counter()
        self.settle_time = 0.65
        self.collect_time = 1.05
        self.active = True
        self.finished = False
        self.cancelled = False

    def current_point(self):
        if self.idx >= len(self.points):
            return None
        return self.points[self.idx]

    def update(self, gaze_data, now):
        if not self.active or self.finished or self.cancelled:
            return
        pt = self.current_point()
        if pt is None:
            self.finished = True
            self.active = False
            return

        elapsed = now - self.point_start
        if gaze_data is not None and elapsed >= self.settle_time:
            self.curr_buf.append((gaze_data["gaze_x"], gaze_data["gaze_y"]))

        if elapsed >= (self.settle_time + self.collect_time):
            if len(self.curr_buf) >= 5:
                xs = sorted(p[0] for p in self.curr_buf)
                ys = sorted(p[1] for p in self.curr_buf)
                trim = max(1, len(xs) // 5)
                mx = (
                    float(np.mean(xs[trim:-trim]))
                    if len(xs) > 4
                    else float(np.median(xs))
                )
                my = (
                    float(np.mean(ys[trim:-trim]))
                    if len(ys) > 4
                    else float(np.median(ys))
                )
                self.samples[(pt[0], pt[1])] = (mx, my)
                play_beep(880, 55)
                self.idx += 1
                self.curr_buf.clear()
                self.point_start = now
                if self.idx >= len(self.points):
                    mapper.fit(self.samples, "FACE")
                    gaze_filter.reset()
                    face_stabilizer.reset()
                    fixation_lock.reset()
                    play_beep(1180, 120)
                    speak_feedback("Kalibracja twarzy zakończona.")
                    self.finished = True
                    self.active = False
            else:
                self.curr_buf.clear()
                self.point_start = now

    def render_fullscreen(self):
        canvas = np.full((screen_h, screen_w, 3), (16, 18, 24), dtype=np.uint8)
        pt = self.current_point()
        if pt is None:
            return canvas

        nx, ny, label = pt
        px = int(nx * screen_w)
        py = int(ny * screen_h)
        now = time.perf_counter()
        elapsed = now - self.point_start

        for i, (gx, gy, _) in enumerate(self.points):
            gx_px, gy_px = int(gx * screen_w), int(gy * screen_h)
            if i < self.idx:
                cv2.circle(canvas, (gx_px, gy_px), 8, C_GREEN, -1, cv2.LINE_AA)
            elif i > self.idx:
                cv2.circle(
                    canvas, (gx_px, gy_px), 6, (65, 72, 90), 2, cv2.LINE_AA
                )

        if elapsed < self.settle_time:
            prog = elapsed / self.settle_time
            ring_r = int(46 - 20 * prog)
            ring_col = C_AMBER
            status_txt = "SKIERUJ TWARZ NA PUNKT..."
        else:
            prog = min(1.0, (elapsed - self.settle_time) / self.collect_time)
            ring_r = 26
            ring_col = C_GREEN
            status_txt = f"ZAPISYWANIE POZYCJI ({int(prog * 100)}%)..."

        cv2.circle(canvas, (px, py), ring_r + 8, (45, 52, 68), 2, cv2.LINE_AA)
        cv2.ellipse(
            canvas,
            (px, py),
            (ring_r, ring_r),
            -90,
            0,
            int(360 * prog),
            ring_col,
            4,
            cv2.LINE_AA,
        )
        cv2.circle(canvas, (px, py), 7, (255, 255, 255), -1, cv2.LINE_AA)
        cv2.circle(canvas, (px, py), 3, C_RED, -1, cv2.LINE_AA)

        pil = Image.fromarray(cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB))
        draw = ImageDraw.Draw(pil)
        f_title = get_pl_font(24, bold=True)
        f_sub = get_pl_font(17, bold=False)

        draw.text(
            (screen_w // 2 - 260, 36),
            f"KALIBRACJA TWARZY — Punkt {self.idx + 1} z {len(self.points)}: {label}",
            font=f_title,
            fill=(245, 247, 252),
        )
        draw.text(
            (screen_w // 2 - 210, 74),
            f"{status_txt}   |   ESC = Anuluj",
            font=f_sub,
            fill=_bgr_to_rgb(ring_col),
        )
        return cv2.cvtColor(np.asarray(pil), cv2.COLOR_RGB2BGR)


class VoiceCalibrationWizard:
    """Kreator kalibracji mikrofonu (szum tła + wzmocnienie + próbki komend WAV)."""

    def __init__(self):
        self.active = True
        self.finished = False
        self.stage = "INIT"
        self.cmd_idx = 0
        self.progress = 0.0
        self.prompt_word = ""
        self.status_line = "Przygotowywanie mikrofonu..."
        self.last_recognized = ""
        self._stop_flag = False
        threading.Thread(target=self._run_worker, daemon=True).start()

    def cancel(self):
        self._stop_flag = True
        self.active = False

    def _record_seconds(self, stream, samplerate, seconds, p_start, p_end):
        chunks = []
        target_frames = int(samplerate * seconds)
        collected = 0
        while collected < target_frames and not self._stop_flag:
            data, _ = stream.read(1600)
            raw = bytes(data)
            chunks.append(raw)
            collected += len(raw) // 2
            ratio = min(1.0, collected / max(1, target_frames))
            self.progress = p_start + (p_end - p_start) * ratio
        return b"".join(chunks)

    def _run_worker(self):
        if not HAS_VOSK or not HAS_SD or sd is None or KaldiRecognizer is None:
            self.status_line = "Brak bibliotek vosk / sounddevice!"
            time.sleep(1.5)
            self.active = False
            return

        was_running = voice_engine.running
        if was_running:
            voice_engine.stop()
            time.sleep(0.25)

        try:
            model = voice_engine.get_model()
            dev_info = sd.query_devices(kind="input")
            samplerate = int(dev_info.get("default_samplerate", 16000))

            with sd.RawInputStream(
                samplerate=samplerate,
                blocksize=1600,
                dtype="int16",
                channels=1,
            ) as stream:
                force_app_mixer_volume(1.0)
                self.stage = "NOISE"
                self.prompt_word = "(CISZA — NIE MÓW)"
                self.status_line = "Pomiar szumu otoczenia (1.5 s)..."
                speak_feedback("Zachowaj ciszę przez chwilę.", force=True)
                noise_pcm = self._record_seconds(
                    stream, samplerate, 1.5, 0.0, 0.15
                )
                if self._stop_flag:
                    return
                noise_rms = max(40.0, compute_pcm_rms(noise_pcm))
                voice_store.noise_rms = noise_rms

                cmds_to_train = VOICE_COMMANDS_DEF[:10]
                speech_peaks = []

                for idx, c_def in enumerate(cmds_to_train):
                    if self._stop_flag:
                        return
                    self.stage = "COMMAND"
                    self.cmd_idx = idx + 1
                    self.prompt_word = c_def["prompt"].upper()
                    self.status_line = (
                        f"Powiedz wyraźnie: „{c_def['prompt']}” ({idx + 1}/{len(cmds_to_train)})"
                    )
                    play_beep(920, 45)
                    p0 = 0.15 + 0.85 * (idx / len(cmds_to_train))
                    p1 = 0.15 + 0.85 * ((idx + 1) / len(cmds_to_train))
                    raw_pcm = self._record_seconds(
                        stream, samplerate, 1.75, p0, p1
                    )
                    if self._stop_flag:
                        return

                    rms = compute_pcm_rms(raw_pcm)
                    if rms > noise_rms * 1.4:
                        speech_peaks.append(rms)

                    boosted = apply_mic_gain(raw_pcm, voice_store.audio_gain)
                    rec = KaldiRecognizer(model, samplerate)
                    rec.AcceptWaveform(boosted)
                    res = json.loads(rec.FinalResult())
                    heard = res.get("text", "").strip()
                    self.last_recognized = heard or "(zapisano dźwięk)"
                    voice_store.add_calibrated_sample(
                        c_def["id"], raw_pcm, samplerate, heard
                    )

                if speech_peaks:
                    avg_speech = float(np.median(speech_peaks))
                    if avg_speech > 50.0:
                        ideal_gain = max(0.75, min(3.2, 2600.0 / avg_speech))
                        voice_store.audio_gain = round(ideal_gain, 2)

                voice_store.save()
                self.progress = 1.0
                self.stage = "DONE"
                self.status_line = (
                    f"Gotowe! Wzmocnienie mikrofonu: {voice_store.audio_gain:.2f}x"
                )
                play_beep(1220, 120)
                speak_feedback("Kalibracja głosu zakończona.", force=True)
                time.sleep(1.0)
        except Exception as exc:
            self.status_line = f"Błąd kalibracji audio: {exc}"
            time.sleep(1.5)
        finally:
            self.finished = True
            self.active = False
            if was_running or mapper.settings.get("voice_click", True):
                voice_engine.reload_commands()
                voice_engine.start()


class StudioUI:
    """5-zakładkowy panel boczny z pełną listą komend głosowych i wyłącznikami."""

    def __init__(self):
        self.active_tab = 0
        self.calib_level = 4
        self.hitboxes = []
        self.sliders = []
        self.active_slider = None
        self.pending_actions = []
        self.toast_text = ""
        self.toast_until = 0.0

    def show_toast(self, msg, duration=2.4):
        self.toast_text = msg
        self.toast_until = time.perf_counter() + duration

    def push_action(self, action, payload=None):
        self.pending_actions.append((action, payload))

    def pop_actions(self):
        acts = list(self.pending_actions)
        self.pending_actions.clear()
        return acts

    def handle_mouse(self, event, x, y, flags):
        if event == cv2.EVENT_LBUTTONDOWN:
            for s in self.sliders:
                x1, y1, x2, y2 = s["rect"]
                if (x1 - 8) <= x <= (x2 + 8) and (y1 - 8) <= y <= (y2 + 8):
                    self.active_slider = s
                    self._update_slider_value(s, x)
                    return

            for hb in self.hitboxes:
                x1, y1, x2, y2 = hb["rect"]
                if x1 <= x <= x2 and y1 <= y <= y2:
                    hb["callback"]()
                    return

        elif event == cv2.EVENT_MOUSEMOVE and self.active_slider is not None:
            self._update_slider_value(self.active_slider, x)

        elif event == cv2.EVENT_LBUTTONUP:
            if self.active_slider is not None:
                if self.active_slider.get("on_release"):
                    self.active_slider["on_release"]()
                self.active_slider = None

    @staticmethod
    def _update_slider_value(slider, mouse_x):
        x1, _, x2, _ = slider["rect"]
        ratio = max(0.0, min(1.0, (mouse_x - x1) / max(1, x2 - x1)))
        vmin, vmax = slider["min"], slider["max"]
        val = vmin + ratio * (vmax - vmin)
        if slider.get("is_int"):
            val = int(round(val))
        else:
            val = round(val, 3)
        slider["setter"](val)

    def _add_button(
        self,
        draw,
        rect,
        label,
        callback,
        bg=C_CARD_ALT,
        fg=C_TEXT,
        border=C_BORDER,
        font_size=13,
        bold=True,
    ):
        self.hitboxes.append({"rect": rect, "callback": callback})
        x1, y1, x2, y2 = rect
        draw.rounded_rectangle(
            [x1, y1, x2, y2],
            radius=7,
            fill=_bgr_to_rgb(bg),
            outline=_bgr_to_rgb(border),
            width=1,
        )
        font = get_pl_font(font_size, bold=bold)
        bbox = draw.textbbox((0, 0), label, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        tx = x1 + (x2 - x1 - tw) // 2
        ty = y1 + (y2 - y1 - th) // 2 - 1
        draw.text((tx, ty), label, font=font, fill=_bgr_to_rgb(fg))

    def _draw_switch_pill(self, draw, sx1, sy1, sw_w, sw_h, is_on, show_text=True):
        pill_col = C_GREEN if is_on else (68, 74, 92)
        draw.rounded_rectangle(
            [sx1, sy1, sx1 + sw_w, sy1 + sw_h],
            radius=sw_h // 2,
            fill=_bgr_to_rgb(pill_col),
        )
        knob_d = sw_h - 6
        knob_x = (sx1 + sw_w - knob_d - 3) if is_on else (sx1 + 3)
        draw.ellipse(
            [knob_x, sy1 + 3, knob_x + knob_d, sy1 + 3 + knob_d],
            fill=(255, 255, 255),
        )
        if show_text and sw_w >= 42:
            f_sw = get_pl_font(9, bold=True)
            if is_on:
                draw.text(
                    (sx1 + 6, sy1 + (sw_h - 11) // 2),
                    "ON",
                    font=f_sw,
                    fill=(16, 22, 18),
                )
            else:
                draw.text(
                    (sx1 + sw_w - 22, sy1 + (sw_h - 11) // 2),
                    "OFF",
                    font=f_sw,
                    fill=(210, 215, 228),
                )

    def _add_toggle(self, draw, x, y, w, label, value, callback, sublabel=None):
        h = 44 if sublabel else 35
        rect = (x, y, x + w, y + h)
        self.hitboxes.append({"rect": rect, "callback": callback})
        draw.rounded_rectangle(
            [x, y, x + w, y + h],
            radius=7,
            fill=_bgr_to_rgb(C_CARD),
            outline=_bgr_to_rgb(C_GREEN if value else C_BORDER),
            width=1,
        )
        f_main = get_pl_font(13, bold=True)
        draw.text(
            (x + 11, y + (6 if sublabel else 9)),
            label,
            font=f_main,
            fill=_bgr_to_rgb(C_TEXT),
        )
        if sublabel:
            f_sub = get_pl_font(11, bold=False)
            draw.text(
                (x + 11, y + 24), sublabel, font=f_sub, fill=_bgr_to_rgb(C_MUTED)
            )

        sw_w, sw_h = 48, 22
        sx1 = x + w - sw_w - 10
        sy1 = y + (h - sw_h) // 2
        self._draw_switch_pill(draw, sx1, sy1, sw_w, sw_h, value, show_text=True)
        return y + h + 6

    def _add_slider(
        self,
        draw,
        x,
        y,
        w,
        label,
        val_str,
        value,
        vmin,
        vmax,
        setter,
        is_int=False,
        on_release=None,
    ):
        h = 45
        draw.rounded_rectangle(
            [x, y, x + w, y + h],
            radius=7,
            fill=_bgr_to_rgb(C_CARD),
            outline=_bgr_to_rgb(C_BORDER),
            width=1,
        )
        f_lbl = get_pl_font(12, bold=True)
        f_val = get_pl_font(12, bold=True)
        draw.text((x + 11, y + 6), label, font=f_lbl, fill=_bgr_to_rgb(C_TEXT))
        vb = draw.textbbox((0, 0), val_str, font=f_val)
        draw.text(
            (x + w - 11 - (vb[2] - vb[0]), y + 6),
            val_str,
            font=f_val,
            fill=_bgr_to_rgb(C_ACCENT),
        )

        bar_x1 = x + 13
        bar_x2 = x + w - 13
        bar_y = y + 30
        draw.rounded_rectangle(
            [bar_x1, bar_y - 3, bar_x2, bar_y + 3], radius=3, fill=(64, 70, 88)
        )
        ratio = max(0.0, min(1.0, (value - vmin) / max(1e-6, vmax - vmin)))
        fill_x = int(bar_x1 + ratio * (bar_x2 - bar_x1))
        draw.rounded_rectangle(
            [bar_x1, bar_y - 3, fill_x, bar_y + 3],
            radius=3,
            fill=_bgr_to_rgb(C_ACCENT),
        )
        draw.ellipse(
            [fill_x - 6, bar_y - 6, fill_x + 6, bar_y + 6],
            fill=(255, 255, 255),
            outline=_bgr_to_rgb(C_ACCENT),
            width=2,
        )

        self.sliders.append(
            {
                "rect": (bar_x1, bar_y - 8, bar_x2, bar_y + 8),
                "min": vmin,
                "max": vmax,
                "setter": setter,
                "is_int": is_int,
                "on_release": on_release,
            }
        )
        return y + h + 5

    def render_frame(self, cam_bgr, state):
        self.hitboxes.clear()
        self.sliders.clear()

        canvas = np.full((TOTAL_H, TOTAL_W, 3), C_BG, dtype=np.uint8)

        if cam_bgr is not None:
            resized = cv2.resize(
                cam_bgr, (CAM_W, CAM_H), interpolation=cv2.INTER_LINEAR
            )
            canvas[TOP_BAR_H : TOP_BAR_H + CAM_H, 0:CAM_W] = resized

        canvas[TOP_BAR_H : TOP_BAR_H + CAM_H, CAM_W:TOTAL_W] = C_PANEL

        pil = Image.fromarray(cv2.cvtColor(canvas, cv2.COLOR_BGR2RGB))
        draw = ImageDraw.Draw(pil)

        self._draw_top_bar(draw, state)
        self._draw_camera_hud(draw, state)
        self._draw_side_panel(draw, state)
        self._draw_bottom_bar(draw)

        return cv2.cvtColor(np.asarray(pil), cv2.COLOR_RGB2BGR)

    def _draw_top_bar(self, draw, state):
        draw.rectangle([0, 0, TOTAL_W, TOP_BAR_H], fill=(22, 25, 33))
        draw.line(
            [0, TOP_BAR_H - 1, TOTAL_W, TOP_BAR_H - 1],
            fill=_bgr_to_rgb(C_BORDER),
            width=1,
        )

        f_logo = get_pl_font(18, bold=True)
        f_badge = get_pl_font(12, bold=True)
        draw.text(
            (16, 16), "VISIONCURSOR STUDIO", font=f_logo, fill=_bgr_to_rgb(C_TEXT)
        )

        draw.rounded_rectangle(
            [236, 14, 412, 42], radius=14, fill=_bgr_to_rgb(C_PURPLE)
        )
        draw.text(
            (251, 20), "ŚLEDZENIE TWARZY 3D", font=f_badge, fill=(18, 20, 26)
        )

        if state.get("mouse_override", False):
            st_txt, st_col = "MYSZ RĘCZNA (PAUZA TWARZY)", C_AMBER
        elif state["is_paused"]:
            st_txt, st_col = "KURSOR WSTRZYMANY", C_RED
        elif voice_engine.is_dictating:
            st_txt, st_col = "DYKTOWANIE ('PRZESTAŃ')", C_PURPLE
        elif voice_engine.is_sleeping:
            st_txt, st_col = "GŁOS UŚPIONY ('SŁUCHAJ')", C_AMBER
        else:
            st_txt, st_col = "STEROWANIE AKTYWNE", C_GREEN

        draw.rounded_rectangle(
            [422, 14, 668, 42],
            radius=14,
            fill=_bgr_to_rgb(C_CARD),
            outline=_bgr_to_rgb(st_col),
            width=1,
        )
        draw.text((438, 20), st_txt, font=f_badge, fill=_bgr_to_rgb(st_col))

        tab_w = (PANEL_W - 24) // len(TABS)
        for i, t_name in enumerate(TABS):
            tx1 = CAM_W + 12 + i * tab_w
            tx2 = tx1 + tab_w - 5
            ty1, ty2 = 10, 46
            is_sel = i == self.active_tab
            bg = C_ACCENT if is_sel else C_CARD
            fg = (18, 20, 26) if is_sel else C_MUTED
            self._add_button(
                draw,
                (tx1, ty1, tx2, ty2),
                t_name,
                lambda idx=i: setattr(self, "active_tab", idx),
                bg=bg,
                fg=fg,
                border=C_ACCENT if is_sel else C_BORDER,
                font_size=12,
                bold=True,
            )

    def _draw_camera_hud(self, draw, state):
        """Rysuje klasyczne pigułki HUD ze starej wersji: KOTWICA AKTYWNA + Stabilność 3D."""
        f_hud = get_pl_font(13, bold=True)
        f_small = get_pl_font(12, bold=False)

        # Pigułka 1 (lewy górny róg): KOTWICA AKTYWNA (0 DRGAŃ) / RUCH / MYSZ RĘCZNA
        if state.get("mouse_override", False):
            rem = max(0.0, float(state.get("mouse_override_left", 0.0)))
            pill_col = C_AMBER
            pill_msg = f"MYSZ RĘCZNA (POWRÓT ZA {rem:.1f}s)"
        elif state["is_paused"]:
            pill_col = C_RED
            pill_msg = "KURSOR WSTRZYMANY (PAUZA)"
        elif not state["face_detected"]:
            pill_col = C_RED
            pill_msg = "SZUKAM TWARZY W KADRZE..."
        elif fixation_lock.locked:
            pill_col = C_OLD_GREEN
            pill_msg = "KOTWICA AKTYWNA (0 DRGAŃ)"
        else:
            pill_col = C_OLD_YELLOW
            pill_msg = "ŚLEDZENIE RUCHU GŁOWY"

        tb1 = draw.textbbox((0, 0), pill_msg, font=f_hud)
        p1_w = max(275, (tb1[2] - tb1[0]) + 54)
        p1_x1, p1_y1 = 16, TOP_BAR_H + 14
        p1_x2, p1_y2 = p1_x1 + p1_w, p1_y1 + 36
        draw.rounded_rectangle(
            [p1_x1, p1_y1, p1_x2, p1_y2],
            radius=9,
            fill=(16, 22, 30),
            outline=(45, 58, 72),
            width=1,
        )
        draw.ellipse(
            [p1_x1 + 14, p1_y1 + 12, p1_x1 + 26, p1_y1 + 24],
            fill=_bgr_to_rgb(pill_col),
        )
        draw.text(
            (p1_x1 + 34, p1_y1 + 9),
            pill_msg,
            font=f_hud,
            fill=_bgr_to_rgb(pill_col),
        )

        # Pigułka 2 pod spodem: Stabilność 3D: XX% + turkusowy pasek postępu
        stab = max(0.0, min(1.0, float(state.get("stability", 1.0))))
        stab_pct = int(round(stab * 100))
        p2_x1, p2_y1 = 16, p1_y2 + 8
        p2_x2, p2_y2 = p2_x1 + 246, p2_y1 + 30
        draw.rounded_rectangle(
            [p2_x1, p2_y1, p2_x2, p2_y2],
            radius=8,
            fill=(16, 22, 30),
            outline=(45, 58, 72),
            width=1,
        )
        draw.text(
            (p2_x1 + 12, p2_y1 + 7),
            f"Stabilność 3D: {stab_pct}%",
            font=f_small,
            fill=(215, 225, 238),
        )
        bar_x1, bar_y1 = p2_x1 + 136, p2_y1 + 11
        bar_x2, bar_y2 = p2_x2 - 14, p2_y1 + 19
        draw.rounded_rectangle(
            [bar_x1, bar_y1, bar_x2, bar_y2], radius=4, fill=(36, 48, 64)
        )
        fill_w = max(8, int((bar_x2 - bar_x1) * stab))
        draw.rounded_rectangle(
            [bar_x1, bar_y1, bar_x1 + fill_w, bar_y2],
            radius=4,
            fill=_bgr_to_rgb(C_OLD_CYAN),
        )

        # Dolny pasek telemetrii (zostawia wolny prawy róg na mini-monitor)
        by = TOP_BAR_H + CAM_H - 38
        draw.rounded_rectangle(
            [14, by, CAM_W - 186, by + 28],
            radius=8,
            fill=(16, 22, 30),
            outline=(45, 58, 72),
            width=1,
        )
        l_open = state.get("l_open", 0.0)
        r_open = state.get("r_open", 0.0)
        hud_bot = (
            f"Oczy L:{l_open:.2f} P:{r_open:.2f}  |  "
            f"Kalibracja: {len(mapper.anchor_samples)}pkt  |  "
            f"Głos: {voice_engine.last_heard or '—'}  |  {state['fps']:.0f} FPS"
        )
        draw.text(
            (22, by + 6), hud_bot[:64], font=f_small, fill=_bgr_to_rgb(C_MUTED)
        )

        if self.toast_text and time.perf_counter() < self.toast_until:
            tb = draw.textbbox((0, 0), self.toast_text, font=f_hud)
            tw = tb[2] - tb[0]
            tx = (CAM_W - tw) // 2
            ty = TOP_BAR_H + CAM_H - 86
            draw.rounded_rectangle(
                [tx - 18, ty - 8, tx + tw + 18, ty + 26],
                radius=10,
                fill=_bgr_to_rgb(C_ACCENT),
            )
            draw.text((tx, ty), self.toast_text, font=f_hud, fill=(18, 20, 26))

    def _draw_side_panel(self, draw, state):
        px = CAM_W + 14
        pw = PANEL_W - 28
        y = TOP_BAR_H + 10

        if self.active_tab == 0:
            self._tab_control(draw, px, y, pw, state)
        elif self.active_tab == 1:
            self._tab_calibration(draw, px, y, pw)
        elif self.active_tab == 2:
            self._tab_voice(draw, px, y, pw)
        elif self.active_tab == 3:
            self._tab_settings(draw, px, y, pw)
        elif self.active_tab == 4:
            self._tab_system(draw, px, y, pw)

    def _tab_control(self, draw, x, y, w, state):
        f_sec = get_pl_font(12, bold=True)

        bw4 = (w - 18) // 4
        pause_lbl = "WZNÓW (SPACJA)" if state["is_paused"] else "PAUZA (SPACJA)"
        self._add_button(
            draw,
            (x, y, x + bw4, y + 36),
            pause_lbl,
            lambda: self.push_action("TOGGLE_PAUSE"),
            bg=C_GREEN if state["is_paused"] else C_RED,
            fg=(18, 20, 26),
            font_size=12,
        )
        self._add_button(
            draw,
            (x + bw4 + 6, y, x + 2 * bw4 + 6, y + 36),
            "WYŚRODKUJ (R)",
            lambda: self.push_action("RECENTER"),
            bg=C_CARD_ALT,
            font_size=12,
        )
        self._add_button(
            draw,
            (x + 2 * (bw4 + 6), y, x + 3 * bw4 + 12, y + 36),
            "KALIBRUJ (C)",
            lambda: self.push_action("START_CALIB", self.calib_level),
            bg=C_PURPLE,
            fg=(18, 20, 26),
            font_size=12,
        )
        self._add_button(
            draw,
            (x + 3 * (bw4 + 6), y, x + w, y + 36),
            "PLAN LEKCJI (L)",
            lambda: self.push_action("OPEN_PLAN"),
            bg=C_ACCENT,
            fg=(18, 20, 26),
            border=C_ACCENT,
            font_size=12,
        )
        y += 42

        draw.text(
            (x, y),
            "SZYBKIE URUCHAMIANIE APLIKACJI (KLIKNIJ LUB POWIEDZ NAZWĘ):",
            font=f_sec,
            fill=_bgr_to_rgb(C_MUTED),
        )
        y += 17
        apps = [
            ("Spotify", "OPEN_SPOTIFY", C_GREEN),
            ("Discord", "OPEN_DISCORD", C_PURPLE),
            ("Notatnik", "OPEN_NOTEPAD", C_AMBER),
            ("Visual Studio", "OPEN_VS", C_ACCENT),
        ]
        for idx, (lbl, cmd_id, col) in enumerate(apps):
            bx1 = x + idx * (bw4 + 6)
            bx2 = w + x if idx == 3 else bx1 + bw4
            self._add_button(
                draw,
                (bx1, y, bx2, y + 30),
                lbl,
                lambda cid=cmd_id: self.push_action("LAUNCH_APP", cid),
                bg=C_CARD,
                fg=C_TEXT,
                border=col,
                font_size=12,
            )
        y += 38

        col_gap = 10
        cw = (w - col_gap) // 2
        lx = x
        rx = x + cw + col_gap

        draw.text(
            (lx, y),
            "CZUŁOŚĆ, KRZYWA I STABILIZACJA 3D",
            font=f_sec,
            fill=_bgr_to_rgb(C_MUTED),
        )
        draw.text(
            (rx, y),
            "MYSZ RĘCZNA, KLIKANIE I GŁOS",
            font=f_sec,
            fill=_bgr_to_rgb(C_MUTED),
        )
        y += 19

        s = mapper.settings
        ly = y
        ly = self._add_slider(
            draw,
            lx,
            ly,
            cw,
            "Czułość pozioma (Obrót X)",
            f"{s['sens_x']:.2f}x",
            s["sens_x"],
            0.40,
            2.20,
            lambda v: s.__setitem__("sens_x", v),
            on_release=mapper.save_all,
        )
        ly = self._add_slider(
            draw,
            lx,
            ly,
            cw,
            "Czułość pionowa (Pochylenie Y)",
            f"{s['sens_y']:.2f}x",
            s["sens_y"],
            0.40,
            2.20,
            lambda v: s.__setitem__("sens_y", v),
            on_release=mapper.save_all,
        )
        ly = self._add_slider(
            draw,
            lx,
            ly,
            cw,
            "Krzywa precyzji (Środek vs Brzegi)",
            f"{s.get('precision_curve', 1.25):.2f}",
            s.get("precision_curve", 1.25),
            1.00,
            2.00,
            lambda v: s.__setitem__("precision_curve", v),
            on_release=mapper.save_all,
        )

        def _set_smooth(v):
            s["smoothing"] = v
            gaze_filter.set_smoothing(v)

        ly = self._add_slider(
            draw,
            lx,
            ly,
            cw,
            "Wygładzanie drgań (Filtr 3D)",
            f"{int(s['smoothing'] * 100)}%",
            s["smoothing"],
            0.15,
            0.96,
            _set_smooth,
            on_release=mapper.save_all,
        )
        ly = self._add_slider(
            draw,
            lx,
            ly,
            cw,
            "Martwa strefa (Deadzone)",
            f"{int(s['deadzone'])} px",
            s["deadzone"],
            4,
            45,
            lambda v: s.__setitem__("deadzone", int(v)),
            is_int=True,
            on_release=mapper.save_all,
        )
        ly = self._add_slider(
            draw,
            lx,
            ly,
            cw,
            "Siła kotwicy (0 drgań)",
            f"{s['anchor_strength']:.2f}x",
            s["anchor_strength"],
            0.40,
            2.00,
            lambda v: s.__setitem__("anchor_strength", v),
            on_release=mapper.save_all,
        )

        ry = y
        mouse_sub = (
            "AKTYWNA — kursor oddany fizycznej myszy"
            if state.get("mouse_override", False)
            else f"Wstrzymuje twarz przy ruchu myszą ({s.get('mouse_override_delay', 1.20):.1f} s)"
        )
        ry = self._add_toggle(
            draw,
            rx,
            ry,
            cw,
            "Auto-pauza przy ruchu myszką",
            s.get("mouse_override", True),
            lambda: self._toggle_setting("mouse_override"),
            sublabel=mouse_sub,
        )
        ry = self._add_toggle(
            draw,
            rx,
            ry,
            cw,
            "Klikanie mrugnięciem (L/P oko)",
            s["wink_click"],
            lambda: self._toggle_setting("wink_click"),
            sublabel="Lewe oko = LPM, Prawe oko = PPM",
        )
        ry = self._add_toggle(
            draw,
            rx,
            ry,
            cw,
            "Klikanie zatrzymaniem (Dwell)",
            s["dwell_click"],
            lambda: self._toggle_setting("dwell_click"),
            sublabel=f"Klik po zatrzymaniu na {s['dwell_time']:.2f} s",
        )
        ry = self._add_toggle(
            draw,
            rx,
            ry,
            cw,
            "Samouczenie kursora (IRLS)",
            s["auto_learn"],
            lambda: self._toggle_setting("auto_learn"),
            sublabel=f"Zebrane próbki: {len(mapper.learned_samples)} / 70",
        )

        def _toggle_voice_quick():
            nv = not mapper.settings["voice_click"]
            mapper.settings["voice_click"] = nv
            mapper.save_all()
            if nv:
                voice_engine.start()
            else:
                voice_engine.stop()

        active_cmds = sum(
            1
            for c in VOICE_COMMANDS_DEF
            if voice_store.is_command_enabled(c["id"])
        )
        ry = self._add_toggle(
            draw,
            rx,
            ry,
            cw,
            "Sterowanie głosem (Vosk PL)",
            s["voice_click"],
            _toggle_voice_quick,
            sublabel=f"Aktywne komendy: {active_cmds}/{len(VOICE_COMMANDS_DEF)}",
        )
        self._add_button(
            draw,
            (rx, ry + 2, rx + cw, ry + 38),
            f"OTWÓRZ LISTĘ {len(VOICE_COMMANDS_DEF)} KOMEND GŁOSOWYCH ->",
            lambda: setattr(self, "active_tab", 2),
            bg=C_ACCENT,
            fg=(18, 20, 26),
            border=C_ACCENT,
            font_size=12,
        )

    def _tab_calibration(self, draw, x, y, w):
        f_sec = get_pl_font(13, bold=True)
        f_txt = get_pl_font(12, bold=False)

        draw.text(
            (x, y),
            "WYBIERZ DOKŁADNOŚĆ SIATKI KALIBRACJI TWARZY (POZIOMY 1–9)",
            font=f_sec,
            fill=_bgr_to_rgb(C_MUTED),
        )
        y += 22

        grid_desc = {
            1: "3 pkt (Ekspres)",
            2: "5 pkt (Narożniki)",
            3: "7 pkt (Szeroka)",
            4: "9 pkt (Siatka 3x3)",
            5: "12 pkt (4x3)",
            6: "15 pkt (5x3)",
            7: "16 pkt (4x4)",
            8: "20 pkt (5x4)",
            9: "25 pkt (5x5 Max)",
        }

        cols = 3
        bw = (w - 12) // 3
        bh = 42
        for lvl in range(1, 10):
            r = (lvl - 1) // cols
            c = (lvl - 1) % cols
            bx = x + c * (bw + 6)
            by = y + r * (bh + 6)
            is_sel = self.calib_level == lvl
            self._add_button(
                draw,
                (bx, by, bx + bw, by + bh),
                f"Poziom {lvl}: {grid_desc[lvl]}",
                lambda l=lvl: setattr(self, "calib_level", l),
                bg=C_ACCENT if is_sel else C_CARD,
                fg=(18, 20, 26) if is_sel else C_TEXT,
                border=C_ACCENT if is_sel else C_BORDER,
                font_size=12,
            )
        y += 3 * (bh + 6) + 8

        preview_w = 220
        preview_h = 124
        draw.rounded_rectangle(
            [x, y, x + w - preview_w - 10, y + preview_h],
            radius=8,
            fill=_bgr_to_rgb(C_CARD),
            outline=_bgr_to_rgb(C_BORDER),
        )
        draw.text(
            (x + 14, y + 12),
            f"Wybrany wariant: {grid_desc[self.calib_level]}",
            font=f_sec,
            fill=_bgr_to_rgb(C_ACCENT),
        )
        draw.text(
            (x + 14, y + 38),
            "1. Usiądź wygodnie na wprost kamery.",
            font=f_txt,
            fill=_bgr_to_rgb(C_TEXT),
        )
        draw.text(
            (x + 14, y + 60),
            "2. Skieruj lekko twarz na kolejno zapalające się punkty.",
            font=f_txt,
            fill=_bgr_to_rgb(C_MUTED),
        )
        draw.text(
            (x + 14, y + 82),
            "3. Po kalibracji naciśnij [R], aby szybko wyśrodkować kursor.",
            font=f_txt,
            fill=_bgr_to_rgb(C_MUTED),
        )

        px1 = x + w - preview_w
        py1 = y
        draw.rounded_rectangle(
            [px1, py1, px1 + preview_w, py1 + preview_h],
            radius=8,
            fill=(16, 18, 24),
            outline=_bgr_to_rgb(C_ACCENT),
        )
        pts = generate_calibration_points(self.calib_level)
        for idx_p, (gnx, gny, _) in enumerate(pts):
            dx = int(px1 + 16 + gnx * (preview_w - 32))
            dy = int(py1 + 14 + gny * (preview_h - 28))
            col_p = C_GREEN if idx_p == 0 else C_ACCENT
            draw.ellipse([dx - 4, dy - 4, dx + 4, dy + 4], fill=_bgr_to_rgb(col_p))
        y += preview_h + 12

        self._add_button(
            draw,
            (x, y, x + w, y + 46),
            f"URUCHOM KALIBRACJĘ TWARZY ({grid_desc[self.calib_level]})",
            lambda: self.push_action("START_CALIB", self.calib_level),
            bg=C_GREEN,
            fg=(18, 20, 26),
            font_size=15,
        )
        y += 58

        draw.text(
            (x, y),
            "INTELIGENTNE SAMOUCZENIE KURSORA (IRLS)",
            font=f_sec,
            fill=_bgr_to_rgb(C_MUTED),
        )
        y += 22
        y = self._add_toggle(
            draw,
            x,
            y,
            w,
            "Samouczenie przy każdym kliknięciu (dostraja model twarzy)",
            mapper.settings["auto_learn"],
            lambda: self._toggle_setting("auto_learn"),
            sublabel=f"Zebrane próbki korekcyjne: {len(mapper.learned_samples)} / 70",
        )

        hw = (w - 8) // 2
        self._add_button(
            draw,
            (x, y, x + hw, y + 38),
            "Wyczyść próbki uczące",
            lambda: self.push_action("CLEAR_LEARNED"),
            bg=C_CARD_ALT,
            font_size=13,
        )
        self._add_button(
            draw,
            (x + hw + 8, y, x + w, y + 38),
            "Resetuj kalibrację twarzy",
            lambda: self.push_action("RESET_CALIB"),
            bg=C_RED,
            fg=(18, 20, 26),
            font_size=13,
        )

    def _tab_voice(self, draw, x, y, w):
        f_sec = get_pl_font(12, bold=True)
        f_cmd = get_pl_font(12, bold=True)
        f_desc = get_pl_font(11, bold=False)

        def _toggle_voice():
            nv = not mapper.settings["voice_click"]
            mapper.settings["voice_click"] = nv
            mapper.save_all()
            if nv:
                voice_engine.start()
            else:
                voice_engine.stop()

        y = self._add_toggle(
            draw,
            x,
            y,
            w,
            "Główny wyłącznik sterowania głosem offline (Vosk PL)",
            mapper.settings["voice_click"],
            _toggle_voice,
            sublabel=f"Status: {voice_engine.status}  |  Ostatnio rozpoznano: {voice_engine.last_heard or '—'}",
        )

        left_w = 344
        right_x = x + left_w + 8
        right_w = w - left_w - 8

        self._add_slider(
            draw,
            x,
            y,
            left_w,
            "Wzmocnienie mikrofonu (Gain)",
            f"{voice_store.audio_gain:.2f}x",
            voice_store.audio_gain,
            0.50,
            3.50,
            lambda v: setattr(voice_store, "audio_gain", v),
            on_release=voice_store.save,
        )

        def _enable_all():
            voice_store.enable_all_commands()
            voice_engine.reload_commands()
            self.show_toast("Włączono wszystkie komendy głosowe")

        def _disable_all():
            for item in VOICE_COMMANDS_DEF:
                voice_store.disabled_commands.add(item["id"])
            voice_store.save()
            voice_engine.reload_commands()
            self.show_toast("Wyłączono wszystkie komendy głosowe")

        bw3 = (right_w - 8) // 3
        self._add_button(
            draw,
            (right_x, y, right_x + bw3, y + 45),
            f"Kalibruj ({voice_store.calibrated_count()}/10)",
            lambda: self.push_action("START_VOICE_CALIB"),
            bg=C_ACCENT,
            fg=(18, 20, 26),
            border=C_ACCENT,
            font_size=12,
        )
        self._add_button(
            draw,
            (right_x + bw3 + 4, y, right_x + 2 * bw3 + 4, y + 45),
            "Włącz wszystkie",
            _enable_all,
            bg=C_GREEN,
            fg=(18, 20, 26),
            border=C_GREEN,
            font_size=12,
        )
        self._add_button(
            draw,
            (right_x + 2 * (bw3 + 4), y, right_x + right_w, y + 45),
            "Wyłącz wszystkie",
            _disable_all,
            bg=C_CARD_ALT,
            fg=C_TEXT,
            font_size=12,
        )
        y += 51

        active_cnt = sum(
            1
            for c in VOICE_COMMANDS_DEF
            if voice_store.is_command_enabled(c["id"])
        )
        total_cnt = len(VOICE_COMMANDS_DEF)
        draw.text(
            (x, y),
            f"WSZYSTKIE KOMENDY GŁOSOWE ({active_cnt}/{total_cnt} AKTYWNYCH) — KLIKNIJ WYŁĄCZNIK ABY PRZEŁĄCZYĆ:",
            font=f_sec,
            fill=_bgr_to_rgb(C_MUTED),
        )
        y += 20

        cols = 2
        col_gap = 8
        col_w = (w - col_gap) // cols
        rows = (total_cnt + cols - 1) // cols
        row_pitch = 34
        card_h = 31

        for idx, c_def in enumerate(VOICE_COMMANDS_DEF):
            col_i = idx // rows
            row_i = idx % rows
            cx = x + col_i * (col_w + col_gap)
            cy = y + row_i * row_pitch

            cid = c_def["id"]
            prompt_txt = c_def["prompt"]
            desc_txt = c_def["desc"]
            enabled = voice_store.is_command_enabled(cid)
            has_wav = voice_store.has_sample(cid)

            rect = (cx, cy, cx + col_w, cy + card_h)

            def _toggle_single_cmd(cmd_id=cid, cmd_label=prompt_txt):
                now_on = voice_store.toggle_command(cmd_id)
                voice_engine.reload_commands()
                state_str = "WŁĄCZONA" if now_on else "WYŁĄCZONA"
                self.show_toast(
                    f"Komenda „{cmd_label}”: {state_str}", duration=1.6
                )

            self.hitboxes.append({"rect": rect, "callback": _toggle_single_cmd})

            draw.rounded_rectangle(
                [rect[0], rect[1], rect[2], rect[3]],
                radius=6,
                fill=_bgr_to_rgb(C_CARD if enabled else C_CARD_OFF),
                outline=_bgr_to_rgb(C_GREEN if enabled else C_BORDER),
                width=1,
            )

            dot_col = C_GREEN if enabled else C_RED
            draw.ellipse(
                [cx + 8, cy + 11, cx + 16, cy + 19], fill=_bgr_to_rgb(dot_col)
            )

            trigger_str = f"„{prompt_txt}”"
            draw.text(
                (cx + 21, cy + 8),
                trigger_str,
                font=f_cmd,
                fill=_bgr_to_rgb(C_TEXT if enabled else C_MUTED),
            )
            tb = draw.textbbox((0, 0), trigger_str, font=f_cmd)
            prompt_w = tb[2] - tb[0]

            sw_w, sw_h = 44, 18
            sx1 = cx + col_w - sw_w - 7
            sy1 = cy + (card_h - sw_h) // 2
            self._draw_switch_pill(
                draw, sx1, sy1, sw_w, sw_h, enabled, show_text=True
            )

            desc_x = cx + 21 + prompt_w + 7
            max_desc_x = sx1 - (36 if has_wav else 6)
            if max_desc_x > desc_x + 20:
                short_desc = desc_txt
                while (
                    len(short_desc) > 4
                    and draw.textbbox((0, 0), short_desc, font=f_desc)[2]
                    > (max_desc_x - desc_x)
                ):
                    short_desc = short_desc[:-2] + "…"
                draw.text(
                    (desc_x, cy + 9),
                    short_desc,
                    font=f_desc,
                    fill=_bgr_to_rgb(C_MUTED),
                )

            if has_wav:
                draw.text(
                    (sx1 - 32, cy + 9),
                    "[WAV]",
                    font=f_desc,
                    fill=_bgr_to_rgb(C_ACCENT),
                )

    def _tab_settings(self, draw, x, y, w):
        f_sec = get_pl_font(12, bold=True)
        col_gap = 10
        cw = (w - col_gap) // 2
        lx = x
        rx = x + cw + col_gap

        draw.text(
            (lx, y),
            "PROGI MRUGNIĘĆ, CZASY I MYSZ",
            font=f_sec,
            fill=_bgr_to_rgb(C_MUTED),
        )
        draw.text(
            (rx, y),
            "FUNKCJE DODATKOWE I LEKTOR",
            font=f_sec,
            fill=_bgr_to_rgb(C_MUTED),
        )
        y += 20

        s = mapper.settings
        ly = y
        ly = self._add_slider(
            draw,
            lx,
            ly,
            cw,
            "Czas powrotu po ruchu myszy",
            f"{s.get('mouse_override_delay', 1.20):.2f} s",
            s.get("mouse_override_delay", 1.20),
            0.30,
            3.50,
            lambda v: s.__setitem__("mouse_override_delay", v),
            on_release=mapper.save_all,
        )
        ly = self._add_slider(
            draw,
            lx,
            ly,
            cw,
            "Czas zamknięcia oka do kliku",
            f"{s['wink_time']:.2f} s",
            s["wink_time"],
            0.10,
            0.60,
            lambda v: s.__setitem__("wink_time", v),
            on_release=mapper.save_all,
        )
        ly = self._add_slider(
            draw,
            lx,
            ly,
            cw,
            "Próg przymknięcia powieki",
            f"{s['close_thresh']:.3f}",
            s["close_thresh"],
            0.08,
            0.24,
            lambda v: s.__setitem__("close_thresh", v),
            on_release=mapper.save_all,
        )
        ly = self._add_slider(
            draw,
            lx,
            ly,
            cw,
            "Czas kliknięcia zatrzymaniem (Dwell)",
            f"{s['dwell_time']:.2f} s",
            s["dwell_time"],
            0.50,
            2.50,
            lambda v: s.__setitem__("dwell_time", v),
            on_release=mapper.save_all,
        )
        ly = self._add_slider(
            draw,
            lx,
            ly,
            cw,
            "Prędkość przewijania krawędzią",
            f"{int(s['scroll_speed'])}",
            s["scroll_speed"],
            30,
            300,
            lambda v: s.__setitem__("scroll_speed", int(v)),
            is_int=True,
            on_release=mapper.save_all,
        )
        ly = self._add_slider(
            draw,
            lx,
            ly,
            cw,
            "Szybkość lektora głosowego (TTS)",
            f"{int(s.get('tts_rate', 2))}",
            s.get("tts_rate", 2),
            -4,
            6,
            lambda v: s.__setitem__("tts_rate", int(v)),
            is_int=True,
            on_release=mapper.save_all,
        )
        ly = self._add_slider(
            draw,
            lx,
            ly,
            cw,
            "Głośność lektora głosowego (TTS)",
            f"{int(s['tts_volume'])}%",
            s["tts_volume"],
            10,
            100,
            lambda v: s.__setitem__("tts_volume", int(v)),
            is_int=True,
            on_release=mapper.save_all,
        )

        ry = y
        ry = self._add_toggle(
            draw,
            rx,
            ry,
            cw,
            "Lektor głosowy (Adam / Paulina)",
            s["tts_enabled"],
            lambda: self._toggle_setting("tts_enabled"),
            sublabel="Komunikaty głosowe po polsku",
        )
        ry = self._add_toggle(
            draw,
            rx,
            ry,
            cw,
            "Lektor potwierdza kliknięcia",
            s.get("tts_clicks", True),
            lambda: self._toggle_setting("tts_clicks"),
            sublabel="Czyta 'Lewy', 'Prawy', 'Podwójny'",
        )
        ry = self._add_toggle(
            draw,
            rx,
            ry,
            cw,
            "Dźwięki potwierdzeń (Beep)",
            s["beep_enabled"],
            lambda: self._toggle_setting("beep_enabled"),
            sublabel="Sygnały kalibracji i przełączeń",
        )
        ry = self._add_toggle(
            draw,
            rx,
            ry,
            cw,
            "Dźwięk kliknięcia myszy",
            s.get("click_sound", True),
            lambda: self._toggle_setting("click_sound"),
            sublabel="Krótki impuls audio przy kliku",
        )
        ry = self._add_toggle(
            draw,
            rx,
            ry,
            cw,
            "Przewijanie przy krawędziach",
            s["edge_scroll"],
            lambda: self._toggle_setting("edge_scroll"),
            sublabel="Scroll przy górnej/dolnej krawędzi",
        )
        ry = self._add_toggle(
            draw,
            rx,
            ry,
            cw,
            "Bezpieczny margines ekranu",
            s["safe_edges"],
            lambda: self._toggle_setting("safe_edges"),
            sublabel="Blokuje ucieczkę kursora poza ekran",
        )
        ry = self._add_toggle(
            draw,
            rx,
            ry,
            cw,
            "Odwróć oś poziomą (Lustro X)",
            s["invert_x"],
            lambda: self._toggle_setting("invert_x"),
            sublabel="Odwraca kierunek lewo / prawo",
        )

    def _tab_system(self, draw, x, y, w):
        f_sec = get_pl_font(12, bold=True)
        col_gap = 10
        cw = (w - col_gap) // 2
        lx = x
        rx = x + cw + col_gap

        draw.text(
            (lx, y),
            "TRYBY OKNA, PRYWATNOŚĆ I KOPIE",
            font=f_sec,
            fill=_bgr_to_rgb(C_MUTED),
        )
        draw.text(
            (rx, y),
            "PROGRAMY I NARZĘDZIA SZYBKIEGO DOSTĘPU",
            font=f_sec,
            fill=_bgr_to_rgb(C_MUTED),
        )
        y += 20

        s = mapper.settings
        ly = y
        ly = self._add_toggle(
            draw,
            lx,
            ly,
            cw,
            "Tryb pełnoekranowy (F)",
            s["fullscreen"],
            lambda: self.push_action("TOGGLE_FULLSCREEN"),
            sublabel="Rozciąga okno na cały monitor",
        )
        ly = self._add_toggle(
            draw,
            lx,
            ly,
            cw,
            "Tryb prywatności kamery (P)",
            s["privacy_mode"],
            lambda: self._toggle_setting("privacy_mode"),
            sublabel="Zasłania podgląd wideo (śledzenie działa)",
        )
        ly = self._add_toggle(
            draw,
            lx,
            ly,
            cw,
            "Auto-pauza bez twarzy w kadrze",
            s["auto_pause_no_face"],
            lambda: self._toggle_setting("auto_pause_no_face"),
            sublabel="Zatrzymuje kursor gdy odejdziesz",
        )

        ly += 8
        self._add_button(
            draw,
            (lx, ly, lx + cw, ly + 38),
            "ZAPISZ KOPIĘ ZAPASOWĄ USTAWIEŃ",
            lambda: self.push_action("BACKUP_SAVE"),
            bg=C_ACCENT,
            fg=(18, 20, 26),
        )
        ly += 46
        self._add_button(
            draw,
            (lx, ly, lx + cw, ly + 38),
            "PRZYWRÓĆ KOPIĘ ZAPASOWĄ",
            lambda: self.push_action("BACKUP_LOAD"),
            bg=C_CARD_ALT,
        )
        ly += 46
        self._add_button(
            draw,
            (lx, ly, lx + cw, ly + 38),
            "ODBLOKUJ MIKSER AUDIO WINDOWS (100%)",
            lambda: (
                force_app_mixer_volume(1.0),
                play_beep(980, 70),
                speak_feedback("Dźwięk odblokowany.", force=True),
                self.show_toast("Mikser audio ustawiony na 100%"),
            ),
            bg=C_CARD_ALT,
        )
        ly += 46
        self._add_button(
            draw,
            (lx, ly, lx + cw, ly + 38),
            "PRZYWRÓĆ USTAWIENIA FABRYCZNE",
            lambda: self.push_action("FACTORY_RESET"),
            bg=C_RED,
            fg=(18, 20, 26),
        )

        ry = y
        self._add_button(
            draw,
            (rx, ry, rx + cw, ry + 40),
            "OTWÓRZ PLAN LEKCJI (KROPKA INFOTECH)",
            lambda: self.push_action("OPEN_PLAN"),
            bg=C_ACCENT,
            fg=(18, 20, 26),
            border=C_ACCENT,
        )
        ry += 48
        self._add_button(
            draw,
            (rx, ry, rx + cw, ry + 40),
            "URUCHOM SPOTIFY",
            lambda: self.push_action("LAUNCH_APP", "OPEN_SPOTIFY"),
            bg=C_CARD,
            border=C_GREEN,
        )
        ry += 48
        self._add_button(
            draw,
            (rx, ry, rx + cw, ry + 40),
            "URUCHOM DISCORD",
            lambda: self.push_action("LAUNCH_APP", "OPEN_DISCORD"),
            bg=C_CARD,
            border=C_PURPLE,
        )
        ry += 48
        self._add_button(
            draw,
            (rx, ry, rx + cw, ry + 40),
            "URUCHOM NOTATNIK",
            lambda: self.push_action("LAUNCH_APP", "OPEN_NOTEPAD"),
            bg=C_CARD,
            border=C_AMBER,
        )
        ry += 48
        self._add_button(
            draw,
            (rx, ry, rx + cw, ry + 40),
            "URUCHOM VISUAL STUDIO",
            lambda: self.push_action("LAUNCH_APP", "OPEN_VS"),
            bg=C_CARD,
            border=C_ACCENT,
        )
        ry += 48
        self._add_button(
            draw,
            (rx, ry, rx + cw, ry + 40),
            "KALIBRACJA MIKROFONU (10 KOMEND)",
            lambda: self.push_action("START_VOICE_CALIB"),
            bg=C_GREEN,
            fg=(18, 20, 26),
        )

    def _toggle_setting(self, key):
        mapper.settings[key] = not mapper.settings.get(key, False)
        mapper.save_all()

    def _draw_bottom_bar(self, draw):
        by = TOTAL_H - BOTTOM_BAR_H
        draw.rectangle([0, by, TOTAL_W, TOTAL_H], fill=(22, 25, 33))
        draw.line(
            [0, by, TOTAL_W, by], fill=_bgr_to_rgb(C_BORDER), width=1
        )
        f_bar = get_pl_font(12, bold=False)
        shortcuts = (
            "Skróty: [SPACJA] Pauza/Start   |   [R] Wyśrodkuj   |   [C] Kalibracja   |   "
            "[L] Plan lekcji   |   [F] Pełny ekran   |   [P] Prywatność   |   [ESC] Wyjście"
        )
        draw.text((16, by + 12), shortcuts, font=f_bar, fill=_bgr_to_rgb(C_MUTED))


def _draw_rounded_box_bgr(img, x1, y1, x2, y2, r, bg_col, border_col, thickness=2):
    """Rysuje zaokrąglony prostokąt w OpenCV dla mini-ekranu radaru."""
    cv2.rectangle(img, (x1 + r, y1), (x2 - r, y2), bg_col, -1)
    cv2.rectangle(img, (x1, y1 + r), (x2, y2 - r), bg_col, -1)
    for cx, cy in ((x1 + r, y1 + r), (x2 - r, y1 + r), (x1 + r, y2 - r), (x2 - r, y2 - r)):
        cv2.circle(img, (cx, cy), r, bg_col, -1, cv2.LINE_AA)

    cv2.line(img, (x1 + r, y1), (x2 - r, y1), border_col, thickness, cv2.LINE_AA)
    cv2.line(img, (x1 + r, y2), (x2 - r, y2), border_col, thickness, cv2.LINE_AA)
    cv2.line(img, (x1, y1 + r), (x1, y2 - r), border_col, thickness, cv2.LINE_AA)
    cv2.line(img, (x2, y1 + r), (x2, y2 - r), border_col, thickness, cv2.LINE_AA)
    cv2.ellipse(img, (x1 + r, y1 + r), (r, r), 180, 0, 90, border_col, thickness, cv2.LINE_AA)
    cv2.ellipse(img, (x2 - r, y1 + r), (r, r), 270, 0, 90, border_col, thickness, cv2.LINE_AA)
    cv2.ellipse(img, (x1 + r, y2 - r), (r, r), 90, 0, 90, border_col, thickness, cv2.LINE_AA)
    cv2.ellipse(img, (x2 - r, y2 - r), (r, r), 0, 0, 90, border_col, thickness, cv2.LINE_AA)


def _draw_eye_reticle(frame, center_pt, color_main=(235, 240, 248)):
    """Rysuje delikatny okrąg oraz 4-ramienną białą gwiazdkę celownika na źrenicy."""
    ex, ey = center_pt
    cv2.circle(frame, (ex, ey), 10, (170, 178, 192), 1, cv2.LINE_AA)
    cv2.line(frame, (ex - 4, ey), (ex + 4, ey), color_main, 1, cv2.LINE_AA)
    cv2.line(frame, (ex, ey - 4), (ex, ey + 4), color_main, 1, cv2.LINE_AA)
    cv2.circle(frame, (ex, ey), 2, (255, 255, 255), -1, cv2.LINE_AA)


def draw_camera_overlays(
    frame,
    gaze_data,
    cursor_x=None,
    cursor_y=None,
    dwell_progress=0.0,
    wink_progress=0.0,
    mouse_override=False,
):
    """Rysuje klasyczne nakładki 3D: żółte narożniki, obrys twarzy, źrenice, wektor nosa i mini-ekran."""
    h, w = frame.shape[:2]

    if mapper.settings.get("privacy_mode", False):
        frame[:] = (22, 24, 30)
        cx, cy = w // 2, h // 2
        cv2.circle(frame, (cx, cy), 46, C_ACCENT, 2, cv2.LINE_AA)
        cv2.line(
            frame, (cx - 32, cy - 32), (cx + 32, cy + 32), C_RED, 3, cv2.LINE_AA
        )
        return frame

    main_col = C_AMBER if mouse_override else C_OLD_YELLOW

    if gaze_data is not None:
        # 1. Żółte narożniki ramki twarzy (4 kątowniki L)
        bx1, by1, bx2, by2 = gaze_data["face_bbox"]
        pad_x = int((bx2 - bx1) * w * 0.12)
        pad_y = int((by2 - by1) * h * 0.10)
        x1 = max(10, int(bx1 * w) - pad_x)
        y1 = max(10, int(by1 * h) - pad_y)
        x2 = min(w - 10, int(bx2 * w) + pad_x)
        y2 = min(h - 10, int(by2 * h) + pad_y)
        blen = max(18, min(32, int((x2 - x1) * 0.18)))

        # Lewy górny
        cv2.line(frame, (x1, y1), (x1 + blen, y1), main_col, 2, cv2.LINE_AA)
        cv2.line(frame, (x1, y1), (x1, y1 + blen), main_col, 2, cv2.LINE_AA)
        # Prawy górny
        cv2.line(frame, (x2, y1), (x2 - blen, y1), main_col, 2, cv2.LINE_AA)
        cv2.line(frame, (x2, y1), (x2, y1 + blen), main_col, 2, cv2.LINE_AA)
        # Lewy dolny
        cv2.line(frame, (x1, y2), (x1 + blen, y2), main_col, 2, cv2.LINE_AA)
        cv2.line(frame, (x1, y2), (x1, y2 - blen), main_col, 2, cv2.LINE_AA)
        # Prawy dolny
        cv2.line(frame, (x2, y2), (x2 - blen, y2), main_col, 2, cv2.LINE_AA)
        cv2.line(frame, (x2, y2), (x2, y2 - blen), main_col, 2, cv2.LINE_AA)

        # 2. Gładki żółty kontur owalu twarzy
        oval = gaze_data.get("oval_pts", [])
        if len(oval) > 3:
            pts = np.array(
                [(int(px * w), int(py * h)) for px, py in oval], dtype=np.int32
            )
            cv2.polylines(
                frame,
                [pts],
                isClosed=True,
                color=main_col,
                thickness=1,
                lineType=cv2.LINE_AA,
            )

        # 3. Celowniki na obu źrenicach
        if "l_iris" in gaze_data and "r_iris" in gaze_data:
            lix = int(gaze_data["l_iris"][0] * w)
            liy = int(gaze_data["l_iris"][1] * h)
            rix = int(gaze_data["r_iris"][0] * w)
            riy = int(gaze_data["r_iris"][1] * h)
            _draw_eye_reticle(frame, (lix, liy))
            _draw_eye_reticle(frame, (rix, riy))

        # 4. Żółty punkt zakotwiczenia na nosie + promień wektora 3D z kulką na końcu
        nx, ny = int(gaze_data["nose"][0] * w), int(gaze_data["nose"][1] * h)
        vx = int(nx + gaze_data["yaw"] * 240)
        vy = int(ny + gaze_data["pitch"] * 240)
        vx = max(12, min(w - 12, vx))
        vy = max(12, min(h - 12, vy))

        cv2.line(frame, (nx, ny), (vx, vy), main_col, 3, cv2.LINE_AA)
        cv2.circle(frame, (nx, ny), 11, main_col, 1, cv2.LINE_AA)
        cv2.circle(frame, (nx, ny), 5, main_col, -1, cv2.LINE_AA)
        cv2.circle(frame, (vx, vy), 5, main_col, -1, cv2.LINE_AA)

        # Pierścień postępu mrugnięcia / dwell
        if not mouse_override and wink_progress > 0.05:
            cv2.ellipse(
                frame,
                (nx, ny),
                (19, 19),
                -90,
                0,
                int(360 * min(1.0, wink_progress)),
                C_OLD_GREEN,
                3,
                cv2.LINE_AA,
            )

        if not mouse_override and dwell_progress > 0.02:
            cv2.ellipse(
                frame,
                (nx, ny),
                (25, 25),
                -90,
                0,
                int(360 * min(1.0, dwell_progress)),
                C_OLD_CYAN,
                3,
                cv2.LINE_AA,
            )

    # 5. Mini-ekran monitora w prawym dolnym rogu (radar pozycji kursora)
    mw, mh = 152, 88
    mx2 = w - 12
    my2 = h - 10
    mx1 = mx2 - mw
    my1 = my2 - mh
    _draw_rounded_box_bgr(
        frame, mx1, my1, mx2, my2, r=8, bg_col=(14, 20, 28), border_col=C_OLD_CYAN, thickness=1
    )
    mid_x = (mx1 + mx2) // 2
    mid_y = (my1 + my2) // 2
    cv2.line(frame, (mid_x, my1 + 4), (mid_x, my2 - 4), (48, 62, 78), 1)
    cv2.line(frame, (mx1 + 4, mid_y), (mx2 - 4, mid_y), (48, 62, 78), 1)

    if cursor_x is not None and cursor_y is not None:
        norm_cx = max(0.0, min(1.0, float(cursor_x) / max(1, screen_w)))
        norm_cy = max(0.0, min(1.0, float(cursor_y) / max(1, screen_h)))
        dot_x = int(mx1 + 4 + norm_cx * (mw - 8))
        dot_y = int(my1 + 4 + norm_cy * (mh - 8))
        dot_col = C_AMBER if mouse_override else C_OLD_GREEN
        cv2.circle(frame, (dot_x, dot_y), 8, dot_col, 1, cv2.LINE_AA)
        cv2.circle(frame, (dot_x, dot_y), 4, dot_col, -1, cv2.LINE_AA)

    return frame