import ctypes
import glob
import math
import os
import shutil
import subprocess
import time
import webbrowser

import cv2
import mediapipe as mp
import pyautogui

from tracking_core import (
    BACKUP_FILE,
    BASE_DIR,
    CALIB_FILE,
    CLICK_COOLDOWN,
    DEFAULT_SETTINGS,
    FREEZE_THRESH,
    LESSON_PLAN_URL,
    OPEN_THRESH,
    create_face_detector,
    extract_combined_gaze,
    face_stabilizer,
    fixation_lock,
    gaze_filter,
    mapper,
    screen_h,
    screen_w,
)
from ui_studio import (
    TOTAL_H,
    TOTAL_W,
    WIN_NAME,
    CalibrationWizard,
    StudioUI,
    VoiceCalibrationWizard,
    draw_camera_overlays,
)
from voice_engine import (
    force_app_mixer_volume,
    play_beep,
    play_click_cue,
    press_virtual_key,
    speak_feedback,
    tts_engine,
    type_polish_text,
    voice_engine,
)


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def get_os_cursor_pos():
    pt = _POINT()
    if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
        return int(pt.x), int(pt.y)
    pos = pyautogui.position()
    return int(pos[0]), int(pos[1])


def set_os_cursor_pos(x, y):
    ix = max(0, min(screen_w - 1, int(round(x))))
    iy = max(0, min(screen_h - 1, int(round(y))))
    ctypes.windll.user32.SetCursorPos(ix, iy)
    return ix, iy


class MouseOverrideTracker:
    """Wykrywa ruch lub kliknięcie fizyczną myszką i wstrzymuje śledzenie twarzy na czas jej użycia."""

    def __init__(self):
        self.active = False
        self.last_activity = 0.0
        self.last_set_pos = None
        self.programmatic_until = 0.0
        self.resume_blend_until = 0.0

    def notify_programmatic_click(self, now):
        self.programmatic_until = now + 0.14

    def record_programmatic_move(self, ix, iy):
        self.last_set_pos = (int(ix), int(iy))

    def clear(self):
        self.active = False
        self.last_set_pos = None

    @staticmethod
    def _physical_button_down():
        u32 = ctypes.windll.user32
        return bool(
            (u32.GetAsyncKeyState(0x01) & 0x8000)
            or (u32.GetAsyncKeyState(0x02) & 0x8000)
            or (u32.GetAsyncKeyState(0x04) & 0x8000)
        )

    def update(self, now, enabled=True, delay=1.20):
        rx, ry = get_os_cursor_pos()
        if not enabled:
            self.active = False
            self.last_set_pos = None
            return False, (rx, ry), 0.0, False

        moved_by_user = False
        if self.last_set_pos is not None:
            dist = math.hypot(rx - self.last_set_pos[0], ry - self.last_set_pos[1])
            if dist > 4.0:
                moved_by_user = True

        clicked_by_user = (
            now > self.programmatic_until and self._physical_button_down()
        )

        if moved_by_user or clicked_by_user:
            self.active = True
            self.last_activity = now
            self.last_set_pos = (rx, ry)
            return True, (rx, ry), float(delay), False

        if self.active:
            self.last_set_pos = (rx, ry)
            elapsed = now - self.last_activity
            if elapsed >= max(0.20, float(delay)):
                self.active = False
                self.resume_blend_until = now + 0.28
                return False, (rx, ry), 0.0, True
            return True, (rx, ry), max(0.0, float(delay) - elapsed), False

        return False, (rx, ry), 0.0, False


def open_lesson_plan(ui=None):
    """Otwiera plan lekcji Infotech w przeglądarce (lub lokalny plik zapasowy)."""
    plan_url = str(mapper.settings.get("plan_url", LESSON_PLAN_URL)).strip()
    if not plan_url:
        plan_url = LESSON_PLAN_URL

    if ui is not None:
        ui.show_toast("Otwieram plan lekcji (Infotech)...")
    play_beep(960, 55)
    speak_feedback("Otwieram plan lekcji.")

    try:
        if webbrowser.open(plan_url, new=2):
            return True
    except Exception:
        pass

    try:
        os.startfile(plan_url)
        return True
    except Exception:
        pass

    candidates = [
        "plan.html",
        "plan.pdf",
        "plan.docx",
        "plan.xlsx",
        "plan.txt",
        "plan_lekcji.html",
        "plan_lekcji.pdf",
    ]
    for fname in candidates:
        fpath = os.path.join(BASE_DIR, fname)
        if os.path.exists(fpath):
            os.startfile(fpath)
            return True
    return False


def launch_application(app_cmd, ui=None):
    """Uruchamia wskazaną aplikację pulpitu (Spotify, Discord, Notatnik, Visual Studio)."""
    play_beep(960, 55)

    if app_cmd == "OPEN_SPOTIFY":
        if ui is not None:
            ui.show_toast("Otwieram Spotify...")
        speak_feedback("Otwieram Spotify.")
        try:
            os.startfile("spotify:")
            return True
        except Exception:
            pass
        sp_exe = os.path.join(
            os.environ.get("APPDATA", ""), "Spotify", "Spotify.exe"
        )
        if os.path.exists(sp_exe):
            subprocess.Popen([sp_exe])
            return True
        webbrowser.open("https://open.spotify.com")
        return True

    if app_cmd == "OPEN_DISCORD":
        if ui is not None:
            ui.show_toast("Otwieram Discord...")
        speak_feedback("Otwieram Discord.")
        local_app = os.environ.get("LOCALAPPDATA", "")
        for folder in ("Discord", "DiscordPTB", "DiscordCanary"):
            upd = os.path.join(local_app, folder, "Update.exe")
            if os.path.exists(upd):
                subprocess.Popen([upd, "--processStart", f"{folder}.exe"])
                return True
        try:
            os.startfile("discord:")
            return True
        except Exception:
            pass
        webbrowser.open("https://discord.com/app")
        return True

    if app_cmd == "OPEN_NOTEPAD":
        if ui is not None:
            ui.show_toast("Otwieram Notatnik...")
        speak_feedback("Otwieram Notatnik.")
        try:
            subprocess.Popen(["notepad.exe"])
            return True
        except Exception:
            os.startfile("notepad")
            return True

    if app_cmd == "OPEN_VS":
        if ui is not None:
            ui.show_toast("Otwieram Visual Studio...")
        speak_feedback("Otwieram Visual Studio.")
        vs_patterns = [
            r"C:\Program Files\Microsoft Visual Studio\*\*\Common7\IDE\devenv.exe",
            r"C:\Program Files (x86)\Microsoft Visual Studio\*\*\Common7\IDE\devenv.exe",
        ]
        for pat in vs_patterns:
            matches = sorted(glob.glob(pat), reverse=True)
            if matches:
                subprocess.Popen([matches[0]])
                return True

        devenv_path = shutil.which("devenv")
        if devenv_path:
            subprocess.Popen([devenv_path])
            return True

        vscode_exe = os.path.join(
            os.environ.get("LOCALAPPDATA", ""),
            "Programs",
            "Microsoft VS Code",
            "Code.exe",
        )
        if os.path.exists(vscode_exe):
            subprocess.Popen([vscode_exe])
            return True

        code_path = shutil.which("code")
        if code_path:
            subprocess.Popen([code_path])
            return True

        try:
            os.startfile("devenv")
            return True
        except Exception:
            if ui is not None:
                ui.show_toast("Nie znaleziono Visual Studio na dysku")
            return False

    return False


def apply_fullscreen_state(is_full):
    try:
        prop = cv2.WINDOW_FULLSCREEN if is_full else cv2.WINDOW_NORMAL
        cv2.setWindowProperty(WIN_NAME, cv2.WND_PROP_FULLSCREEN, prop)
        if not is_full:
            cv2.resizeWindow(WIN_NAME, TOTAL_W, TOTAL_H)
    except cv2.error:
        pass


def main():
    force_app_mixer_volume(1.0)
    detector = create_face_detector()

    cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap = cv2.VideoCapture(0)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
    cap.set(cv2.CAP_PROP_FPS, 60)

    cv2.namedWindow(WIN_NAME, cv2.WINDOW_NORMAL)
    cv2.resizeWindow(WIN_NAME, TOTAL_W, TOTAL_H)
    if mapper.settings.get("fullscreen", False):
        apply_fullscreen_state(True)

    ui = StudioUI()
    cv2.setMouseCallback(
        WIN_NAME, lambda ev, x, y, fl, _: ui.handle_mouse(ev, x, y, fl)
    )

    mapper.activate_mode("FACE")
    gaze_filter.set_smoothing(mapper.settings.get("smoothing", 0.65))

    is_paused = False
    last_gaze_data = None
    last_raw_gx = 0.0
    last_raw_gy = 0.0
    curr_x, curr_y = get_os_cursor_pos()

    mouse_guard = MouseOverrideTracker()

    face_lost_frames = 0
    reacquire_frames = 0

    l_closed_since = None
    r_closed_since = None
    last_click_time = 0.0

    dwell_anchor = None
    dwell_start = None

    calib_wizard = None
    voice_wizard = None

    prev_t = time.perf_counter()
    fps_smooth = 60.0
    start_ts = time.perf_counter()

    def perform_click(btn="left", double=False):
        nonlocal last_click_time
        now = time.perf_counter()
        if (now - last_click_time) < CLICK_COOLDOWN and not double:
            return
        last_click_time = now
        mouse_guard.notify_programmatic_click(now)

        cx, cy = get_os_cursor_pos()
        if double:
            pyautogui.doubleClick(cx, cy)
            play_click_cue(is_right=False)
            speak_feedback("Podwójny klik.", is_click=True)
        elif btn == "right":
            pyautogui.rightClick(cx, cy)
            play_click_cue(is_right=True)
            speak_feedback("Prawy.", is_click=True)
        else:
            pyautogui.click(cx, cy)
            play_click_cue(is_right=False)
            speak_feedback("Lewy.", is_click=True)

        if mapper.settings.get("auto_learn", True) and last_gaze_data is not None:
            tnx = max(0.0, min(1.0, cx / max(1, screen_w)))
            tny = max(0.0, min(1.0, cy / max(1, screen_h)))
            mapper.learn_from_interaction(
                tnx, tny, last_raw_gx, last_raw_gy, "FACE"
            )

    speak_feedback("Śledzenie twarzy gotowe.")

    try:
        while True:
            now = time.perf_counter()
            dt = max(1e-4, now - prev_t)
            prev_t = now
            fps_smooth = fps_smooth * 0.90 + (1.0 / dt) * 0.10

            ok, frame = cap.read()
            if not ok:
                time.sleep(0.01)
                continue

            frame = cv2.flip(frame, 1)
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            ts_ms = int((now - start_ts) * 1000.0)
            results = detector.detect_for_video(mp_img, ts_ms)

            gaze_data = None
            if results.face_landmarks:
                gaze_data = extract_combined_gaze(
                    results, results.face_landmarks[0]
                )

            if gaze_data is not None:
                if face_lost_frames > 3:
                    face_stabilizer.reset()
                    gaze_filter.reset()
                    fixation_lock.reset()
                    reacquire_frames = 5
                face_lost_frames = 0
                last_gaze_data = gaze_data
                last_raw_gx = gaze_data["gaze_x"]
                last_raw_gy = gaze_data["gaze_y"]
            else:
                face_lost_frames += 1

            # --- 0. DETEKCJA RUCHU FIZYCZNĄ MYSZKĄ ---
            manual_mouse, (os_mx, os_my), override_left, just_resumed = (
                mouse_guard.update(
                    now,
                    enabled=mapper.settings.get("mouse_override", True),
                    delay=mapper.settings.get("mouse_override_delay", 1.20),
                )
            )
            if manual_mouse:
                curr_x, curr_y = float(os_mx), float(os_my)
                gaze_filter.sync_position(curr_x, curr_y, now)
                fixation_lock.sync_position(curr_x, curr_y, now)
                dwell_anchor = None
                l_closed_since = None
                r_closed_since = None
            elif just_resumed:
                curr_x, curr_y = float(os_mx), float(os_my)
                gaze_filter.sync_position(curr_x, curr_y, now)
                fixation_lock.sync_position(curr_x, curr_y, now)

            # --- 1. OBSŁUGA KOLEJKI KOMEND GŁOSOWYCH ---
            while not voice_engine.cmd_queue.empty():
                try:
                    ev_type, payload = voice_engine.cmd_queue.get_nowait()
                except Exception:
                    break

                if ev_type == "WAKE_STATE":
                    if payload:
                        play_beep(1040, 60)
                        speak_feedback("Słucham.")
                        ui.show_toast("Głos aktywny — słucham")
                    else:
                        play_beep(520, 70)
                        speak_feedback("Tryb uśpienia.")
                        ui.show_toast("Głos uśpiony (powiedz 'Słuchaj')")

                elif ev_type == "DICTATION":
                    if payload:
                        play_beep(960, 50)
                        speak_feedback("Dyktowanie.")
                        ui.show_toast("Tryb pisania — mów tekst")
                    else:
                        play_beep(620, 50)
                        speak_feedback("Koniec pisania.")
                        ui.show_toast("Zakończono dyktowanie")

                elif ev_type == "TYPE":
                    type_polish_text(str(payload))

                elif ev_type == "CMD":
                    cid = str(payload)
                    if cid not in (
                        "OPEN_PLAN",
                        "OPEN_SPOTIFY",
                        "OPEN_DISCORD",
                        "OPEN_NOTEPAD",
                        "OPEN_VS",
                    ):
                        ui.show_toast(f"Komenda głosowa: {cid}")
                    if cid == "LEWY":
                        perform_click("left")
                    elif cid == "PRAWY":
                        perform_click("right")
                    elif cid == "DOUBLE":
                        perform_click("left", double=True)
                    elif cid == "STOP":
                        is_paused = True
                        mouse_guard.clear()
                        speak_feedback("Zatrzymano kursor.")
                    elif cid == "START":
                        is_paused = False
                        mouse_guard.clear()
                        speak_feedback("Wznowiono kursor.")
                    elif cid == "CAL_VOICE":
                        if voice_wizard is None or not voice_wizard.active:
                            voice_wizard = VoiceCalibrationWizard()
                    elif cid == "CAL_FACE":
                        calib_wizard = CalibrationWizard(ui.calib_level)
                    elif cid in (
                        "OPEN_SPOTIFY",
                        "OPEN_DISCORD",
                        "OPEN_NOTEPAD",
                        "OPEN_VS",
                    ):
                        launch_application(cid, ui)
                    elif cid == "MUSIC":
                        press_virtual_key(0xB3)
                    elif cid == "NEXT_TRACK":
                        press_virtual_key(0xB0)
                    elif cid == "VOL_UP":
                        press_virtual_key(0xAF, repeat=3)
                    elif cid == "VOL_DOWN":
                        press_virtual_key(0xAE, repeat=3)
                    elif cid == "MUTE":
                        press_virtual_key(0xAD)
                    elif cid == "SCROLL_DOWN":
                        pyautogui.scroll(-int(mapper.settings["scroll_speed"] * 3))
                    elif cid == "SCROLL_UP":
                        pyautogui.scroll(int(mapper.settings["scroll_speed"] * 3))
                    elif cid == "ENTER":
                        press_virtual_key(0x0D)
                    elif cid == "UNDO":
                        pyautogui.hotkey("ctrl", "z")
                    elif cid == "DESKTOP":
                        pyautogui.hotkey("win", "d")
                    elif cid == "BROWSER":
                        webbrowser.open("https://www.google.com")
                    elif cid == "CLOSE_TAB":
                        pyautogui.hotkey("ctrl", "w")
                    elif cid == "OPEN_PLAN":
                        open_lesson_plan(ui)
                    elif cid == "FULLSCREEN":
                        mapper.settings["fullscreen"] = True
                        mapper.save_all()
                        apply_fullscreen_state(True)
                    elif cid == "WINDOWED":
                        mapper.settings["fullscreen"] = False
                        mapper.save_all()
                        apply_fullscreen_state(False)
                    elif cid == "TOGGLE_PRIVACY":
                        mapper.settings["privacy_mode"] = not mapper.settings.get(
                            "privacy_mode", False
                        )
                        mapper.save_all()

            # --- 2. AKCJE Z PANELU UI ---
            for act, payload in ui.pop_actions():
                if act == "TOGGLE_PAUSE":
                    is_paused = not is_paused
                    mouse_guard.clear()
                    speak_feedback("Pauza." if is_paused else "Start.")
                elif act == "RECENTER":
                    if last_gaze_data is not None:
                        mapper.recenter(last_raw_gx, last_raw_gy, "FACE")
                        gaze_filter.reset()
                        fixation_lock.reset()
                        mouse_guard.clear()
                        play_beep(920, 50)
                        ui.show_toast("Wyśrodkowano kursor")
                elif act == "OPEN_PLAN":
                    open_lesson_plan(ui)
                elif act == "LAUNCH_APP":
                    launch_application(str(payload), ui)
                elif act == "START_CALIB":
                    mouse_guard.clear()
                    calib_wizard = CalibrationWizard(payload)
                elif act == "START_VOICE_CALIB":
                    if voice_wizard is None or not voice_wizard.active:
                        voice_wizard = VoiceCalibrationWizard()
                elif act == "CLEAR_LEARNED":
                    mapper.clear_learned("FACE")
                    ui.show_toast("Wyczyszczono próbki samouczenia")
                elif act == "RESET_CALIB":
                    mapper.reset_to_defaults("FACE")
                    mapper.save_all()
                    ui.show_toast("Zresetowano kalibrację twarzy")
                elif act == "TOGGLE_FULLSCREEN":
                    nf = not mapper.settings.get("fullscreen", False)
                    mapper.settings["fullscreen"] = nf
                    mapper.save_all()
                    apply_fullscreen_state(nf)
                elif act == "BACKUP_SAVE":
                    if mapper.save_all(BACKUP_FILE):
                        ui.show_toast("Zapisano kopię zapasową")
                elif act == "BACKUP_LOAD":
                    if os.path.exists(BACKUP_FILE):
                        shutil.copyfile(BACKUP_FILE, CALIB_FILE)
                        mapper._load_all()
                        mapper.activate_mode("FACE")
                        ui.show_toast("Przywrócono kopię zapasową")
                    else:
                        ui.show_toast("Brak pliku kopii zapasowej")
                elif act == "FACTORY_RESET":
                    mapper.settings = dict(DEFAULT_SETTINGS)
                    mapper.profiles.clear()
                    mapper.reset_to_defaults("FACE")
                    gaze_filter.set_smoothing(mapper.settings["smoothing"])
                    mapper.save_all()
                    ui.show_toast("Przywrócono ustawienia fabryczne")

            # --- 3. TRYB KREATORA KALIBRACJI TWARZY ---
            if calib_wizard is not None and calib_wizard.active:
                calib_wizard.update(gaze_data, now)
                cal_frame = calib_wizard.render_fullscreen()
                cv2.imshow(WIN_NAME, cal_frame)
                key = cv2.waitKey(1) & 0xFF
                if key == 27:
                    calib_wizard.cancelled = True
                    calib_wizard.active = False
                    ui.show_toast("Anulowano kalibrację")
                continue

            # --- 4. RUCH KURSORA, MRUGNIĘCIA I DWELL-CLICK ---
            dwell_progress = 0.0
            wink_progress = 0.0
            auto_paused = (
                mapper.settings.get("auto_pause_no_face", False)
                and gaze_data is None
            )

            if (
                gaze_data is not None
                and not is_paused
                and not auto_paused
                and not manual_mouse
            ):
                l_open = gaze_data["l_open"]
                r_open = gaze_data["r_open"]
                close_th = mapper.settings["close_thresh"]
                wink_req = mapper.settings["wink_time"]

                wink_freezing = mapper.settings["wink_click"] and (
                    l_open < FREEZE_THRESH or r_open < FREEZE_THRESH
                )

                if not wink_freezing:
                    raw_sx, raw_sy = mapper.map_to_screen(
                        gaze_data["gaze_x"], gaze_data["gaze_y"]
                    )
                    stab_damping = 0.65 + 0.35 * gaze_data["stability"]
                    filt_x, filt_y, is_fix = gaze_filter.update(
                        raw_sx, raw_sy, now, extra_damping=stab_damping
                    )
                    locked_x, locked_y, _ = fixation_lock.process(
                        filt_x,
                        filt_y,
                        curr_x,
                        curr_y,
                        is_fix,
                        mapper.settings["deadzone"],
                        now=now,
                        anchor_strength=mapper.settings["anchor_strength"],
                    )
                    if reacquire_frames > 0:
                        reacquire_frames -= 1
                        curr_x += (locked_x - curr_x) * 0.38
                        curr_y += (locked_y - curr_y) * 0.38
                    elif now < mouse_guard.resume_blend_until:
                        curr_x += (locked_x - curr_x) * 0.30
                        curr_y += (locked_y - curr_y) * 0.30
                    else:
                        curr_x, curr_y = locked_x, locked_y

                    ix, iy = set_os_cursor_pos(curr_x, curr_y)
                    mouse_guard.record_programmatic_move(ix, iy)

                if mapper.settings["wink_click"]:
                    if l_open < close_th and r_open > OPEN_THRESH:
                        if l_closed_since is None:
                            l_closed_since = now
                        else:
                            held = now - l_closed_since
                            if held < 5.0:
                                wink_progress = max(
                                    wink_progress, held / max(0.05, wink_req)
                                )
                            if held >= wink_req:
                                perform_click("left")
                                l_closed_since = now + 10.0
                    elif l_open > OPEN_THRESH:
                        l_closed_since = None

                    if r_open < close_th and l_open > OPEN_THRESH:
                        if r_closed_since is None:
                            r_closed_since = now
                        else:
                            held = now - r_closed_since
                            if held < 5.0:
                                wink_progress = max(
                                    wink_progress, held / max(0.05, wink_req)
                                )
                            if held >= wink_req:
                                perform_click("right")
                                r_closed_since = now + 10.0
                    elif r_open > OPEN_THRESH:
                        r_closed_since = None

                if mapper.settings["dwell_click"]:
                    if dwell_anchor is None:
                        dwell_anchor = (curr_x, curr_y)
                        dwell_start = now
                    else:
                        dist = math.hypot(
                            curr_x - dwell_anchor[0], curr_y - dwell_anchor[1]
                        )
                        if dist <= max(24.0, mapper.settings["deadzone"] * 2.0):
                            dwell_progress = (now - dwell_start) / max(
                                0.2, mapper.settings["dwell_time"]
                            )
                            if dwell_progress >= 1.0:
                                perform_click("left")
                                dwell_anchor = (curr_x, curr_y)
                                dwell_start = now + 0.6
                                dwell_progress = 0.0
                        else:
                            dwell_anchor = (curr_x, curr_y)
                            dwell_start = now
                else:
                    dwell_anchor = None

                if mapper.settings["edge_scroll"]:
                    spd = int(mapper.settings["scroll_speed"] * 0.25)
                    if curr_y <= 18:
                        pyautogui.scroll(max(1, spd))
                    elif curr_y >= (screen_h - 18):
                        pyautogui.scroll(-max(1, spd))
            else:
                mouse_guard.last_set_pos = None

            # --- 5. RENDEROWANIE KAMERY I PANELU STUDIO ---
            cam_vis = draw_camera_overlays(
                frame.copy(),
                gaze_data,
                cursor_x=curr_x,
                cursor_y=curr_y,
                dwell_progress=dwell_progress,
                wink_progress=wink_progress,
                mouse_override=manual_mouse,
            )

            if voice_wizard is not None and voice_wizard.active:
                overlay = cam_vis.copy()
                cv2.rectangle(overlay, (30, 140), (610, 340), (18, 20, 26), -1)
                cv2.addWeighted(overlay, 0.88, cam_vis, 0.12, 0, cam_vis)
                cv2.rectangle(cam_vis, (30, 140), (610, 340), (235, 165, 45), 2)
                bar_w = int(520 * max(0.0, min(1.0, voice_wizard.progress)))
                cv2.rectangle(cam_vis, (60, 295), (580, 315), (55, 60, 75), -1)
                cv2.rectangle(
                    cam_vis, (60, 295), (60 + bar_w, 315), (95, 205, 85), -1
                )
                cv2.putText(
                    cam_vis,
                    f"KALIBRACJA GLOSU: {voice_wizard.prompt_word}",
                    (55, 195),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.75,
                    (255, 255, 255),
                    2,
                    cv2.LINE_AA,
                )
                cv2.putText(
                    cam_vis,
                    voice_wizard.status_line[:52],
                    (55, 240),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.55,
                    (235, 195, 95),
                    1,
                    cv2.LINE_AA,
                )

            ui_state = {
                "is_paused": is_paused or auto_paused,
                "mouse_override": manual_mouse,
                "mouse_override_left": override_left,
                "cursor_x": curr_x,
                "cursor_y": curr_y,
                "face_detected": gaze_data is not None,
                "l_open": gaze_data["l_open"] if gaze_data else 0.0,
                "r_open": gaze_data["r_open"] if gaze_data else 0.0,
                "stability": gaze_data["stability"] if gaze_data else 1.0,
                "fps": fps_smooth,
            }
            full_screen_ui = ui.render_frame(cam_vis, ui_state)
            cv2.imshow(WIN_NAME, full_screen_ui)

            # --- 6. SKRÓTY KLAWIATUROWE ---
            key = cv2.waitKey(1) & 0xFF
            if key in (27, ord("q"), ord("Q")):
                break
            elif key == 32:  # SPACJA
                is_paused = not is_paused
                mouse_guard.clear()
                ui.show_toast(
                    "Kursor wstrzymany" if is_paused else "Kursor aktywny"
                )
            elif key in (ord("r"), ord("R")):
                if last_gaze_data is not None:
                    mapper.recenter(last_raw_gx, last_raw_gy, "FACE")
                    gaze_filter.reset()
                    fixation_lock.reset()
                    mouse_guard.clear()
                    ui.show_toast("Wyśrodkowano kursor")
            elif key in (ord("c"), ord("C")):
                mouse_guard.clear()
                calib_wizard = CalibrationWizard(ui.calib_level)
            elif key in (ord("l"), ord("L")):
                open_lesson_plan(ui)
            elif key in (ord("f"), ord("F")):
                nf = not mapper.settings.get("fullscreen", False)
                mapper.settings["fullscreen"] = nf
                mapper.save_all()
                apply_fullscreen_state(nf)
            elif key in (ord("p"), ord("P")):
                mapper.settings["privacy_mode"] = not mapper.settings.get(
                    "privacy_mode", False
                )
                mapper.save_all()

            if cv2.getWindowProperty(WIN_NAME, cv2.WND_PROP_VISIBLE) < 1:
                break

    finally:
        voice_engine.stop()
        tts_engine.stop()
        mapper.save_all()
        cap.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()