import os
import random
import sys
import threading
import queue
import tkinter as tk
from tkinter.scrolledtext import ScrolledText
import pygame

pygame.init()

os.environ["SDL_VIDEO_CENTERED"] = "1"
monitor_info = pygame.display.Info()
WIDTH = monitor_info.current_w
HEIGHT = monitor_info.current_h

screen = pygame.display.set_mode((WIDTH, HEIGHT), pygame.NOFRAME)
pygame.display.set_caption("Cosmic Chess")

SPACE_BLACK = (10, 12, 26)
BOARD_DARK = (25, 35, 65)
BOARD_LIGHT = (70, 90, 140)
NEON_BLUE = (0, 191, 255)
NEON_RED = (255, 69, 0)
WHITE = (255, 255, 255)
GRAY_PANEL = (30, 35, 50)
GOLD = (255, 215, 0)
PURPLE_EPIC = (155, 89, 182)

font_ui = pygame.font.SysFont("Courier", int(HEIGHT * 0.02), bold=True)
font_title = pygame.font.SysFont("Courier", int(HEIGHT * 0.035), bold=True)
font_desc = pygame.font.SysFont("Arial", int(HEIGHT * 0.018))
font_pieces = pygame.font.SysFont("Segoe UI Symbol", int(HEIGHT * 0.068))
font_console = pygame.font.SysFont("Consolas", int(HEIGHT * 0.022))

CELL_SIZE = int(HEIGHT * 0.09)
BOARD_SIZE = CELL_SIZE * 8
BOARD_X = (WIDTH - BOARD_SIZE) // 2
BOARD_Y = (HEIGHT - BOARD_SIZE) // 2

turn_count = 0
selected_piece = None
current_turn = "white"
possible_moves = []
game_over_winner = None

castle_rights = {
    "white_king_moved": False, "white_rook_a_moved": False, "white_rook_h_moved": False,
    "black_king_moved": False, "black_rook_a_moved": False, "black_rook_h_moved": False
}

show_console = False
is_admin = False
console_input = ""
console_logs = ["Нажмите '~' (Ё) для закрытия. Введите пароль '123' для ADMIN доступа."]


# Mirror mode and cinematic nuke animation state
MIRROR_MODE = False
nuke_animation = None  # {"start": pygame ticks, "duration": ms, "target": (row, col)}

# ---------------------------------------------------------------------------
# COSMIC EXPANSION PACK: cosmetics, telemetry, event feed and visual particles
# ---------------------------------------------------------------------------
COSMIC_THEMES = {
    "nebula": {"space": (10, 12, 26), "light": (70, 90, 140), "dark": (25, 35, 65), "accent": (0, 191, 255)},
    "emerald": {"space": (7, 22, 22), "light": (48, 105, 91), "dark": (18, 55, 52), "accent": (65, 230, 170)},
    "sunset": {"space": (29, 12, 24), "light": (145, 83, 91), "dark": (76, 35, 62), "accent": (255, 155, 75)},
    "ice": {"space": (8, 20, 34), "light": (120, 165, 195), "dark": (42, 76, 112), "accent": (135, 225, 255)},
    "mono": {"space": (12, 12, 16), "light": (115, 120, 130), "dark": (43, 47, 57), "accent": (220, 225, 235)},
}
active_theme = "nebula"
particles_enabled = True
ambient_stars = []
particle_bursts = []
match_history = []
match_stats = {"moves": 0, "captures": 0, "abilities": 0, "promotions": 0, "checks": 0}
event_feed = []
current_event = "Тихий космос"
show_coordinates = True
show_fps = False
show_piece_glow = True
last_status_message = "Система готова"
achievements = set()
ACHIEVEMENT_RULES = {
    "Первый контакт": (lambda: match_stats["moves"] >= 1, "Сделан первый ход"),
    "Коллекционер": (lambda: len(player_white["abilities"]) + len(player_black["abilities"]) >= 10, "Суммарно собрано 10 способностей"),
    "Тактик": (lambda: match_stats["captures"] >= 5, "Совершено 5 взятий"),
    "Арканист": (lambda: match_stats["abilities"] >= 5, "Активировано 5 способностей"),
    "Кузнец звёзд": (lambda: match_stats["promotions"] >= 1, "Пешка превращена в ферзя"),
    "Долгая партия": (lambda: match_stats["moves"] >= 40, "Сделано 40 ходов")
}


def check_achievements():
    for title, (condition, description) in ACHIEVEMENT_RULES.items():
        if title not in achievements and condition():
            achievements.add(title)
            cosmic_log(f"🏆 ДОСТИЖЕНИЕ: {title} — {description}")


def cosmic_log(message, color="system"):
    """Add a short timestamp-free message to the in-game event feed and console."""
    global last_status_message
    last_status_message = str(message)
    event_feed.append(str(message))
    del event_feed[:-6]
    console_logs.append(">> " + str(message))
    del console_logs[:-500]


def add_particle_burst(board_cell, color=(90, 210, 255), amount=18):
    """Create lightweight screen-space particles around a board cell."""
    if not particles_enabled:
        return
    import math
    row, col = board_cell
    cx = BOARD_X + col * CELL_SIZE + CELL_SIZE / 2
    cy = BOARD_Y + row * CELL_SIZE + CELL_SIZE / 2
    now = pygame.time.get_ticks()
    for i in range(amount):
        angle = (math.pi * 2 * i / max(1, amount)) + random.uniform(-0.15, 0.15)
        speed = random.uniform(35, 150)
        particle_bursts.append({"x": cx, "y": cy, "vx": math.cos(angle)*speed,
                               "vy": math.sin(angle)*speed, "born": now,
                               "life": random.randint(350, 850), "color": color,
                               "radius": random.randint(2, 5)})


def update_cosmic_particles():
    """Update and draw particles using frame delta, with a hard memory cap."""
    if not particles_enabled:
        particle_bursts.clear()
        return
    now = pygame.time.get_ticks()
    alive = []
    for particle in particle_bursts[-450:]:
        age = now - particle["born"]
        if age >= particle["life"]:
            continue
        dt = min(0.04, max(0.0, age / 1000.0))
        x = particle["x"] + particle["vx"] * dt
        y = particle["y"] + particle["vy"] * dt
        fade = 1.0 - age / particle["life"]
        radius = max(1, int(particle["radius"] * fade))
        color = tuple(max(0, min(255, int(v * fade))) for v in particle["color"])
        pygame.draw.circle(screen, color, (int(x), int(y)), radius)
        alive.append(particle)
    particle_bursts[:] = alive


def init_ambient_stars():
    """Build a stable parallax star field once, rather than rerolling it per frame."""
    global ambient_stars
    ambient_stars = []
    for _ in range(145):
        ambient_stars.append({"x": random.randrange(max(1, WIDTH)),
                              "y": random.randrange(max(1, HEIGHT)),
                              "r": random.choice((1, 1, 1, 2)),
                              "phase": random.random() * 6.28,
                              "speed": random.uniform(0.3, 1.4)})


def draw_ambient_stars():
    if not ambient_stars:
        init_ambient_stars()
    now = pygame.time.get_ticks() / 1000.0
    for star in ambient_stars:
        pulse = 0.65 + 0.35 * (0.5 + 0.5 * __import__("math").sin(now * star["speed"] + star["phase"]))
        shade = int(115 + 140 * pulse)
        pygame.draw.circle(screen, (shade, shade, min(255, shade + 12)),
                           (star["x"], star["y"]), star["r"])


def record_move(origin, target, piece, captured=" "):
    """Record compact algebraic-like history for debugging and match recap."""
    global match_stats
    match_stats["moves"] += 1
    if captured != " ":
        match_stats["captures"] += 1
        add_particle_burst(target, (255, 105, 90), 24)
    else:
        add_particle_burst(target, (100, 205, 255), 9)
    entry = {"ply": global_ply + 1, "side": current_turn,
             "piece": piece, "from": origin, "to": target, "capture": captured != " "}
    match_history.append(entry)
    del match_history[:-120]
    check_achievements()


def pick_random_event():
    """Choose a harmless board-wide modifier announcement for atmosphere."""
    global current_event
    events = ["Туманность: частицы мерцают ярче", "Ионный ветер: доска светится",
              "Тихий космос: стандартные правила", "Звёздный дождь: бонусные искры",
              "Гравитационный штиль: всё спокойно"]
    current_event = random.choice(events)
    cosmic_log("Событие: " + current_event)


def apply_theme(name):
    """Apply a named palette without changing chess logic."""
    global active_theme, SPACE_BLACK, BOARD_LIGHT, BOARD_DARK, NEON_BLUE
    if name not in COSMIC_THEMES:
        return False
    palette = COSMIC_THEMES[name]
    active_theme = name
    SPACE_BLACK = palette["space"]
    BOARD_LIGHT = palette["light"]
    BOARD_DARK = palette["dark"]
    NEON_BLUE = palette["accent"]
    cosmic_log("Тема интерфейса: " + name)
    return True


def expansion_ability(side, name, row, col):
    """Resolve the extra abilities. Returns True only when an action was applied."""
    piece = board[row][col]
    if piece == " ":
        return False
    is_white = side == "white"
    enemy = (lambda value: value != " " and value.islower() != is_white)
    color = (100, 220, 255)
    target_cell = (row, col)
    changed_path = [(row, col)]

    if name == "Пульсар" and piece.lower() == "q":
        candidates = []
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                rr, cc = row + dr, col + dc
                tr, tc = row + dr*2, col + dc*2
                if (dr or dc) and 0 <= rr < 8 and 0 <= cc < 8 and 0 <= tr < 8 and 0 <= tc < 8:
                    if enemy(board[rr][cc]) and board[rr][cc].lower() != "k" and board[tr][tc] == " " and not is_melted(tr, tc):
                        candidates.append(((rr, cc), (tr, tc)))
        if not candidates:
            return False
        (rr, cc), (tr, tc) = random.choice(candidates)
        board[tr][tc], board[rr][cc] = board[rr][cc], " "
        target_cell, changed_path, color = (tr, tc), [(rr, cc), (tr, tc)], (255, 105, 210)

    elif name == "Гравитационный рывок" and piece.lower() == "n":
        options = [(rr, cc) for rr in range(max(0,row-3), min(8,row+4))
                   for cc in range(max(0,col-3), min(8,col+4))
                   if (rr,cc)!=(row,col) and board[rr][cc] == " " and not is_melted(rr,cc)]
        if not options:
            return False
        target_cell = random.choice(options)
        board[target_cell[0]][target_cell[1]], board[row][col] = piece, " "
        changed_path, color = [target_cell], (170, 105, 255)

    elif name == "Хроно-ловушка" and piece.lower() == "b":
        for dr, dc in ((-1,-1),(-1,1),(1,-1),(1,1)):
            for step in (1, 2):
                rr, cc = row + dr*step, col + dc*step
                if 0 <= rr < 8 and 0 <= cc < 8 and board[rr][cc] == " ":
                    melted_cells[(rr,cc)] = global_ply + 5
                    changed_path.append((rr,cc))
        if len(changed_path) == 1:
            return False
        color = (80, 240, 205)

    elif name == "Орбитальный щит" and piece.lower() == "k":
        if (row,col) in shielded_cells:
            return False
        shielded_cells.append((row,col))
        color = (95, 190, 255)

    elif name == "Метеоритный след" and piece.lower() == "r":
        for dr in (-1, 1):
            for step in (1, 2):
                rr, cc = row + dr*step, col
                if 0 <= rr < 8 and board[rr][cc] == " ":
                    melted_cells[(rr,cc)] = global_ply + 5
                    changed_path.append((rr,cc))
        if len(changed_path) == 1:
            return False
        color = (255, 150, 65)

    elif name == "Зеркальный барьер":
        for dr in (-1,0,1):
            for dc in (-1,0,1):
                rr, cc = row+dr, col+dc
                if 0 <= rr < 8 and 0 <= cc < 8 and board[rr][cc] != " " and board[rr][cc].islower() == is_white:
                    if (rr,cc) not in shielded_cells:
                        shielded_cells.append((rr,cc))
                        changed_path.append((rr,cc))
        if len(changed_path) == 1:
            return False
        color = (130, 190, 255)
    else:
        return False

    # Never allow a special effect to expose its own king.
    if is_in_check(is_white):
        # Roll back is only needed for movement/push effects; defensive zones are removed.
        if name == "Гравитационный рывок":
            board[row][col], board[target_cell[0]][target_cell[1]] = piece, " "
        elif name == "Пульсар":
            (old_r, old_c), (new_r, new_c) = changed_path
            board[old_r][old_c], board[new_r][new_c] = board[new_r][new_c], " "
        elif name == "Орбитальный щит":
            if (row,col) in shielded_cells: shielded_cells.remove((row,col))
        else:
            for cell in changed_path[1:]:
                melted_cells.pop(cell, None)
                if cell in shielded_cells: shielded_cells.remove(cell)
        return False
    start_ability_animation(name, (row,col), target_cell, changed_path, color)
    ability_cooldowns[side][name] = 4
    match_stats["abilities"] += 1
    check_achievements()
    add_particle_burst(target_cell, color, 28)
    cosmic_log(f"{side}: активирована способность «{name}»")
    return True


# External developer console: a separate desktop window, while commands are
# executed by the Pygame game loop to keep game-state changes on its main thread.
console_command_queue = queue.Queue()
_console_window_started = False

def open_external_console():
    global _console_window_started
    if _console_window_started:
        console_command_queue.put("__FOCUS_CONSOLE__")
        return
    _console_window_started = True

    def console_ui():
        root = tk.Tk()
        root.title("COSMIC CHESS // DEVELOPER CONSOLE")
        root.geometry("900x560")
        root.configure(bg="#090b10")
        root.minsize(620, 360)

        header = tk.Frame(root, bg="#111722", height=34)
        header.pack(fill="x")
        tk.Label(header, text="● COSMIC CHESS  /  DEVELOPER TERMINAL",
                 fg="#00d7ff", bg="#111722", font=("Consolas", 11, "bold")).pack(
                     side="left", padx=12, pady=8)
        status = tk.Label(header, text="CONNECTED", fg="#55dd88",
                          bg="#111722", font=("Consolas", 9, "bold"))
        status.pack(side="right", padx=12)

        output = ScrolledText(root, bg="#080a0e", fg="#c9d1d9",
                              insertbackground="#ffffff", relief="flat",
                              font=("Consolas", 10), wrap="none",
                              padx=10, pady=8)
        output.pack(fill="both", expand=True, padx=8, pady=(8, 4))
        output.tag_config("success", foreground="#ffd84d")
        output.tag_config("error", foreground="#ff5c6c")
        output.tag_config("system", foreground="#58c7ff")
        output.tag_config("admin", foreground="#b99aff")
        output.tag_config("normal", foreground="#c9d1d9")

        bottom = tk.Frame(root, bg="#111722")
        bottom.pack(fill="x", padx=8, pady=(4, 8))
        tk.Label(bottom, text="COMMAND >", fg="#00d7ff", bg="#111722",
                 font=("Consolas", 10, "bold")).pack(side="left", padx=(8, 4))
        entry = tk.Entry(bottom, bg="#090b10", fg="#ffffff",
                         insertbackground="#ffffff", relief="flat",
                         font=("Consolas", 11))
        entry.pack(side="left", fill="x", expand=True, ipady=9, padx=(0, 8))
        entry.focus_set()

        last_snapshot = []
        def submit(_event=None):
            command = entry.get().strip()
            if command:
                console_command_queue.put(command)
                entry.delete(0, "end")
            return "break"
        entry.bind("<Return>", submit)

        def refresh():
            nonlocal last_snapshot
            snapshot = list(console_logs)
            if snapshot != last_snapshot:
                output.delete("1.0", "end")
                for line in snapshot[-500:]:
                    low = line.lower()
                    tag = ("error" if "ошибка" in low or "невер" in low or "unknown" in low
                           else "success" if "успеш" in low or "выдан" in low or "готов" in low
                           else "admin" if "[admin]" in low
                           else "system" if "команд" in low or "console" in low
                           else "normal")
                    output.insert("end", line + "\n", tag)
                output.see("end")
                last_snapshot = snapshot
            root.after(150, refresh)

        def on_close():
            root.withdraw()
        root.protocol("WM_DELETE_WINDOW", on_close)
        refresh()
        root.mainloop()

    threading.Thread(target=console_ui, daemon=True, name="CosmicChessConsole").start()


show_upgrade_menu = False
draft_phase = None
generated_upgrades = []
draft_rerolls = {"white": 1, "black": 1}

shielded_cells = []
used_lasers = []
used_comets = []
used_swap = {"white": False, "black": False}
used_phase = []
used_prism = []
used_shadow = {"white": False, "black": False}
ability_hover_rects = []
manual_menu = False

# Cooldowns are measured in the owner's turns. A value of 4 means the ability
# becomes available again on that player's fourth turn after activation.
ability_cooldowns = {"white": {}, "black": {}}
side_turn_count = {"white": 0, "black": 0}
global_ply = 0
melted_cells = {}  # (row, col): global_ply at which the tile becomes usable again
ability_animation = None

player_white = {"name": "Astral_Commander", "color": NEON_BLUE, "abilities": []}
player_black = {"name": "Void_Emperor", "color": NEON_RED, "abilities": []}

ALL_ABILITIES = [
    "Реактивный ранец", "Световой барьер", "Лазерный залп", "Космическая комета",
    "Квантовая рокировка", "Фазовый скачок", "Призма епископа", "Гравитационная волна",
    "Теневой шаг", "Звёздная кузница", "Пульсар", "Гравитационный рывок",
    "Хроно-ловушка", "Орбитальный щит", "Метеоритный след", "Зеркальный барьер"
]

ABILITY_INFO = {
    "Реактивный ранец": "Пешка может перепрыгнуть одну фигуру впереди, если клетка приземления свободна.",
    "Световой барьер": "ПКМ по своей фигуре: щит поглощает одно вражеское взятие.",
    "Лазерный залп": "ПКМ по пешке: уничтожает первую вражескую фигуру впереди на расстоянии до 2 клеток. Один раз на пешку.",
    "Космическая комета": "ПКМ по ладье: комета летит по вертикали и сбивает первую вражескую фигуру. Один раз на ладью.",
    "Квантовая рокировка": "ЛКМ по королю, затем по своей фигуре: меняет их местами, если король не окажется под шахом. Один раз за игру.",
    "Фазовый скачок": "ПКМ по коню: телепортирует его на любую свободную клетку в пределах 2 клеток. Один раз на коня.",
    "Призма епископа": "ПКМ по слону: уничтожает первую вражескую фигуру на диагонали, не трогая короля. Один раз на слона.",
    "Гравитационная волна": "ПКМ по ферзю: отталкивает ближайшую соседнюю вражескую фигуру на одну клетку от ферзя, если клетка свободна.",
    "Теневой шаг": "Один раз за игру: ПКМ по своей фигуре перемещает её на соседнюю пустую клетку, даже если обычный ход туда недоступен. Король остаётся в безопасности.",
    "Звёздная кузница": "Пешка может сделать рывок на 2 клетки с любой горизонтали, если обе клетки впереди свободны.",
    "Пульсар": "Ферзь выпускает импульс: отталкивает соседнюю вражескую фигуру на две клетки, если путь свободен.",
    "Гравитационный рывок": "Конь телепортируется на любую свободную клетку в радиусе трёх клеток.",
    "Хроно-ловушка": "Слон создаёт временную зону: диагональные клетки вокруг него временно становятся опасными.",
    "Орбитальный щит": "Король получает защиту от одного взятия. Можно применить к королю правой кнопкой.",
    "Метеоритный след": "Ладья оставляет за собой светящийся след из временно недоступных клеток.",
    "Зеркальный барьер": "Любая своя фигура создаёт защитное поле на соседних клетках."
}


UPGRADES_POOL = {
    "COMMON": [
        {"name": "Реактивный ранец", "desc": ABILITY_INFO["Реактивный ранец"]},
        {"name": "Квантовая рокировка", "desc": ABILITY_INFO["Квантовая рокировка"]},
        {"name": "Теневой шаг", "desc": ABILITY_INFO["Теневой шаг"]},
        {"name": "Звёздная кузница", "desc": ABILITY_INFO["Звёздная кузница"]},
        {"name": "Орбитальный щит", "desc": ABILITY_INFO["Орбитальный щит"]},
        {"name": "Зеркальный барьер", "desc": ABILITY_INFO["Зеркальный барьер"]}
    ],
    "EPIC": [
        {"name": "Световой барьер", "desc": ABILITY_INFO["Световой барьер"]},
        {"name": "Космическая комета", "desc": ABILITY_INFO["Космическая комета"]},
        {"name": "Фазовый скачок", "desc": ABILITY_INFO["Фазовый скачок"]},
        {"name": "Призма епископа", "desc": ABILITY_INFO["Призма епископа"]},
        {"name": "Гравитационная волна", "desc": ABILITY_INFO["Гравитационная волна"]},
        {"name": "Гравитационный рывок", "desc": ABILITY_INFO["Гравитационный рывок"]},
        {"name": "Хроно-ловушка", "desc": ABILITY_INFO["Хроно-ловушка"]},
        {"name": "Метеоритный след", "desc": ABILITY_INFO["Метеоритный след"]}
    ],
    "LEGENDARY": [
        {"name": "Лазерный залп", "desc": ABILITY_INFO["Лазерный залп"]},
        {"name": "Пульсар", "desc": ABILITY_INFO["Пульсар"]}
    ]
}

board = [
    ["R", "N", "B", "Q", "K", "B", "N", "R"],
    ["P", "P", "P", "P", "P", "P", "P", "P"],
    [" ", " ", " ", " ", " ", " ", " ", " "],
    [" ", " ", " ", " ", " ", " ", " ", " "],
    [" ", " ", " ", " ", " ", " ", " ", " "],
    [" ", " ", " ", " ", " ", " ", " ", " "],
    ["p", "p", "p", "p", "p", "p", "p", "p"],
    ["r", "n", "b", "q", "k", "b", "n", "r"],
]

PIECE_SYMBOLS = {
    "p": "♙", "r": "♖", "n": "♘", "b": "♗", "q": "♕", "k": "♔",
    "P": "♟", "R": "♜", "N": "♞", "B": "♝", "Q": "♛", "K": "♚",
}

def generate_drop(side=None):
    """Generate three distinct draft cards; never offer a duplicate in one draft."""
    owned = set()
    if side == "white":
        owned = set(player_white["abilities"])
    elif side == "black":
        owned = set(player_black["abilities"])

    candidates = []
    for rarity, items in UPGRADES_POOL.items():
        for item in items:
            if item["name"] not in owned:
                color = GOLD if rarity == "LEGENDARY" else PURPLE_EPIC if rarity == "EPIC" else WHITE
                candidates.append((rarity, color, item))

    # If the player already owns nearly everything, allow owned abilities as a
    # fallback, but still keep all three cards different.
    if len(candidates) < 3:
        for rarity, items in UPGRADES_POOL.items():
            for item in items:
                if not any(entry[2]["name"] == item["name"] for entry in candidates):
                    color = GOLD if rarity == "LEGENDARY" else PURPLE_EPIC if rarity == "EPIC" else WHITE
                    candidates.append((rarity, color, item))

    # Weighted rarity selection without replacement.
    result = []
    weights = {"LEGENDARY": 5, "EPIC": 25, "COMMON": 70}
    while candidates and len(result) < 3:
        weighted = []
        for entry in candidates:
            weighted.extend([entry] * weights[entry[0]])
        chosen = random.choice(weighted)
        result.append({
            "name": chosen[2]["name"],
            "rarity": chosen[0],
            "color": chosen[1],
            "desc": chosen[2]["desc"]
        })
        candidates = [entry for entry in candidates if entry[2]["name"] != chosen[2]["name"]]
    return result

def reset_game():
    global board, turn_count, selected_piece, current_turn, possible_moves, game_over_winner
    global shielded_cells, used_lasers, used_comets, used_swap, used_phase, used_prism, used_shadow, castle_rights
    global ability_cooldowns, side_turn_count, global_ply, melted_cells, ability_animation, draft_rerolls
    board = [
        ["R", "N", "B", "Q", "K", "B", "N", "R"], ["P"] * 8,
        [" "] * 8, [" "] * 8, [" "] * 8, [" "] * 8, ["p"] * 8,
        ["r", "n", "b", "q", "k", "b", "n", "r"]]
    turn_count = 0
    selected_piece = None
    current_turn = "white"
    possible_moves = []
    game_over_winner = None
    shielded_cells = []
    used_lasers = []
    used_comets = []
    used_swap = {"white": False, "black": False}
    used_phase = []
    used_prism = []
    used_shadow = {"white": False, "black": False}
    ability_cooldowns = {"white": {}, "black": {}}
    side_turn_count = {"white": 0, "black": 0}
    global_ply = 0
    melted_cells = {}
    ability_animation = None
    draft_rerolls = {"white": 1, "black": 1}
    castle_rights = {"white_king_moved": False, "white_rook_a_moved": False, "white_rook_h_moved": False,
                     "black_king_moved": False, "black_rook_a_moved": False, "black_rook_h_moved": False}
    player_white["abilities"].clear()
    player_black["abilities"].clear()



# ---------------------------------------------------------------------------
# DEVELOPER TOOLKIT V2 — persistence, diagnostics, board utilities and macros
# ---------------------------------------------------------------------------
import json
from datetime import datetime

CONSOLE_ALIASES = {
    "/?": "/help", "/h": "/help", "/cls": "/clear",
    "/save": "/save_game", "/load": "/load_game",
    "/mat": "/material", "/where": "/locate"
}
CONSOLE_MACROS = {}
CONSOLE_COMMAND_COUNT = 0
CONSOLE_LAST_COMMAND = ""
CONSOLE_MUTED = False
CONSOLE_VERBOSE = True
CONSOLE_SAFE_MODE = False
CONSOLE_BACKUP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cosmic_chess_save.json")

PIECE_VALUES = {"p": 1, "n": 3, "b": 3, "r": 5, "q": 9, "k": 0}
PIECE_NAMES_RU = {"p": "пешка", "n": "конь", "b": "слон",
                  "r": "ладья", "q": "ферзь", "k": "король"}


def console_say(message, kind="system"):
    """Single output gateway used by the extended developer commands."""
    if not CONSOLE_MUTED or kind in ("error", "success"):
        console_logs.append(">> " + str(message))
        del console_logs[:-500]


def board_to_text():
    """Return a compact, copy-friendly board representation."""
    rows = ["    a b c d e f g h"]
    for r, row in enumerate(board):
        rows.append(f" {8-r}  " + " ".join("." if p == " " else p for p in row))
    return "\n".join(rows)


def board_material():
    """Calculate material balance without assigning value to kings."""
    totals = {"white": 0, "black": 0}
    counts = {"white": {}, "black": {}}
    for row in board:
        for piece in row:
            if piece == " ":
                continue
            side = "white" if piece.islower() else "black"
            key = piece.lower()
            totals[side] += PIECE_VALUES[key]
            counts[side][key] = counts[side].get(key, 0) + 1
    return totals, counts


def locate_piece(letter):
    """Find every matching piece; letter is case-insensitive."""
    wanted = letter.lower()
    return [(r, c, board[r][c]) for r in range(8) for c in range(8)
            if board[r][c] != " " and board[r][c].lower() == wanted]


def make_game_snapshot():
    """Create a JSON-safe snapshot of mutable game state."""
    return {
        "version": 2,
        "saved_at": datetime.now().isoformat(timespec="seconds"),
        "board": [row[:] for row in board],
        "current_turn": current_turn,
        "turn_count": turn_count,
        "global_ply": global_ply,
        "players": {
            "white": {"name": player_white["name"], "abilities": player_white["abilities"][:]},
            "black": {"name": player_black["name"], "abilities": player_black["abilities"][:]}
        },
        "cooldowns": {side: dict(values) for side, values in ability_cooldowns.items()},
        "melted": [[r, c, expiry] for (r, c), expiry in melted_cells.items()],
        "shields": [list(cell) for cell in shielded_cells],
        "stats": dict(match_stats),
        "theme": active_theme
    }


def save_game_snapshot(path=None):
    """Persist a snapshot; return its destination or raise an informative error."""
    destination = path or CONSOLE_BACKUP_FILE
    snapshot = make_game_snapshot()
    with open(destination, "w", encoding="utf-8") as stream:
        json.dump(snapshot, stream, ensure_ascii=False, indent=2)
    return destination


def load_game_snapshot(path=None):
    """Load only validated game data; malformed files never partially mutate a match."""
    global board, current_turn, turn_count, global_ply, ability_cooldowns
    global melted_cells, shielded_cells
    source = path or CONSOLE_BACKUP_FILE
    with open(source, "r", encoding="utf-8") as stream:
        data = json.load(stream)

    new_board = data.get("board")
    if (not isinstance(new_board, list) or len(new_board) != 8 or
            any(not isinstance(row, list) or len(row) != 8 for row in new_board) or
            any(not isinstance(piece, str) or piece not in " prnbqkPRNBQK" or len(piece) != 1
                for row in new_board for piece in row)):
        raise ValueError("Файл содержит некорректную шахматную доску.")
    new_turn = data.get("current_turn")
    if new_turn not in ("white", "black"):
        raise ValueError("Некорректная сторона хода.")
    players = data.get("players", {})
    for side, target in (("white", player_white), ("black", player_black)):
        player_data = players.get(side, {})
        abilities = player_data.get("abilities", [])
        if not isinstance(abilities, list) or any(a not in ALL_ABILITIES for a in abilities):
            raise ValueError(f"Некорректный список способностей: {side}.")
    # All validation is complete; apply the snapshot.
    board = [row[:] for row in new_board]
    current_turn = new_turn
    turn_count = max(0, int(data.get("turn_count", 0)))
    global_ply = max(0, int(data.get("global_ply", 0)))
    for side, target in (("white", player_white), ("black", player_black)):
        player_data = players.get(side, {})
        target["name"] = str(player_data.get("name", target["name"]))[:28]
        target["abilities"] = list(dict.fromkeys(player_data.get("abilities", [])))
    raw_cd = data.get("cooldowns", {})
    ability_cooldowns = {
        side: {str(name): max(0, int(value)) for name, value in raw_cd.get(side, {}).items()
               if name in ALL_ABILITIES}
        for side in ("white", "black")
    }
    melted_cells = {}
    for item in data.get("melted", []):
        if isinstance(item, list) and len(item) == 3:
            r, c, expiry = map(int, item)
            if 0 <= r < 8 and 0 <= c < 8:
                melted_cells[(r, c)] = expiry
    shielded_cells = []
    for item in data.get("shields", []):
        if isinstance(item, list) and len(item) == 2:
            r, c = map(int, item)
            if 0 <= r < 8 and 0 <= c < 8 and (r, c) not in shielded_cells:
                shielded_cells.append((r, c))
    for key in match_stats:
        match_stats[key] = max(0, int(data.get("stats", {}).get(key, match_stats[key])))
    theme = data.get("theme")
    if theme in COSMIC_THEMES:
        apply_theme(theme)
    return source


def console_piece_at(args):
    """Parse row/column arguments and return a validated coordinate."""
    if len(args) < 2:
        raise ValueError("Нужны ROW и COL (0–7).")
    r, c = int(args[0]), int(args[1])
    if not (0 <= r < 8 and 0 <= c < 8):
        raise ValueError("ROW и COL должны быть от 0 до 7.")
    return r, c


def console_help_advanced():
    lines = [
        "--- DEVELOPER TOOLKIT V2 ---",
        "/save_game [путь] - сохранить партию в JSON",
        "/load_game [путь] - загрузить сохранение с проверкой данных",
        "/material - материальный баланс и количество фигур",
        "/locate p|r|n|b|q|k - найти все фигуры указанного типа",
        "/inspect ROW COL - подробная информация о клетке",
        "/move_list - легальные ходы всех фигур текущей стороны",
        "/threats - показать атакуемые клетки и шах",
        "/clone ROW COL ROW2 COL2 - скопировать фигуру в другую клетку",
        "/swap ROW COL ROW2 COL2 - поменять две клетки местами",
        "/clear_row ROW - очистить горизонталь",
        "/clear_column COL - очистить вертикаль",
        "/fill_empty white|black p|r|n|b|q|k - заполнить пустые клетки",
        "/promote ROW COL q|r|b|n - превратить фигуру в выбранную",
        "/protect ROW COL - добавить щит фигуре",
        "/unprotect ROW COL - снять щит",
        "/freeze ROW COL ХОДЫ - заморозить клетку на заданное число полуходов",
        "/unfreeze ROW COL - разморозить клетку",
        "/set_turns N - установить счётчик полных ходов",
        "/set_name white|black ИМЯ - задать имя фракции",
        "/macro save|delete|list|run НАЗВАНИЕ [КОМАНДЫ] - макросы консоли",
        "/batch КОМАНДА ; КОМАНДА - выполнить несколько команд",
        "/alias - список псевдонимов | /last - последняя команда",
        "/console_info - диагностика консоли и движка",
        "/quiet on|off - скрыть обычные сообщения",
        "/safe_mode on|off - запретить потенциально разрушительные команды",
        "/random_event - случайное событие | /backup - быстрое сохранение",
        "hydrogen_bomb (или nuke) - анимация падения бомбы и игровой взрыв",
        "mirror [on|off|toggle] - зеркалить ходы белых ходами чёрных",
        "Префикс / необязателен: можно вводить команды как help, save_game, hydrogen_bomb",
        "Координаты ROW/COL начинаются с нуля; A1 = (7,0).",
        "--------------------------------"
    ]
    console_logs.extend(">> " + line for line in lines)


def execute_advanced_console_command(command, args):
    """Handle V2 commands. Return True if the command name was recognized."""
    global board, current_turn, turn_count, global_ply, melted_cells
    global shielded_cells, CONSOLE_COMMAND_COUNT, CONSOLE_LAST_COMMAND
    global CONSOLE_MUTED, CONSOLE_VERBOSE, CONSOLE_SAFE_MODE
    CONSOLE_COMMAND_COUNT += 1
    CONSOLE_LAST_COMMAND = command

    destructive = {"/clear_row", "/clear_column", "/fill_empty", "/clone",
                   "/swap", "/promote", "/remove", "/reset", "/load_game",
                   "/hydrogen_bomb", "/hydrogenbomb", "/nuke"}
    if CONSOLE_SAFE_MODE and command in destructive:
        console_say("Команда заблокирована SAFE MODE. Используй /safe_mode off.", "error")
        return True

    try:
        if command in ("/save_game", "/backup"):
            path = " ".join(args) if args else None
            saved = save_game_snapshot(path)
            console_say(f"Сохранение создано: {saved}", "success")
        elif command == "/load_game":
            loaded = load_game_snapshot(" ".join(args) if args else None)
            console_say(f"Сохранение загружено: {loaded}", "success")
        elif command == "/material":
            totals, counts = board_material()
            for side in ("white", "black"):
                detail = ", ".join(f"{PIECE_NAMES_RU[k]}×{v}" for k, v in sorted(counts[side].items())) or "нет фигур"
                console_say(f"{side}: {totals[side]} очков материала | {detail}")
            console_say(f"Разница белые−чёрные: {totals['white'] - totals['black']:+d}")
        elif command == "/locate":
            if len(args) != 1 or args[0].lower() not in PIECE_VALUES:
                raise ValueError("Использование: /locate p|r|n|b|q|k")
            found = locate_piece(args[0])
            console_say(f"Найдено фигур {args[0].upper()}: {len(found)}")
            for r, c, piece in found:
                console_say(f"  {piece} на ({r},{c}) / {chr(97+c)}{8-r}")
        elif command == "/inspect":
            r, c = console_piece_at(args)
            piece = board[r][c]
            side = "пусто" if piece == " " else ("white" if piece.islower() else "black")
            console_say(f"Клетка ({r},{c}) {chr(97+c)}{8-r}: {piece!r}; сторона={side}; "
                        f"расплавлена={is_melted(r,c)}; щит={(r,c) in shielded_cells}")
            if piece != " ":
                console_say("Доступные ходы: " + str(get_valid_moves(r,c)))
        elif command == "/move_list":
            total = 0
            for r in range(8):
                for c in range(8):
                    piece = board[r][c]
                    if piece != " " and piece.islower() == (current_turn == "white"):
                        moves = get_valid_moves(r,c)
                        if moves:
                            total += len(moves)
                            console_say(f"{piece} ({r},{c}) -> {moves}")
            console_say(f"Всего доступно ходов: {total}")
        elif command == "/threats":
            enemy_white = current_turn == "black"
            attacked = []
            for r in range(8):
                for c in range(8):
                    if is_cell_attacked(r, c, enemy_white):
                        attacked.append(f"{chr(97+c)}{8-r}")
            console_say("Атакуемые клетки: " + (", ".join(attacked) if attacked else "нет"))
            console_say("Текущая сторона под шахом: " + ("ДА" if is_in_check(current_turn == "white") else "нет"))
        elif command in ("/clone", "/swap"):
            if len(args) != 4:
                raise ValueError(f"Использование: {command} ROW COL ROW2 COL2")
            r1, c1 = console_piece_at(args[:2])
            r2, c2 = console_piece_at(args[2:])
            if command == "/clone":
                if board[r1][c1] == " ":
                    raise ValueError("Исходная клетка пуста.")
                board[r2][c2] = board[r1][c1]
            else:
                board[r1][c1], board[r2][c2] = board[r2][c2], board[r1][c1]
            cosmic_log(f"{command}: ({r1},{c1}) <-> ({r2},{c2})")
        elif command in ("/clear_row", "/clear_column"):
            if len(args) != 1:
                raise ValueError(f"Использование: {command} N")
            index = int(args[0])
            if not 0 <= index < 8:
                raise ValueError("Индекс должен быть от 0 до 7.")
            if command == "/clear_row":
                board[index] = [" "] * 8
            else:
                for r in range(8):
                    board[r][index] = " "
            cosmic_log(f"Очищена {'строка' if command == '/clear_row' else 'колонка'} {index}.")
        elif command == "/fill_empty":
            if len(args) != 2 or args[0].lower() not in ("white", "black") or args[1].lower() not in PIECE_VALUES:
                raise ValueError("Использование: /fill_empty white|black p|r|n|b|q|k")
            piece = args[1].lower() if args[0].lower() == "white" else args[1].upper()
            changed = 0
            for r in range(8):
                for c in range(8):
                    if board[r][c] == " " and not is_melted(r,c):
                        board[r][c] = piece
                        changed += 1
            cosmic_log(f"Заполнено пустых клеток: {changed}.")
        elif command == "/promote":
            if len(args) != 3 or args[2].lower() not in "qrbn":
                raise ValueError("Использование: /promote ROW COL q|r|b|n")
            r, c = console_piece_at(args[:2])
            if board[r][c] == " " or board[r][c].lower() != "p":
                raise ValueError("В выбранной клетке нет пешки.")
            board[r][c] = args[2].lower() if board[r][c].islower() else args[2].upper()
            match_stats["promotions"] += 1
            cosmic_log(f"Пешка превращена в {board[r][c]}.")
        elif command in ("/protect", "/unprotect"):
            r, c = console_piece_at(args)
            if board[r][c] == " ":
                raise ValueError("Нельзя менять щит пустой клетки.")
            if command == "/protect":
                if (r,c) not in shielded_cells:
                    shielded_cells.append((r,c))
                console_say(f"Щит установлен на ({r},{c}).", "success")
            else:
                if (r,c) in shielded_cells:
                    shielded_cells.remove((r,c))
                console_say(f"Щит снят с ({r},{c}).")
        elif command in ("/freeze", "/unfreeze"):
            r, c = console_piece_at(args)
            if command == "/freeze":
                if len(args) != 3:
                    raise ValueError("Использование: /freeze ROW COL ХОДЫ")
                duration = max(1, min(1000, int(args[2])))
                melted_cells[(r,c)] = global_ply + duration
                console_say(f"Клетка ({r},{c}) закрыта на {duration} полуходов.")
            else:
                melted_cells.pop((r,c), None)
                console_say(f"Клетка ({r},{c}) восстановлена.")
        elif command == "/set_turns":
            if len(args) != 1:
                raise ValueError("Использование: /set_turns N")
            turn_count = max(0, min(999999, int(args[0])))
            console_say(f"Счётчик полных ходов: {turn_count}.", "success")
        elif command == "/set_name":
            if len(args) < 2 or args[0].lower() not in ("white", "black"):
                raise ValueError("Использование: /set_name white|black ИМЯ")
            target = player_white if args[0].lower() == "white" else player_black
            target["name"] = " ".join(args[1:])[:28]
            console_say(f"Новое имя: {target['name']}", "success")
        elif command == "/macro":
            if not args:
                raise ValueError("Использование: /macro save|delete|list|run НАЗВАНИЕ [КОМАНДЫ]")
            action = args[0].lower()
            name = args[1] if len(args) > 1 else ""
            if action == "list":
                console_say("Макросы: " + (", ".join(CONSOLE_MACROS) or "нет"))
            elif action == "save" and name and len(args) >= 3:
                CONSOLE_MACROS[name] = " ".join(args[2:])
                console_say(f"Макрос «{name}» сохранён.", "success")
            elif action == "delete" and name:
                CONSOLE_MACROS.pop(name, None)
                console_say(f"Макрос «{name}» удалён.")
            elif action == "run" and name in CONSOLE_MACROS:
                console_command_queue.put(CONSOLE_MACROS[name])
                console_say(f"Макрос «{name}» поставлен в очередь.")
            else:
                raise ValueError("Неверный формат макроса.")
        elif command == "/batch":
            raw = " ".join(args)
            commands = [part.strip() for part in raw.split(";") if part.strip()]
            if not commands or len(commands) > 20:
                raise ValueError("Укажи от 1 до 20 команд через ';'.")
            for item in commands:
                console_command_queue.put(item)
            console_say(f"В очередь добавлено команд: {len(commands)}.")
        elif command == "/alias":
            console_say("Псевдонимы: " + ", ".join(f"{k}={v}" for k,v in CONSOLE_ALIASES.items()))
        elif command == "/last":
            console_say("Последняя команда: " + (CONSOLE_LAST_COMMAND or "нет"))
        elif command == "/console_info":
            console_say(f"Команд обработано: {CONSOLE_COMMAND_COUNT}; очередь: {console_command_queue.qsize()}; "
                        f"логов: {len(console_logs)}; макросов: {len(CONSOLE_MACROS)}; "
                        f"поток консоли: {'запущен' if _console_window_started else 'не запущен'}.")
            console_say(f"Python {sys.version.split()[0]} | Pygame {pygame.version.ver} | экран {WIDTH}x{HEIGHT}")
        elif command in ("/quiet", "/safe_mode"):
            if len(args) != 1 or args[0].lower() not in ("on", "off"):
                raise ValueError(f"Использование: {command} on|off")
            enabled = args[0].lower() == "on"
            if command == "/quiet":
                CONSOLE_MUTED = enabled
            else:
                CONSOLE_SAFE_MODE = enabled
            console_say(f"{command}: {'ON' if enabled else 'OFF'}", "success")
        elif command in ("/mirror",):
            global MIRROR_MODE
            if len(args) > 1 or (args and args[0].lower() not in ("on", "off", "toggle")):
                raise ValueError("Использование: mirror [on|off|toggle]")
            if not args or args[0].lower() == "toggle":
                MIRROR_MODE = not MIRROR_MODE
            else:
                MIRROR_MODE = args[0].lower() == "on"
            console_say(f"Зеркальный режим: {'ВКЛ' if MIRROR_MODE else 'ВЫКЛ'}", "success")
        elif command in ("/hydrogen_bomb", "/hydrogenbomb", "/nuke"):
            # Кинематографическая игровая анимация падения бомбы и вспышки.
            global nuke_animation
            nuke_animation = {"start": pygame.time.get_ticks(), "duration": 2600, "target": (3, 3)}
            # Аркадный эффект только внутри шахматной партии: уничтожает фигуры,
            # оставляя королей и защищённые фигуры.
            destroyed = 0
            for r in range(8):
                for c in range(8):
                    piece = board[r][c]
                    if piece != " " and piece.lower() != "k" and (r, c) not in shielded_cells:
                        board[r][c] = " "
                        destroyed += 1
                        add_particle_burst((r, c), color=(255, 105, 35), amount=5)
            console_say(f"☢ HYDROGEN BOMB! Уничтожено фигур: {destroyed}. Короли и защищённые фигуры уцелели.", "success")
            cosmic_log("☢ Гипотетический игровой взрыв: доска очищена от незащищённых фигур.")
        elif command == "/random_event":
            pick_random_event()
        else:
            return False
    except (ValueError, TypeError, OSError, json.JSONDecodeError) as exc:
        console_say(f"Ошибка команды {command}: {exc}", "error")
    return True



def execute_console_command(cmd_text):
    global is_admin, console_logs, show_upgrade_menu, draft_phase, generated_upgrades, show_console
    global manual_menu, current_turn, turn_count, game_over_winner, selected_piece, possible_moves
    global draft_rerolls, ability_cooldowns, melted_cells, shielded_cells
    global particles_enabled, show_coordinates, show_fps
    cmd_text = cmd_text.strip()
    if not is_admin:
        if cmd_text == "123":
            is_admin = True
            console_logs.append(">> Доступ одобрен. Введите /help.")
        else:
            console_logs.append(">> Неверный пароль.")
        return
    parts = cmd_text.split()
    if not parts:
        return
    # Пользователь может вводить команды как со слешем, так и без него.
    raw_command = parts[0].lower()
    command = raw_command if raw_command.startswith("/") else "/" + raw_command
    args = parts[1:]
    command = CONSOLE_ALIASES.get(command, command)
    console_logs.append(f"[ADMIN]: {cmd_text}")

    if execute_advanced_console_command(command, args):
        return

    if command == "/open_console":
        open_external_console()
        console_logs.append(">> Отдельная консоль открыта.")
    elif command == "/help":
        for line in [
            "--- КОМАНДЫ РАЗРАБОТЧИКА (слеш / необязателен) ---",
            "/help - список команд | /clear - очистить логи | /open_console - отдельная консоль",
            "/add_white N, /add_black N - выдать способность 1-10",
            "/add_all_white, /add_all_black - выдать все способности",
            "/clear_white, /clear_black - убрать способности фракции",
            "/open_menu - открыть меню драфта | /close_menu - закрыть",
            "/draft_now - запустить обычный драфт для обеих сторон",
            "/reset - перезапустить партию | /turn white/black - сменить ход",
            "Активные способности: КД 4 своих хода; расплавленные клетки закрыты на 2 полных хода.",
            "/win white/black - завершить партию победой стороны",
            "/draw - завершить партию ничьей | /status - состояние игры",
            "/reroll_draft - один бесплатный переброс карточек текущей стороны",
            "/list_abilities - список способностей и номеров",
            "/clear_cooldowns - сбросить все перезарядки",
            "/set_cd white/black НОМЕР ХОДОВ - установить КД способности",
            "/spawn white/black p|r|n|b|q|k ROW COL - поставить фигуру",
            "/remove ROW COL - убрать фигуру | /melt ROW COL - расплавить клетку",
            "/give_white_all /give_black_all - выдать все силы",
            "/board - вывести доску в консоль | /help_more - расширенные функции",
            "/themes, /theme, /particles, /event, /stats, /history, /hint",
            "help_v2 - новые команды | save_game/load_game - сохранения | hydrogen_bomb - игровой взрыв",
            "/material, /locate, /inspect, /move_list, /threats - анализ доски",
            "/clone, /swap, /clear_row, /clear_column, /fill_empty, /promote - редактор",
            "/protect, /unprotect, /freeze, /unfreeze - управление клетками",
            "/macro, /batch, /alias, /last, /console_info - инструменты консоли",
            "/set_turns, /set_name, /quiet, /safe_mode, /random_event - настройки",
            "Новые способности: Пульсар, Гравитационный рывок, Хроно-ловушка,",
            "Орбитальный щит, Метеоритный след, Зеркальный барьер",
            "----------------------------"]:
            console_logs.append(line)
    elif command == "/help_v2":
        console_help_advanced()
    elif command == "/clear":
        console_logs = [">> Логи очищены."]
    elif command in ("/add_white", "/add_black"):
        if len(args) != 1 or not args[0].isdigit() or not 1 <= int(args[0]) <= len(ALL_ABILITIES):
            console_logs.append(f">> Использование: {command} <1-{len(ALL_ABILITIES)}>.")
        else:
            target = player_white if command == "/add_white" else player_black
            name = ALL_ABILITIES[int(args[0])-1]
            if name not in target["abilities"]:
                target["abilities"].append(name)
                console_logs.append(f">> Выдано: {name}")
            else:
                console_logs.append(">> Эта способность уже есть.")
    elif command in ("/add_all_white", "/add_all_black"):
        target = player_white if command.endswith("white") else player_black
        target["abilities"] = ALL_ABILITIES.copy()
        console_logs.append(">> Выданы все способности.")
    elif command in ("/clear_white", "/clear_black"):
        target = player_white if command.endswith("white") else player_black
        target["abilities"].clear()
        console_logs.append(">> Способности очищены.")
    elif command == "/open_menu":
        show_console = False
        manual_menu = True
        show_upgrade_menu = True
        draft_phase = "white"
        draft_rerolls = {"white": 1, "black": 1}
        generated_upgrades = generate_drop(draft_phase)
        console_logs.append(">> Меню драфта открыто. Выбери карточку мышью.")
    elif command == "/close_menu":
        manual_menu = False
        show_upgrade_menu = False
        draft_phase = None
        generated_upgrades = []
        console_logs.append(">> Меню закрыто.")
    elif command == "/draft_now":
        manual_menu = False
        show_upgrade_menu = True
        draft_phase = "white"
        generated_upgrades = generate_drop(draft_phase)
        console_logs.append(">> Запущен драфт белых, затем чёрных.")
    elif command == "/turn" and len(args) == 1 and args[0].lower() in ("white", "black"):
        current_turn = args[0].lower()
        selected_piece = None
        possible_moves = []
        console_logs.append(f">> Сейчас ходят: {current_turn}.")
    elif command == "/win" and len(args) == 1 and args[0].lower() in ("white", "black"):
        game_over_winner = args[0].lower()
        console_logs.append(">> Тестовое завершение партии.")
    elif command == "/draw":
        game_over_winner = "draw"
        console_logs.append(">> Установлена ничья.")
    elif command == "/status":
        console_logs.append(f">> Ход: {current_turn}; полный ход: {turn_count}; белые: {len(player_white['abilities'])} абилок; чёрные: {len(player_black['abilities'])} абилок; расплавлено клеток: {len(melted_cells)}.")
    elif command == "/cooldowns":
        for side in ("white", "black"):
            active = [f"{name}: {left}" for name, left in ability_cooldowns[side].items() if left > 0]
            console_logs.append(f">> {side}: " + (", ".join(active) if active else "все способности готовы"))
    elif command == "/clear_melt":
        melted_cells.clear()
        console_logs.append(">> Все расплавленные клетки восстановлены.")
    elif command == "/reroll_draft":
        if not show_upgrade_menu or draft_phase not in ("white", "black"):
            console_logs.append(">> Сначала откройте драфт: /open_menu.")
        elif draft_rerolls[draft_phase] <= 0:
            console_logs.append(">> Переброс этой стороны уже использован.")
        else:
            draft_rerolls[draft_phase] -= 1
            generated_upgrades = generate_drop(draft_phase)
            console_logs.append(">> Карточки обновлены. Остался 0 перебросов.")
    elif command == "/list_abilities":
        for i, name in enumerate(ALL_ABILITIES, 1):
            console_logs.append(f">> {i}. {name}")
    elif command == "/clear_cooldowns":
        ability_cooldowns = {"white": {}, "black": {}}
        console_logs.append(">> Все перезарядки сброшены.")
    elif command == "/set_cd" and len(args) == 3 and args[0].lower() in ("white", "black") and args[2].isdigit():
        side = args[0].lower()
        try:
            idx = int(args[1]) - 1
            name = ALL_ABILITIES[idx]
            ability_cooldowns[side][name] = max(0, int(args[2]))
            console_logs.append(f">> КД {name} для {side}: {ability_cooldowns[side][name]}.")
        except (ValueError, IndexError):
            console_logs.append(">> Использование: /set_cd white/black НОМЕР ХОДОВ")
    elif command == "/spawn" and len(args) == 4 and args[0].lower() in ("white", "black"):
        side, piece, row_s, col_s = args
        piece = piece.lower()
        if piece not in "prnbqk" or not row_s.isdigit() or not col_s.isdigit():
            console_logs.append(">> Использование: /spawn white/black p|r|n|b|q|k ROW COL")
        else:
            rr, cc = int(row_s), int(col_s)
            if not (0 <= rr < 8 and 0 <= cc < 8):
                console_logs.append(">> ROW и COL должны быть от 0 до 7.")
            else:
                board[rr][cc] = piece if side.lower() == "white" else piece.upper()
                console_logs.append(f">> Фигура поставлена на {rr},{cc}.")
    elif command == "/remove" and len(args) == 2 and all(v.isdigit() for v in args):
        rr, cc = map(int, args)
        if 0 <= rr < 8 and 0 <= cc < 8:
            board[rr][cc] = " "
            console_logs.append(f">> Клетка {rr},{cc} очищена.")
        else:
            console_logs.append(">> Координаты должны быть от 0 до 7.")
    elif command == "/melt" and len(args) == 2 and all(v.isdigit() for v in args):
        rr, cc = map(int, args)
        if 0 <= rr < 8 and 0 <= cc < 8:
            melted_cells[(rr, cc)] = global_ply + 4
            console_logs.append(f">> Клетка {rr},{cc} расплавлена на 2 полных хода.")
        else:
            console_logs.append(">> Координаты должны быть от 0 до 7.")
    elif command == "/board":
        for row in board:
            console_logs.append(">> " + " ".join(row))
    elif command in ("/give_white_all", "/give_black_all"):
        target = player_white if command == "/give_white_all" else player_black
        target["abilities"] = ALL_ABILITIES.copy()
        console_logs.append(">> Выданы все способности.")
    elif command == "/reset":
        reset_game()
        match_history.clear()
        achievements.clear()
        event_feed.clear()
        match_stats.update({"moves": 0, "captures": 0, "abilities": 0, "promotions": 0, "checks": 0})
        cosmic_log("Партия сброшена. Статистика и достижения очищены.")
    elif command == "/theme" and len(args) == 1:
        if not apply_theme(args[0].lower()):
            console_logs.append(">> Темы: nebula, emerald, sunset, ice, mono.")
    elif command == "/themes":
        console_logs.append(">> Темы: " + ", ".join(COSMIC_THEMES) + f" | активная: {active_theme}")
    elif command == "/particles" and len(args) == 1 and args[0].lower() in ("on", "off"):
        particles_enabled = args[0].lower() == "on"
        cosmic_log("Частицы: " + ("включены" if particles_enabled else "выключены"))
    elif command == "/event":
        pick_random_event()
    elif command == "/stats":
        console_logs.append(">> СТАТИСТИКА: " + " | ".join(f"{k}: {v}" for k,v in match_stats.items()))
        console_logs.append(f">> Достижения: {len(achievements)}/{len(ACHIEVEMENT_RULES)}")
    elif command == "/achievements":
        for title, (_, description) in ACHIEVEMENT_RULES.items():
            marker = "[X]" if title in achievements else "[ ]"
            console_logs.append(f">> {marker} {title}: {description}")
    elif command == "/history":
        if not match_history:
            console_logs.append(">> История ходов пока пуста.")
        for entry in match_history[-20:]:
            fr, to = entry["from"], entry["to"]
            console_logs.append(f">> #{entry['ply']} {entry['side']} {entry['piece']} ({fr[0]},{fr[1]}) -> ({to[0]},{to[1]})" + (" взятие" if entry["capture"] else ""))
    elif command == "/clear_history":
        match_history.clear()
        cosmic_log("История ходов очищена.")
    elif command == "/grant" and len(args) >= 2 and args[0].lower() in ("white", "black"):
        target = player_white if args[0].lower() == "white" else player_black
        matches = [name for name in ALL_ABILITIES if name.lower() == " ".join(args[1:]).lower()]
        if matches and matches[0] not in target["abilities"]:
            target["abilities"].append(matches[0]); cosmic_log(f"Выдано {matches[0]} стороне {args[0]}.")
        else:
            console_logs.append(">> Способность не найдена или уже есть. Используй /list_abilities.")
    elif command == "/revoke" and len(args) >= 2 and args[0].lower() in ("white", "black"):
        target = player_white if args[0].lower() == "white" else player_black
        name = " ".join(args[1:])
        if name in target["abilities"]:
            target["abilities"].remove(name)
            cosmic_log(f"Способность «{name}» удалена у {args[0]}.")
        else:
            console_logs.append(">> У этой стороны нет такой способности.")
    elif command == "/name" and len(args) >= 2 and args[0].lower() in ("white", "black"):
        target = player_white if args[0].lower() == "white" else player_black
        target["name"] = " ".join(args[1:])[:28]
        cosmic_log(f"Новое имя фракции: {target['name']}")
    elif command == "/coords" and len(args) == 1 and args[0].lower() in ("on", "off"):
        show_coordinates = args[0].lower() == "on"
        cosmic_log("Координаты " + ("включены" if show_coordinates else "выключены"))
    elif command == "/fps" and len(args) == 1 and args[0].lower() in ("on", "off"):
        show_fps = args[0].lower() == "on"
        cosmic_log("Счётчик FPS " + ("включён" if show_fps else "выключен"))
    elif command == "/hint":
        side = current_turn
        own = [(r,c) for r in range(8) for c in range(8) if board[r][c] != " " and board[r][c].islower() == (side == "white")]
        random.shuffle(own)
        hint = None
        for r,c in own:
            moves = get_valid_moves(r,c)
            if moves:
                hint = (r,c,moves[0]); break
        console_logs.append(">> Подсказка: " + (f"фигура ({hint[0]},{hint[1]}) может пойти на ({hint[2][0]},{hint[2][1]})." if hint else "легальных ходов нет."))
    elif command == "/heal_board":
        melted_cells.clear(); shielded_cells.clear()
        cosmic_log("Доска очищена от временных эффектов.")
    elif command == "/help_more":
        for line in ["--- COSMIC EXPANSION ---", "/theme nebula|emerald|sunset|ice|mono - сменить оформление", "/themes - список тем", "/particles on/off - частицы", "/event - случайное космическое событие", "/stats - статистика матча", "/achievements - достижения", "/history - последние ходы", "/clear_history - очистить историю", "/grant white/black НАЗВАНИЕ - выдать способность", "/revoke white/black НАЗВАНИЕ - забрать способность", "/name white/black ИМЯ - переименовать фракцию", "/coords on/off - координаты доски", "/fps on/off - счётчик FPS", "/hint - подсказка легального хода", "/heal_board - очистить временные эффекты", "Новые способности: Пульсар, Гравитационный рывок, Хроно-ловушка, Орбитальный щит, Метеоритный след, Зеркальный барьер."]:
            console_logs.append(line)
    else:
        console_logs.append(">> Неизвестная команда или неверные аргументы. Введите /help или /help_more.")



def is_melted(row, col):
    """True while a scorched square is still cooling down."""
    expiry = melted_cells.get((row, col))
    if expiry is None:
        return False
    if global_ply >= expiry:
        melted_cells.pop((row, col), None)
        return False
    return True


def start_ability_animation(name, origin, target=None, path=None, color=(80, 210, 255)):
    """Start a short screen-space effect and scorch the affected board tiles."""
    global ability_animation
    now = pygame.time.get_ticks()
    path = list(path or [])
    # A scorched square is unavailable for two complete rounds (four plies).
    # The ability's own ply is counted immediately after this function returns.
    if not path:
        path = [origin]
    for cell in path:
        if 0 <= cell[0] < 8 and 0 <= cell[1] < 8:
            melted_cells[cell] = global_ply + 5
    ability_animation = {
        "name": name, "origin": origin, "target": target or origin,
        "path": path, "color": color, "started": now, "duration": 950
    }


def ability_ready(side, name):
    return ability_cooldowns[side].get(name, 0) <= 0


def consume_ability(side, name, origin, target=None, path=None, color=(80, 210, 255)):
    ability_cooldowns[side][name] = 4
    match_stats["abilities"] += 1
    start_ability_animation(name, origin, target, path, color)
    add_particle_burst(target or origin, color, 22)


def advance_turn():
    """Finish the current side's turn, then tick the incoming side's cooldowns."""
    global current_turn, turn_count, global_ply
    current_turn = "black" if current_turn == "white" else "white"
    global_ply += 1
    if current_turn == "white":
        turn_count += 1
    for ability in list(ability_cooldowns[current_turn]):
        if ability_cooldowns[current_turn][ability] > 0:
            ability_cooldowns[current_turn][ability] -= 1


def draw_ability_effects():
    """Draw laser/comet/energy effects and the temporary molten-square overlay."""
    global ability_animation
    now = pygame.time.get_ticks()
    # Persistent scorched tiles: dark crust, orange glow and simple crack lines.
    for (r, c), expiry in list(melted_cells.items()):
        if global_ply >= expiry:
            melted_cells.pop((r, c), None)
            continue
        rect = pygame.Rect(BOARD_X + c * CELL_SIZE, BOARD_Y + r * CELL_SIZE, CELL_SIZE, CELL_SIZE)
        overlay = pygame.Surface((CELL_SIZE, CELL_SIZE), pygame.SRCALPHA)
        overlay.fill((95, 24, 12, 175))
        screen.blit(overlay, rect.topleft)
        pygame.draw.rect(screen, (255, 105, 25), rect, 2)
        pygame.draw.line(screen, (255, 190, 70), (rect.left + CELL_SIZE*0.25, rect.top + CELL_SIZE*0.2),
                         (rect.left + CELL_SIZE*0.58, rect.top + CELL_SIZE*0.52), 2)
        pygame.draw.line(screen, (255, 125, 35), (rect.left + CELL_SIZE*0.58, rect.top + CELL_SIZE*0.52),
                         (rect.left + CELL_SIZE*0.42, rect.bottom - CELL_SIZE*0.12), 2)
        left = max(0, expiry - global_ply)
        label = font_desc.render(str((left + 1) // 2), True, (255, 225, 180))
        screen.blit(label, (rect.x + 3, rect.y + 2))

    if not ability_animation:
        return
    elapsed = now - ability_animation["started"]
    duration = ability_animation["duration"]
    if elapsed >= duration:
        ability_animation = None
        return
    progress = max(0.0, min(1.0, elapsed / duration))
    # origin/target are board coordinates: (row, column), not nested tuples.
    origin_row, origin_col = ability_animation["origin"]
    target_row, target_col = ability_animation["target"]
    sx = BOARD_X + origin_col * CELL_SIZE + CELL_SIZE // 2
    sy = BOARD_Y + origin_row * CELL_SIZE + CELL_SIZE // 2
    ex = BOARD_X + target_col * CELL_SIZE + CELL_SIZE // 2
    ey = BOARD_Y + target_row * CELL_SIZE + CELL_SIZE // 2
    color = ability_animation["color"]
    name = ability_animation["name"]
    if name in ("Лазерный залп", "Космическая комета", "Призма епископа"):
        pygame.draw.line(screen, color, (sx, sy), (ex, ey), max(2, int(10 * (1-progress))))
        pygame.draw.line(screen, (255, 255, 235), (sx, sy), (ex, ey), max(1, int(3 * (1-progress))))
        radius = int(CELL_SIZE * (0.15 + 0.35 * progress))
        pygame.draw.circle(screen, color, (int(sx+(ex-sx)*progress), int(sy+(ey-sy)*progress)), radius, 3)
    elif name == "Космическая комета":
        pygame.draw.circle(screen, (255, 130, 35), (int(sx+(ex-sx)*progress), int(sy+(ey-sy)*progress)), int(CELL_SIZE*0.22))
    else:
        radius = int(CELL_SIZE * (0.2 + 1.1 * progress))
        pygame.draw.circle(screen, color, (sx, sy), radius, max(2, int(7*(1-progress))))
        pygame.draw.circle(screen, (235, 250, 255), (sx, sy), max(2, radius//2), 2)


def apply_screen_shake():
    """Briefly offset the completed frame for impact feedback."""
    if not ability_animation:
        return
    elapsed = pygame.time.get_ticks() - ability_animation["started"]
    if elapsed > 650:
        return
    import math
    strength = max(0, int(9 * (1 - elapsed / 650)))
    if strength:
        frame = screen.copy()
        screen.fill(SPACE_BLACK)
        screen.blit(frame, (random.randint(-strength, strength), random.randint(-strength, strength)))


def is_cell_attacked(row, col, by_white):
    for r in range(8):
        for c in range(8):
            p = board[r][c]
            if p == " " or p.islower() != by_white:
                continue
            if p.lower() == 'p':
                direction = -1 if by_white else 1
                if r + direction == row and abs(c - col) == 1:
                    return True
                continue
            if p.lower() == 'n':
                if (abs(r - row), abs(c - col)) in [(2,1), (1,2)]:
                    return True
                continue
            if p.lower() == 'k':
                if max(abs(r - row), abs(c - col)) == 1:
                    return True
                continue
            dirs = []
            if p.lower() == 'r':
                dirs = [(-1, 0), (1, 0), (0, -1), (0, 1)]
            elif p.lower() == 'b':
                dirs = [(-1, -1), (-1, 1), (1, -1), (1, 1)]
            elif p.lower() == 'q':
                dirs = [(-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)]
            for dr, dc in dirs:
                curr_r, curr_c = r + dr, c + dc
                while 0 <= curr_r < 8 and 0 <= curr_c < 8:
                    if curr_r == row and curr_c == col:
                        return True
                    if board[curr_r][curr_c] != " ":
                        break
                    curr_r += dr
                    curr_c += dc
    return False

def is_in_check(for_white):
    target_king = 'k' if for_white else 'K'
    for r in range(8):
        for c in range(8):
            if board[r][c] == target_king:
                return is_cell_attacked(r, c, not for_white)
    return False
def get_raw_moves(row, col):
    moves = []
    piece = board[row][col]
    if piece == " ":
        return moves
    is_white = piece.islower()
    if piece.lower() == 'p':
        direction = -1 if is_white else 1
        start_row = 6 if is_white else 1
        if 0 <= row + direction < 8 and board[row + direction][col] == " ":
            moves.append((row + direction, col))
            if row == start_row and board[row + 2 * direction][col] == " ":
                moves.append((row + 2 * direction, col))
        has_star_forge = "Звёздная кузница" in (player_white["abilities"] if is_white else player_black["abilities"])
        if has_star_forge and 0 <= row + 2 * direction < 8 and board[row + direction][col] == " " and board[row + 2 * direction][col] == " ":
            moves.append((row + 2 * direction, col))
        has_jetpack = "Реактивный ранец" in (player_white["abilities"] if is_white else player_black["abilities"])
        if has_jetpack and 0 <= row + 2 * direction < 8:
            if board[row + direction][col] != " " and board[row + 2 * direction][col] == " ":
                moves.append((row + 2 * direction, col))
        for dc in [-1, 1]:
            if 0 <= row + direction < 8 and 0 <= col + dc < 8:
                tgt = board[row + direction][col + dc]
                if tgt != " " and tgt.islower() != is_white:
                    moves.append((row + direction, col + dc))
        return moves
    if piece.lower() == 'n':
        for dr, dc in [(-2,-1),(-2,1),(-1,-2),(-1,2),(1,-2),(1,2),(2,-1),(2,1)]:
            r, c = row + dr, col + dc
            if 0 <= r < 8 and 0 <= c < 8 and (board[r][c] == " " or board[r][c].islower() != is_white):
                moves.append((r, c))
        return moves
    if piece.lower() == 'k':
        for dr in [-1, 0, 1]:
            for dc in [-1, 0, 1]:
                if dr == 0 and dc == 0:
                    continue
                r, c = row + dr, col + dc
                if 0 <= r < 8 and 0 <= c < 8 and (board[r][c] == " " or board[r][c].islower() != is_white):
                    moves.append((r, c))
        if not is_in_check(is_white):
            if is_white and not castle_rights["white_king_moved"]:
                if (not castle_rights["white_rook_h_moved"] and board[7][7] == "r"
                        and board[7][5] == " " and board[7][6] == " "):
                    if not is_cell_attacked(7, 5, False) and not is_cell_attacked(7, 6, False):
                        moves.append((7, 6))
                if (not castle_rights["white_rook_a_moved"] and board[7][0] == "r"
                        and board[7][1] == " " and board[7][2] == " " and board[7][3] == " "):
                    if not is_cell_attacked(7, 2, False) and not is_cell_attacked(7, 3, False):
                        moves.append((7, 2))
            elif not is_white and not castle_rights["black_king_moved"]:
                if (not castle_rights["black_rook_h_moved"] and board[0][7] == "R"
                        and board[0][5] == " " and board[0][6] == " "):
                    if not is_cell_attacked(0, 5, True) and not is_cell_attacked(0, 6, True):
                        moves.append((0, 6))
                if (not castle_rights["black_rook_a_moved"] and board[0][0] == "R"
                        and board[0][1] == " " and board[0][2] == " " and board[0][3] == " "):
                    if not is_cell_attacked(0, 2, True) and not is_cell_attacked(0, 3, True):
                        moves.append((0, 2))
        return moves
    dirs = []
    if piece.lower() == 'r':
        dirs = [(-1, 0), (1, 0), (0, -1), (0, 1)]
    elif piece.lower() == 'b':
        dirs = [(-1, -1), (-1, 1), (1, -1), (1, 1)]
    elif piece.lower() == 'q':
        dirs = [(-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)]
    for dr, dc in dirs:
        r, c = row + dr, col + dc
        while 0 <= r < 8 and 0 <= c < 8:
            if board[r][c] == " ":
                moves.append((r, c))
            elif board[r][c].islower() != is_white:
                moves.append((r, c))
                break
            else:
                break
            r += dr
            c += dc
    return moves

def get_valid_moves(row, col):
    raw_moves = get_raw_moves(row, col)
    valid_moves = []
    piece = board[row][col]
    is_white = piece.islower()
    for r, c in raw_moves:
        if is_melted(r, c):
            continue
        if board[r][c] != " " and board[r][c].lower() == "k":
            continue
        saved_piece = board[r][c]
        board[r][c] = piece
        board[row][col] = " "
        if not is_in_check(is_white):
            valid_moves.append((r, c))
        board[row][col] = piece
        board[r][c] = saved_piece
    return valid_moves

def has_legal_moves(for_white):
    for r in range(8):
        for c in range(8):
            piece = board[r][c]
            if piece != " " and piece.islower() == for_white:
                if get_valid_moves(r, c):
                    return True
    return False


def update_game_state():
    """Detect checkmate and stalemate after the side to move changes."""
    global game_over_winner
    side_is_white = current_turn == "white"
    if not has_legal_moves(side_is_white):
        if is_in_check(side_is_white):
            game_over_winner = "black" if side_is_white else "white"
        else:
            game_over_winner = "draw"


def _cast_ability_right_click_raw(row, col):
    piece = board[row][col]
    if piece == " ":
        return False
    is_white = piece.islower()
    abilities = player_white["abilities"] if is_white else player_black["abilities"]
    if current_turn == "white" and not is_white:
        return False
    if current_turn == "black" and is_white:
        return False
    if piece.lower() == 'p' and "Лазерный залп" in abilities:
        direction = -1 if is_white else 1
        for distance in (1, 2):
            target_row = row + distance * direction
            if not 0 <= target_row < 8:
                break
            target = board[target_row][col]
            if target != " ":
                if target.islower() != is_white and target.lower() != "k":
                    board[target_row][col] = " "
                    used_lasers.append((row, col))
                    return True
                return False
        return False
    if "Световой барьер" in abilities and (row, col) not in shielded_cells:
        shielded_cells.append((row, col))
        return True
    if piece.lower() == 'r' and "Космическая комета" in abilities:
        for direction in (-1, 1):
            curr_r = row + direction
            while 0 <= curr_r < 8:
                target = board[curr_r][col]
                if target != " ":
                    if target.islower() != is_white and target.lower() != "k":
                        board[curr_r][col] = " "
                        used_comets.append((row, col))
                        return True
                    break
                curr_r += direction
    if piece.lower() == 'n' and "Фазовый скачок" in abilities:
        # ПКМ по коню открывает выбор телепорта: ближайшая пустая клетка в радиусе 2.
        for dr in range(-2, 3):
            for dc in range(-2, 3):
                rr, cc = row + dr, col + dc
                if (dr or dc) and max(abs(dr), abs(dc)) <= 2 and 0 <= rr < 8 and 0 <= cc < 8 and board[rr][cc] == " " and not is_melted(rr, cc):
                    board[rr][cc] = piece
                    board[row][col] = " "
                    used_phase.append((row, col))
                    return True
    if piece.lower() == 'b' and "Призма епископа" in abilities:
        for dr, dc in ((-1,-1),(-1,1),(1,-1),(1,1)):
            rr, cc = row + dr, col + dc
            while 0 <= rr < 8 and 0 <= cc < 8:
                target = board[rr][cc]
                if target != " ":
                    if target.islower() != is_white and target.lower() != "k":
                        board[rr][cc] = " "
                        used_prism.append((row, col))
                        return True
                    break
                rr += dr; cc += dc
    if piece.lower() == 'q' and "Гравитационная волна" in abilities:
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                rr, cc = row + dr, col + dc
                if 0 <= rr < 8 and 0 <= cc < 8:
                    target = board[rr][cc]
                    tr, tc = rr + dr, cc + dc
                    if target != " " and target.islower() != is_white and target.lower() != "k" and 0 <= tr < 8 and 0 <= tc < 8 and board[tr][tc] == " ":
                        board[tr][tc] = target
                        board[rr][cc] = " "
                        return True
    if "Теневой шаг" in abilities and not used_shadow[current_turn]:
        # Соседняя пустая клетка; не позволяет королю войти под шах.
        for dr in (-1, 0, 1):
            for dc in (-1, 0, 1):
                rr, cc = row + dr, col + dc
                if (dr or dc) and 0 <= rr < 8 and 0 <= cc < 8 and board[rr][cc] == " " and not is_melted(rr, cc):
                    board[rr][cc] = piece
                    board[row][col] = " "
                    if is_in_check(is_white):
                        board[row][col] = piece
                        board[rr][cc] = " "
                        continue
                    used_shadow[current_turn] = True
                    return True
    return False


def cast_ability_right_click(row, col):
    piece = board[row][col]
    if piece == " ":
        return False
    side = "white" if piece.islower() else "black"
    if side != current_turn or is_melted(row, col):
        return False
    kind = piece.lower()
    abilities = player_white["abilities"] if side == "white" else player_black["abilities"]
    ability = None
    color = (90, 210, 255)
    if kind == "p" and "Лазерный залп" in abilities:
        ability, color = "Лазерный залп", (255, 65, 35)
    elif kind == "r" and "Космическая комета" in abilities:
        ability, color = "Космическая комета", (255, 135, 35)
    elif kind == "n" and "Фазовый скачок" in abilities:
        ability, color = "Фазовый скачок", (165, 90, 255)
    elif kind == "b" and "Призма епископа" in abilities:
        ability, color = "Призма епископа", (90, 245, 220)
    elif kind == "q" and "Гравитационная волна" in abilities:
        ability, color = "Гравитационная волна", (170, 100, 255)
    elif "Световой барьер" in abilities and (row, col) not in shielded_cells:
        ability, color = "Световой барьер", (80, 180, 255)
    elif "Теневой шаг" in abilities:
        ability, color = "Теневой шаг", (130, 100, 210)
    extra_candidates = {
        "q": "Пульсар", "n": "Гравитационный рывок", "b": "Хроно-ловушка",
        "k": "Орбитальный щит", "r": "Метеоритный след"
    }
    extra_name = extra_candidates.get(kind)
    if extra_name in abilities and ability_ready(side, extra_name):
        if expansion_ability(side, extra_name, row, col):
            return True
    if "Зеркальный барьер" in abilities and ability_ready(side, "Зеркальный барьер"):
        if expansion_ability(side, "Зеркальный барьер", row, col):
            return True
    if ability is None or not ability_ready(side, ability):
        return False

    before = [line[:] for line in board]
    ok = _cast_ability_right_click_raw(row, col)
    if not ok:
        extra_names = ("Пульсар", "Гравитационный рывок", "Хроно-ловушка",
                       "Орбитальный щит", "Метеоритный след", "Зеркальный барьер")
        for extra_name in extra_names:
            if extra_name in abilities and ability_ready(side, extra_name):
                if expansion_ability(side, extra_name, row, col):
                    return True
        return False

    # Find the moved/destroyed squares to scorch. Keep the effect local to the action.
    changed = []
    for rr in range(8):
        for cc in range(8):
            if before[rr][cc] != board[rr][cc] and (rr, cc) != (row, col):
                changed.append((rr, cc))
    path = []
    if ability in ("Лазерный залп", "Космическая комета"):
        direction = -1 if side == "white" else 1
        max_steps = 2 if ability == "Лазерный залп" else 7
        for step in range(1, max_steps + 1):
            rr = row + direction * step
            if not 0 <= rr < 8:
                break
            path.append((rr, col))
            if before[rr][col] != " ":
                break
    elif ability == "Призма епископа":
        for rr, cc in changed:
            path.append((rr, cc))
    else:
        path.extend(changed)
    target = changed[-1] if changed else (row, col)
    consume_ability(side, ability, (row, col), target, path, color)
    return True


def draw_nuke_animation():
    """Draw a purely fictional arcade bomb-drop sequence over the chess board."""
    global nuke_animation
    if not nuke_animation:
        return
    now = pygame.time.get_ticks()
    elapsed = now - nuke_animation["start"]
    duration = nuke_animation["duration"]
    if elapsed >= duration:
        nuke_animation = None
        return
    progress = max(0.0, min(1.0, elapsed / duration))
    cx = BOARD_X + BOARD_SIZE // 2
    top_y = BOARD_Y - int(CELL_SIZE * 1.4)
    impact_y = BOARD_Y + BOARD_SIZE // 2
    if progress < 0.72:
        fall = progress / 0.72
        y = int(top_y + (impact_y - top_y) * fall)
        # Bomb body, fins, nose and glowing trail.
        pygame.draw.line(screen, (255, 145, 55), (cx, y - 55), (cx, y - 5), 5)
        pygame.draw.ellipse(screen, (45, 48, 58), (cx - 13, y - 38, 26, 58))
        pygame.draw.polygon(screen, (190, 195, 205), [(cx - 13, y - 35), (cx, y - 58), (cx + 13, y - 35)])
        pygame.draw.polygon(screen, (220, 70, 35), [(cx - 12, y + 10), (cx - 28, y + 25), (cx - 8, y + 18)])
        pygame.draw.polygon(screen, (220, 70, 35), [(cx + 12, y + 10), (cx + 28, y + 25), (cx + 8, y + 18)])
    else:
        blast = (progress - 0.72) / 0.28
        radius = int(CELL_SIZE * (0.3 + blast * 5.5))
        alpha = int(220 * (1.0 - blast))
        overlay = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
        pygame.draw.circle(overlay, (255, 190, 70, alpha), (cx, impact_y), radius)
        pygame.draw.circle(overlay, (255, 245, 205, min(255, alpha + 25)),
                           (cx, impact_y), max(2, int(radius * 0.35)), max(1, int(CELL_SIZE * 0.12)))
        screen.blit(overlay, (0, 0))
        if blast < 0.65:
            label = font_title.render("☢ BOOOOM!", True, (255, 235, 180))
            screen.blit(label, (cx - label.get_width() // 2, impact_y - radius - 45))


def draw_background():
    screen.fill(SPACE_BLACK)
    draw_ambient_stars()

def draw_chess_board():
    white_in_check = is_in_check(True)
    black_in_check = is_in_check(False)
    for row in range(8):
        for col in range(8):
            rect = pygame.Rect(BOARD_X + col * CELL_SIZE, BOARD_Y + row * CELL_SIZE, CELL_SIZE, CELL_SIZE)
            color = BOARD_LIGHT if (row + col) % 2 == 0 else BOARD_DARK
            if selected_piece == (row, col):
                color = (40, 180, 100)
            pygame.draw.rect(screen, color, rect)
            pygame.draw.rect(screen, (15, 25, 50), rect, 1)
            if show_coordinates and (row == 7 or col == 0):
                coord_color = (205, 215, 235, 150)
                if row == 7:
                    coord = font_desc.render("abcdefgh"[col], True, coord_color[:3])
                    screen.blit(coord, (rect.right - coord.get_width() - 4, rect.bottom - coord.get_height() - 2))
                if col == 0:
                    coord = font_desc.render(str(8-row), True, coord_color[:3])
                    screen.blit(coord, (rect.x + 3, rect.y + 2))
            if (row, col) in shielded_cells:
                pygame.draw.rect(screen, PURPLE_EPIC, rect, 3, border_radius=4)
            if (row, col) in possible_moves:
                dot_surface = pygame.Surface((CELL_SIZE, CELL_SIZE), pygame.SRCALPHA)
                if board[row][col] == " ":
                    pygame.draw.circle(dot_surface, (46, 204, 113, 180), (CELL_SIZE//2, CELL_SIZE//2), CELL_SIZE//6)
                else:
                    pygame.draw.circle(dot_surface, (231, 76, 60, 180), (CELL_SIZE//2, CELL_SIZE//2), CELL_SIZE//2.3, 4)
                screen.blit(dot_surface, (rect.x, rect.y))
            piece = board[row][col]
            if piece != " ":
                if piece.lower() == "k" and ((piece.islower() and white_in_check) or (piece.isupper() and black_in_check)):
                    pulse = 2 + int((pygame.time.get_ticks() // 120) % 3)
                    pygame.draw.rect(screen, (255, 75, 75), rect, pulse, border_radius=5)
                symbol = PIECE_SYMBOLS.get(piece, piece)
                p_color = (200, 240, 255) if piece.islower() else (25, 25, 40)
                txt = font_pieces.render(symbol, True, p_color)
                screen.blit(txt, (rect.x + (CELL_SIZE - txt.get_width()) // 2, rect.y + (CELL_SIZE - txt.get_height()) // 2))

def draw_hud_panels():
    global ability_hover_rects
    ability_hover_rects = []
    left_rect = pygame.Rect(20, BOARD_Y, BOARD_X - 40, BOARD_SIZE)
    pygame.draw.rect(screen, GRAY_PANEL, left_rect, border_radius=15)
    pygame.draw.rect(screen, NEON_BLUE, left_rect, 2, border_radius=15)
    right_x = BOARD_X + BOARD_SIZE + 20
    right_rect = pygame.Rect(right_x, BOARD_Y, WIDTH - right_x - 20, BOARD_SIZE)
    pygame.draw.rect(screen, GRAY_PANEL, right_rect, border_radius=15)
    pygame.draw.rect(screen, NEON_RED, right_rect, 2, border_radius=15)
    w_title = font_ui.render(player_white["name"], True, WHITE)
    screen.blit(w_title, (left_rect.x + 20, left_rect.y + 20))
    for i, ab in enumerate(player_white["abilities"]):
        cd = ability_cooldowns["white"].get(ab, 0)
        label = f"• {ab}" + (f" [{cd}]" if cd else "")
        txt = font_desc.render(label, True, GOLD)
        pos = (left_rect.x + 20, left_rect.y + 70 + i * 25)
        screen.blit(txt, pos)
        ability_hover_rects.append((pygame.Rect(pos[0], pos[1], txt.get_width(), txt.get_height()), ab))
    b_title = font_ui.render(player_black["name"], True, WHITE)
    screen.blit(b_title, (right_rect.x + 20, right_rect.y + 20))
    for i, ab in enumerate(player_black["abilities"]):
        cd = ability_cooldowns["black"].get(ab, 0)
        label = f"• {ab}" + (f" [{cd}]" if cd else "")
        txt = font_desc.render(label, True, GOLD)
        pos = (right_rect.x + 20, right_rect.y + 70 + i * 25)
        screen.blit(txt, pos)
        ability_hover_rects.append((pygame.Rect(pos[0], pos[1], txt.get_width(), txt.get_height()), ab))
    moves_left = 10 - (turn_count % 10)
    top_txt = font_title.render(f"ХОДОВ ДО ДРАФТА СПОСОБНОСТЕЙ: {moves_left}", True, GOLD)
    screen.blit(top_txt, ((WIDTH - top_txt.get_width()) // 2, BOARD_Y - 60))
    event_txt = font_desc.render(current_event, True, (150, 190, 220))
    screen.blit(event_txt, ((WIDTH - event_txt.get_width()) // 2, BOARD_Y + BOARD_SIZE + 12))
    footer = font_desc.render("F2 событие  •  F3 частицы  •  F4 тема  •  F5 подсказка  •  Ё консоль", True, (105, 125, 155))
    screen.blit(footer, ((WIDTH - footer.get_width()) // 2, HEIGHT - footer.get_height() - 8))
    if show_fps:
        fps_txt = font_desc.render(f"FPS {int(clock.get_fps())}", True, (170, 190, 210))
        screen.blit(fps_txt, (WIDTH - fps_txt.get_width() - 18, 12))

def draw_ability_tooltip():
    mouse = pygame.mouse.get_pos()
    for rect, ability in ability_hover_rects:
        if rect.collidepoint(mouse):
            lines = []
            side = "white" if ability in player_white["abilities"] else "black"
            cd = ability_cooldowns[side].get(ability, 0)
            detail = ABILITY_INFO.get(ability, "Описание отсутствует.") + (f" Перезарядка: {cd} хода." if cd else " Способность готова.")
            words = detail.split()
            line = ""
            max_width = int(WIDTH * 0.25)
            for word in words:
                test = (line + " " + word).strip()
                if font_desc.size(test)[0] > max_width and line:
                    lines.append(line); line = word
                else:
                    line = test
            if line: lines.append(line)
            box_w = min(max_width + 24, WIDTH - 20)
            box_h = len(lines) * (font_desc.get_height() + 5) + 18
            x = min(mouse[0] + 18, WIDTH - box_w - 10)
            y = min(mouse[1] + 18, HEIGHT - box_h - 10)
            panel = pygame.Surface((box_w, box_h), pygame.SRCALPHA)
            panel.fill((8, 12, 28, 245))
            screen.blit(panel, (x, y))
            pygame.draw.rect(screen, GOLD, (x, y, box_w, box_h), 2, border_radius=7)
            for i, line in enumerate(lines):
                screen.blit(font_desc.render(line, True, WHITE), (x + 10, y + 8 + i * (font_desc.get_height() + 5)))
            break

def draw_hades_upgrade_menu():
    overlay = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
    overlay.fill((5, 5, 15, 240))
    screen.blit(overlay, (0, 0))
    menu_w, menu_h = int(WIDTH * 0.6), int(HEIGHT * 0.7)
    menu_x, menu_y = (WIDTH - menu_w) // 2, (HEIGHT - menu_h) // 2
    pygame.draw.rect(screen, (20, 20, 30), (menu_x, menu_y, menu_w, menu_h), border_radius=10)
    pygame.draw.rect(screen, GOLD, (menu_x, menu_y, menu_w, menu_h), 2, border_radius=10)
    active_name = player_white["name"] if draft_phase == "white" else player_black["name"]
    active_color = NEON_BLUE if draft_phase == "white" else NEON_RED
    t_surf = font_title.render(f"ВЫБОР СИЛЫ: {active_name}", True, active_color)
    screen.blit(t_surf, ((WIDTH - t_surf.get_width()) // 2, menu_y + 30))
    card_h = int(menu_h * 0.2)
    for i, upgrade in enumerate(generated_upgrades):
        card_y = menu_y + 120 + i * (card_h + 20)
        card_rect = pygame.Rect(menu_x + 40, card_y, menu_w - 80, card_h)
        mx, my = pygame.mouse.get_pos()
        bg_color = (40, 45, 65) if card_rect.collidepoint(mx, my) else (25, 28, 40)
        pygame.draw.rect(screen, bg_color, card_rect, border_radius=8)
        pygame.draw.rect(screen, upgrade["color"], card_rect, 1, border_radius=8)
        name_surf = font_ui.render(upgrade["name"], True, WHITE)
        rarity_surf = font_ui.render(upgrade["rarity"], True, upgrade["color"])
        screen.blit(name_surf, (card_rect.x + 30, card_rect.y + 15))
        screen.blit(rarity_surf, (card_rect.x + card_rect.width - rarity_surf.get_width() - 30, card_rect.y + 15))
        desc_surf = font_desc.render(upgrade["desc"], True, (180, 190, 200))
        screen.blit(desc_surf, (card_rect.x + 30, card_rect.y + 45))

def draw_developer_console():
    con_h = int(HEIGHT * 0.3)
    con_surface = pygame.Surface((WIDTH, con_h), pygame.SRCALPHA)
    con_surface.fill((15, 18, 30, 245))
    pygame.draw.line(con_surface, GOLD if is_admin else NEON_BLUE, (0, 0), (WIDTH, 0), 2)
    start_y = 15
    for log in console_logs[-9:]:
        log_color = (255, 215, 0) if "Успешно" in log or "КОМАНДЫ" in log else (46, 204, 113) if "ACTIVE" in log else WHITE
        if "Ошибка" in log:
            log_color = (231, 76, 60)
        txt_surf = font_console.render(log, True, log_color)
        con_surface.blit(txt_surf, (20, start_y))
        start_y += int(HEIGHT * 0.025)
    prompt = "[ADMIN] > " if is_admin else "[GUEST] Enter Password > "
    input_surf = font_console.render(prompt + console_input + "_", True, WHITE)
    con_surface.blit(input_surf, (20, con_h - int(HEIGHT * 0.04)))
    screen.blit(con_surface, (0, HEIGHT - con_h))

def apply_mirrored_black_reply(white_from, white_to):
    """Mirror a white move through the board centre and play it for black if legal."""
    if not MIRROR_MODE or current_turn != "black":
        return False
    (sr, sc), (dr, dc) = white_from, white_to
    black_from = (7 - sr, 7 - sc)
    black_to = (7 - dr, 7 - dc)
    br, bc = black_from
    if board[br][bc] == " " or board[br][bc].islower():
        cosmic_log("MIRROR: зеркальная чёрная фигура отсутствует — ответ пропущен.")
        return False
    legal = get_valid_moves(br, bc)
    if black_to not in legal:
        cosmic_log("MIRROR: зеркальный ход чёрных нелегален — ответ пропущен.")
        return False
    moving = board[br][bc]
    captured = board[black_to[0]][black_to[1]]
    record_move(black_from, black_to, moving, captured)
    board[black_to[0]][black_to[1]] = moving
    board[br][bc] = " "
    if (br, bc) in shielded_cells:
        shielded_cells.remove((br, bc))
        shielded_cells.append(black_to)
    advance_turn()
    cosmic_log(f"MIRROR: чёрные повторили ход {black_from} → {black_to}.")
    return True


def handle_click(pos, is_right_click=False):
    global selected_piece, turn_count, show_upgrade_menu, current_turn, generated_upgrades, draft_phase, possible_moves, game_over_winner, manual_menu, draft_rerolls
    if show_console or game_over_winner:
        return
    if show_upgrade_menu:
        if is_right_click:
            return
        menu_w, menu_h = int(WIDTH * 0.6), int(HEIGHT * 0.7)
        menu_x, menu_y = (WIDTH - menu_w) // 2, (HEIGHT - menu_h) // 2
        card_h = int(menu_h * 0.2)
        for i, upgrade in enumerate(generated_upgrades):
            card_y = menu_y + 120 + i * (card_h + 20)
            card_rect = pygame.Rect(menu_x + 40, card_y, menu_w - 80, card_h)
            if card_rect.collidepoint(pos):
                if draft_phase == "white":
                    if upgrade["name"] not in player_white["abilities"]:
                        player_white["abilities"].append(upgrade["name"])
                    draft_phase = "black"
                    generated_upgrades = generate_drop(draft_phase)
                else:
                    if upgrade["name"] not in player_black["abilities"]:
                        player_black["abilities"].append(upgrade["name"])
                    show_upgrade_menu = False
                    draft_phase = None
                    generated_upgrades = []
                    manual_menu = False
                return
    x, y = pos
    if BOARD_X <= x < BOARD_X + BOARD_SIZE and BOARD_Y <= y < BOARD_Y + BOARD_SIZE:
        col = (x - BOARD_X) // CELL_SIZE
        row = (y - BOARD_Y) // CELL_SIZE
        if is_right_click:
            if cast_ability_right_click(row, col):
                selected_piece = None
                possible_moves = []
                advance_turn()
                if current_turn == "white":
                    if turn_count % 10 == 0 and turn_count > 0:
                        show_upgrade_menu = True
                        draft_phase = "white"
                        draft_rerolls = {"white": 1, "black": 1}
                        generated_upgrades = generate_drop(draft_phase)
                update_game_state()
            return
        if selected_piece is None:
            piece = board[row][col]
            if piece != " " and not is_melted(row, col) and ((current_turn == "white" and piece.islower()) or (current_turn == "black" and piece.isupper())):
                selected_piece = (row, col)
                possible_moves = get_valid_moves(row, col)
        else:
            s_row, s_col = selected_piece
            piece = board[s_row][s_col]
            if piece.lower() == 'k' and board[row][col] != " " and board[row][col].islower() == piece.islower() and "Квантовая рокировка" in (player_white["abilities"] if current_turn == "white" else player_black["abilities"]) and not used_swap[current_turn] and ability_ready(current_turn, "Квантовая рокировка"):
                board[s_row][s_col], board[row][col] = board[row][col], board[s_row][s_col]
                if is_in_check(current_turn == "white"):
                    board[s_row][s_col], board[row][col] = board[row][col], board[s_row][s_col]
                    selected_piece = None
                    possible_moves = []
                    return
                used_swap[current_turn] = True
                consume_ability(current_turn, "Квантовая рокировка", (s_row, s_col), (row, col), [(s_row, s_col), (row, col)], (90, 230, 255))
                advance_turn()
                selected_piece = None
                possible_moves = []
                return
            if (row, col) in possible_moves:
                pawn_direction = -1 if current_turn == "white" else 1
                middle_piece = board[s_row + pawn_direction][s_col] if piece.lower() == "p" and 0 <= s_row + pawn_direction < 8 else " "
                target = board[row][col]
                recorded_capture = target if not (target != " " and (row, col) in shielded_cells) else " "
                white_move_from = (s_row, s_col) if current_turn == "white" else None
                white_move_to = (row, col) if current_turn == "white" else None
                record_move((s_row, s_col), (row, col), piece, recorded_capture)
                if target.lower() == 'k':
                    game_over_winner = "white" if target.isupper() else "black"
                if piece.lower() == 'k' and abs(s_col - col) == 2:
                    if col == 6:
                        board[row][5] = board[row][7]
                        board[row][7] = " "
                    elif col == 2:
                        board[row][3] = board[row][0]
                        board[row][0] = " "
                if piece == 'k':
                    castle_rights["white_king_moved"] = True
                elif piece == 'K':
                    castle_rights["black_king_moved"] = True
                elif piece == 'r' and s_row == 7 and s_col == 0:
                    castle_rights["white_rook_a_moved"] = True
                elif piece == 'r' and s_row == 7 and s_col == 7:
                    castle_rights["white_rook_h_moved"] = True
                elif piece == 'R' and s_row == 0 and s_col == 0:
                    castle_rights["black_rook_a_moved"] = True
                elif piece == 'R' and s_row == 0 and s_col == 7:
                    castle_rights["black_rook_h_moved"] = True
                if target != " " and (row, col) in shielded_cells:
                    shielded_cells.remove((row, col))
                    board[s_row][s_col] = " "
                else:
                    if (s_row, s_col) in shielded_cells:
                        shielded_cells.remove((s_row, s_col))
                        shielded_cells.append((row, col))
                    board[row][col] = board[s_row][s_col]
                    board[s_row][s_col] = " "
                    if board[row][col] == "p" and row == 0:
                        board[row][col] = "q"
                        match_stats["promotions"] += 1
                        cosmic_log("Белая пешка превратилась в ферзя!")
                        check_achievements()
                    elif board[row][col] == "P" and row == 7:
                        board[row][col] = "Q"
                        match_stats["promotions"] += 1
                        cosmic_log("Чёрная пешка превратилась в ферзя!")
                        check_achievements()
                # Passive pawn abilities also receive their own visual effect and cooldown.
                if piece.lower() == "p" and abs(row - s_row) == 2:
                    side = current_turn
                    abilities = player_white["abilities"] if side == "white" else player_black["abilities"]
                    start_row = 6 if side == "white" else 1
                    passive_name = None
                    passive_color = (70, 220, 255)
                    if middle_piece != " " and "Реактивный ранец" in abilities and ability_ready(side, "Реактивный ранец"):
                        passive_name, passive_color = "Реактивный ранец", (80, 220, 255)
                    elif s_row != start_row and "Звёздная кузница" in abilities and ability_ready(side, "Звёздная кузница"):
                        passive_name, passive_color = "Звёздная кузница", (255, 190, 70)
                    if passive_name:
                        consume_ability(side, passive_name, (s_row, s_col), (row, col),
                                        [(s_row + pawn_direction, s_col), (row, col)], passive_color)
                advance_turn()
                if white_move_from is not None and MIRROR_MODE:
                    apply_mirrored_black_reply(white_move_from, white_move_to)
                if current_turn == "white":
                    if turn_count % 10 == 0 and turn_count > 0:
                        show_upgrade_menu = True
                        draft_phase = "white"
                        draft_rerolls = {"white": 1, "black": 1}
                        generated_upgrades = generate_drop(draft_phase)
                update_game_state()
            selected_piece = None
            possible_moves = []

def draw_game_over_screen():
    overlay = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
    overlay.fill((5, 5, 15, 220))
    screen.blit(overlay, (0, 0))
    box_w, box_h = int(WIDTH * 0.5), int(HEIGHT * 0.4)
    box_x, box_y = (WIDTH - box_w) // 2, (HEIGHT - box_h) // 2
    pygame.draw.rect(screen, (20, 24, 40), (box_x, box_y, box_w, box_h), border_radius=15)
    is_draw = game_over_winner == "draw"
    color = GOLD if is_draw else (NEON_BLUE if game_over_winner == "white" else NEON_RED)
    pygame.draw.rect(screen, color, (box_x, box_y, box_w, box_h), 2, border_radius=15)
    name = "НИЧЬЯ" if is_draw else (player_white["name"] if game_over_winner == "white" else player_black["name"])
    win_txt = font_title.render("ПАТ! НИЧЬЯ" if is_draw else f"ФРАКЦИЯ {name} ПОБЕДИЛА!", True, color)
    info_txt = font_ui.render(f"Всего раундов продержалась система: {turn_count}", True, WHITE)
    esc_txt = font_desc.render("Нажмите ESC для выхода в открытый космос", True, (150, 160, 180))
    screen.blit(win_txt, ((WIDTH - win_txt.get_width()) // 2, box_y + 60))
    screen.blit(info_txt, ((WIDTH - info_txt.get_width()) // 2, box_y + 140))
    screen.blit(esc_txt, ((WIDTH - esc_txt.get_width()) // 2, box_y + 220))

init_ambient_stars()
clock = pygame.time.Clock()
running = True
while running:
    while not console_command_queue.empty():
        queued_command = console_command_queue.get()
        if queued_command == "__FOCUS_CONSOLE__":
            continue
        execute_console_command(queued_command)
    for event in pygame.event.get():
        if event.type == pygame.QUIT:
            running = False
        elif event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                running = False
            if event.key == pygame.K_BACKQUOTE and not game_over_winner:
                open_external_console()
            elif event.key == pygame.K_F2 and not game_over_winner:
                pick_random_event()
            elif event.key == pygame.K_F3:
                particles_enabled = not particles_enabled
                cosmic_log("Частицы " + ("включены" if particles_enabled else "выключены"))
            elif event.key == pygame.K_F4:
                theme_names = list(COSMIC_THEMES)
                next_index = (theme_names.index(active_theme) + 1) % len(theme_names)
                apply_theme(theme_names[next_index])
            elif event.key == pygame.K_F5 and not game_over_winner:
                execute_console_command("/hint")
        elif event.type == pygame.MOUSEBUTTONDOWN:
            if event.button == 1:
                handle_click(pygame.mouse.get_pos(), is_right_click=False)
            elif event.button == 3:
                handle_click(pygame.mouse.get_pos(), is_right_click=True)
                
    draw_background()
    draw_chess_board()
    draw_nuke_animation()
    draw_ability_effects()
    update_cosmic_particles()
    draw_hud_panels()
    draw_ability_tooltip()
    if show_upgrade_menu:
        draw_hades_upgrade_menu()
    if game_over_winner:
        draw_game_over_screen()
    apply_screen_shake()
    pygame.display.flip()
    clock.tick(60)

pygame.quit()
sys.exit()

