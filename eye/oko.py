from collections import deque
import ctypes
import difflib
import json
import math
import os
import queue
import subprocess
import threading
import time
import urllib.request
import wave
import webbrowser
import winsound
import zipfile
import cv2
import mediapipe as mp
from mediapipe.tasks import python
from mediapipe.tasks.python import vision
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import pyautogui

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

pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0
screen_w, screen_h = pyautogui.size()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
MODEL_PATH = os.path.join(BASE_DIR, "face_landmarker.task")
VOSK_MODEL_DIR = os.path.join(BASE_DIR, "vosk-model-small-pl-0.22")
VOSK_ZIP_PATH = os.path.join(BASE_DIR, "vosk-model-small-pl-0.22.zip")
VOICE_SAMPLES_DIR = os.path.join(BASE_DIR, "voice_samples")
VOICE_PROFILE_FILE = os.path.join(VOICE_SAMPLES_DIR, "voice_profile.json")
CALIB_FILE = os.path.join(BASE_DIR, "eye_calibration_v8.json")
BACKUP_FILE = os.path.join(BASE_DIR, "backup_vision_cursor.json")
LEGACY_CALIB_FILES = [
    os.path.join(BASE_DIR, "eye_calibration_v7.json"),
    os.path.join(BASE_DIR, "eye_calibration_v6.json"),
]

os.makedirs(VOICE_SAMPLES_DIR, exist_ok=True)


# --- AUTOMATYCZNE ODBLOKOWANIE I USTAWIENIE 100% W MIKSERZE WINDOWS (CORE AUDIO API) ---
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


if not os.path.exists(MODEL_PATH):
  print("Pobieranie modelu śledzenia oczu i twarzy...")
  url = "https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task"
  urllib.request.urlretrieve(url, MODEL_PATH)

base_options = python.BaseOptions(model_asset_path=MODEL_PATH)
options = vision.FaceLandmarkerOptions(
    base_options=base_options,
    running_mode=vision.RunningMode.VIDEO,
    num_faces=1,
    min_face_detection_confidence=0.68,
    min_face_presence_confidence=0.68,
    min_tracking_confidence=0.75,
    output_facial_transformation_matrixes=True,
)
detector = vision.FaceLandmarker.create_from_options(options)
cap = cv2.VideoCapture(0)


# --- LEKTOR GŁOSOWY WINDOWS (ADAM / PAULINA) Z ODTWARZANIEM WASAPI ---
class PolishSpeechEngine:
  """Asynchroniczny lektor głosowy (Adam / Paulina) z odtwarzaniem WASAPI i odblokowaniem miksera."""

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


# --- WINDOWS API: WPISYWANIE POLSKICH ZNAKÓW I KLAWISZE MULTIMEDIALNE ---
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
  """Wysyła systemowy klawisz wirtualny (np. Play/Pause, Głośność, Win)."""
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


# --- DEFINICJA KOMEND GŁOSOWYCH I PROFILU PRÓBEK ---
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
        "desc": "Kalibracja oczu/twarzy",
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
        "desc": "Otwiera plan lekcji",
        "defaults": ["plan", "plan lekcji", "pokaż plan", "otwórz plan"],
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


# --- NIEZALEŻNY POLSKI SILNIK ROZPOZNAWANIA GŁOSU (VOSK OFFLINE) ---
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

          # --- TRYB 0: UŚPIENIE (CZEKA WYŁĄCZNIE NA KOMENDĘ "SŁUCHAJ") ---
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

          # --- TRYB 1: DYKTATOR ("PISZ" ... "PRZESTAŃ") ---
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

          # --- TRYB 2: AKTYWNE KOMENDY STERUJĄCE ---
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


# --- ŁADOWANIE POLSKICH CZCIONEK WINDOWS ---
def load_ui_font(size, bold=False):
  candidates = (
      [
          r"C:\Windows\Fonts\segoeuib.ttf",
          r"C:\Windows\Fonts\arialbd.ttf",
      ]
      if bold
      else [
          r"C:\Windows\Fonts\segoeui.ttf",
          r"C:\Windows\Fonts\arial.ttf",
      ]
  )
  for path in candidates:
    if os.path.exists(path):
      try:
        return ImageFont.truetype(path, size)
      except OSError:
        pass
  return ImageFont.load_default()


FONT_TITLE = load_ui_font(19, bold=True)
FONT_SUBTITLE = load_ui_font(12, bold=False)
FONT_SEC = load_ui_font(11, bold=True)
FONT_BODY = load_ui_font(14, bold=False)
FONT_BOLD = load_ui_font(14, bold=True)
FONT_SMALL = load_ui_font(12, bold=False)
FONT_TINY = load_ui_font(11, bold=False)
FONT_BADGE = load_ui_font(10, bold=True)


# --- DEDYKOWANY STABILIZATOR POZYCJI 3D TWARZY (MEDIANA + BRAMKA SZUMÓW) ---
class FacePoseStabilizer:
  """3-klatkowa mediana + adaptacyjna bramka szumów 3D: odcina drgania kamery, zachowuje płynny ruch."""

  def __init__(self):
    self.yaw = None
    self.pitch = None
    self.cx = None
    self.cy = None
    self.nose_x = None
    self.nose_y = None
    self.stability_score = 1.0
    self._buf_yaw = deque(maxlen=3)
    self._buf_pitch = deque(maxlen=3)
    self._buf_cx = deque(maxlen=3)
    self._buf_cy = deque(maxlen=3)
    self._buf_nx = deque(maxlen=3)
    self._buf_ny = deque(maxlen=3)

  def reset(self):
    self.yaw = None
    self.pitch = None
    self.cx = None
    self.cy = None
    self.nose_x = None
    self.nose_y = None
    self.stability_score = 1.0
    self._buf_yaw.clear()
    self._buf_pitch.clear()
    self._buf_cx.clear()
    self._buf_cy.clear()
    self._buf_nx.clear()
    self._buf_ny.clear()

  @staticmethod
  def _med3(buf):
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
    alpha = min_alpha + (max_alpha - min_alpha) * (motion_ratio ** 1.65)
    return prev_val + alpha * eff_delta, abs_d

  def update(
      self,
      raw_yaw,
      raw_pitch,
      raw_cx,
      raw_cy,
      raw_nx,
      raw_ny,
      smoothing_slider=0.55,
  ):
    self._buf_yaw.append(raw_yaw)
    self._buf_pitch.append(raw_pitch)
    self._buf_cx.append(raw_cx)
    self._buf_cy.append(raw_cy)
    self._buf_nx.append(raw_nx)
    self._buf_ny.append(raw_ny)

    m_yaw = self._med3(self._buf_yaw)
    m_pitch = self._med3(self._buf_pitch)
    m_cx = self._med3(self._buf_cx)
    m_cy = self._med3(self._buf_cy)
    m_nx = self._med3(self._buf_nx)
    m_ny = self._med3(self._buf_ny)

    if self.yaw is None:
      self.yaw = m_yaw
      self.pitch = m_pitch
      self.cx = m_cx
      self.cy = m_cy
      self.nose_x = m_nx
      self.nose_y = m_ny
      self.stability_score = 1.0
      return (
          self.yaw,
          self.pitch,
          (self.cx, self.cy),
          (self.nose_x, self.nose_y),
          1.0,
      )

    s_mult = 0.75 + float(smoothing_slider) * 0.90
    ang_deadband = 0.0040 * s_mult
    pos_deadband = 0.0019 * s_mult

    self.yaw, dyaw = self._soft_gate_step(
        m_yaw, self.yaw, ang_deadband, 0.20, 0.055, 0.68, 0.036
    )
    self.pitch, dpitch = self._soft_gate_step(
        m_pitch, self.pitch, ang_deadband, 0.20, 0.055, 0.68, 0.034
    )
    self.cx, dcx = self._soft_gate_step(
        m_cx, self.cx, pos_deadband, 0.10, 0.065, 0.70, 0.022
    )
    self.cy, dcy = self._soft_gate_step(
        m_cy, self.cy, pos_deadband, 0.10, 0.065, 0.70, 0.022
    )
    self.nose_x, _ = self._soft_gate_step(
        m_nx, self.nose_x, pos_deadband * 0.80, 0.10, 0.12, 0.76, 0.020
    )
    self.nose_y, _ = self._soft_gate_step(
        m_ny, self.nose_y, pos_deadband * 0.80, 0.10, 0.12, 0.76, 0.020
    )

    inst_motion = min(1.0, (dyaw + dpitch) * 32.0 + (dcx + dcy) * 50.0)
    inst_stab = 1.0 - inst_motion
    self.stability_score = self.stability_score * 0.85 + inst_stab * 0.15

    return (
        self.yaw,
        self.pitch,
        (self.cx, self.cy),
        (self.nose_x, self.nose_y),
        self.stability_score,
    )


class SmartGazeFilter:
  """Inteligentny filtr rozróżniający szybkie skoki (sakkady) od skupienia (fiksacji)."""

  def __init__(self, smoothing=0.55):
    self.x_prev = None
    self.y_prev = None
    self.dx_prev = 0.0
    self.dy_prev = 0.0
    self.t_prev = None
    self.fixation_start = None
    self.is_fixating = False
    self.set_smoothing(smoothing)

  def set_smoothing(self, smoothing):
    s = max(0.10, min(1.00, smoothing))
    self.min_cutoff = 0.055 + (1.0 - s) * 0.65
    self.beta = 0.0030 + (1.0 - s) * 0.028

  def reset(self):
    self.x_prev = None
    self.y_prev = None
    self.dx_prev = 0.0
    self.dy_prev = 0.0
    self.t_prev = None
    self.fixation_start = None
    self.is_fixating = False

  @staticmethod
  def _alpha(cutoff, dt):
    tau = 1.0 / (2.0 * math.pi * cutoff)
    return 1.0 / (1.0 + tau / dt)

  def update(self, raw_x, raw_y, t, extra_damping=1.0):
    if self.t_prev is None:
      self.x_prev, self.y_prev = raw_x, raw_y
      self.t_prev = t
      return raw_x, raw_y, False

    dt = max(1e-4, t - self.t_prev)
    self.t_prev = t

    vx = (raw_x - self.x_prev) / dt
    vy = (raw_y - self.y_prev) / dt
    a_d = self._alpha(1.0, dt)
    self.dx_prev = a_d * vx + (1.0 - a_d) * self.dx_prev
    self.dy_prev = a_d * vy + (1.0 - a_d) * self.dy_prev

    speed = math.hypot(self.dx_prev, self.dy_prev)

    enter_thresh = 240.0
    exit_thresh = 325.0
    if not self.is_fixating:
      if speed < enter_thresh:
        if self.fixation_start is None:
          self.fixation_start = t
        elif (t - self.fixation_start) > 0.10:
          self.is_fixating = True
      else:
        self.fixation_start = None
    else:
      if speed > exit_thresh:
        self.is_fixating = False
        self.fixation_start = None

    fix_scale = 0.28 if self.is_fixating else 1.22
    eff_cutoff = (
        self.min_cutoff * fix_scale * extra_damping + self.beta * speed
    )
    a = self._alpha(max(0.02, eff_cutoff), dt)

    fx = a * raw_x + (1.0 - a) * self.x_prev
    fy = a * raw_y + (1.0 - a) * self.y_prev
    self.x_prev, self.y_prev = fx, fy
    return fx, fy, self.is_fixating


class ScreenFixationLock:
  """Magnetyczna kotwica na ekranie: blokuje drgania 0 px podczas patrzenia w cel i płynnie zwalnia przy ruchu."""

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

  def process(
      self,
      target_x,
      target_y,
      curr_x,
      curr_y,
      is_fixating,
      deadzone_px,
      is_face_mode,
      now,
      anchor_strength=1.0,
  ):
    if self.anchor_x is None:
      self.anchor_x, self.anchor_y = curr_x, curr_y

    base_r = (
        max(22.0, deadzone_px * 2.25)
        if is_face_mode
        else max(8.0, deadzone_px * 1.25)
    )
    lock_r = base_r * max(0.4, min(2.2, float(anchor_strength)))
    dist_anchor = math.hypot(
        target_x - self.anchor_x, target_y - self.anchor_y
    )

    if is_fixating and dist_anchor < lock_r:
      self.locked = True
      if self.hold_start is None:
        self.hold_start = now
      creep = 0.022 if (now - self.hold_start) > 0.35 else 0.0
      if creep > 0.0:
        self.anchor_x += (target_x - self.anchor_x) * creep
        self.anchor_y += (target_y - self.anchor_y) * creep
      return self.anchor_x, self.anchor_y, True

    if self.locked and dist_anchor < lock_r * 1.45:
      excess = dist_anchor - lock_r
      ux = (target_x - self.anchor_x) / max(1e-5, dist_anchor)
      uy = (target_y - self.anchor_y) / max(1e-5, dist_anchor)
      new_x = self.anchor_x + ux * excess
      new_y = self.anchor_y + uy * excess
      self.anchor_x, self.anchor_y = new_x, new_y
      self.locked = False
      self.hold_start = None
      return new_x, new_y, False

    self.locked = False
    self.hold_start = None
    self.anchor_x, self.anchor_y = target_x, target_y
    return target_x, target_y, False


DEFAULT_SETTINGS = {
    "sens_x": 1.00,
    "sens_y": 1.00,
    "smoothing": 0.60,
    "deadzone": 14,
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
    "safe_edges": False,
    "edge_margin": 20,
    "invert_x": False,
    "click_sound": True,
    "anchor_strength": 1.00,
}


class AdaptiveGazeMapper:
  """Wielomianowy model 2D z odpornym samouczeniem (IRLS) i profilami dla Oczu, Nosa oraz Twarzy."""

  def __init__(self):
    self.profiles = {}
    self.settings = dict(DEFAULT_SETTINGS)
    self.anchor_samples = {}
    self.learned_samples = deque(maxlen=70)
    self.reset_to_defaults("EYE")
    self._load_all()

  def reset_to_defaults(self, mode):
    self.wx = np.zeros(10, dtype=np.float64)
    self.wy = np.zeros(10, dtype=np.float64)
    self.wx[0] = 0.5
    self.wy[0] = 0.5

    if mode == "NOSE":
      self.wx[1] = 2.4
      self.wy[2] = 3.8
    elif mode == "FACE":
      self.wx[1] = 1.95
      self.wy[2] = 2.85
    else:  # "EYE"
      self.wx[1] = 3.2
      self.wy[2] = 9.5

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

  def fit(self, samples_dict, mode):
    self.offset_x = 0.0
    self.offset_y = 0.0
    self.anchor_samples = {
        (float(k[0]), float(k[1])): [float(v[0]), float(v[1])]
        for k, v in samples_dict.items()
    }
    self.learned_samples.clear()
    self._solve_robust_model()
    self._store_profile(mode)
    self.save_all()

  def clear_learned(self, mode):
    self.learned_samples.clear()
    if self.anchor_samples:
      self._solve_robust_model()
      self._store_profile(mode)
    else:
      self.reset_to_defaults(mode)
    self.save_all()

  def learn_from_interaction(self, target_nx, target_ny, raw_gx, raw_gy, mode):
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
    self._store_profile(mode)
    return True

  def _store_profile(self, mode):
    self.profiles[mode] = {
        "wx": self.wx.tolist(),
        "wy": self.wy.tolist(),
        "offset_x": self.offset_x,
        "offset_y": self.offset_y,
        "anchors": [
            [k[0], k[1], v[0], v[1]] for k, v in self.anchor_samples.items()
        ],
        "learned": [list(item) for item in self.learned_samples],
    }

  def activate_mode(self, mode):
    if mode in self.profiles:
      p = self.profiles[mode]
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
    self.reset_to_defaults(mode)
    return False

  def recenter(self, current_gx, current_gy, mode):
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
    self._store_profile(mode)

  def save_all(self, target_path=None):
    path = target_path or CALIB_FILE
    try:
      with open(path, "w", encoding="utf-8") as f:
        json.dump(
            {
                "version": 8,
                "profiles": self.profiles,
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
        if isinstance(data.get("profiles"), dict):
          self.profiles = {
              k: v
              for k, v in data["profiles"].items()
              if k in ("EYE", "NOSE", "FACE")
          }
        if isinstance(data.get("settings"), dict):
          self.settings.update(data["settings"])
    except (OSError, ValueError, KeyError):
      pass

  def map_to_screen(self, gx, gy):
    raw_nx, raw_ny = self._eval_raw(gx + self.offset_x, gy + self.offset_y)
    dx = (raw_nx - 0.5) * self.settings["sens_x"]
    if self.settings.get("invert_x", False):
      dx = -dx
    dy = (raw_ny - 0.5) * self.settings["sens_y"]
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

# Sztywne punkty czaszki (czoło, kości policzkowe, nasada nosa) - odporne na mimikę ust/żuchwy
RIGID_CRANIAL_IDS = [10, 151, 9, 168, 6, 234, 454, 50, 280]


def avg_landmarks(landmarks, indices):
  x = sum(landmarks[i].x for i in indices) / len(indices)
  y = sum(landmarks[i].y for i in indices) / len(indices)
  return x, y


def analyze_eye_precise(
    landmarks, corner_a_ids, corner_b_ids, top_ids, bottom_ids, iris_ids
):
  ax, ay = avg_landmarks(landmarks, corner_a_ids)
  bx, by = avg_landmarks(landmarks, corner_b_ids)
  tx, ty = avg_landmarks(landmarks, top_ids)
  botx, boty = avg_landmarks(landmarks, bottom_ids)
  ix, iy = avg_landmarks(landmarks, iris_ids)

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

  mid_x, mid_y = (lx + rx) / 2.0, (ly + ry) / 2.0
  rel_x, rel_y = ix - mid_x, iy - mid_y

  eye_rx = (rel_x * ux + rel_y * uy) / eye_width
  eye_ry = (rel_x * vx + rel_y * vy) / eye_width

  lid_dx, lid_dy = botx - tx, boty - ty
  openness = abs(lid_dx * vx + lid_dy * vy) / eye_width

  return eye_rx, eye_ry, openness, (ix, iy)


face_stabilizer = FacePoseStabilizer()
fixation_lock = ScreenFixationLock()


def extract_head_and_face_3d(results, landmarks):
  raw_nose_pt = avg_landmarks(landmarks, [1, 4, 195])

  oval_pts = [(landmarks[i].x, landmarks[i].y) for i in FACE_OVAL_IDS]
  oval_cx = sum(p[0] for p in oval_pts) / len(oval_pts)
  oval_cy = sum(p[1] for p in oval_pts) / len(oval_pts)

  cranial_cx, cranial_cy = avg_landmarks(landmarks, RIGID_CRANIAL_IDS)
  raw_fcx = cranial_cx * 0.80 + oval_cx * 0.20
  raw_fcy = cranial_cy * 0.80 + oval_cy * 0.20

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
  geom_yaw = (raw_nose_pt[0] - (lx + rx) / 2.0) / max(1e-5, abs(rx - lx))
  geom_pitch = (raw_nose_pt[1] - (tx + bx) / 2.0) / max(1e-5, abs(by - ty))

  if (
      hasattr(results, "facial_transformation_matrixes")
      and results.facial_transformation_matrixes
  ):
    mat = results.facial_transformation_matrixes[0]
    mat_yaw = float(mat[0, 2])
    mat_pitch = float(-mat[1, 2])
    raw_yaw = mat_yaw * 0.72 + geom_yaw * 0.28
    raw_pitch = mat_pitch * 0.72 + geom_pitch * 0.28
  else:
    raw_yaw = geom_yaw
    raw_pitch = geom_pitch

  yaw, pitch, face_center, nose_pt, stab = face_stabilizer.update(
      raw_yaw,
      raw_pitch,
      raw_fcx,
      raw_fcy,
      raw_nose_pt[0],
      raw_nose_pt[1],
      smoothing_slider=mapper.settings.get("smoothing", 0.60),
  )

  pos_x = nose_pt[0] - 0.5
  pos_y = nose_pt[1] - 0.5

  return {
      "yaw": yaw,
      "pitch": pitch,
      "pos_x": pos_x,
      "pos_y": pos_y,
      "nose_pt": nose_pt,
      "face_center": face_center,
      "face_bbox": face_bbox,
      "oval_pts": oval_pts,
      "stability": stab,
  }


mapper = AdaptiveGazeMapper()
gaze_filter = SmartGazeFilter(smoothing=mapper.settings["smoothing"])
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


tracking_mode = "EYE"  # "EYE", "NOSE", "FACE"
pending_recenter = False
pending_calibration = False
pending_voice_calibration = False

HEAD_YAW_WEIGHT = 0.45
HEAD_PITCH_WEIGHT = 0.40
HEAD_SHIFT_WEIGHT = 0.12

FREEZE_THRESH = 0.175
OPEN_THRESH = 0.185
CLICK_COOLDOWN = 0.55

left_wink_start = None
right_wink_start = None
left_clicked = False
right_clicked = False
last_synthetic_click_time = 0
post_blink_freeze_until = 0
was_blinking = False

dwell_anchor_x = None
dwell_anchor_y = None
dwell_start_time = None
dwell_triggered = False
dwell_progress = 0.0

last_scroll_time = 0

status_text = ""
status_until = 0
curr_x, curr_y = screen_w / 2.0, screen_h / 2.0
last_placed_x, last_placed_y = curr_x, curr_y
manual_mouse_override_until = 0
last_timestamp = 0

paused = False
auto_paused_by_absence = False
last_face_seen_time = time.perf_counter()
hotkey_locked = False
arrow_locked = False
prev_phys_lbutton = False
last_save_time = time.perf_counter()

# --- DEFINICJE ZAKŁADEK I SUWAKÓW W PANELU ---
TABS = [
    ("TRACKING", "1. ŚLEDZ."),
    ("CLICKS", "2. KLIK/AI"),
    ("AUDIO", "3. AUDIO"),
    ("COMMANDS", "4. KOMENDY"),
    ("SETTINGS", "5. USTAW."),
]
active_tab = "TRACKING"

SLIDER_DEFS = {
    "sens_x": {"label": "Czułość Pozioma (X)", "min": 0.30, "max": 2.50, "step": 0.05, "fmt": "{:.2f}"},
    "sens_y": {"label": "Czułość Pionowa (Y)", "min": 0.30, "max": 2.50, "step": 0.05, "fmt": "{:.2f}"},
    "smoothing": {"label": "Płynność / Wygładzanie", "min": 0.10, "max": 1.00, "step": 0.05, "fmt": "{:.2f}"},
    "deadzone": {"label": "Stabilizacja Fiksacji", "min": 0, "max": 45, "step": 2, "fmt": "{:.0f} px"},
    "wink_time": {"label": "Czas Mrugnięcia (Klik)", "min": 0.10, "max": 0.60, "step": 0.02, "fmt": "{:.2f} s"},
    "dwell_time": {"label": "Czas Kliku Wzrokiem", "min": 0.50, "max": 2.50, "step": 0.10, "fmt": "{:.2f} s"},
    "close_thresh": {"label": "Czułość Mrugnięcia", "min": 0.10, "max": 0.21, "step": 0.005, "fmt": "{:.3f}"},
    "scroll_speed": {"label": "Prędkość Przewijania", "min": 40, "max": 320, "step": 20, "fmt": "{:.0f}"},
    "mic_gain": {"label": "Wzmocnienie Mikrofonu", "min": 0.50, "max": 4.50, "step": 0.10, "fmt": "{:.2f}x"},
    "tts_rate": {"label": "Szybkość Mowy Lektora", "min": -3, "max": 6, "step": 1, "fmt": "{:+.0f}"},
    "tts_volume": {"label": "Głośność Lektora", "min": 10, "max": 100, "step": 5, "fmt": "{:.0f}%"},
    "anchor_strength": {"label": "Siła Kotwicy Fiksacji", "min": 0.50, "max": 2.00, "step": 0.10, "fmt": "{:.2f}x"},
    "edge_margin": {"label": "Margines Krawędzi Ekranu", "min": 0, "max": 60, "step": 5, "fmt": "{:.0f} px"},
}

TAB_SLIDERS = {
    "TRACKING": ["sens_x", "sens_y", "smoothing", "deadzone"],
    "CLICKS": ["wink_time", "dwell_time", "close_thresh", "scroll_speed"],
    "AUDIO": ["mic_gain", "tts_rate", "tts_volume"],
    "COMMANDS": [],
    "SETTINGS": ["anchor_strength", "edge_margin"],
}

selected_slider_key = "sens_x"
dragging_slider_key = None

MAIN_WIN_NAME = "Vision Cursor AI - Studio"
MODE_NAMES = {
    "EYE": "OCZY",
    "NOSE": "NOS",
    "FACE": "TWARZ",
}
MODE_SPOKEN = {
    "EYE": "Tryb śledzenia oczu",
    "NOSE": "Tryb śledzenia nosa",
    "FACE": "Tryb śledzenia twarzy",
}

UI_W, UI_H = 1220, 710
ui_hitboxes = []
hover_pos = (-1, -1)

is_fullscreen = bool(mapper.settings.get("fullscreen", False))
disp_transform = {
    "scale": 1.0,
    "off_x": 0,
    "off_y": 0,
    "out_w": UI_W,
    "out_h": UI_H,
}


def set_status(msg, duration=1.6):
  global status_text, status_until
  status_text = msg
  status_until = time.perf_counter() + duration


def apply_window_mode(fullscreen_flag, save=True, announce=False):
  global is_fullscreen
  is_fullscreen = bool(fullscreen_flag)
  if save:
    mapper.settings["fullscreen"] = is_fullscreen
    mapper.save_all()
  try:
    if is_fullscreen:
      cv2.setWindowProperty(
          MAIN_WIN_NAME, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN
      )
    else:
      cv2.setWindowProperty(
          MAIN_WIN_NAME, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_NORMAL
      )
      cv2.resizeWindow(MAIN_WIN_NAME, UI_W, UI_H)
  except Exception:
    pass

  if announce:
    label = "TRYB PEŁNOEKRANOWY" if is_fullscreen else "TRYB OKIENKOWY"
    set_status(f"Ekran: {label}", 1.6)
    play_beep(880 if is_fullscreen else 680, 50)
    speak_feedback(
        "Włączono tryb pełnoekranowy"
        if is_fullscreen
        else "Włączono tryb okienkowy"
    )


def map_window_to_ui(x, y):
  if is_fullscreen:
    sc = max(1e-5, disp_transform["scale"])
    ux = int((x - disp_transform["off_x"]) / sc)
    uy = int((y - disp_transform["off_y"]) / sc)
    return ux, uy
  try:
    _, _, rw, rh = cv2.getWindowImageRect(MAIN_WIN_NAME)
    if rw > 50 and rh > 50:
      return int(x * UI_W / float(rw)), int(y * UI_H / float(rh))
  except Exception:
    pass
  return int(x), int(y)


def present_dashboard(dash_bgr):
  if is_fullscreen:
    scale = min(screen_w / float(UI_W), screen_h / float(UI_H))
    new_w = int(round(UI_W * scale))
    new_h = int(round(UI_H * scale))
    off_x = (screen_w - new_w) // 2
    off_y = (screen_h - new_h) // 2
    resized = cv2.resize(
        dash_bgr, (new_w, new_h), interpolation=cv2.INTER_LINEAR
    )
    full_canvas = np.full((screen_h, screen_w, 3), (20, 14, 11), dtype=np.uint8)
    full_canvas[off_y : off_y + new_h, off_x : off_x + new_w] = resized
    disp_transform["scale"] = scale
    disp_transform["off_x"] = off_x
    disp_transform["off_y"] = off_y
    disp_transform["out_w"] = screen_w
    disp_transform["out_h"] = screen_h
    cv2.imshow(MAIN_WIN_NAME, full_canvas)
  else:
    disp_transform["scale"] = 1.0
    disp_transform["off_x"] = 0
    disp_transform["off_y"] = 0
    disp_transform["out_w"] = UI_W
    disp_transform["out_h"] = UI_H
    cv2.imshow(MAIN_WIN_NAME, dash_bgr)


def get_setting_val(key):
  if key == "mic_gain":
    return float(voice_store.audio_gain)
  return mapper.settings[key]


def update_slider_by_key(key, new_val):
  s_def = SLIDER_DEFS[key]
  clamped = max(s_def["min"], min(s_def["max"], new_val))
  if key in ("deadzone", "scroll_speed", "tts_rate", "tts_volume", "edge_margin"):
    val = int(round(clamped))
  elif key == "close_thresh":
    val = round(float(clamped), 3)
  else:
    val = round(float(clamped), 2)

  if key == "mic_gain":
    voice_store.audio_gain = val
    voice_store.save()
    return

  mapper.settings[key] = val
  if key == "smoothing":
    gaze_filter.set_smoothing(val)
  mapper.save_all()


def switch_tracking_mode(new_mode):
  global tracking_mode, pending_recenter
  if new_mode not in ("EYE", "NOSE", "FACE"):
    new_mode = "EYE"
  tracking_mode = new_mode
  has_prof = mapper.activate_mode(tracking_mode)
  gaze_filter.reset()
  face_stabilizer.reset()
  fixation_lock.reset()
  if not has_prof:
    pending_recenter = True
  set_status(f"Tryb śledzenia: {MODE_NAMES[tracking_mode]}")
  speak_feedback(MODE_SPOKEN[tracking_mode])


def switch_tab(new_tab):
  global active_tab, selected_slider_key
  active_tab = new_tab
  sliders = TAB_SLIDERS.get(active_tab, [])
  if sliders and selected_slider_key not in sliders:
    selected_slider_key = sliders[0]
  play_beep(760, 30)


def toggle_setting(key):
  mapper.settings[key] = not mapper.settings[key]
  mapper.save_all()
  is_on = mapper.settings[key]

  if key == "voice_click":
    if is_on:
      voice_engine.start()
      set_status("Mikrofon: WŁĄCZONY")
      speak_feedback("Sterowanie głosem włączone")
    else:
      voice_engine.stop()
      set_status("Mikrofon: WYŁĄCZONY")
      speak_feedback("Sterowanie głosem wyłączone")
  elif key == "tts_enabled":
    if is_on:
      force_app_mixer_volume(1.0)
      set_status("Lektor głosowy: WŁĄCZONY")
      speak_feedback("Lektor głosowy włączony. Będę informować co robię.", force=True)
    else:
      tts_engine.cancel()
      set_status("Lektor głosowy: WYŁĄCZONY")
  elif key == "beep_enabled":
    set_status(f"Dźwięki Beep: {'WŁĄCZONE' if is_on else 'WYŁĄCZONE'}")
    if is_on:
      play_beep(880, 60)
  elif key == "tts_clicks":
    set_status(f"Lektor kliknięć: {'WŁĄCZONY' if is_on else 'WYŁĄCZONY'}")
    if is_on:
      speak_feedback("Będę czytać kliknięcia myszy")
  elif key == "auto_learn":
    set_status(f"Auto-uczenie AI: {'WŁĄCZONE' if is_on else 'WYŁĄCZONE'}")
    speak_feedback("Auto-uczenie włączone" if is_on else "Auto-uczenie wyłączone")
  elif key == "wink_click":
    set_status(f"Klik mrugnięciem: {'WŁĄCZONY' if is_on else 'WYŁĄCZONY'}")
    speak_feedback("Klikanie mrugnięciem włączone" if is_on else "Klikanie mrugnięciem wyłączone")
  elif key == "dwell_click":
    set_status(f"Klik wzrokiem: {'WŁĄCZONY' if is_on else 'WYŁĄCZONY'}")
    speak_feedback("Klikanie wzrokiem włączone" if is_on else "Klikanie wzrokiem wyłączone")
  elif key == "edge_scroll":
    set_status(f"Auto-przewijanie: {'WŁĄCZONE' if is_on else 'WYŁĄCZONE'}")
    speak_feedback("Automatyczne przewijanie włączone" if is_on else "Automatyczne przewijanie wyłączone")
  elif key == "privacy_mode":
    set_status(f"Prywatność kamery: {'UKRYTA' if is_on else 'WIDOCZNA'}")
    play_beep(780 if is_on else 620, 45)
    speak_feedback("Podgląd kamery ukryty" if is_on else "Podgląd kamery widoczny")
  elif key == "auto_pause_no_face":
    set_status(f"Auto-pauza bez twarzy: {'WŁĄCZONA' if is_on else 'WYŁĄCZONA'}")
    speak_feedback("Automatyczna pauza przy braku twarzy włączona" if is_on else "Automatyczna pauza wyłączona")
  elif key == "safe_edges":
    set_status(f"Ochrona krawędzi ekranu: {'WŁĄCZONA' if is_on else 'WYŁĄCZONA'}")
    speak_feedback("Ochrona krawędzi ekranu włączona" if is_on else "Ochrona krawędzi wyłączona")
  elif key == "invert_x":
    set_status(f"Odwrócenie osi X: {'WŁĄCZONE' if is_on else 'WYŁĄCZONE'}")
    speak_feedback("Odwrócono oś poziomą" if is_on else "Przywrócono normalną oś poziomą")
  elif key == "click_sound":
    set_status(f"Dźwięk kliku: {'WŁĄCZONY' if is_on else 'WYŁĄCZONY'}")
    if is_on:
      play_beep(960, 40)


def on_gui_mouse(event, raw_x, raw_y, flags, param):
  global dragging_slider_key, selected_slider_key, paused, auto_paused_by_absence, pending_calibration, pending_voice_calibration, pending_recenter, manual_mouse_override_until, hover_pos

  x, y = map_window_to_ui(raw_x, raw_y)
  hover_pos = (x, y)

  if event == cv2.EVENT_LBUTTONDOWN:
    manual_mouse_override_until = time.perf_counter() + 1.5
    fixation_lock.reset()
    for box in ui_hitboxes:
      x1, y1, x2, y2 = box["rect"]
      if x1 <= x <= x2 and y1 <= y <= y2:
        act = box["action"]
        arg = box["arg"]

        if act == "tab":
          switch_tab(arg)
        elif act == "mode":
          switch_tracking_mode(arg)
        elif act == "set_screen_mode":
          apply_window_mode(bool(arg), save=True, announce=True)
        elif act == "toggle_screen_mode":
          apply_window_mode(not is_fullscreen, save=True, announce=True)
        elif act == "toggle":
          toggle_setting(arg)
        elif act == "toggle_cmd":
          is_en = voice_store.toggle_command(arg)
          voice_engine.reload_commands()
          cmd_label = next(
              (c["prompt"] for c in VOICE_COMMANDS_DEF if c["id"] == arg), arg
          )
          state_str = "WŁĄCZONA" if is_en else "WYŁĄCZONA"
          set_status(f"Komenda „{cmd_label}”: {state_str}", 1.4)
          play_beep(860 if is_en else 480, 45)
          speak_feedback(
              f"Komenda {cmd_label} {'włączona' if is_en else 'wyłączona'}"
          )
        elif act == "enable_all_cmds":
          voice_store.enable_all_commands()
          voice_engine.reload_commands()
          set_status("Włączono wszystkie komendy głosowe", 1.5)
          play_beep(880, 55)
          speak_feedback("Włączono wszystkie komendy")
        elif act == "reset_learn":
          mapper.clear_learned(tracking_mode)
          set_status("Zresetowano dane samouczenia")
          speak_feedback("Zresetowano pamięć uczenia")
        elif act == "backup_profile":
          if mapper.save_all(BACKUP_FILE):
            set_status("Zapisano kopię: backup_vision_cursor.json", 2.0)
            play_beep(920, 65)
            speak_feedback("Zapisano kopię zapasową profilu")
          else:
            set_status("Błąd zapisu kopii profilu!", 2.0)
        elif act == "factory_reset":
          keep_fs = is_fullscreen
          mapper.settings = dict(DEFAULT_SETTINGS)
          mapper.settings["fullscreen"] = keep_fs
          mapper.save_all()
          gaze_filter.set_smoothing(mapper.settings["smoothing"])
          voice_store.audio_gain = 1.0
          voice_store.save()
          set_status("Przywrócono ustawienia domyślne!", 2.0)
          play_beep(620, 85)
          speak_feedback("Przywrócono ustawienia fabryczne")
        elif act == "test_tts":
          force_app_mixer_volume(1.0)
          set_status("Test lektora głosowego...")
          speak_feedback(
              "Cześć! Tu lektor Adam. System działa poprawnie.",
              force=True,
          )
        elif act == "slider":
          dragging_slider_key = arg
          selected_slider_key = arg
          s_def = SLIDER_DEFS[arg]
          ratio = max(0.0, min(1.0, (x - x1) / max(1, x2 - x1)))
          val = s_def["min"] + ratio * (s_def["max"] - s_def["min"])
          update_slider_by_key(arg, val)
        elif act == "calibrate":
          pending_calibration = True
          speak_feedback("Konfiguracja śledzenia")
        elif act == "voice_calibrate":
          pending_voice_calibration = True
          speak_feedback("Konfiguracja mikrofonu")
        elif act == "recenter":
          pending_recenter = True
          set_status("Wycentrowano punkt zerowy!")
          speak_feedback("Wycentrowano kursor na środek")
        elif act == "pause":
          paused = not paused
          auto_paused_by_absence = False
          if paused:
            play_beep(420, 140)
            set_status("ZATRZYMANO (Ctrl+Alt+Spacja)")
            speak_feedback("Zatrzymano kursor")
          else:
            gaze_filter.reset()
            face_stabilizer.reset()
            fixation_lock.reset()
            play_beep(840, 140)
            set_status("WZNOWIONO sterowanie")
            speak_feedback("Wznowiono sterowanie")
        break

  elif event == cv2.EVENT_MOUSEMOVE and dragging_slider_key is not None:
    manual_mouse_override_until = time.perf_counter() + 1.5
    for box in ui_hitboxes:
      if box["action"] == "slider" and box["arg"] == dragging_slider_key:
        x1, _, x2, _ = box["rect"]
        s_def = SLIDER_DEFS[dragging_slider_key]
        ratio = max(0.0, min(1.0, (x - x1) / max(1, x2 - x1)))
        val = s_def["min"] + ratio * (s_def["max"] - s_def["min"])
        update_slider_by_key(dragging_slider_key, val)
        break

  elif event == cv2.EVENT_LBUTTONUP:
    dragging_slider_key = None


def extract_combined_gaze(results, landmarks):
  left_eye = analyze_eye_precise(
      landmarks,
      [33, 130],
      [133, 173],
      [159, 160],
      [145, 144],
      [468, 469, 470, 471, 472],
  )
  right_eye = analyze_eye_precise(
      landmarks,
      [362, 398],
      [263, 359],
      [386, 385],
      [374, 373],
      [473, 474, 475, 476, 477],
  )
  if not left_eye or not right_eye:
    return None

  l_rx, l_ry, l_open, l_iris = left_eye
  r_rx, r_ry, r_open, r_iris = right_eye

  w_l = max(0.1, l_open)
  w_r = max(0.1, r_open)
  total_w = w_l + w_r

  eye_x = (l_rx * w_l + r_rx * w_r) / total_w
  eye_y = (l_ry * w_l + r_ry * w_r) / total_w

  hf = extract_head_and_face_3d(results, landmarks)
  yaw, pitch = hf["yaw"], hf["pitch"]
  pos_x, pos_y = hf["pos_x"], hf["pos_y"]
  face_shift_x = hf["face_center"][0] - 0.5
  face_shift_y = hf["face_center"][1] - 0.5

  if tracking_mode == "NOSE":
    gaze_x = (HEAD_YAW_WEIGHT * 1.85) * yaw + (HEAD_SHIFT_WEIGHT * 2.0) * pos_x
    gaze_y = (HEAD_PITCH_WEIGHT * 1.95) * pitch + (
        HEAD_SHIFT_WEIGHT * 2.0
    ) * pos_y
  elif tracking_mode == "FACE":
    gaze_x = 0.58 * yaw + 0.38 * face_shift_x
    gaze_y = 0.64 * pitch + 0.42 * face_shift_y
  else:  # "EYE"
    gaze_x = eye_x * 1.35
    gaze_y = eye_y * 1.35

  return {
      "gaze_x": gaze_x,
      "gaze_y": gaze_y,
      "l_open": l_open,
      "r_open": r_open,
      "l_iris": l_iris,
      "r_iris": r_iris,
      "nose": hf["nose_pt"],
      "face_center": hf["face_center"],
      "face_bbox": hf["face_bbox"],
      "oval_pts": hf["oval_pts"],
      "yaw": yaw,
      "pitch": pitch,
      "stability": hf["stability"],
  }


def check_global_hotkeys():
  global paused, auto_paused_by_absence, hotkey_locked, arrow_locked, selected_slider_key

  user32 = ctypes.windll.user32
  ctrl_down = (user32.GetAsyncKeyState(0x11) & 0x8000) != 0
  alt_down = (user32.GetAsyncKeyState(0x12) & 0x8000) != 0
  space_down = (user32.GetAsyncKeyState(0x20) & 0x8000) != 0

  if ctrl_down and alt_down and space_down:
    if not hotkey_locked:
      paused = not paused
      auto_paused_by_absence = False
      hotkey_locked = True
      if paused:
        play_beep(420, 140)
        set_status("ZATRZYMANO (Ctrl+Alt+Spacja)", 2.0)
        speak_feedback("Zatrzymano kursor")
      else:
        gaze_filter.reset()
        face_stabilizer.reset()
        fixation_lock.reset()
        play_beep(840, 140)
        set_status("WZNOWIONO sterowanie", 2.0)
        speak_feedback("Wznowiono sterowanie")
  else:
    hotkey_locked = False

  fg_hwnd = user32.GetForegroundWindow()
  tracker_hwnd = user32.FindWindowW(None, MAIN_WIN_NAME)
  if fg_hwnd and tracker_hwnd and fg_hwnd == tracker_hwnd:
    left_down = (user32.GetAsyncKeyState(0x25) & 0x8000) != 0
    up_down = (user32.GetAsyncKeyState(0x26) & 0x8000) != 0
    right_down = (user32.GetAsyncKeyState(0x27) & 0x8000) != 0
    down_down = (user32.GetAsyncKeyState(0x28) & 0x8000) != 0

    sliders = TAB_SLIDERS.get(active_tab, [])
    if sliders and (left_down or right_down or up_down or down_down):
      if not arrow_locked:
        arrow_locked = True
        if selected_slider_key not in sliders:
          selected_slider_key = sliders[0]
        cur_idx = sliders.index(selected_slider_key)
        if left_down:
          selected_slider_key = sliders[(cur_idx - 1) % len(sliders)]
        elif right_down:
          selected_slider_key = sliders[(cur_idx + 1) % len(sliders)]
        elif up_down:
          s_def = SLIDER_DEFS[selected_slider_key]
          update_slider_by_key(
              selected_slider_key,
              get_setting_val(selected_slider_key) + s_def["step"],
          )
        elif down_down:
          s_def = SLIDER_DEFS[selected_slider_key]
          update_slider_by_key(
              selected_slider_key,
              get_setting_val(selected_slider_key) - s_def["step"],
          )
    else:
      arrow_locked = False


def render_pil_canvas(width, height):
  img = Image.new("RGB", (width, height), (11, 14, 20))
  return img, ImageDraw.Draw(img)


# --- KREATOR KALIBRACJI GŁOSU I ZAPISU PRÓBEK ---
def run_voice_calibration_wizard():
  """Kalibruje czułość mikrofonu i zapisuje próbki .wav oraz aliasy fonetyczne w voice_samples/."""
  win_name = "Kalibracja Głosu"
  cv2.namedWindow(win_name, cv2.WND_PROP_FULLSCREEN)
  cv2.setWindowProperty(
      win_name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN
  )

  was_running = voice_engine.running
  voice_engine.stop()
  time.sleep(0.25)

  if not HAS_VOSK:
    cv2.destroyWindow(win_name)
    set_status("Brak bibliotek vosk / sounddevice!", 2.5)
    return

  model = voice_engine.get_model()
  if model is None:
    cv2.destroyWindow(win_name)
    set_status("Nie udało się załadować modelu mowy PL", 2.5)
    return

  try:
    dev_info = sd.query_devices(kind="input")
    samplerate = int(dev_info.get("default_samplerate", 16000))
    mic_name = str(dev_info.get("name", "Mikrofon"))
  except Exception:
    cv2.destroyWindow(win_name)
    set_status("Brak podłączonego mikrofonu!", 2.5)
    return

  live_rms = [0.0]
  rec_active = [False]
  rec_chunks = []
  peak_speech_rms = [0.0]

  def cal_audio_cb(indata, frames, time_info, status):
    raw = bytes(indata)
    rms = compute_pcm_rms(raw)
    live_rms[0] = live_rms[0] * 0.55 + rms * 0.45
    if rec_active[0]:
      rec_chunks.append(raw)
      if rms > peak_speech_rms[0]:
        peak_speech_rms[0] = rms

  try:
    stream = sd.RawInputStream(
        samplerate=samplerate,
        blocksize=2048,
        dtype="int16",
        channels=1,
        callback=cal_audio_cb,
    )
    stream.start()
  except Exception:
    cv2.destroyWindow(win_name)
    set_status("Nie można otworzyć strumienia mikrofonu!", 2.5)
    return

  try:
    noise_samples = []
    t_noise_start = time.perf_counter()
    while (time.perf_counter() - t_noise_start) < 1.8:
      noise_samples.append(live_rms[0])
      img, draw = render_pil_canvas(screen_w, screen_h)
      cx, cy = screen_w // 2, screen_h // 2
      draw.rounded_rectangle(
          [cx - 420, cy - 170, cx + 420, cy + 170],
          radius=18,
          fill=(20, 25, 36),
          outline=(0, 210, 255),
          width=2,
      )
      draw.text(
          (cx - 370, cy - 135),
          "KALIBRACJA GŁOSU — KROK 1: POMIAR TŁA MIKROFONU",
          font=FONT_TITLE,
          fill=(0, 225, 255),
      )
      draw.text(
          (cx - 370, cy - 85),
          f"Mikrofon: {mic_name}",
          font=FONT_BODY,
          fill=(180, 195, 215),
      )
      draw.text(
          (cx - 370, cy - 45),
          "Zachowaj ciszę przez 2 sekundy (mierzę poziom szumu)...",
          font=FONT_BOLD,
          fill=(240, 245, 255),
      )
      lvl = min(1.0, live_rms[0] / 4000.0)
      draw.rounded_rectangle(
          [cx - 370, cy + 10, cx + 370, cy + 36], radius=8, fill=(35, 42, 58)
      )
      draw.rounded_rectangle(
          [cx - 370, cy + 10, int(cx - 370 + 740 * lvl), cy + 36],
          radius=8,
          fill=(50, 230, 140),
      )
      cv2.imshow(win_name, cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR))
      if (cv2.waitKey(15) & 0xFF) == 27:
        return

    avg_noise = max(60.0, float(np.median(noise_samples)) if noise_samples else 150.0)
    voice_store.noise_rms = avg_noise
    trigger_thresh = max(avg_noise * 2.3, 280.0)

    active_cmds = [
        c for c in VOICE_COMMANDS_DEF if voice_store.is_command_enabled(c["id"])
    ]
    if not active_cmds:
      active_cmds = list(VOICE_COMMANDS_DEF)

    total_cmds = len(active_cmds)
    idx = 0
    state = "WAIT_VOICE"
    rec_start_t = 0.0
    silence_since = None
    step_feedback = ""
    feedback_until = 0.0

    while idx < total_cmds:
      cmd_def = active_cmds[idx]
      cid = cmd_def["id"]
      now = time.perf_counter()

      if state == "WAIT_VOICE":
        if live_rms[0] > trigger_thresh and now > feedback_until:
          rec_chunks.clear()
          rec_active[0] = True
          rec_start_t = now
          silence_since = None
          state = "RECORDING"

      elif state == "RECORDING":
        elapsed = now - rec_start_t
        if live_rms[0] < trigger_thresh * 0.72:
          if silence_since is None:
            silence_since = now
        else:
          silence_since = None

        stop_by_silence = (
            silence_since is not None
            and (now - silence_since) > 0.65
            and elapsed > 0.55
        )
        if elapsed >= 2.6 or stop_by_silence:
          rec_active[0] = False
          raw_pcm = b"".join(rec_chunks)

          if peak_speech_rms[0] > 120.0:
            target_rms = 4600.0
            ideal_gain = max(0.8, min(4.5, target_rms / peak_speech_rms[0]))
            voice_store.audio_gain = round(
                voice_store.audio_gain * 0.5 + ideal_gain * 0.5, 2
            )

          boosted_pcm = apply_mic_gain(raw_pcm, voice_store.audio_gain)
          open_rec = KaldiRecognizer(model, samplerate)
          open_rec.AcceptWaveform(boosted_pcm)
          final_res = json.loads(open_rec.FinalResult())
          heard = final_res.get("text", "").strip()

          voice_store.add_calibrated_sample(cid, boosted_pcm, samplerate, heard)
          preview = heard if heard else "(zapisano nagranie audio)"
          step_feedback = f"Zapisano próbkę! Rozpoznano jako: „{preview}”"
          feedback_until = now + 1.05
          play_beep(880, 75)
          state = "NEXT_DELAY"

      elif state == "NEXT_DELAY" and now >= feedback_until:
        idx += 1
        state = "WAIT_VOICE"

      img, draw = render_pil_canvas(screen_w, screen_h)
      cx, cy = screen_w // 2, screen_h // 2

      draw.rounded_rectangle(
          [cx - 460, cy - 260, cx + 460, cy + 260],
          radius=18,
          fill=(20, 25, 36),
          outline=(55, 70, 95),
          width=2,
      )
      draw.text(
          (cx - 410, cy - 230),
          f"KALIBRACJA GŁOSU ({idx + 1}/{total_cmds})  —  Folder: voice_samples\\",
          font=FONT_TITLE,
          fill=(0, 225, 255),
      )
      draw.text(
          (cx - 410, cy - 195),
          f"Wzmocnienie mikrofonu: {voice_store.audio_gain:.2f}x  |  Zapisane próbki: {voice_store.calibrated_count()}/{len(VOICE_COMMANDS_DEF)}",
          font=FONT_SMALL,
          fill=(150, 170, 195),
      )

      draw.rounded_rectangle(
          [cx - 410, cy - 155, cx + 410, cy + 5],
          radius=14,
          fill=(28, 35, 50),
          outline=(0, 190, 240) if state == "RECORDING" else (60, 75, 100),
          width=2,
      )
      draw.text(
          (cx - 380, cy - 135),
          "POWIEDZ TERAZ KOMENDĘ:",
          font=FONT_SEC,
          fill=(140, 160, 185),
      )
      draw.text(
          (cx - 380, cy - 102),
          f"„{cmd_def['prompt']}”",
          font=FONT_TITLE,
          fill=(50, 230, 140),
      )
      draw.text(
          (cx - 380, cy - 62),
          f"Działanie: {cmd_def['desc']}",
          font=FONT_BODY,
          fill=(225, 232, 245),
      )

      aliases_str = ", ".join(voice_store.get_aliases_for(cid)[:5])
      draw.text(
          (cx - 380, cy - 28),
          f"Aktywne warianty: {aliases_str}",
          font=FONT_SMALL,
          fill=(145, 160, 185),
      )

      draw.text(
          (cx - 410, cy + 25),
          "Poziom głosu na mikrofonie:",
          font=FONT_SMALL,
          fill=(170, 185, 205),
      )
      bar_x1, bar_y1, bar_x2, bar_y2 = cx - 410, cy + 48, cx + 410, cy + 74
      draw.rounded_rectangle(
          [bar_x1, bar_y1, bar_x2, bar_y2], radius=8, fill=(35, 42, 58)
      )
      lvl = min(1.0, live_rms[0] / 6500.0)
      bar_col = (255, 85, 85) if state == "RECORDING" else (0, 210, 255)
      draw.rounded_rectangle(
          [bar_x1, bar_y1, int(bar_x1 + (bar_x2 - bar_x1) * lvl), bar_y2],
          radius=8,
          fill=bar_col,
      )
      trig_x = int(
          bar_x1 + min(1.0, trigger_thresh / 6500.0) * (bar_x2 - bar_x1)
      )
      draw.line(
          [trig_x, bar_y1 - 4, trig_x, bar_y2 + 4], fill=(255, 210, 60), width=2
      )

      if state == "RECORDING":
        st_txt, st_col = "NAGRYWANIE... Mów wyraźnie!", (255, 95, 95)
      elif state == "NEXT_DELAY":
        st_txt, st_col = step_feedback, (50, 230, 140)
      else:
        st_txt, st_col = (
            "Czekam na Twój głos (zacznij mówić lub naciśnij SPACJĘ)...",
            (0, 220, 255),
        )

      draw.text((cx - 410, cy + 98), st_txt, font=FONT_BOLD, fill=st_col)
      draw.text(
          (cx - 410, cy + 195),
          "[SPACJA] Wymuś nagranie   |   [N] Pomiń komendę   |   [ESC] Zakończ i zapisz",
          font=FONT_SMALL,
          fill=(145, 160, 185),
      )

      cv2.imshow(win_name, cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR))
      key = cv2.waitKey(15) & 0xFF
      if key == 27:
        rec_active[0] = False
        break
      elif key == 32 and state == "WAIT_VOICE":
        rec_chunks.clear()
        rec_active[0] = True
        rec_start_t = time.perf_counter()
        silence_since = None
        state = "RECORDING"
      elif key in (ord("n"), ord("N")):
        rec_active[0] = False
        idx += 1
        state = "WAIT_VOICE"

  finally:
    rec_active[0] = False
    try:
      stream.stop()
      stream.close()
    except Exception:
      pass
    cv2.destroyWindow(win_name)
    voice_store.save()
    if was_running or mapper.settings["voice_click"]:
      voice_engine.start()
    cnt = voice_store.calibrated_count()
    set_status(f"Kalibracja głosu zapisana ({cnt} próbek)", 2.2)
    speak_feedback(f"Zapisano profil głosowy. Liczba próbek: {cnt}")


def run_calibration_wizard():
  global last_timestamp, curr_x, curr_y, last_placed_x, last_placed_y, tracking_mode, pending_recenter

  win_name = "Kalibracja"
  cv2.namedWindow(win_name, cv2.WND_PROP_FULLSCREEN)
  cv2.setWindowProperty(
      win_name, cv2.WND_PROP_FULLSCREEN, cv2.WINDOW_FULLSCREEN
  )

  selected_target = None
  valid_saved = [k for k in ("EYE", "NOSE", "FACE") if k in mapper.profiles]

  while cap.isOpened() and selected_target is None:
    success, _ = cap.read()
    if not success:
      break

    img, draw = render_pil_canvas(screen_w, screen_h)
    cx, cy = screen_w // 2, screen_h // 2

    draw.rounded_rectangle(
        [cx - 420, cy - 235, cx + 420, cy + 225],
        radius=18,
        fill=(20, 25, 36),
        outline=(55, 70, 95),
        width=2,
    )
    draw.text(
        (cx - 370, cy - 205),
        "KROK 1/2 — WYBIERZ TRYB ŚLEDZENIA DO KALIBRACJI",
        font=FONT_TITLE,
        fill=(0, 225, 255),
    )

    items = [
        ("[1]  OCZY", "Precyzyjne sterowanie samym ruchem tęczówek", (50, 230, 140)),
        ("[2]  NOS", "Stabilne celowanie czubkiem nosa", (235, 240, 250)),
        ("[3]  TWARZ", "Płynne śledzenie 3D całej twarzy ze stabilizacją", (0, 215, 255)),
    ]
    for i, (t1, t2, col) in enumerate(items):
      y0 = cy - 145 + i * 68
      draw.rounded_rectangle(
          [cx - 370, y0, cx + 370, y0 + 54],
          radius=10,
          fill=(28, 35, 50),
          outline=(58, 72, 98),
      )
      draw.text((cx - 350, y0 + 8), t1, font=FONT_BOLD, fill=col)
      draw.text((cx - 350, y0 + 30), t2, font=FONT_SMALL, fill=(160, 175, 195))

    if valid_saved:
      saved_str = ", ".join(MODE_NAMES[k] for k in valid_saved)
      draw.rounded_rectangle(
          [cx - 370, cy + 72, cx + 370, cy + 114],
          radius=10,
          fill=(24, 42, 62),
          outline=(60, 140, 210),
      )
      draw.text(
          (cx - 350, cy + 84),
          f"[4]  Wczytaj zapisany profil ({saved_str})",
          font=FONT_BOLD,
          fill=(110, 200, 255),
      )

    draw.text(
        (cx - 370, cy + 165),
        "Naciśnij klawisz 1–4 na klawiaturze  |  [ESC] Pomiń kalibrację",
        font=FONT_SMALL,
        fill=(140, 150, 170),
    )

    cv2.imshow(win_name, cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR))
    key = cv2.waitKey(1) & 0xFF

    if key == ord("1"):
      selected_target = "EYE"
    elif key == ord("2"):
      selected_target = "NOSE"
    elif key == ord("3"):
      selected_target = "FACE"
    elif key == ord("4") and valid_saved:
      candidate = valid_saved[0]
      tracking_mode = candidate
      mapper.activate_mode(candidate)
      gaze_filter.reset()
      face_stabilizer.reset()
      fixation_lock.reset()
      cv2.destroyWindow(win_name)
      speak_feedback(f"Wczytano zapisany profil {MODE_NAMES[candidate]}")
      return
    elif key == 27:
      cv2.destroyWindow(win_name)
      return

  tracking_mode = selected_target
  face_stabilizer.reset()
  fixation_lock.reset()

  selected_level = None
  auto_capture_mode = True
  levels = [
      "Poziom 1 — Ekspresowa (3 punkty)",
      "Poziom 2 — Bardzo krótka (5 punktów)",
      "Poziom 3 — Krótka (7 punktów)",
      "Poziom 4 — Średnia (9 punktów — siatka 3x3)",
      "Poziom 5 — Rozszerzona (12 punktów — siatka 4x3)",
      "Poziom 6 — Dokładna (15 punktów — siatka 5x3)",
      "Poziom 7 — Wysoka (16 punktów — siatka 4x4)",
      "Poziom 8 — Bardzo wysoka (20 punktów — siatka 5x4)",
      "Poziom 9 — Maksymalna (25 punktów — siatka 5x5)",
  ]

  while cap.isOpened() and selected_level is None:
    success, _ = cap.read()
    if not success:
      break

    img, draw = render_pil_canvas(screen_w, screen_h)
    cx, cy = screen_w // 2, screen_h // 2

    draw.rounded_rectangle(
        [cx - 430, cy - 280, cx + 430, cy + 280],
        radius=18,
        fill=(20, 25, 36),
        outline=(55, 70, 95),
        width=2,
    )
    draw.text(
        (cx - 380, cy - 250),
        f"KROK 2/2 — POZIOM KALIBRACJI (1–9)  |  TRYB: {MODE_NAMES[tracking_mode]}",
        font=FONT_TITLE,
        fill=(0, 225, 255),
    )

    for idx, desc in enumerate(levels):
      y0 = cy - 200 + idx * 42
      is_rec = idx in (3, 8)
      draw.rounded_rectangle(
          [cx - 380, y0, cx + 380, y0 + 34],
          radius=8,
          fill=(28, 35, 48),
      )
      col = (50, 230, 140) if is_rec else (235, 240, 250)
      draw.text((cx - 360, y0 + 7), f"[{idx + 1}]  {desc}", font=FONT_BODY, fill=col)

    auto_txt = (
        "AUTOMATYCZNA (patrz na kropkę przez 1s — bez klikania)"
        if auto_capture_mode
        else "RĘCZNA (zatwierdzanie klawiszem ENTER)"
    )
    auto_col = (50, 230, 140) if auto_capture_mode else (255, 190, 60)
    draw.text(
        (cx - 380, cy + 195),
        f"[A] Metoda zapisu: {auto_txt}",
        font=FONT_BOLD,
        fill=auto_col,
    )
    draw.text(
        (cx - 380, cy + 235),
        "Naciśnij klawisz 1–9 aby rozpocząć  |  [ESC] Anuluj",
        font=FONT_SMALL,
        fill=(140, 150, 170),
    )

    cv2.imshow(win_name, cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR))
    key = cv2.waitKey(1) & 0xFF

    if ord("1") <= key <= ord("9"):
      selected_level = key - ord("0")
    elif key in (ord("a"), ord("A")):
      auto_capture_mode = not auto_capture_mode
    elif key == 27:
      cv2.destroyWindow(win_name)
      return

  points = generate_calibration_points(selected_level)
  samples = {}
  recent_gaze = deque(maxlen=22)
  total = len(points)
  step = 0
  steady_since = None
  step_started_at = time.perf_counter()
  AUTO_HOLD_SECONDS = 0.95

  while step < total and cap.isOpened():
    success, frame = cap.read()
    if not success:
      break

    frame = cv2.flip(frame, 1)
    rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_frame)

    now = time.perf_counter()
    timestamp_ms = int(now * 1000)
    if timestamp_ms <= last_timestamp:
      timestamp_ms = last_timestamp + 1
    last_timestamp = timestamp_ms

    results = detector.detect_for_video(mp_image, timestamp_ms)
    target_ready = False
    is_steady = False

    if results.face_landmarks:
      data = extract_combined_gaze(results, results.face_landmarks[0])
      if data:
        target_ready = (
            True
            if tracking_mode in ("NOSE", "FACE")
            else (data["l_open"] > OPEN_THRESH and data["r_open"] > OPEN_THRESH)
        )
        if target_ready:
          recent_gaze.append((data["gaze_x"], data["gaze_y"]))
          if len(recent_gaze) >= 8:
            std_x = float(np.std([s[0] for s in list(recent_gaze)[-8:]]))
            std_y = float(np.std([s[1] for s in list(recent_gaze)[-8:]]))
            is_steady = std_x < 0.014 and std_y < 0.014

    auto_progress = 0.0
    if auto_capture_mode and (now - step_started_at) > 0.35:
      if target_ready and is_steady:
        if steady_since is None:
          steady_since = now
        auto_progress = min(1.0, (now - steady_since) / AUTO_HOLD_SECONDS)
      else:
        steady_since = None

    img, draw = render_pil_canvas(screen_w, screen_h)
    cx, cy = screen_w // 2, screen_h // 2

    for done_nx, done_ny in samples.keys():
      dx_p, dy_p = int(done_nx * screen_w), int(done_ny * screen_h)
      draw.ellipse(
          [dx_p - 5, dy_p - 5, dx_p + 5, dy_p + 5], fill=(45, 110, 75)
      )

    nx, ny, label = points[step]
    px, py = int(nx * screen_w), int(ny * screen_h)

    draw.rounded_rectangle(
        [cx - 340, cy - 75, cx + 340, cy + 75],
        radius=14,
        fill=(20, 25, 36),
        outline=(50, 62, 85),
    )
    if tracking_mode == "NOSE":
      action_hint = "Celuj nosem w kropkę"
    elif tracking_mode == "FACE":
      action_hint = "Skieruj twarz na kropkę"
    else:
      action_hint = "Patrz spokojnie na kropkę"

    draw.text(
        (cx - 310, cy - 55),
        f"Punkt {step + 1} z {total} ({label}) — {action_hint}",
        font=FONT_BOLD,
        fill=(240, 245, 255),
    )
    draw.text(
        (cx - 310, cy - 22),
        "ENTER: zatwierdź ręcznie  |  A: przełącz Auto/Ręczna  |  ESC: przerwij",
        font=FONT_SMALL,
        fill=(150, 165, 185),
    )

    if not target_ready:
      st_msg, st_col = "UWAGA: Ustaw twarz przed kamerą / otwórz oczy", (255, 85, 85)
    elif auto_capture_mode and auto_progress > 0.0:
      st_msg, st_col = f"Zapisywanie pomiaru... {int(auto_progress * 100)}%", (50, 230, 140)
    elif is_steady:
      st_msg, st_col = "Pomiar stabilny — naciśnij ENTER!", (50, 230, 140)
    else:
      st_msg, st_col = "Skup punkt na świecącym celowniku...", (0, 210, 255)

    draw.text((cx - 310, cy + 22), st_msg, font=FONT_BOLD, fill=st_col)

    ring_col = (50, 230, 140) if is_steady else (0, 190, 255)
    pulse = int(22 + 3 * math.sin(now * 6))
    draw.ellipse(
        [px - pulse, py - pulse, px + pulse, py + pulse],
        outline=ring_col,
        width=3,
    )
    draw.ellipse([px - 7, py - 7, px + 7, py + 7], fill=(255, 255, 255))

    if auto_capture_mode and auto_progress > 0.0:
      draw.pieslice(
          [px - 32, py - 32, px + 32, py + 32],
          start=-90,
          end=-90 + int(360 * auto_progress),
          outline=(50, 230, 140),
          width=4,
      )

    cv2.imshow(win_name, cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR))
    key = cv2.waitKey(1) & 0xFF

    if key == 27:
      break
    elif key in (ord("a"), ord("A")):
      auto_capture_mode = not auto_capture_mode
      steady_since = None

    manual_confirm = key in (13, 10, 32) and len(recent_gaze) >= 6
    auto_confirm = (
        auto_capture_mode and auto_progress >= 1.0 and len(recent_gaze) >= 8
    )

    if manual_confirm or auto_confirm:
      latest = list(recent_gaze)[-12:]
      xs_sorted = sorted(s[0] for s in latest)
      ys_sorted = sorted(s[1] for s in latest)
      trim = max(1, len(xs_sorted) // 5)
      clean_x = float(np.median(xs_sorted[trim:-trim]))
      clean_y = float(np.median(ys_sorted[trim:-trim]))

      samples[(nx, ny)] = (clean_x, clean_y)
      recent_gaze.clear()
      steady_since = None
      step_started_at = time.perf_counter()
      play_beep(700 + min(step * 25, 600), 70)
      step += 1

  cv2.destroyWindow(win_name)

  if len(samples) == total:
    mapper.fit(samples, tracking_mode)
    gaze_filter.reset()
    face_stabilizer.reset()
    fixation_lock.reset()
    curr_x, curr_y = screen_w / 2.0, screen_h / 2.0
    last_placed_x, last_placed_y = curr_x, curr_y
    pyautogui.moveTo(int(curr_x), int(curr_y))
    speak_feedback("Kalibracja zakończona pomyślnie")
  else:
    if not mapper.activate_mode(tracking_mode):
      pending_recenter = True


def _is_hovered(rect):
  hx, hy = hover_pos
  return rect[0] <= hx <= rect[2] and rect[1] <= hy <= rect[3]


def _draw_toggle_row(draw, x1, y1, x2, label, is_on, key, has_reset=False):
  y2 = y1 + 32
  end_x = x2 - 70 if has_reset else x2
  row_rect = (x1, y1, end_x, y2)
  hov = _is_hovered(row_rect)

  bg_col = (29, 36, 51) if hov else (23, 29, 41)
  out_col = (55, 70, 96) if hov else (34, 42, 58)
  draw.rounded_rectangle(row_rect, radius=8, fill=bg_col, outline=out_col)

  sw_x1, sw_y1, sw_x2, sw_y2 = x1 + 10, y1 + 7, x1 + 48, y1 + 25
  sw_bg = (35, 195, 115) if is_on else (55, 65, 85)
  draw.rounded_rectangle([sw_x1, sw_y1, sw_x2, sw_y2], radius=9, fill=sw_bg)
  knob_x = sw_x2 - 15 if is_on else sw_x1 + 3
  draw.ellipse(
      [knob_x, sw_y1 + 2, knob_x + 13, sw_y1 + 15], fill=(255, 255, 255)
  )

  draw.text(
      (x1 + 58, y1 + 7),
      label,
      font=FONT_BODY,
      fill=(238, 244, 255) if is_on else (150, 165, 185),
  )

  ui_hitboxes.append({"rect": row_rect, "action": "toggle", "arg": key})

  if has_reset:
    rst_rect = (x2 - 64, y1, x2, y2)
    rst_hov = _is_hovered(rst_rect)
    draw.rounded_rectangle(
        rst_rect,
        radius=8,
        fill=(55, 66, 90) if rst_hov else (38, 46, 64),
        outline=(75, 90, 120) if rst_hov else (48, 58, 80),
    )
    draw.text(
        (rst_rect[0] + 14, y1 + 8),
        "Reset",
        font=FONT_SMALL,
        fill=(220, 230, 245),
    )
    ui_hitboxes.append(
        {"rect": rst_rect, "action": "reset_learn", "arg": None}
    )


def _draw_slider_row(draw, x1, y1, x2, key):
  s_def = SLIDER_DEFS[key]
  is_sel = key == selected_slider_key
  val = get_setting_val(key)
  val_str = s_def["fmt"].format(val)

  card_rect = (x1, y1, x2, y1 + 38)
  hov = _is_hovered(card_rect) or dragging_slider_key == key
  card_bg = (27, 34, 48) if (is_sel or hov) else (22, 28, 39)
  card_out = (0, 165, 220) if is_sel else ((55, 70, 96) if hov else (34, 42, 58))
  draw.rounded_rectangle(card_rect, radius=8, fill=card_bg, outline=card_out)

  lbl_col = (0, 225, 255) if is_sel else (215, 225, 240)
  prefix = "▸ " if is_sel else ""
  draw.text(
      (x1 + 10, y1 + 10), f"{prefix}{s_def['label']}", font=FONT_SMALL, fill=lbl_col
  )

  val_box = (x2 - 64, y1 + 7, x2 - 8, y1 + 31)
  draw.rounded_rectangle(val_box, radius=6, fill=(16, 21, 30))
  vw = draw.textlength(val_str, font=FONT_SMALL)
  draw.text(
      (int(val_box[0] + (56 - vw) / 2), y1 + 11),
      val_str,
      font=FONT_SMALL,
      fill=(0, 225, 255) if is_sel else (230, 238, 250),
  )

  bar_x1, bar_y1, bar_x2, bar_y2 = x1 + 195, y1 + 15, x2 - 74, y1 + 23
  draw.rounded_rectangle(
      [bar_x1, bar_y1, bar_x2, bar_y2], radius=4, fill=(38, 46, 64)
  )
  ratio = (val - s_def["min"]) / max(1e-5, s_def["max"] - s_def["min"])
  fill_x = int(bar_x1 + max(0.0, min(1.0, ratio)) * (bar_x2 - bar_x1))
  draw.rounded_rectangle(
      [bar_x1, bar_y1, fill_x, bar_y2], radius=4, fill=(0, 195, 245)
  )
  draw.ellipse(
      [fill_x - 7, y1 + 12, fill_x + 7, y1 + 26],
      fill=(255, 255, 255),
      outline=(0, 180, 235),
      width=2,
  )

  ui_hitboxes.append(
      {
          "rect": (bar_x1 - 10, y1, bar_x2 + 10, y1 + 38),
          "action": "slider",
          "arg": key,
      }
  )


def draw_modern_dashboard(
    cam_bgr,
    now,
    fps,
    is_fixating,
    is_anchor_locked,
    norm_gaze_x,
    norm_gaze_y,
    learn_flash,
    face_stability=1.0,
    face_data=None,
):
  global ui_hitboxes
  ui_hitboxes = []

  img = Image.new("RGB", (UI_W, UI_H), (11, 14, 20))
  draw = ImageDraw.Draw(img)

  # --- 1. GÓRNY PASEK NAGŁÓWKA ---
  draw.rectangle([0, 0, UI_W, 58], fill=(17, 22, 31))
  draw.line([0, 58, UI_W, 58], fill=(38, 47, 66), width=1)

  draw.ellipse(
      [20, 14, 48, 42], fill=(16, 36, 52), outline=(0, 215, 255), width=2
  )
  draw.ellipse([29, 23, 39, 33], fill=(0, 225, 255))
  draw.text(
      (58, 12),
      "VISION CURSOR AI",
      font=FONT_TITLE,
      fill=(244, 248, 255),
  )
  draw.text(
      (58, 35),
      "Studio Sterowania Wzrokiem, Nosem, Twarzą oraz Głosem",
      font=FONT_SMALL,
      fill=(135, 150, 175),
  )

  # Pigułka aktywnego trybu śledzenia
  mode_pill = (UI_W - 680, 14, UI_W - 555, 44)
  draw.rounded_rectangle(
      mode_pill, radius=15, fill=(22, 34, 50), outline=(0, 175, 225), width=1
  )
  m_badge_txt = f"TRYB: {MODE_NAMES[tracking_mode]}"
  mw = draw.textlength(m_badge_txt, font=FONT_SMALL)
  draw.text(
      (int(mode_pill[0] + (125 - mw) / 2), 21),
      m_badge_txt,
      font=FONT_SMALL,
      fill=(0, 225, 255),
  )

  # Przycisk Pełny Ekran / Okno [F]
  scr_pill = (UI_W - 546, 14, UI_W - 416, 44)
  scr_hov = _is_hovered(scr_pill)
  scr_fill = (
      (0, 125, 185)
      if is_fullscreen
      else ((36, 45, 64) if scr_hov else (25, 32, 46))
  )
  scr_out = (0, 210, 255) if is_fullscreen else (52, 66, 92)
  draw.rounded_rectangle(
      scr_pill, radius=15, fill=scr_fill, outline=scr_out, width=1
  )
  scr_txt = "OKNO [F]" if is_fullscreen else "PEŁNY EKRAN [F]"
  sw_txt = draw.textlength(scr_txt, font=FONT_TINY)
  draw.text(
      (int(scr_pill[0] + (130 - sw_txt) / 2), 22),
      scr_txt,
      font=FONT_TINY,
      fill=(255, 255, 255) if is_fullscreen else (200, 215, 238),
  )
  ui_hitboxes.append(
      {"rect": scr_pill, "action": "toggle_screen_mode", "arg": None}
  )

  # Pigułka FPS
  fps_pill = (UI_W - 407, 14, UI_W - 328, 44)
  draw.rounded_rectangle(
      fps_pill, radius=15, fill=(24, 30, 42), outline=(44, 54, 74), width=1
  )
  fps_txt = f"{int(fps)} FPS"
  fw = draw.textlength(fps_txt, font=FONT_SMALL)
  draw.text(
      (int(fps_pill[0] + (79 - fw) / 2), 21),
      fps_txt,
      font=FONT_SMALL,
      fill=(165, 180, 205),
  )

  # Pigułka Pauzy / Aktywności
  pause_pill = (UI_W - 318, 13, UI_W - 20, 45)
  if paused:
    badge_col, badge_txt = (205, 50, 62), "PAUZA  •  Ctrl + Alt + Spacja"
  else:
    badge_col, badge_txt = (32, 175, 105), "AKTYWNY  •  Ctrl + Alt + Spacja"
  draw.rounded_rectangle(pause_pill, radius=16, fill=badge_col)
  bw = draw.textlength(badge_txt, font=FONT_BOLD)
  draw.text(
      (int(pause_pill[0] + (298 - bw) / 2), 20),
      badge_txt,
      font=FONT_BOLD,
      fill=(255, 255, 255),
  )
  ui_hitboxes.append({"rect": pause_pill, "action": "pause", "arg": None})

  # --- 2. LEWY PANEL: PODGLĄD KAMERY + HUD + TELEMETRIA ---
  cam_x1, cam_y1, cam_w, cam_h = 20, 72, 660, 495
  cam_x2, cam_y2 = cam_x1 + cam_w, cam_y1 + cam_h

  if mapper.settings.get("privacy_mode", False):
    draw.rounded_rectangle(
        [cam_x1, cam_y1, cam_x2, cam_y2],
        radius=12,
        fill=(14, 19, 28),
        outline=(45, 56, 78),
        width=2,
    )
    for gx_line in range(cam_x1 + 60, cam_x2, 60):
      draw.line(
          [gx_line, cam_y1 + 10, gx_line, cam_y2 - 10],
          fill=(22, 29, 42),
          width=1,
      )
    for gy_line in range(cam_y1 + 60, cam_y2, 60):
      draw.line(
          [cam_x1 + 10, gy_line, cam_x2 - 10, gy_line],
          fill=(22, 29, 42),
          width=1,
      )
    if face_data and "oval_pts" in face_data:
      poly = [
          (int(cam_x1 + px * cam_w), int(cam_y1 + py * cam_h))
          for px, py in face_data["oval_pts"]
      ]
      draw.polygon(poly, outline=(0, 195, 245))
      fcx = int(cam_x1 + face_data["face_center"][0] * cam_w)
      fcy = int(cam_y1 + face_data["face_center"][1] * cam_h)
      draw.ellipse(
          [fcx - 6, fcy - 6, fcx + 6, fcy + 6], fill=(50, 230, 140)
      )
    priv_msg = "TRYB PRYWATNOŚCI KAMERY [H] — Podgląd wideo ukryty"
    pmw = draw.textlength(priv_msg, font=FONT_SMALL)
    draw.text(
        (int(cam_x1 + (cam_w - pmw) / 2), cam_y1 + cam_h // 2 - 8),
        priv_msg,
        font=FONT_SMALL,
        fill=(120, 145, 175),
    )
  else:
    cam_rgb = cv2.cvtColor(cam_bgr, cv2.COLOR_BGR2RGB)
    cam_pil = Image.fromarray(cam_rgb).resize((cam_w, cam_h))
    img.paste(cam_pil, (cam_x1, cam_y1))
    draw.rounded_rectangle(
        [cam_x1 - 1, cam_y1 - 1, cam_x2 + 1, cam_y2 + 1],
        radius=12,
        outline=(45, 56, 78),
        width=2,
    )

  hud_bg = (14, 18, 27)
  draw.rounded_rectangle(
      [cam_x1 + 14, cam_y1 + 14, cam_x1 + 310, cam_y1 + 46],
      radius=8,
      fill=hud_bg,
      outline=(45, 58, 82),
  )
  if is_anchor_locked:
    fix_dot_col = (50, 235, 145)
    fix_hud_txt = "KOTWICA AKTYWNA (0 DRGAŃ)"
  elif is_fixating:
    fix_dot_col = (120, 230, 180)
    fix_hud_txt = "FIKSACJA NA CELU"
  else:
    fix_dot_col = (0, 210, 255)
    fix_hud_txt = f"ŚLEDZENIE: {MODE_NAMES[tracking_mode]}"

  draw.ellipse(
      [cam_x1 + 24, cam_y1 + 25, cam_x1 + 33, cam_y1 + 34], fill=fix_dot_col
  )
  draw.text(
      (cam_x1 + 41, cam_y1 + 22), fix_hud_txt, font=FONT_SMALL, fill=fix_dot_col
  )

  if tracking_mode == "FACE":
    stab_pct = int(max(0, min(100, face_stability * 100)))
    sb_x1, sb_y1 = cam_x1 + 14, cam_y1 + 54
    draw.rounded_rectangle(
        [sb_x1, sb_y1, sb_x1 + 215, sb_y1 + 26],
        radius=7,
        fill=hud_bg,
        outline=(40, 52, 74),
    )
    draw.text(
        (sb_x1 + 10, sb_y1 + 6),
        f"Stabilność 3D: {stab_pct}%",
        font=FONT_TINY,
        fill=(180, 200, 225),
    )
    bar_s1, bar_s2 = sb_x1 + 124, sb_x1 + 202
    draw.rounded_rectangle(
        [bar_s1, sb_y1 + 9, bar_s2, sb_y1 + 17], radius=4, fill=(35, 44, 60)
    )
    fill_s = int(bar_s1 + (bar_s2 - bar_s1) * (stab_pct / 100.0))
    s_col = (50, 230, 140) if stab_pct >= 75 else (0, 205, 245)
    draw.rounded_rectangle(
        [bar_s1, sb_y1 + 9, fill_s, sb_y1 + 17], radius=4, fill=s_col
    )

  # Mini-radar ekranu (prawy dolny róg kamery)
  rad_w, rad_h = 152, 88
  rx1, ry1 = cam_x2 - rad_w - 14, cam_y2 - rad_h - 14
  rx2, ry2 = cam_x2 - 14, cam_y2 - 14
  draw.rounded_rectangle(
      [rx1, ry1, rx2, ry2],
      radius=8,
      fill=(14, 18, 27),
      outline=(0, 195, 245),
      width=1,
  )
  draw.line(
      [(rx1 + rx2) // 2, ry1, (rx1 + rx2) // 2, ry2], fill=(35, 45, 62), width=1
  )
  draw.line(
      [rx1, (ry1 + ry2) // 2, rx2, (ry1 + ry2) // 2], fill=(35, 45, 62), width=1
  )
  gx_p = int(rx1 + max(0.0, min(1.0, norm_gaze_x)) * rad_w)
  gy_p = int(ry1 + max(0.0, min(1.0, norm_gaze_y)) * rad_h)
  dot_c = (50, 230, 140) if is_anchor_locked else (0, 215, 255)
  draw.ellipse(
      [gx_p - 9, gy_p - 9, gx_p + 9, gy_p + 9], outline=dot_c, width=1
  )
  draw.ellipse([gx_p - 4, gy_p - 4, gx_p + 4, gy_p + 4], fill=dot_c)

  if mapper.settings["dwell_click"] and dwell_progress > 0.0:
    draw.pieslice(
        [gx_p - 13, gy_p - 13, gx_p + 13, gy_p + 13],
        start=-90,
        end=-90 + int(360 * dwell_progress),
        outline=(255, 210, 60),
        width=2,
    )

  if now < status_until:
    toast_rect = [cam_x1 + 14, cam_y2 - 48, rx1 - 12, cam_y2 - 14]
    draw.rounded_rectangle(
        toast_rect,
        radius=8,
        fill=(16, 22, 34),
        outline=(0, 200, 245),
        width=1,
    )
    draw.rounded_rectangle(
        [toast_rect[0], toast_rect[1], toast_rect[0] + 5, toast_rect[3]],
        radius=3,
        fill=(0, 215, 255),
    )
    draw.text(
        (toast_rect[0] + 14, toast_rect[1] + 9),
        status_text,
        font=FONT_BOLD,
        fill=(235, 248, 255),
    )

  # --- KARTY TELEMETRII POD KAMERĄ (3 KOLUMNY) ---
  tel_y1, tel_y2 = 580, 694
  card_gap = 10
  card_w = (cam_w - 2 * card_gap) // 3

  c1_x1 = cam_x1
  draw.rounded_rectangle(
      [c1_x1, tel_y1, c1_x1 + card_w, tel_y2],
      radius=12,
      fill=(18, 23, 33),
      outline=(36, 45, 63),
  )
  draw.text(
      (c1_x1 + 14, tel_y1 + 12),
      "ŚLEDZENIE I KURSOR",
      font=FONT_SEC,
      fill=(130, 145, 172),
  )
  if is_anchor_locked:
    st_label, st_c = "KOTWICA (0 DRGAŃ)", (50, 230, 140)
  elif is_fixating:
    st_label, st_c = "FIKSACJA", (120, 230, 180)
  else:
    st_label, st_c = "AKTYWNY RUCH", (0, 215, 255)
  draw.text((c1_x1 + 14, tel_y1 + 34), st_label, font=FONT_BOLD, fill=st_c)
  draw.text(
      (c1_x1 + 14, tel_y1 + 60),
      f"Tryb: {MODE_NAMES[tracking_mode]}  •  {'Pełny ekran' if is_fullscreen else 'Okno'}",
      font=FONT_SMALL,
      fill=(195, 208, 228),
  )
  draw.text(
      (c1_x1 + 14, tel_y1 + 82),
      f"Martwa strefa: {int(mapper.settings['deadzone'])} px",
      font=FONT_TINY,
      fill=(135, 150, 175),
  )

  c2_x1 = c1_x1 + card_w + card_gap
  draw.rounded_rectangle(
      [c2_x1, tel_y1, c2_x1 + card_w, tel_y2],
      radius=12,
      fill=(18, 23, 33),
      outline=(36, 45, 63),
  )
  draw.text(
      (c2_x1 + 14, tel_y1 + 12),
      "MIKROFON I GŁOS",
      font=FONT_SEC,
      fill=(130, 145, 172),
  )
  mic_str = (
      voice_engine.status
      if mapper.settings["voice_click"]
      else "WYŁĄCZONY"
  )
  if "UŚPIONY" in mic_str or "PISANIE" in mic_str:
    mic_col = (255, 195, 60)
  elif "AKTYWNY" in mic_str:
    mic_col = (50, 230, 140)
  elif "BŁĄD" in mic_str or "BRAK" in mic_str:
    mic_col = (255, 95, 95)
  else:
    mic_col = (165, 180, 205)

  short_mic = mic_str.split("(")[0].strip()
  draw.text((c2_x1 + 14, tel_y1 + 34), short_mic, font=FONT_BOLD, fill=mic_col)
  enabled_cmds_cnt = len(VOICE_COMMANDS_DEF) - len(
      voice_store.disabled_commands
  )
  cal_v_cnt = voice_store.calibrated_count()
  draw.text(
      (c2_x1 + 14, tel_y1 + 60),
      f"Komendy: {enabled_cmds_cnt}/{len(VOICE_COMMANDS_DEF)}  •  Próbki: {cal_v_cnt}",
      font=FONT_SMALL,
      fill=(195, 208, 228),
  )
  tts_str = "WŁ." if mapper.settings.get("tts_enabled", True) else "WYŁ."
  draw.text(
      (c2_x1 + 14, tel_y1 + 82),
      f"Lektor: {tts_str}  •  Hasło: „Słuchaj”",
      font=FONT_TINY,
      fill=(135, 150, 175),
  )

  c3_x1 = c2_x1 + card_w + card_gap
  draw.rounded_rectangle(
      [c3_x1, tel_y1, cam_x2, tel_y2],
      radius=12,
      fill=(18, 23, 33),
      outline=(50, 220, 140) if learn_flash else (36, 45, 63),
  )
  draw.text(
      (c3_x1 + 14, tel_y1 + 12),
      "PAMIĘĆ AI I SKRÓTY",
      font=FONT_SEC,
      fill=(130, 145, 172),
  )
  learned_cnt = len(mapper.learned_samples)
  draw.text(
      (c3_x1 + 14, tel_y1 + 34),
      f"Próbki AI: {learned_cnt} / 70",
      font=FONT_BOLD,
      fill=(50, 230, 140) if learn_flash else (225, 235, 250),
  )
  ai_b1, ai_b2 = c3_x1 + 14, cam_x2 - 14
  draw.rounded_rectangle(
      [ai_b1, tel_y1 + 60, ai_b2, tel_y1 + 68], radius=4, fill=(34, 42, 58)
  )
  ai_fill = int(ai_b1 + (ai_b2 - ai_b1) * min(1.0, learned_cnt / 70.0))
  draw.rounded_rectangle(
      [ai_b1, tel_y1 + 60, ai_fill, tel_y1 + 68],
      radius=4,
      fill=(0, 195, 245),
  )
  draw.text(
      (c3_x1 + 14, tel_y1 + 80),
      "[1-5] Zakładki  [F] Ekran  [C] Centruj",
      font=FONT_TINY,
      fill=(135, 150, 175),
  )

  # --- 3. PRAWY PANEL: STUDIO STEROWANIA (5 ZAKŁADEK) ---
  px1, py1, px2, py2 = 700, 72, 1200, 694
  draw.rounded_rectangle(
      [px1, py1, px2, py2],
      radius=14,
      fill=(18, 23, 33),
      outline=(38, 47, 66),
      width=1,
  )

  tab_area_x1, tab_area_y1 = px1 + 14, py1 + 14
  tab_gap = 5
  tab_w = (px2 - px1 - 28 - (len(TABS) - 1) * tab_gap) // len(TABS)
  for i, (t_id, t_lbl) in enumerate(TABS):
    tx1 = tab_area_x1 + i * (tab_w + tab_gap)
    ty1 = tab_area_y1
    tx2 = tx1 + tab_w
    ty2 = ty1 + 36
    t_rect = (tx1, ty1, tx2, ty2)
    is_act = active_tab == t_id
    hov = _is_hovered(t_rect)
    bg_c = (0, 145, 210) if is_act else ((34, 43, 60) if hov else (25, 31, 44))
    fg_c = (255, 255, 255) if is_act else (175, 190, 212)
    draw.rounded_rectangle(t_rect, radius=8, fill=bg_c)
    if is_act:
      draw.rounded_rectangle(
          [tx1 + 12, ty2 - 3, tx2 - 12, ty2], radius=2, fill=(140, 240, 255)
      )
    tw = draw.textlength(t_lbl, font=FONT_TINY)
    draw.text(
        (int(tx1 + (tab_w - tw) / 2), ty1 + 11),
        t_lbl,
        font=FONT_TINY,
        fill=fg_c,
    )
    ui_hitboxes.append({"rect": t_rect, "action": "tab", "arg": t_id})

  draw.line([px1 + 14, py1 + 60, px2 - 14, py1 + 60], fill=(36, 45, 63), width=1)

  cx1 = px1 + 16
  cx2 = px2 - 16
  cur_y = py1 + 72

  if active_tab == "TRACKING":
    draw.text(
        (cx1, cur_y),
        "WYBÓR TRYBU ŚLEDZENIA (3 TRYBY)",
        font=FONT_SEC,
        fill=(130, 145, 172),
    )
    cur_y += 22
    modes = [
        ("EYE", "OCZY", "Ruch tęczówek"),
        ("NOSE", "NOS", "Czubek nosa"),
        ("FACE", "TWARZ", "Stabilizacja 3D"),
    ]
    pill_gap = 8
    pill_w = (cx2 - cx1 - 2 * pill_gap) // 3
    for i, (m_key, m_lbl, m_sub) in enumerate(modes):
      bx1 = cx1 + i * (pill_w + pill_gap)
      bx2 = bx1 + pill_w
      by2 = cur_y + 54
      m_rect = (bx1, cur_y, bx2, by2)
      is_act = tracking_mode == m_key
      hov = _is_hovered(m_rect)
      fill_c = (
          (0, 135, 200)
          if is_act
          else ((33, 42, 58) if hov else (24, 30, 43))
      )
      out_c = (
          (0, 220, 255)
          if is_act
          else ((58, 74, 102) if hov else (36, 45, 63))
      )
      draw.rounded_rectangle(
          m_rect, radius=10, fill=fill_c, outline=out_c, width=2 if is_act else 1
      )

      tw = draw.textlength(m_lbl, font=FONT_BOLD)
      draw.text(
          (int(bx1 + (pill_w - tw) / 2), cur_y + 9),
          m_lbl,
          font=FONT_BOLD,
          fill=(255, 255, 255) if is_act else (210, 220, 238),
      )
      sw = draw.textlength(m_sub, font=FONT_TINY)
      draw.text(
          (int(bx1 + (pill_w - sw) / 2), cur_y + 30),
          m_sub,
          font=FONT_TINY,
          fill=(215, 245, 255) if is_act else (130, 145, 170),
      )
      ui_hitboxes.append({"rect": m_rect, "action": "mode", "arg": m_key})

    cur_y += 66
    prof_ok = tracking_mode in mapper.profiles
    prof_txt = (
        f"Profil [{MODE_NAMES[tracking_mode]}]: SKALIBROWANY I GOTOWY"
        if prof_ok
        else f"Profil [{MODE_NAMES[tracking_mode]}]: DOMYŚLNY (Użyj K lub C)"
    )
    prof_col = (50, 230, 140) if prof_ok else (255, 195, 70)
    draw.rounded_rectangle(
        [cx1, cur_y, cx2, cur_y + 34],
        radius=8,
        fill=(22, 28, 40),
        outline=(36, 45, 63),
    )
    draw.ellipse(
        [cx1 + 12, cur_y + 13, cx1 + 20, cur_y + 21], fill=prof_col
    )
    draw.text((cx1 + 28, cur_y + 9), prof_txt, font=FONT_SMALL, fill=prof_col)

    cur_y += 48
    draw.text(
        (cx1, cur_y),
        "CZUŁOŚĆ I STABILIZACJA KURSORA",
        font=FONT_SEC,
        fill=(130, 145, 172),
    )
    cur_y += 22
    for s_key in TAB_SLIDERS["TRACKING"]:
      _draw_slider_row(draw, cx1, cur_y, cx2, s_key)
      cur_y += 46

  elif active_tab == "CLICKS":
    draw.text(
        (cx1, cur_y),
        "AUTOMATYCZNE KLIKANIE I UCZENIE AI",
        font=FONT_SEC,
        fill=(130, 145, 172),
    )
    cur_y += 22
    click_toggles = [
        ("wink_click", "Klikanie Mrugnięciem (Lewe / Prawe oko)", False),
        ("dwell_click", "Klikanie Wzrokiem (Dwell Click)", False),
        ("edge_scroll", "Auto-Przewijanie (Góra / Dół ekranu)", False),
        ("auto_learn", "Auto-Uczenie AI (z kliknięć myszą)", True),
    ]
    for t_key, t_lbl, has_rst in click_toggles:
      _draw_toggle_row(
          draw, cx1, cur_y, cx2, t_lbl, bool(mapper.settings[t_key]), t_key, has_rst
      )
      cur_y += 38

    cur_y += 12
    draw.text(
        (cx1, cur_y),
        "PARAMETRY CZASOWE I PROGI",
        font=FONT_SEC,
        fill=(130, 145, 172),
    )
    cur_y += 22
    for s_key in TAB_SLIDERS["CLICKS"]:
      _draw_slider_row(draw, cx1, cur_y, cx2, s_key)
      cur_y += 46

  elif active_tab == "AUDIO":
    draw.text(
        (cx1, cur_y),
        "STEROWANIE GŁOSEM I POWIADOMIENIA AUDIO",
        font=FONT_SEC,
        fill=(130, 145, 172),
    )
    cur_y += 22
    audio_toggles = [
        ("voice_click", "Sterowanie Głosem (Komendy i Dyktowanie)", False),
        ("tts_enabled", "Lektor Głosowy (Mówi co robi)", False),
        ("beep_enabled", "Dźwięki Systemowe (Beep)", False),
        ("tts_clicks", "Lektor: Czytaj też kliknięcia myszy", False),
    ]
    for t_key, t_lbl, _ in audio_toggles:
      _draw_toggle_row(
          draw, cx1, cur_y, cx2, t_lbl, bool(mapper.settings[t_key]), t_key, False
      )
      cur_y += 38

    cur_y += 10
    draw.text(
        (cx1, cur_y),
        "USTAWIENIA MIKROFONU I LEKTORA",
        font=FONT_SEC,
        fill=(130, 145, 172),
    )
    cur_y += 22
    for s_key in TAB_SLIDERS["AUDIO"]:
      _draw_slider_row(draw, cx1, cur_y, cx2, s_key)
      cur_y += 45

    cur_y += 6
    btn_gap = 10
    half_w = (cx2 - cx1 - btn_gap) // 2
    tb_rect = (cx1, cur_y, cx1 + half_w, cur_y + 38)
    tb_hov = _is_hovered(tb_rect)
    draw.rounded_rectangle(
        tb_rect,
        radius=8,
        fill=(52, 75, 110) if tb_hov else (38, 56, 84),
        outline=(80, 110, 155),
    )
    t_txt = "Testuj głos lektora"
    ttw = draw.textlength(t_txt, font=FONT_BOLD)
    draw.text(
        (int(tb_rect[0] + (half_w - ttw) / 2), cur_y + 11),
        t_txt,
        font=FONT_BOLD,
        fill=(242, 248, 255),
    )
    ui_hitboxes.append({"rect": tb_rect, "action": "test_tts", "arg": None})

    gb_rect = (cx1 + half_w + btn_gap, cur_y, cx2, cur_y + 38)
    gb_hov = _is_hovered(gb_rect)
    draw.rounded_rectangle(
        gb_rect,
        radius=8,
        fill=(130, 88, 220) if gb_hov else (110, 72, 195),
    )
    g_txt = "Nagraj próbki głosu (G)"
    gtw = draw.textlength(g_txt, font=FONT_BOLD)
    draw.text(
        (int(gb_rect[0] + (half_w - gtw) / 2), cur_y + 11),
        g_txt,
        font=FONT_BOLD,
        fill=(255, 255, 255),
    )
    ui_hitboxes.append(
        {"rect": gb_rect, "action": "voice_calibrate", "arg": None}
    )

  elif active_tab == "COMMANDS":
    draw.text(
        (cx1, cur_y),
        "KLIKNIJ KOMENDĘ ABY WŁĄCZYĆ / WYŁĄCZYĆ",
        font=FONT_SEC,
        fill=(130, 145, 172),
    )
    if voice_store.disabled_commands:
      ea_rect = (cx2 - 116, cur_y - 3, cx2, cur_y + 18)
      ea_hov = _is_hovered(ea_rect)
      draw.rounded_rectangle(
          ea_rect,
          radius=6,
          fill=(52, 68, 96) if ea_hov else (38, 50, 72),
      )
      draw.text(
          (ea_rect[0] + 12, ea_rect[1] + 4),
          "Włącz wszystkie",
          font=FONT_TINY,
          fill=(140, 225, 255),
      )
      ui_hitboxes.append(
          {"rect": ea_rect, "action": "enable_all_cmds", "arg": None}
      )

    cur_y += 20
    col_w = (cx2 - cx1 - 8) // 2
    row_h = 34
    for idx, c_def in enumerate(VOICE_COMMANDS_DEF):
      col_i = idx % 2
      row_i = idx // 2
      bx1 = cx1 + col_i * (col_w + 8)
      by1 = cur_y + row_i * row_h
      bx2 = bx1 + col_w
      by2 = by1 + row_h - 3
      c_rect = (bx1, by1, bx2, by2)

      cid = c_def["id"]
      is_en = voice_store.is_command_enabled(cid)
      hov = _is_hovered(c_rect)
      card_bg = (
          ((32, 41, 58) if hov else (25, 32, 46))
          if is_en
          else ((24, 29, 40) if hov else (19, 23, 32))
      )
      card_out = (
          ((60, 78, 108) if hov else (38, 49, 70))
          if is_en
          else (28, 33, 44)
      )
      draw.rounded_rectangle(
          c_rect, radius=7, fill=card_bg, outline=card_out
      )

      has_s = voice_store.has_sample(cid)
      if not is_en:
        dot_col = (65, 72, 88)
      elif has_s:
        dot_col = (50, 230, 140)
      else:
        dot_col = (0, 200, 245)
      draw.ellipse([bx1 + 8, by1 + 11, bx1 + 15, by1 + 18], fill=dot_col)

      prompt_col = (240, 246, 255) if is_en else (105, 115, 135)
      desc_col = (145, 160, 185) if is_en else (80, 90, 108)
      draw.text(
          (bx1 + 21, by1 + 2),
          f"„{c_def['prompt']}”",
          font=FONT_SMALL,
          fill=prompt_col,
      )
      draw.text(
          (bx1 + 21, by1 + 16),
          c_def["desc"],
          font=FONT_TINY,
          fill=desc_col,
      )

      pill_x1, pill_y1, pill_x2, pill_y2 = bx2 - 42, by1 + 6, bx2 - 6, by1 + 24
      pill_bg = (32, 180, 108) if is_en else (52, 60, 76)
      pill_txt = "WŁ" if is_en else "WYŁ"
      pill_fg = (255, 255, 255) if is_en else (160, 170, 185)
      draw.rounded_rectangle(
          [pill_x1, pill_y1, pill_x2, pill_y2], radius=5, fill=pill_bg
      )
      ptw = draw.textlength(pill_txt, font=FONT_BADGE)
      draw.text(
          (int(pill_x1 + (36 - ptw) / 2), pill_y1 + 3),
          pill_txt,
          font=FONT_BADGE,
          fill=pill_fg,
      )

      ui_hitboxes.append(
          {"rect": c_rect, "action": "toggle_cmd", "arg": cid}
      )

  elif active_tab == "SETTINGS":
    draw.text(
        (cx1, cur_y),
        "TRYB WYŚWIETLANIA OKNA (SKRÓT: F)",
        font=FONT_SEC,
        fill=(130, 145, 172),
    )
    cur_y += 20
    scr_gap = 10
    scr_w = (cx2 - cx1 - scr_gap) // 2
    scr_modes = [
        (False, "TRYB OKIENKOWY", f"Okno {UI_W}×{UI_H}"),
        (True, "PEŁNY EKRAN", f"Pełny ekran {screen_w}×{screen_h}"),
    ]
    for i, (fs_val, s_lbl, s_sub) in enumerate(scr_modes):
      sx1 = cx1 + i * (scr_w + scr_gap)
      sx2 = sx1 + scr_w
      sy2 = cur_y + 46
      s_rect = (sx1, cur_y, sx2, sy2)
      is_act = is_fullscreen == fs_val
      hov = _is_hovered(s_rect)
      fill_c = (
          (0, 135, 200)
          if is_act
          else ((33, 42, 58) if hov else (24, 30, 43))
      )
      out_c = (
          (0, 220, 255)
          if is_act
          else ((58, 74, 102) if hov else (36, 45, 63))
      )
      draw.rounded_rectangle(
          s_rect, radius=9, fill=fill_c, outline=out_c, width=2 if is_act else 1
      )
      tw = draw.textlength(s_lbl, font=FONT_BOLD)
      draw.text(
          (int(sx1 + (scr_w - tw) / 2), cur_y + 6),
          s_lbl,
          font=FONT_BOLD,
          fill=(255, 255, 255) if is_act else (210, 220, 238),
      )
      sw = draw.textlength(s_sub, font=FONT_TINY)
      draw.text(
          (int(sx1 + (scr_w - sw) / 2), cur_y + 26),
          s_sub,
          font=FONT_TINY,
          fill=(215, 245, 255) if is_act else (130, 145, 170),
      )
      ui_hitboxes.append(
          {"rect": s_rect, "action": "set_screen_mode", "arg": fs_val}
      )

    cur_y += 56
    draw.text(
        (cx1, cur_y),
        "DODATKOWE OPCJE I OCHRONA",
        font=FONT_SEC,
        fill=(130, 145, 172),
    )
    cur_y += 20
    extra_toggles = [
        ("privacy_mode", "Tryb Prywatności Kamery (Ukryj obraz wideo [H])"),
        ("auto_pause_no_face", "Auto-Pauza przy Braku Twarzy (> 1.5 s)"),
        ("safe_edges", "Ochrona Krawędzi Ekranu (Blokada narożników)"),
        ("invert_x", "Odwrócenie Osi Poziomej (Lustro X)"),
        ("click_sound", "Dźwięk Potwierdzenia Kliknięcia"),
    ]
    for t_key, t_lbl in extra_toggles:
      _draw_toggle_row(
          draw, cx1, cur_y, cx2, t_lbl, bool(mapper.settings.get(t_key, False)), t_key, False
      )
      cur_y += 36

    cur_y += 6
    draw.text(
        (cx1, cur_y),
        "DOSTROJENIE KOTWICY I MARGINESU",
        font=FONT_SEC,
        fill=(130, 145, 172),
    )
    cur_y += 20
    for s_key in TAB_SLIDERS["SETTINGS"]:
      _draw_slider_row(draw, cx1, cur_y, cx2, s_key)
      cur_y += 42

    cur_y += 4
    b_gap = 10
    hw = (cx2 - cx1 - b_gap) // 2
    bk_rect = (cx1, cur_y, cx1 + hw, cur_y + 34)
    bk_hov = _is_hovered(bk_rect)
    draw.rounded_rectangle(
        bk_rect,
        radius=8,
        fill=(44, 68, 102) if bk_hov else (32, 50, 76),
        outline=(70, 100, 145),
    )
    bk_txt = "Kopia zapasowa profilu"
    bkw = draw.textlength(bk_txt, font=FONT_SMALL)
    draw.text(
        (int(bk_rect[0] + (hw - bkw) / 2), cur_y + 9),
        bk_txt,
        font=FONT_SMALL,
        fill=(235, 245, 255),
    )
    ui_hitboxes.append(
        {"rect": bk_rect, "action": "backup_profile", "arg": None}
    )

    fr_rect = (cx1 + hw + b_gap, cur_y, cx2, cur_y + 34)
    fr_hov = _is_hovered(fr_rect)
    draw.rounded_rectangle(
        fr_rect,
        radius=8,
        fill=(110, 44, 54) if fr_hov else (82, 34, 42),
        outline=(155, 65, 78),
    )
    fr_txt = "Ustawienia fabryczne"
    frw = draw.textlength(fr_txt, font=FONT_SMALL)
    draw.text(
        (int(fr_rect[0] + (hw - frw) / 2), cur_y + 9),
        fr_txt,
        font=FONT_SMALL,
        fill=(255, 230, 235),
    )
    ui_hitboxes.append(
        {"rect": fr_rect, "action": "factory_reset", "arg": None}
    )

  # --- DOLNY DOK PRZYCISKÓW AKCJI ---
  draw.line([px1 + 14, py2 - 60, px2 - 14, py2 - 60], fill=(36, 45, 63), width=1)
  dock_y1, dock_y2 = py2 - 50, py2 - 12
  dock_gap = 7
  avail_w = px2 - px1 - 28 - 3 * dock_gap
  w1 = int(avail_w * 0.28)
  w2 = int(avail_w * 0.27)
  w3 = int(avail_w * 0.23)
  w4 = avail_w - (w1 + w2 + w3)

  btns = [
      (px1 + 14, w1, "KAL. TWARZY (K)", (0, 145, 215), (0, 168, 240), "calibrate"),
      (px1 + 14 + w1 + dock_gap, w2, "KAL. GŁOSU (G)", (120, 80, 210), (140, 98, 232), "voice_calibrate"),
      (px1 + 14 + w1 + w2 + 2 * dock_gap, w3, "CENTRUJ (C)", (40, 50, 70), (54, 67, 92), "recenter"),
      (
          px1 + 14 + w1 + w2 + w3 + 3 * dock_gap,
          w4,
          "WZNÓW" if paused else "PAUZA",
          (32, 175, 105) if paused else (195, 52, 62),
          (42, 198, 120) if paused else (218, 66, 76),
          "pause",
      ),
  ]
  for bx1, bw_i, b_txt, b_col, b_hov_col, b_act in btns:
    b_rect = (bx1, dock_y1, bx1 + bw_i, dock_y2)
    hov = _is_hovered(b_rect)
    draw.rounded_rectangle(
        b_rect, radius=9, fill=b_hov_col if hov else b_col
    )
    tw = draw.textlength(b_txt, font=FONT_SMALL)
    tx = int(bx1 + (bw_i - tw) / 2)
    draw.text((tx, dock_y1 + 11), b_txt, font=FONT_SMALL, fill=(255, 255, 255))
    ui_hitboxes.append({"rect": b_rect, "action": b_act, "arg": None})

  return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2BGR)


def draw_face_tracking_overlay(frame, data, frame_w, frame_h):
  pts = np.array(
      [[int(px * frame_w), int(py * frame_h)] for px, py in data["oval_pts"]],
      dtype=np.int32,
  )
  cv2.polylines(
      frame,
      [pts],
      isClosed=True,
      color=(0, 215, 255),
      thickness=1,
      lineType=cv2.LINE_AA,
  )

  x1 = max(4, int(data["face_bbox"][0] * frame_w) - 12)
  y1 = max(4, int(data["face_bbox"][1] * frame_h) - 12)
  x2 = min(frame_w - 4, int(data["face_bbox"][2] * frame_w) + 12)
  y2 = min(frame_h - 4, int(data["face_bbox"][3] * frame_h) + 12)
  corner_len = max(16, int((x2 - x1) * 0.17))
  stab = data.get("stability", 1.0)
  col = (50, 235, 145) if stab >= 0.75 else (0, 215, 255)

  cv2.line(frame, (x1, y1), (x1 + corner_len, y1), col, 2, cv2.LINE_AA)
  cv2.line(frame, (x1, y1), (x1, y1 + corner_len), col, 2, cv2.LINE_AA)
  cv2.line(frame, (x2, y1), (x2 - corner_len, y1), col, 2, cv2.LINE_AA)
  cv2.line(frame, (x2, y1), (x2, y1 + corner_len), col, 2, cv2.LINE_AA)
  cv2.line(frame, (x1, y2), (x1 + corner_len, y2), col, 2, cv2.LINE_AA)
  cv2.line(frame, (x1, y2), (x1, y2 - corner_len), col, 2, cv2.LINE_AA)
  cv2.line(frame, (x2, y2), (x2 - corner_len, y2), col, 2, cv2.LINE_AA)
  cv2.line(frame, (x2, y2), (x2, y2 - corner_len), col, 2, cv2.LINE_AA)

  fc_x = int(data["face_center"][0] * frame_w)
  fc_y = int(data["face_center"][1] * frame_h)
  hx = int(fc_x + data["yaw"] * 175)
  hy = int(fc_y + data["pitch"] * 175)
  cv2.circle(frame, (fc_x, fc_y), 11, col, 1, cv2.LINE_AA)
  cv2.circle(frame, (fc_x, fc_y), 4, col, -1, cv2.LINE_AA)
  cv2.line(frame, (fc_x, fc_y), (hx, hy), (0, 225, 255), 2, cv2.LINE_AA)
  cv2.circle(frame, (hx, hy), 5, (0, 225, 255), -1, cv2.LINE_AA)


def execute_voice_command(cmd_id, now):
  global paused, auto_paused_by_absence, last_synthetic_click_time, pending_calibration, pending_voice_calibration

  if not voice_store.is_command_enabled(cmd_id):
    return

  if cmd_id == "STOP":
    if not paused:
      paused = True
      auto_paused_by_absence = False
      play_beep(420, 140)
    set_status("GŁOS: STOP (powiedz 'Start' aby wznowić)", 2.0)
    speak_feedback("Zatrzymano kursor")
    return

  if cmd_id == "START":
    if paused:
      paused = False
      auto_paused_by_absence = False
      gaze_filter.reset()
      face_stabilizer.reset()
      fixation_lock.reset()
      play_beep(840, 140)
    set_status("GŁOS: START (Wznowiono sterowanie)", 1.5)
    speak_feedback("Wznowiono sterowanie")
    return

  if cmd_id == "FULLSCREEN":
    apply_window_mode(True, save=True, announce=True)
    return
  elif cmd_id == "WINDOWED":
    apply_window_mode(False, save=True, announce=True)
    return
  elif cmd_id == "TOGGLE_PRIVACY":
    toggle_setting("privacy_mode")
    return

  if cmd_id == "CAL_VOICE":
    pending_voice_calibration = True
    play_beep(880, 75)
    set_status("GŁOS: OTWIERANIE KALIBRACJI GŁOSU", 1.5)
    speak_feedback("Konfiguracja mikrofonu")
    return
  elif cmd_id == "CAL_FACE":
    pending_calibration = True
    play_beep(880, 75)
    set_status("GŁOS: OTWIERANIE KALIBRACJI TWARZY", 1.5)
    speak_feedback("Konfiguracja śledzenia")
    return
  elif cmd_id == "MUSIC":
    press_virtual_key(0xB3)
    play_beep(780, 65)
    set_status("GŁOS: ODPAL / PAUZA MUZYKI", 1.5)
    speak_feedback("Przełączam odtwarzacz")
    return
  elif cmd_id == "NEXT_TRACK":
    press_virtual_key(0xB0)
    play_beep(920, 65)
    set_status("GŁOS: NASTĘPNA PIOSENKA", 1.4)
    speak_feedback("Następny utwór")
    return
  elif cmd_id == "VOL_UP":
    press_virtual_key(0xAF, repeat=3)
    play_beep(960, 45)
    set_status("GŁOS: GŁOŚNIEJ", 1.1)
    speak_feedback("Podgłaśniam")
    return
  elif cmd_id == "VOL_DOWN":
    press_virtual_key(0xAE, repeat=3)
    play_beep(540, 45)
    set_status("GŁOS: CISZEJ", 1.1)
    speak_feedback("Ściszam")
    return
  elif cmd_id == "MUTE":
    press_virtual_key(0xAD)
    play_beep(460, 65)
    set_status("GŁOS: WYCISZENIE", 1.2)
    speak_feedback("Wyciszam dźwięk")
    return
  elif cmd_id == "DESKTOP":
    pyautogui.hotkey("win", "d")
    play_beep(720, 65)
    set_status("GŁOS: POKAŻ PULPIT", 1.3)
    speak_feedback("Minimalizuję okna")
    return
  elif cmd_id == "BROWSER":
    webbrowser.open("https://www.google.com")
    play_beep(820, 75)
    set_status("GŁOS: OTWIERANIE PRZEGLĄDARKI", 1.6)
    speak_feedback("Uruchamiam internet")
    return
  elif cmd_id == "OPEN_PLAN":
    webbrowser.open("https://kropka.infotech.edu.pl/journal/?tab=plan")
    play_beep(850, 75)
    set_status("GŁOS: OTWIERANIE PLANU LEKCJI", 1.6)
    speak_feedback("Otwieram plan lekcji")
    return
  elif cmd_id == "CLOSE_TAB":
    pyautogui.hotkey("ctrl", "w")
    play_beep(520, 60)
    set_status("GŁOS: ZAMKNIJ KARTĘ (Ctrl+W)", 1.2)
    speak_feedback("Zamykam kartę")
    return
  elif cmd_id == "ENTER":
    pyautogui.press("enter")
    play_beep(880, 50)
    set_status("GŁOS: ENTER", 1.0)
    speak_feedback("Zatwierdzam")
    return
  elif cmd_id == "UNDO":
    pyautogui.hotkey("ctrl", "z")
    play_beep(640, 55)
    set_status("GŁOS: COFNIJ (Ctrl+Z)", 1.2)
    speak_feedback("Cofam akcję")
    return
  elif cmd_id == "SCROLL_DOWN":
    pyautogui.scroll(-550)
    play_beep(620, 45)
    set_status("GŁOS: PRZEWIŃ W DÓŁ", 1.0)
    speak_feedback("Przewijam na dół")
    return
  elif cmd_id == "SCROLL_UP":
    pyautogui.scroll(550)
    play_beep(760, 45)
    set_status("GŁOS: PRZEWIŃ W GÓRĘ", 1.0)
    speak_feedback("Przewijam do góry")
    return

  if paused:
    return

  last_synthetic_click_time = now
  if cmd_id == "LEWY":
    pyautogui.click(button="left")
    play_click_cue(is_right=False)
    set_status("GŁOS: LEWY PRZYCISK (LPM)", 1.0)
    speak_feedback("Kliknięcie lewe", is_click=True)
  elif cmd_id == "PRAWY":
    pyautogui.click(button="right")
    play_click_cue(is_right=True)
    set_status("GŁOS: PRAWY PRZYCISK (PPM)", 1.0)
    speak_feedback("Kliknięcie prawe", is_click=True)
  elif cmd_id == "DOUBLE":
    pyautogui.doubleClick(button="left")
    play_click_cue(is_right=False)
    set_status("GŁOS: PODWÓJNY KLIK", 1.1)
    speak_feedback("Kliknięcie podwójne", is_click=True)


# Start kreatora kalibracji przy uruchomieniu
run_calibration_wizard()
force_app_mixer_volume(1.0)

cv2.namedWindow(MAIN_WIN_NAME, cv2.WINDOW_NORMAL)
cv2.setMouseCallback(MAIN_WIN_NAME, on_gui_mouse)
apply_window_mode(is_fullscreen, save=False, announce=False)

last_gaze_x, last_gaze_y = None, None
recent_live_gaze = deque(maxlen=10)
learn_flash_until = 0
prev_frame_time = time.perf_counter()
smooth_fps = 30.0
last_face_stability = 1.0

try:
  # --- GŁÓWNA PĘTLA PROGRAMU ---
  while cap.isOpened():
    check_global_hotkeys()

    if pending_calibration:
      pending_calibration = False
      run_calibration_wizard()
      cv2.namedWindow(MAIN_WIN_NAME, cv2.WINDOW_NORMAL)
      cv2.setMouseCallback(MAIN_WIN_NAME, on_gui_mouse)
      apply_window_mode(is_fullscreen, save=False, announce=False)

    if pending_voice_calibration:
      pending_voice_calibration = False
      run_voice_calibration_wizard()
      cv2.namedWindow(MAIN_WIN_NAME, cv2.WINDOW_NORMAL)
      cv2.setMouseCallback(MAIN_WIN_NAME, on_gui_mouse)
      apply_window_mode(is_fullscreen, save=False, announce=False)

    success, frame = cap.read()
    if not success:
      break

    now = time.perf_counter()
    dt_frame = max(1e-4, now - prev_frame_time)
    prev_frame_time = now
    smooth_fps = smooth_fps * 0.9 + (1.0 / dt_frame) * 0.1

    while not voice_engine.cmd_queue.empty():
      try:
        ev_type, ev_val = voice_engine.cmd_queue.get_nowait()
      except queue.Empty:
        break

      if not mapper.settings["voice_click"]:
        continue

      if ev_type == "WAKE_STATE":
        if ev_val:
          play_beep(920, 85)
          set_status("GŁOS: AKTYWNY (Wybudzono hasłem 'Słuchaj')", 2.0)
          speak_feedback("Słucham")
        else:
          play_beep(440, 110)
          set_status("GŁOS: UŚPIONY (Powiedz 'Słuchaj' aby włączyć)", 2.4)
          speak_feedback("Usypiam sterowanie głosem. Powiedz słuchaj, aby włączyć.")
      elif ev_type == "DICTATION":
        if ev_val:
          play_beep(1040, 75)
          set_status("GŁOS: TRYB PISANIA (powiedz 'Przestań')", 2.2)
          speak_feedback("Tryb pisania włączony")
        else:
          play_beep(520, 75)
          set_status("GŁOS: ZAKOŃCZONO PISANIE", 1.5)
          speak_feedback("Zakończono pisanie")
      elif ev_type == "TYPE":
        type_polish_text(ev_val)
      elif ev_type == "CMD":
        execute_voice_command(ev_val, now)

    frame = cv2.flip(frame, 1)
    frame_h, frame_w, _ = frame.shape
    rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)

    mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_frame)
    timestamp_ms = int(now * 1000)
    if timestamp_ms <= last_timestamp:
      timestamp_ms = last_timestamp + 1
    last_timestamp = timestamp_ms

    results = detector.detect_for_video(mp_image, timestamp_ms)

    is_fixating = False
    is_anchor_locked = False
    norm_gaze_x, norm_gaze_y = curr_x / screen_w, curr_y / screen_h
    current_face_data = None

    real_mx, real_my = pyautogui.position()
    if math.hypot(real_mx - last_placed_x, real_my - last_placed_y) > 35:
      manual_mouse_override_until = now + 1.2
      curr_x, curr_y = float(real_mx), float(real_my)
      last_placed_x, last_placed_y = curr_x, curr_y
      fixation_lock.reset()

    close_thresh = float(mapper.settings.get("close_thresh", 0.145))

    if results.face_landmarks:
      last_face_seen_time = now
      if auto_paused_by_absence and paused:
        paused = False
        auto_paused_by_absence = False
        gaze_filter.reset()
        face_stabilizer.reset()
        fixation_lock.reset()
        set_status("AUTO-WZNÓW: Wykryto twarz", 1.4)

      data = extract_combined_gaze(results, results.face_landmarks[0])
      current_face_data = data

      if data:
        gx, gy = data["gaze_x"], data["gaze_y"]
        l_open, r_open = data["l_open"], data["r_open"]
        last_gaze_x, last_gaze_y = gx, gy
        last_face_stability = data.get("stability", 1.0)

        if pending_recenter:
          mapper.recenter(gx, gy, tracking_mode)
          mapper.save_all()
          gaze_filter.reset()
          fixation_lock.reset()
          pending_recenter = False

        can_track = (
            True
            if tracking_mode in ("NOSE", "FACE")
            else (l_open > FREEZE_THRESH and r_open > FREEZE_THRESH)
        )
        if can_track:
          recent_live_gaze.append((gx, gy))

        # --- AUTOMATYCZNE SAMOUCZENIE Z FIZYCZNYCH KLIKNIĘĆ ---
        phys_lbutton = (ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000) != 0
        if (
            phys_lbutton
            and not prev_phys_lbutton
            and mapper.settings["auto_learn"]
            and not paused
            and (now - last_synthetic_click_time) > 0.35
            and len(recent_live_gaze) >= 5
        ):
          std_x = float(np.std([s[0] for s in recent_live_gaze]))
          std_y = float(np.std([s[1] for s in recent_live_gaze]))
          if std_x < 0.015 and std_y < 0.015:
            if 0 <= real_mx <= screen_w and 0 <= real_my <= screen_h:
              med_gx = float(np.median([s[0] for s in recent_live_gaze]))
              med_gy = float(np.median([s[1] for s in recent_live_gaze]))
              if mapper.learn_from_interaction(
                  real_mx / screen_w,
                  real_my / screen_h,
                  med_gx,
                  med_gy,
                  tracking_mode,
              ):
                learn_flash_until = now + 0.7
                if now - last_save_time > 8.0:
                  mapper.save_all()
                  last_save_time = now
        prev_phys_lbutton = phys_lbutton

        if not paused:
          # 1. Klikanie mrugnięciem
          wink_hold = mapper.settings["wink_time"]
          both_closed = l_open < close_thresh and r_open < close_thresh
          any_closing = l_open <= FREEZE_THRESH or r_open <= FREEZE_THRESH

          if any_closing:
            was_blinking = True
          elif was_blinking:
            post_blink_freeze_until = now + 0.14
            was_blinking = False

          if both_closed:
            left_wink_start = None
            right_wink_start = None
          elif mapper.settings["wink_click"]:
            if l_open < close_thresh and r_open > OPEN_THRESH:
              if left_wink_start is None:
                left_wink_start = now
              elif (
                  not left_clicked
                  and (now - left_wink_start) >= wink_hold
                  and (now - last_synthetic_click_time) >= CLICK_COOLDOWN
              ):
                last_synthetic_click_time = now
                pyautogui.click(button="left")
                left_clicked = True
                play_click_cue(is_right=False)
                set_status("KLIK: LEWY PRZYCISK (LPM)", 0.9)
                speak_feedback("Kliknięcie lewe", is_click=True)
            elif l_open > OPEN_THRESH:
              left_wink_start = None
              left_clicked = False

            if r_open < close_thresh and l_open > OPEN_THRESH:
              if right_wink_start is None:
                right_wink_start = now
              elif (
                  not right_clicked
                  and (now - right_wink_start) >= wink_hold
                  and (now - last_synthetic_click_time) >= CLICK_COOLDOWN
              ):
                last_synthetic_click_time = now
                pyautogui.click(button="right")
                right_clicked = True
                play_click_cue(is_right=True)
                set_status("KLIK: PRAWY PRZYCISK (PPM)", 0.9)
                speak_feedback("Kliknięcie prawe", is_click=True)
            elif r_open > OPEN_THRESH:
              right_wink_start = None
              right_clicked = False

          # 2. Ruch kursora z magnetyczną kotwicą fiksacji
          can_move = (
              True
              if tracking_mode in ("NOSE", "FACE")
              else (
                  l_open > FREEZE_THRESH
                  and r_open > FREEZE_THRESH
                  and now >= post_blink_freeze_until
              )
          )

          if can_move:
            raw_tx, raw_ty = mapper.map_to_screen(gx, gy)
            extra_damp = 0.58 if tracking_mode == "FACE" else 1.0
            filt_x, filt_y, is_fixating = gaze_filter.update(
                raw_tx, raw_ty, now, extra_damping=extra_damp
            )

            base_dz = float(mapper.settings["deadzone"])
            target_x, target_y, is_anchor_locked = fixation_lock.process(
                filt_x,
                filt_y,
                curr_x,
                curr_y,
                is_fixating,
                base_dz,
                tracking_mode == "FACE",
                now,
                anchor_strength=mapper.settings.get("anchor_strength", 1.0),
            )

            norm_gaze_x = target_x / screen_w
            norm_gaze_y = target_y / screen_h

            if now >= manual_mouse_override_until:
              if tracking_mode == "FACE":
                deadzone = (
                    0.5
                    if is_anchor_locked
                    else max(6.0, base_dz) * (1.20 if is_fixating else 0.65)
                )
              else:
                deadzone = (
                    0.5
                    if is_anchor_locked
                    else base_dz * (1.25 if is_fixating else 0.65)
                )

              dist = math.hypot(target_x - curr_x, target_y - curr_y)
              if dist > deadzone:
                ratio = (dist - deadzone) / dist
                catchup = 0.45 if is_fixating else 0.85
                curr_x += (target_x - curr_x) * ratio * catchup
                curr_y += (target_y - curr_y) * ratio * catchup
                last_placed_x, last_placed_y = int(curr_x), int(curr_y)
                pyautogui.moveTo(last_placed_x, last_placed_y)

            # 3. Dwell-Click
            if (
                mapper.settings["dwell_click"]
                and now >= manual_mouse_override_until
            ):
              if dwell_anchor_x is None:
                dwell_anchor_x, dwell_anchor_y = curr_x, curr_y
                dwell_start_time = now
                dwell_triggered = False
              elif (
                  math.hypot(curr_x - dwell_anchor_x, curr_y - dwell_anchor_y)
                  > 42
              ):
                dwell_anchor_x, dwell_anchor_y = curr_x, curr_y
                dwell_start_time = now
                dwell_triggered = False
                dwell_progress = 0.0
              elif not dwell_triggered:
                dwell_progress = min(
                    1.0, (now - dwell_start_time) / mapper.settings["dwell_time"]
                )
                if dwell_progress >= 1.0:
                  last_synthetic_click_time = now
                  pyautogui.click(button="left")
                  dwell_triggered = True
                  dwell_progress = 0.0
                  play_click_cue(is_right=False)
                  set_status("DWELL KLIK (Wzrok / Twarz)", 0.9)
                  speak_feedback("Kliknięcie wzrokiem", is_click=True)
            else:
              dwell_progress = 0.0
              dwell_anchor_x = None

            # 4. Auto-Przewijanie
            if (
                mapper.settings["edge_scroll"]
                and now >= manual_mouse_override_until
                and (now - last_scroll_time) > 0.12
            ):
              sc_amt = int(mapper.settings.get("scroll_speed", 120))
              if norm_gaze_y < 0.04:
                pyautogui.scroll(sc_amt)
                last_scroll_time = now
              elif norm_gaze_y > 0.96:
                pyautogui.scroll(-sc_amt)
                last_scroll_time = now

        if tracking_mode == "FACE" and not paused:
          draw_face_tracking_overlay(frame, data, frame_w, frame_h)

        if paused:
          l_color = r_color = (140, 140, 140)
        elif tracking_mode in ("NOSE", "FACE"):
          l_color = r_color = (100, 110, 125)
        else:
          l_color = (50, 235, 145) if l_open > close_thresh else (60, 60, 255)
          r_color = (50, 235, 145) if r_open > close_thresh else (60, 60, 255)

        for pt, col in ((data["l_iris"], l_color), (data["r_iris"], r_color)):
          ix_p, iy_p = int(pt[0] * frame_w), int(pt[1] * frame_h)
          cv2.circle(frame, (ix_p, iy_p), 9, col, 1, cv2.LINE_AA)
          cv2.circle(frame, (ix_p, iy_p), 2, (255, 255, 255), -1, cv2.LINE_AA)

        if tracking_mode == "NOSE":
          nx_px = int(data["nose"][0] * frame_w)
          ny_px = int(data["nose"][1] * frame_h)
          n_col = (0, 225, 255)
          hx = int(nx_px + data["yaw"] * 170)
          hy = int(ny_px + data["pitch"] * 170)
          cv2.circle(frame, (nx_px, ny_px), 5, n_col, -1, cv2.LINE_AA)
          cv2.line(frame, (nx_px, ny_px), (hx, hy), n_col, 2, cv2.LINE_AA)
    else:
      if (
          mapper.settings.get("auto_pause_no_face", False)
          and not paused
          and (now - last_face_seen_time) > 1.5
      ):
        paused = True
        auto_paused_by_absence = True
        play_beep(380, 110)
        set_status("AUTO-PAUZA: Brak twarzy przed kamerą", 2.0)

    key = cv2.waitKeyEx(1)
    if key == 27:  # ESC
      mapper.save_all()
      break
    elif key == ord("1"):
      switch_tab("TRACKING")
    elif key == ord("2"):
      switch_tab("CLICKS")
    elif key == ord("3"):
      switch_tab("AUDIO")
    elif key == ord("4"):
      switch_tab("COMMANDS")
    elif key == ord("5"):
      switch_tab("SETTINGS")
    elif key in (ord("f"), ord("F"), 0x7A0000):  # F lub F11
      apply_window_mode(not is_fullscreen, save=True, announce=True)
    elif key in (ord("h"), ord("H")):
      toggle_setting("privacy_mode")
    elif key in (ord("k"), ord("K")):
      pending_calibration = True
      speak_feedback("Konfiguracja śledzenia")
    elif key in (ord("g"), ord("G")):
      pending_voice_calibration = True
      speak_feedback("Konfiguracja mikrofonu")
    elif key in (ord("c"), ord("C")) and last_gaze_x is not None:
      mapper.recenter(last_gaze_x, last_gaze_y, tracking_mode)
      mapper.save_all()
      gaze_filter.reset()
      face_stabilizer.reset()
      fixation_lock.reset()
      set_status("Wycentrowano punkt zerowy!")
      speak_feedback("Wycentrowano kursor na środek")
    elif key in (ord("n"), ord("N")):
      switch_tracking_mode("EYE" if tracking_mode == "NOSE" else "NOSE")
    elif key in (ord("o"), ord("O")):
      switch_tracking_mode("EYE")
    elif key in (ord("t"), ord("T")):
      switch_tracking_mode("EYE" if tracking_mode == "FACE" else "FACE")
    elif key in (ord("v"), ord("V")):
      toggle_setting("voice_click")
    elif key in (ord("l"), ord("L")):
      toggle_setting("auto_learn")

    dashboard = draw_modern_dashboard(
        frame,
        now,
        smooth_fps,
        is_fixating,
        is_anchor_locked,
        norm_gaze_x,
        norm_gaze_y,
        now < learn_flash_until,
        face_stability=last_face_stability,
        face_data=current_face_data,
    )
    present_dashboard(dashboard)
finally:
  tts_engine.stop()
  voice_engine.stop()
  detector.close()
  cap.release()
  cv2.destroyAllWindows()