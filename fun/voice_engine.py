import ctypes
import difflib
import json
import os
import queue
import subprocess
import threading
import time
import urllib.request
import wave
import winsound
import zipfile

import numpy as np

try:
    import sounddevice as sd

    HAS_SD = True
except ImportError:
    HAS_SD = False

try:
    from vosk import KaldiRecognizer, Model, SetLogLevel

    SetLogLevel(-1)
    HAS_VOSK = HAS_SD
except ImportError:
    HAS_VOSK = False

from tracking_core import BASE_DIR, mapper

VOSK_MODEL_DIR = os.path.join(BASE_DIR, "vosk-model-small-pl-0.22")
VOSK_ZIP_PATH = os.path.join(BASE_DIR, "vosk-model-small-pl-0.22.zip")
VOICE_SAMPLES_DIR = os.path.join(BASE_DIR, "voice_samples")
VOICE_PROFILE_FILE = os.path.join(VOICE_SAMPLES_DIR, "voice_profile.json")

os.makedirs(VOICE_SAMPLES_DIR, exist_ok=True)


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _make_guid(d1, d2, d3, d4_tuple):
    return _GUID(d1, d2, d3, (ctypes.c_ubyte * 8)(*d4_tuple))


_CLSID_MMDeviceEnumerator = _make_guid(
    0xBCDE0395, 0xE52F, 0x467C, (0x8E, 0x3D, 0xC4, 0x57, 0x92, 0x91, 0x69, 0x2E)
)
_IID_IMMDeviceEnumerator = _make_guid(
    0xA95664D2, 0x9614, 0x4F35, (0xA7, 0x46, 0xDE, 0x8D, 0xB6, 0x36, 0x17, 0xE6)
)
_IID_IAudioSessionManager2 = _make_guid(
    0x77AA99A0, 0x1BD6, 0x484F, (0x8B, 0xC7, 0x2C, 0x65, 0x4C, 0x9A, 0x9B, 0x6F)
)
_IID_IAudioSessionControl2 = _make_guid(
    0xBFB7FF88, 0x7239, 0x4FC9, (0x8F, 0xA2, 0x07, 0xC9, 0x50, 0xBE, 0x9C, 0x6D)
)
_IID_ISimpleAudioVolume = _make_guid(
    0x87CE5498, 0x68D6, 0x44E5, (0x92, 0x15, 0x6D, 0xA4, 0x7E, 0xF8, 0x83, 0xD8)
)


def _com_call(ptr, index, restype, argtypes, *args):
    vtable = ctypes.cast(
        ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))
    ).contents
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[index])
    return fn(ptr, *args)


def _com_release(ptr):
    if ptr:
        try:
            _com_call(ptr, 2, ctypes.c_ulong, [])
        except Exception:
            pass


def force_app_mixer_volume(level=1.0):
    """Wymusza ustawienie suwaka naszej aplikacji w Mikserze głośności Windows na 100% (1.0)."""
    if os.name != "nt":
        return
    try:
        ole32 = ctypes.windll.ole32
        ole32.CoInitialize(None)
        enumerator = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(
            ctypes.byref(_CLSID_MMDeviceEnumerator),
            None,
            23,
            ctypes.byref(_IID_IMMDeviceEnumerator),
            ctypes.byref(enumerator),
        )
        if hr != 0 or not enumerator:
            return

        device = ctypes.c_void_p()
        mgr = ctypes.c_void_p()
        session_enum = ctypes.c_void_p()
        try:
            hr = _com_call(
                enumerator,
                4,
                ctypes.c_long,
                [ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)],
                0,
                1,
                ctypes.byref(device),
            )
            if hr != 0 or not device:
                return

            hr = _com_call(
                device,
                3,
                ctypes.c_long,
                [
                    ctypes.POINTER(_GUID),
                    ctypes.c_ulong,
                    ctypes.c_void_p,
                    ctypes.POINTER(ctypes.c_void_p),
                ],
                ctypes.byref(_IID_IAudioSessionManager2),
                23,
                None,
                ctypes.byref(mgr),
            )
            if hr != 0 or not mgr:
                return

            hr = _com_call(
                mgr,
                5,
                ctypes.c_long,
                [ctypes.POINTER(ctypes.c_void_p)],
                ctypes.byref(session_enum),
            )
            if hr != 0 or not session_enum:
                return

            count = ctypes.c_int(0)
            _com_call(
                session_enum,
                3,
                ctypes.c_long,
                [ctypes.POINTER(ctypes.c_int)],
                ctypes.byref(count),
            )
            my_pid = os.getpid()

            for i in range(count.value):
                ctrl = ctypes.c_void_p()
                ctrl2 = ctypes.c_void_p()
                vol = ctypes.c_void_p()
                try:
                    hr = _com_call(
                        session_enum,
                        4,
                        ctypes.c_long,
                        [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)],
                        i,
                        ctypes.byref(ctrl),
                    )
                    if hr != 0 or not ctrl:
                        continue

                    hr = _com_call(
                        ctrl,
                        0,
                        ctypes.c_long,
                        [ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)],
                        ctypes.byref(_IID_IAudioSessionControl2),
                        ctypes.byref(ctrl2),
                    )
                    if hr != 0 or not ctrl2:
                        continue

                    pid = ctypes.c_ulong(0)
                    _com_call(
                        ctrl2,
                        14,
                        ctypes.c_long,
                        [ctypes.POINTER(ctypes.c_ulong)],
                        ctypes.byref(pid),
                    )
                    if pid.value == my_pid:
                        hr = _com_call(
                            ctrl,
                            0,
                            ctypes.c_long,
                            [ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)],
                            ctypes.byref(_IID_ISimpleAudioVolume),
                            ctypes.byref(vol),
                        )
                        if hr == 0 and vol:
                            _com_call(
                                vol,
                                5,
                                ctypes.c_long,
                                [ctypes.c_int, ctypes.c_void_p],
                                0,
                                None,
                            )
                            _com_call(
                                vol,
                                3,
                                ctypes.c_long,
                                [ctypes.c_float, ctypes.c_void_p],
                                ctypes.c_float(max(0.0, min(1.0, float(level)))),
                                None,
                            )
                finally:
                    _com_release(vol)
                    _com_release(ctrl2)
                    _com_release(ctrl)
        finally:
            _com_release(session_enum)
            _com_release(mgr)
            _com_release(device)
            _com_release(enumerator)
    except Exception:
        pass


force_app_mixer_volume(1.0)


class PolishSpeechEngine:
    """Asynchroniczny lektor głosowy (Adam / Paulina) z odtwarzaniem WASAPI."""

    def __init__(self):
        self._q = queue.Queue()
        self._running = True
        self._proc = None
        self._stop_event = threading.Event()
        self._play_lock = threading.Lock()
        self._wav_path = os.path.join(BASE_DIR, "_tts_tmp.wav")
        self.status = "GOTOWY"
        threading.Thread(target=self._worker, daemon=True).start()

    def speak(self, text, rate=2, volume=95):
        if not text or not self._running:
            return
        while not self._q.empty():
            try:
                self._q.get_nowait()
            except queue.Empty:
                break
        self._stop_event.set()
        self._q.put(("SPEAK", str(text), int(rate), int(volume)))

    def cancel(self):
        while not self._q.empty():
            try:
                self._q.get_nowait()
            except queue.Empty:
                break
        self._stop_event.set()
        try:
            winsound.PlaySound(None, 0)
        except Exception:
            pass

    def stop(self):
        self._running = False
        self.cancel()
        self._q.put(("QUIT", "", 0, 0))
        if self._proc is not None:
            try:
                self._proc.terminate()
            except Exception:
                pass

    def _play_wav_async(self, wav_path, volume):
        self._stop_event.clear()

        def _runner():
            with self._play_lock:
                try:
                    with wave.open(wav_path, "rb") as wf:
                        nch = wf.getnchannels()
                        sr = wf.getframerate()
                        raw = wf.readframes(wf.getnframes())

                    pcm = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
                    scale = max(0.10, min(1.0, volume / 100.0))
                    pcm = np.clip(pcm * scale, -32768.0, 32767.0).astype(np.int16)

                    if HAS_SD:
                        frames = pcm.reshape(-1, nch) if nch > 1 else pcm.reshape(-1, 1)
                        with sd.OutputStream(
                            samplerate=sr, channels=nch, dtype="int16"
                        ) as out_stream:
                            force_app_mixer_volume(1.0)
                            step = max(512, sr // 10)
                            for idx in range(0, len(frames), step):
                                if self._stop_event.is_set() or not self._running:
                                    break
                                out_stream.write(frames[idx : idx + step])
                    else:
                        force_app_mixer_volume(1.0)
                        winsound.PlaySound(
                            wav_path, winsound.SND_FILENAME | winsound.SND_ASYNC
                        )
                except Exception:
                    try:
                        winsound.PlaySound(
                            wav_path, winsound.SND_FILENAME | winsound.SND_ASYNC
                        )
                    except Exception:
                        pass

        threading.Thread(target=_runner, daemon=True).start()

    def _worker(self):
        startupinfo = None
        if os.name == "nt":
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = 0

        try:
            self._proc = subprocess.Popen(
                [
                    "powershell",
                    "-NoProfile",
                    "-NoLogo",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-Command",
                    "-",
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                startupinfo=startupinfo,
                text=True,
                encoding="utf-8",
            )
            safe_path = self._wav_path.replace("'", "''")
            init_script = (
                "[Console]::InputEncoding = [System.Text.Encoding]::UTF8\n"
                "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n"
                "$ErrorActionPreference = 'SilentlyContinue'\n"
                f"$outWav = '{safe_path}'\n"
                "$useWinRT = $false\n"
                "try {\n"
                "  Add-Type -AssemblyName System.Runtime.WindowsRuntime -ErrorAction Stop\n"
                "  $asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]\n"
                "  function Await-WinRT($WinRtTask, $ResultType) {\n"
                "    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)\n"
                "    $netTask = $asTask.Invoke($null, @($WinRtTask))\n"
                "    $netTask.Wait(-1) | Out-Null\n"
                "    return $netTask.Result\n"
                "  }\n"
                "  [Windows.Media.SpeechSynthesis.SpeechSynthesizer,Windows.Media.SpeechSynthesis,ContentType=WindowsRuntime] | Out-Null\n"
                "  $synth = New-Object Windows.Media.SpeechSynthesis.SpeechSynthesizer\n"
                "  if (-not ($synth.Voice.Language -like 'pl*')) {\n"
                "    $plVoice = [Windows.Media.SpeechSynthesis.SpeechSynthesizer]::AllVoices | Where-Object { $_.DisplayName -match 'Adam' -or $_.Language -like 'pl*' -or $_.DisplayName -match 'Polish|Paulina|Polski' } | Select-Object -First 1\n"
                "    if ($plVoice) { $synth.Voice = $plVoice }\n"
                "  }\n"
                "  $useWinRT = $true\n"
                "} catch { $useWinRT = $false }\n"
                "$sapi = New-Object -ComObject SAPI.SpVoice\n"
                "foreach ($v in $sapi.GetVoices()) {\n"
                "  if ($v.GetDescription() -match 'Adam|Polish|Paulina|Polski') { $sapi.Voice = $v; break }\n"
                "}\n"
            )
            self._proc.stdin.write(init_script)
            self._proc.stdin.flush()
            self.status = "AKTYWNY"
        except Exception:
            self.status = "NIEDOSTĘPNY"
            return

        while self._running:
            try:
                action, text, rate, volume = self._q.get(timeout=0.4)
            except queue.Empty:
                continue

            if action == "QUIT":
                break

            if self._proc is None or self._proc.poll() is not None:
                break

            try:
                clean = (
                    text.replace('"', " ")
                    .replace("'", " ")
                    .replace("`", " ")
                    .replace("$", " ")
                    .replace("\n", " ")
                    .replace("\r", " ")
                    .strip()
                )
                r = max(-6, min(8, rate))
                winrt_rate = round(max(0.6, min(2.2, 1.0 + r * 0.12)), 2)
                cmd = (
                    "if ($useWinRT) {\n"
                    "  try {\n"
                    f"    try {{ $synth.Options.SpeakingRate = {winrt_rate} }} catch {{}}\n"
                    f'    $st = Await-WinRT ($synth.SynthesizeTextToStreamAsync("{clean}")) ([Windows.Media.SpeechSynthesis.SpeechSynthesisStream])\n'
                    "    $ns = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($st)\n"
                    "    $fs = [System.IO.File]::Create($outWav)\n"
                    "    $ns.CopyTo($fs)\n"
                    "    $fs.Close(); $ns.Dispose(); $st.Dispose()\n"
                    "  } catch {\n"
                    "    $fs = New-Object -ComObject SAPI.SpFileStream\n"
                    "    $fs.Open($outWav, 3, $false)\n"
                    "    $sapi.AudioOutputStream = $fs\n"
                    f'    $sapi.Rate = {r}; [void]$sapi.Speak("{clean}", 0)\n'
                    "    $fs.Close()\n"
                    "  }\n"
                    "} else {\n"
                    "  $fs = New-Object -ComObject SAPI.SpFileStream\n"
                    "  $fs.Open($outWav, 3, $false)\n"
                    "  $sapi.AudioOutputStream = $fs\n"
                    f'  $sapi.Rate = {r}; [void]$sapi.Speak("{clean}", 0)\n'
                    "  $fs.Close()\n"
                    "}\n"
                    "[Console]::WriteLine('READY')\n"
                )
                self._proc.stdin.write(cmd)
                self._proc.stdin.flush()
                resp = self._proc.stdout.readline()
                if resp and "READY" in resp and os.path.exists(self._wav_path):
                    self._play_wav_async(self._wav_path, volume)
            except Exception:
                self.status = "BŁĄD"
                break


tts_engine = PolishSpeechEngine()


_PUL = ctypes.POINTER(ctypes.c_ulong)


class _KeyBdInput(ctypes.Structure):
    _fields_ = [
        ("wVk", ctypes.c_ushort),
        ("wScan", ctypes.c_ushort),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", _PUL),
    ]


class _HardwareInput(ctypes.Structure):
    _fields_ = [
        ("uMsg", ctypes.c_ulong),
        ("wParamL", ctypes.c_short),
        ("wParamH", ctypes.c_ushort),
    ]


class _MouseInput(ctypes.Structure):
    _fields_ = [
        ("dx", ctypes.c_long),
        ("dy", ctypes.c_long),
        ("mouseData", ctypes.c_ulong),
        ("dwFlags", ctypes.c_ulong),
        ("time", ctypes.c_ulong),
        ("dwExtraInfo", _PUL),
    ]


class _InputUnion(ctypes.Union):
    _fields_ = [
        ("ki", _KeyBdInput),
        ("mi", _MouseInput),
        ("hi", _HardwareInput),
    ]


class _Input(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("ii", _InputUnion)]


def type_polish_text(text):
    """Wpisuje tekst z polskimi znakami (ą, ć, ę, ł, ń, ó, ś, ź, ż) w aktywne okno."""
    if not text:
        return
    user32 = ctypes.windll.user32
    inputs = []
    for ch in text:
        code = ord(ch)
        inp_down = _Input()
        inp_down.type = 1
        inp_down.ii.ki = _KeyBdInput(0, code, 0x0004, 0, None)

        inp_up = _Input()
        inp_up.type = 1
        inp_up.ii.ki = _KeyBdInput(0, code, 0x0004 | 0x0002, 0, None)

        inputs.append(inp_down)
        inputs.append(inp_up)

    arr = (_Input * len(inputs))(*inputs)
    user32.SendInput(len(inputs), arr, ctypes.sizeof(_Input))


def press_virtual_key(vk_code, repeat=1):
    """Wysyła systemowy klawisz wirtualny (np. Play/Pause, Głośność, Enter)."""
    user32 = ctypes.windll.user32
    for _ in range(repeat):
        inp_down = _Input()
        inp_down.type = 1
        inp_down.ii.ki = _KeyBdInput(vk_code, 0, 0, 0, None)

        inp_up = _Input()
        inp_up.type = 1
        inp_up.ii.ki = _KeyBdInput(vk_code, 0, 0x0002, 0, None)

        arr = (_Input * 2)(inp_down, inp_up)
        user32.SendInput(2, arr, ctypes.sizeof(_Input))


VOICE_COMMANDS_DEF = [
    {
        "id": "WAKE_SLEEP",
        "prompt": "Słuchaj",
        "desc": "Usypia / budzi sterowanie głosem",
        "defaults": ["słuchaj", "sluchaj", "hej słuchaj"],
        "instant": True,
    },
    {
        "id": "LEWY",
        "prompt": "Lewy",
        "desc": "Lewy klik (LPM)",
        "defaults": ["lewy", "lewy przycisk", "kliknij"],
        "instant": True,
    },
    {
        "id": "PRAWY",
        "prompt": "Prawy",
        "desc": "Prawy klik (PPM)",
        "defaults": ["prawy", "prawy przycisk"],
        "instant": True,
    },
    {
        "id": "DOUBLE",
        "prompt": "Podwójny",
        "desc": "Podwójny klik LPM",
        "defaults": ["podwójny", "dwuklik", "podwójny klik"],
        "instant": True,
    },
    {
        "id": "STOP",
        "prompt": "Stop",
        "desc": "Zatrzymuje kursor",
        "defaults": ["stop", "zatrzymaj", "pauza"],
        "instant": True,
    },
    {
        "id": "START",
        "prompt": "Start",
        "desc": "Wznawia kursor",
        "defaults": ["start", "wznów"],
        "instant": True,
    },
    {
        "id": "CAL_VOICE",
        "prompt": "Głos kalibracja",
        "desc": "Kalibracja mikrofonu",
        "defaults": ["głos kalibracja", "kalibracja głosu", "kalibruj głos"],
        "instant": False,
    },
    {
        "id": "CAL_FACE",
        "prompt": "Twarz kalibracja",
        "desc": "Kalibracja twarzy",
        "defaults": [
            "twarz kalibracja",
            "kalibracja twarzy",
            "kalibracja oczu",
            "kalibruj twarz",
        ],
        "instant": False,
    },
    {
        "id": "DICTATE_ON",
        "prompt": "Pisz",
        "desc": "Dyktowanie tekstu",
        "defaults": ["pisz", "dyktuj"],
        "instant": True,
    },
    {
        "id": "DICTATE_OFF",
        "prompt": "Przestań",
        "desc": "Koniec dyktowania",
        "defaults": ["przestań", "przestan", "koniec pisania"],
        "instant": True,
    },
    {
        "id": "OPEN_SPOTIFY",
        "prompt": "Spotify",
        "desc": "Otwiera aplikację Spotify",
        "defaults": [
            "spotify",
            "spotifaj",
            "spoti",
            "otwórz spotify",
            "otwórz spotifaj",
        ],
        "instant": True,
    },
    {
        "id": "OPEN_DISCORD",
        "prompt": "Discord",
        "desc": "Otwiera aplikację Discord",
        "defaults": [
            "discord",
            "diskord",
            "dyskord",
            "otwórz discord",
            "otwórz diskord",
        ],
        "instant": True,
    },
    {
        "id": "OPEN_NOTEPAD",
        "prompt": "Notatnik",
        "desc": "Otwiera Notatnik Windows",
        "defaults": [
            "notatnik",
            "otwórz notatnik",
            "notatki",
        ],
        "instant": True,
    },
    {
        "id": "OPEN_VS",
        "prompt": "Visual Studio",
        "desc": "Otwiera Visual Studio",
        "defaults": [
            "visual studio",
            "wizual studio",
            "visual",
            "wizual",
            "studio",
            "otwórz visual studio",
            "otwórz studio",
            "vs code",
        ],
        "instant": True,
    },
    {
        "id": "MUSIC",
        "prompt": "Odpal muzykę",
        "desc": "Play / Pause muzyki",
        "defaults": [
            "odpal muzykę",
            "odpal muzyke",
            "muzyka",
            "włącz muzykę",
            "graj muzykę",
        ],
        "instant": False,
    },
    {
        "id": "NEXT_TRACK",
        "prompt": "Następna",
        "desc": "Następny utwór",
        "defaults": ["następna", "następna piosenka", "dalej"],
        "instant": False,
    },
    {
        "id": "VOL_UP",
        "prompt": "Głośniej",
        "desc": "Podgłaśnia dźwięk",
        "defaults": ["głośniej", "podgłośnij"],
        "instant": True,
    },
    {
        "id": "VOL_DOWN",
        "prompt": "Ciszej",
        "desc": "Ścisza dźwięk",
        "defaults": ["ciszej", "ścisz"],
        "instant": True,
    },
    {
        "id": "MUTE",
        "prompt": "Wycisz",
        "desc": "Wycisza system",
        "defaults": ["wycisz", "cisza"],
        "instant": True,
    },
    {
        "id": "SCROLL_DOWN",
        "prompt": "W dół",
        "desc": "Przewija stronę w dół",
        "defaults": ["w dół", "przewiń w dół", "niżej"],
        "instant": False,
    },
    {
        "id": "SCROLL_UP",
        "prompt": "W górę",
        "desc": "Przewija stronę w górę",
        "defaults": ["w górę", "przewiń w górę", "wyżej"],
        "instant": False,
    },
    {
        "id": "ENTER",
        "prompt": "Enter",
        "desc": "Naciska Enter",
        "defaults": ["enter", "zatwierdź", "wyślij"],
        "instant": True,
    },
    {
        "id": "UNDO",
        "prompt": "Cofnij",
        "desc": "Cofa akcję (Ctrl+Z)",
        "defaults": ["cofnij", "wróć"],
        "instant": True,
    },
    {
        "id": "DESKTOP",
        "prompt": "Pulpit",
        "desc": "Pokazuje pulpit (Win+D)",
        "defaults": ["pulpit", "pokaż pulpit"],
        "instant": True,
    },
    {
        "id": "BROWSER",
        "prompt": "Przeglądarka",
        "desc": "Otwiera przeglądarkę",
        "defaults": ["przeglądarka", "otwórz internet"],
        "instant": True,
    },
    {
        "id": "CLOSE_TAB",
        "prompt": "Zamknij",
        "desc": "Zamyka kartę (Ctrl+W)",
        "defaults": ["zamknij", "zamknij kartę", "zamknij karte"],
        "instant": True,
    },
    {
        "id": "OPEN_PLAN",
        "prompt": "Plan",
        "desc": "Otwiera plan lekcji (Infotech)",
        "defaults": [
            "plan",
            "plan lekcji",
            "pokaż plan",
            "otwórz plan",
            "dziennik",
            "kropka",
        ],
        "instant": True,
    },
    {
        "id": "FULLSCREEN",
        "prompt": "Pełny ekran",
        "desc": "Włącza tryb pełnoekranowy",
        "defaults": ["pełny ekran", "pelny ekran", "maksymalizuj"],
        "instant": True,
    },
    {
        "id": "WINDOWED",
        "prompt": "Tryb okienkowy",
        "desc": "Przywraca tryb okienkowy",
        "defaults": ["tryb okienkowy", "okno", "zmniejsz okno"],
        "instant": True,
    },
    {
        "id": "TOGGLE_PRIVACY",
        "prompt": "Ukryj kamerę",
        "desc": "Przełącza prywatność kamery",
        "defaults": ["ukryj kamerę", "ukryj kamere", "prywatność"],
        "instant": True,
    },
]


class VoiceProfileStore:
    """Zarządza folderem voice_samples/, profilem kalibracji głosu, aktywnymi komendami i wzmocnieniem."""

    def __init__(self):
        self.audio_gain = 1.0
        self.noise_rms = 180.0
        self.custom_aliases = {}
        self.sample_files = {}
        self.disabled_commands = set()
        self.load()

    def load(self):
        if not os.path.exists(VOICE_PROFILE_FILE):
            return
        try:
            with open(VOICE_PROFILE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            self.audio_gain = float(data.get("audio_gain", 1.0))
            self.noise_rms = float(data.get("noise_rms", 180.0))
            if isinstance(data.get("custom_aliases"), dict):
                self.custom_aliases = data["custom_aliases"]
            if isinstance(data.get("sample_files"), dict):
                self.sample_files = data["sample_files"]
            if isinstance(data.get("disabled_commands"), list):
                self.disabled_commands = set(str(x) for x in data["disabled_commands"])
        except (OSError, ValueError, KeyError):
            pass

    def save(self):
        os.makedirs(VOICE_SAMPLES_DIR, exist_ok=True)
        try:
            with open(VOICE_PROFILE_FILE, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "audio_gain": round(self.audio_gain, 3),
                        "noise_rms": round(self.noise_rms, 2),
                        "custom_aliases": self.custom_aliases,
                        "sample_files": self.sample_files,
                        "disabled_commands": sorted(self.disabled_commands),
                    },
                    f,
                    ensure_ascii=False,
                    indent=2,
                )
        except OSError:
            pass

    def is_command_enabled(self, cmd_id):
        return cmd_id not in self.disabled_commands

    def toggle_command(self, cmd_id):
        if cmd_id in self.disabled_commands:
            self.disabled_commands.remove(cmd_id)
            enabled = True
        else:
            self.disabled_commands.add(cmd_id)
            enabled = False
        self.save()
        return enabled

    def enable_all_commands(self):
        self.disabled_commands.clear()
        self.save()

    def get_aliases_for(self, cmd_id):
        base = []
        for c in VOICE_COMMANDS_DEF:
            if c["id"] == cmd_id:
                base.extend(c["defaults"])
                break
        extra = self.custom_aliases.get(cmd_id, [])
        seen = set()
        merged = []
        for phrase in base + extra:
            p = phrase.strip().lower()
            if p and p not in seen:
                seen.add(p)
                merged.append(p)
        return merged

    def add_calibrated_sample(self, cmd_id, raw_pcm_bytes, samplerate, recognized_text):
        os.makedirs(VOICE_SAMPLES_DIR, exist_ok=True)
        wav_name = f"sample_{cmd_id}.wav"
        wav_path = os.path.join(VOICE_SAMPLES_DIR, wav_name)
        try:
            with wave.open(wav_path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(samplerate)
                wf.writeframes(raw_pcm_bytes)
            self.sample_files[cmd_id] = wav_name
        except OSError:
            pass

        clean = recognized_text.strip().lower()
        if clean and clean != "[unk]":
            existing = self.custom_aliases.setdefault(cmd_id, [])
            if clean not in existing:
                existing.append(clean)
        self.save()

    def has_sample(self, cmd_id):
        fname = self.sample_files.get(cmd_id)
        return bool(fname and os.path.exists(os.path.join(VOICE_SAMPLES_DIR, fname)))

    def calibrated_count(self):
        return sum(1 for c in VOICE_COMMANDS_DEF if self.has_sample(c["id"]))


def apply_mic_gain(raw_bytes, gain):
    if abs(gain - 1.0) < 0.05 or not raw_bytes:
        return raw_bytes
    arr = np.frombuffer(raw_bytes, dtype=np.int16).astype(np.float32)
    arr = np.clip(arr * gain, -32768.0, 32767.0)
    return arr.astype(np.int16).tobytes()


def compute_pcm_rms(raw_bytes):
    if not raw_bytes:
        return 0.0
    arr = np.frombuffer(raw_bytes, dtype=np.int16).astype(np.float32)
    if arr.size == 0:
        return 0.0
    return float(np.sqrt(np.mean(arr * arr)))


voice_store = VoiceProfileStore()


class VoiceClickEngine:
    """Polski silnik offline z trybem uśpienia ('Słuchaj'), kalibracją głosu i komendami."""

    def __init__(self, profile_store):
        self.store = profile_store
        self.cmd_queue = queue.Queue()
        self.running = False
        self.is_dictating = False
        self.is_sleeping = False
        self.status = "WYŁĄCZONY"
        self.last_heard = ""
        self._lock = threading.Lock()
        self._shared_model = None
        self._reload_grammar = False

    def get_model(self):
        if self._shared_model is not None:
            return self._shared_model
        if not HAS_VOSK:
            return None
        if not self._ensure_polish_model():
            return None
        self._shared_model = Model(VOSK_MODEL_DIR)
        return self._shared_model

    def reload_commands(self):
        self._reload_grammar = True

    def start(self):
        self.stop()
        with self._lock:
            self.running = True
            self.is_dictating = False
            self.is_sleeping = False
            self._reload_grammar = False
            self.status = "URUCHAMIANIE..."
            threading.Thread(target=self._worker, daemon=True).start()

    def stop(self):
        with self._lock:
            self.running = False
            self.is_dictating = False
            self.is_sleeping = False
            self.status = "WYŁĄCZONY"

    def _ensure_polish_model(self):
        if os.path.isdir(VOSK_MODEL_DIR) and os.listdir(VOSK_MODEL_DIR):
            return True

        self.status = "POBIERANIE MODELU PL..."
        print("[MIKROFON] Pobieranie polskiego modelu mowy (~50 MB)...")
        model_url = (
            "https://alphacephei.com/vosk/models/vosk-model-small-pl-0.22.zip"
        )
        try:
            urllib.request.urlretrieve(model_url, VOSK_ZIP_PATH)
            self.status = "ROZPAKOWYWANIE MODELU..."
            with zipfile.ZipFile(VOSK_ZIP_PATH, "r") as zf:
                zf.extractall(BASE_DIR)
            if os.path.exists(VOSK_ZIP_PATH):
                os.remove(VOSK_ZIP_PATH)
            return True
        except Exception as exc:
            if os.path.exists(VOSK_ZIP_PATH):
                try:
                    os.remove(VOSK_ZIP_PATH)
                except OSError:
                    pass
            self.status = "BŁĄD POBIERANIA MODELU"
            print(f"[MIKROFON BŁĄD] Nie udało się pobrać modelu PL: {exc}")
            return False

    def _build_grammar_and_map(self):
        phrases = []
        phrase_to_cmd = {}
        instant_cmds = set()

        for c_def in VOICE_COMMANDS_DEF:
            cid = c_def["id"]
            if not self.store.is_command_enabled(cid):
                continue
            if c_def.get("instant"):
                instant_cmds.add(cid)
            for alias in self.store.get_aliases_for(cid):
                if alias not in phrase_to_cmd:
                    phrases.append(alias)
                    phrase_to_cmd[alias] = cid

        phrases.append("[unk]")
        return json.dumps(phrases, ensure_ascii=False), phrase_to_cmd, instant_cmds

    def _build_wake_grammar_and_map(self):
        phrases = []
        phrase_to_cmd = {}
        for alias in self.store.get_aliases_for("WAKE_SLEEP"):
            if alias not in phrase_to_cmd:
                phrases.append(alias)
                phrase_to_cmd[alias] = "WAKE_SLEEP"
        phrases.append("[unk]")
        return json.dumps(phrases, ensure_ascii=False), phrase_to_cmd, {"WAKE_SLEEP"}

    @staticmethod
    def _match_command(text, phrase_to_cmd, instant_cmds, allow_non_instant):
        clean = " ".join(text.lower().split())
        if not clean or clean == "[unk]":
            return None

        if clean in phrase_to_cmd:
            cid = phrase_to_cmd[clean]
            if allow_non_instant or cid in instant_cmds:
                return cid

        for phrase, cid in sorted(
            phrase_to_cmd.items(), key=lambda kv: len(kv[0]), reverse=True
        ):
            if not allow_non_instant and cid not in instant_cmds:
                continue
            if f" {phrase} " in f" {clean} ":
                return cid

        if allow_non_instant:
            best_cid = None
            best_score = 0.0
            for phrase, cid in phrase_to_cmd.items():
                if len(phrase) < 4:
                    continue
                score = difflib.SequenceMatcher(None, clean, phrase).ratio()
                if score > best_score:
                    best_score = score
                    best_cid = cid
            if best_score >= 0.83:
                return best_cid

        return None

    def _worker(self):
        if not HAS_VOSK:
            self.status = "BRAK: vosk / sounddevice"
            print(
                "[MIKROFON BŁĄD] Zainstaluj biblioteki wpisując: py -m pip install vosk sounddevice"
            )
            return

        try:
            model = self.get_model()
        except Exception as exc:
            self.status = "BŁĄD MODELU VOSK"
            print(f"[MIKROFON BŁĄD] Błąd inicjalizacji modelu: {exc}")
            return

        if model is None:
            return

        try:
            dev_info = sd.query_devices(kind="input")
            samplerate = int(dev_info.get("default_samplerate", 16000))
            mic_name = str(dev_info.get("name", "Mikrofon"))
        except Exception as exc:
            self.status = "BRAK MIKROFONU"
            print(f"[MIKROFON BŁĄD] Nie wykryto mikrofonu: {exc}")
            return

        cmd_grammar, phrase_to_cmd, instant_cmds = self._build_grammar_and_map()
        wake_grammar, wake_map, wake_instant = self._build_wake_grammar_and_map()
        stop_dict_aliases = self.store.get_aliases_for("DICTATE_OFF")

        try:
            active_grammar = wake_grammar if self.is_sleeping else cmd_grammar
            rec = KaldiRecognizer(model, samplerate, active_grammar)
        except Exception as exc:
            self.status = "BŁĄD ROZPOZNAWANIA"
            print(f"[MIKROFON BŁĄD] {exc}")
            return

        audio_q = queue.Queue()

        def audio_callback(indata, frames, time_info, status):
            if self.running:
                audio_q.put(bytes(indata))

        last_trigger_time = 0.0

        try:
            with sd.RawInputStream(
                samplerate=samplerate,
                blocksize=3200,
                dtype="int16",
                channels=1,
                callback=audio_callback,
            ):
                force_app_mixer_volume(1.0)
                self.status = (
                    "UŚPIONY (powiedz 'Słuchaj')"
                    if self.is_sleeping
                    else "AKTYWNY (PL)"
                )
                print(
                    f"[MIKROFON] Gotowy ({mic_name}, {samplerate} Hz, gain={self.store.audio_gain:.2f}x)"
                )

                while self.running:
                    if self._reload_grammar:
                        self._reload_grammar = False
                        cmd_grammar, phrase_to_cmd, instant_cmds = (
                            self._build_grammar_and_map()
                        )
                        wake_grammar, wake_map, wake_instant = (
                            self._build_wake_grammar_and_map()
                        )
                        stop_dict_aliases = self.store.get_aliases_for("DICTATE_OFF")
                        if self.is_sleeping:
                            rec = KaldiRecognizer(model, samplerate, wake_grammar)
                        elif not self.is_dictating:
                            rec = KaldiRecognizer(model, samplerate, cmd_grammar)

                    try:
                        raw_chunk = audio_q.get(timeout=0.3)
                    except queue.Empty:
                        continue

                    chunk = apply_mic_gain(raw_chunk, self.store.audio_gain)
                    now_t = time.perf_counter()

                    if self.is_sleeping:
                        is_final = rec.AcceptWaveform(chunk)
                        if is_final:
                            res = json.loads(rec.Result())
                            text = res.get("text", "")
                        else:
                            res = json.loads(rec.PartialResult())
                            text = res.get("partial", "")

                        matched_wake = self._match_command(
                            text, wake_map, wake_instant, allow_non_instant=True
                        )
                        if matched_wake == "WAKE_SLEEP" and (now_t - last_trigger_time) > 0.80:
                            self.last_heard = text.strip()
                            last_trigger_time = now_t
                            self.is_sleeping = False
                            self.status = "AKTYWNY (PL)"
                            rec = KaldiRecognizer(model, samplerate, cmd_grammar)
                            self.cmd_queue.put(("WAKE_STATE", True))
                        continue

                    if self.is_dictating:
                        is_final = rec.AcceptWaveform(chunk)
                        if is_final:
                            res = json.loads(rec.Result())
                            text = res.get("text", "").strip()
                            low = text.lower()
                            matched_stop = next(
                                (a for a in stop_dict_aliases if a in low), None
                            )
                            if matched_stop:
                                idx = low.find(matched_stop)
                                before = text[:idx].strip()
                                if before:
                                    self.cmd_queue.put(("TYPE", before + " "))
                                self.is_dictating = False
                                self.status = "AKTYWNY (PL)"
                                rec = KaldiRecognizer(model, samplerate, cmd_grammar)
                                self.cmd_queue.put(("DICTATION", False))
                                last_trigger_time = now_t
                            elif text:
                                self.last_heard = text
                                self.cmd_queue.put(("TYPE", text + " "))
                        else:
                            res = json.loads(rec.PartialResult())
                            partial = res.get("partial", "").strip()
                            low = partial.lower()
                            matched_stop = next(
                                (a for a in stop_dict_aliases if a in low), None
                            )
                            if matched_stop and (now_t - last_trigger_time) > 0.45:
                                idx = low.find(matched_stop)
                                before = partial[:idx].strip()
                                if before:
                                    self.cmd_queue.put(("TYPE", before + " "))
                                self.is_dictating = False
                                self.status = "AKTYWNY (PL)"
                                rec = KaldiRecognizer(model, samplerate, cmd_grammar)
                                self.cmd_queue.put(("DICTATION", False))
                                last_trigger_time = now_t
                        continue

                    is_final = rec.AcceptWaveform(chunk)
                    if is_final:
                        res = json.loads(rec.Result())
                        text = res.get("text", "")
                        matched_cmd = self._match_command(
                            text, phrase_to_cmd, instant_cmds, allow_non_instant=True
                        )
                    else:
                        res = json.loads(rec.PartialResult())
                        text = res.get("partial", "")
                        matched_cmd = self._match_command(
                            text, phrase_to_cmd, instant_cmds, allow_non_instant=False
                        )

                    if matched_cmd:
                        min_cd = 0.80 if matched_cmd == "WAKE_SLEEP" else 0.48
                        if (now_t - last_trigger_time) > min_cd:
                            self.last_heard = text.strip()
                            last_trigger_time = now_t
                            if matched_cmd == "WAKE_SLEEP":
                                self.is_sleeping = True
                                self.is_dictating = False
                                self.status = "UŚPIONY (powiedz 'Słuchaj')"
                                rec = KaldiRecognizer(model, samplerate, wake_grammar)
                                self.cmd_queue.put(("WAKE_STATE", False))
                            elif matched_cmd == "DICTATE_ON":
                                self.is_dictating = True
                                self.status = "PISANIE (powiedz 'Przestań')"
                                rec = KaldiRecognizer(model, samplerate)
                                self.cmd_queue.put(("DICTATION", True))
                            else:
                                self.cmd_queue.put(("CMD", matched_cmd))
                                rec.Reset()
        except Exception as exc:
            if self.running:
                self.status = "BŁĄD STRUMIENIA AUDIO"
                print(f"[MIKROFON BŁĄD] Błąd nagrywania dźwięku: {exc}")


voice_engine = VoiceClickEngine(voice_store)
if mapper.settings["voice_click"]:
    voice_engine.start()


def play_beep(freq, duration_ms):
    if not mapper.settings.get("beep_enabled", True):
        return

    def _beep_worker():
        try:
            if HAS_SD:
                sr = 22050
                n = max(1, int(sr * (duration_ms / 1000.0)))
                t = np.arange(n, dtype=np.float32) / sr
                env = np.minimum(1.0, np.minimum(t / 0.008, (n / sr - t) / 0.008))
                wave_arr = (
                    np.sin(2.0 * np.pi * float(freq) * t) * env * 0.25 * 32767.0
                ).astype(np.int16)
                with sd.OutputStream(
                    samplerate=sr, channels=1, dtype="int16"
                ) as out_st:
                    force_app_mixer_volume(1.0)
                    out_st.write(wave_arr.reshape(-1, 1))
            else:
                winsound.Beep(freq, duration_ms)
        except Exception:
            try:
                winsound.Beep(freq, duration_ms)
            except Exception:
                pass

    threading.Thread(target=_beep_worker, daemon=True).start()


def play_click_cue(is_right=False):
    if mapper.settings.get("click_sound", True):
        play_beep(680 if is_right else 960, 32)


def speak_feedback(text, is_click=False, force=False):
    if not force:
        if not mapper.settings.get("tts_enabled", True):
            return
        if is_click and not mapper.settings.get("tts_clicks", True):
            return
    tts_engine.speak(
        text,
        rate=mapper.settings.get("tts_rate", 2),
        volume=mapper.settings.get("tts_volume", 95),
    )