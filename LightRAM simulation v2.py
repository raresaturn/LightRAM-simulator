import pygame
import sys
import math
import random
from collections import deque

# ============================================================
# LightRAM Simulation V4.2 - Real Units + Non-Interfering Refresh
# ------------------------------------------------------------
# Cell model:
#
#   SHARED LIGHT
#       ↓
#   READ / WRITE MASK
#       ↓
#   ACTIVE LAYER
#       transparent when floating gate voltage is high enough
#       opaque when floating gate voltage is low
#       ↓
#   FLOATING GATE / CONTROL NODE
#       stores charge as electrons
#       creates field that controls active layer
#       ↓
#   PV LAYER
#       receives light only when active layer is open
#       ├── read signal to latch/SRAM
#       └── feedback/top-up to floating gate
#
# V4.2 change:
#   - READ mode: PV feedback ON, SRAM latch ON.
#   - REFRESH mode: PV feedback ON, SRAM latch OFF.
#   - Post-write refresh also does not disturb SRAM/latch.
#
# Controls:
#   Arrow keys = select cell
#   1          = write 1 / prime selected floating gate
#   0          = write 0 / drain selected floating gate
#   R          = read selected row into SRAM/latch
#   A          = auto-read selected row on/off
#   B          = background refresh scanner on/off
#   [ / ]      = background refresh slower/faster
#   G          = global light on/off
#   N          = random noise pulse
#   L / K      = floating-gate leakage up/down
#   P / O      = light power up/down
#   T / Y      = active threshold up/down
#   F / D      = PV current up/down
#   M / J      = floating gate capacitance up/down
#   C          = clear all cells
#   SPACE      = pause
#   ESC        = quit
# ============================================================

pygame.init()

# ----------------------------
# Display
# ----------------------------
WIDTH, HEIGHT = 1360, 860
screen = pygame.display.set_mode((WIDTH, HEIGHT))
pygame.display.set_caption("LightRAM V4.2 - Real Units + Non-Interfering Refresh")
clock = pygame.time.Clock()
FPS = 60

FONT = pygame.font.SysFont("consolas", 16)
SMALL = pygame.font.SysFont("consolas", 13)
BIG = pygame.font.SysFont("consolas", 24, bold=True)
TITLE = pygame.font.SysFont("consolas", 31, bold=True)

# ----------------------------
# Matrix
# ----------------------------
N = 8
CELL = 54
GAP = 8
GRID_X = 50
GRID_Y = 122

sel_r = 3
sel_c = 3
selected_read_row = 3

# ----------------------------
# Physical constants
# ----------------------------
E_CHARGE = 1.602176634e-19  # coulombs per electron

# ----------------------------
# Real-unit cell parameters
# ----------------------------
FG_CAP_FF = 1.0
FG_CAP_F = FG_CAP_FF * 1e-15

ACTIVE_THRESHOLD_MV = 50.0
ACTIVE_THRESHOLD_V = ACTIVE_THRESHOLD_MV / 1000.0

FG_MAX_MV = 120.0
FG_MAX_V = FG_MAX_MV / 1000.0

WRITE_PRIME_MV = 60.0
WRITE_PRIME_V = WRITE_PRIME_MV / 1000.0

LEAKAGE_E_PER_SEC = 10.0

PV_CURRENT_ON_NA = 50.0
PV_CURRENT_ON_A = PV_CURRENT_ON_NA * 1e-9

# Dark current is deliberately 0 by default.
# If enabled, it is treated as detector noise only, not automatic gate charging.
PV_DARK_CURRENT_FA = 0.0
PV_DARK_CURRENT_A = PV_DARK_CURRENT_FA * 1e-15

PV_READ_THRESHOLD_NA = 5.0
PV_READ_THRESHOLD_A = PV_READ_THRESHOLD_NA * 1e-9

LIGHT_POWER_REL = 1.0
ACTIVE_STEEPNESS_PER_V = 180.0

read_pulse_duration_ns = 5.0
read_pulse_duration_s = read_pulse_duration_ns * 1e-9

# Manual selected-row auto-read.
# This DOES update latch/SRAM because it represents repeated real reads.
auto_read = False
auto_interval = 0.70
auto_timer = 0.0

# Background refresh scanner.
# This DOES NOT update latch/SRAM. It only tops up floating gates.
background_refresh = True
refresh_scan_interval = 0.50
refresh_scan_timer = 0.0
refresh_scan_row = 0

global_light_enabled = True
paused = False

read_flash_timer = 0.0
read_flash_duration_visual = 0.16

# ----------------------------
# Derived physical quantities
# ----------------------------
def electrons_to_volts(electrons):
    if FG_CAP_F <= 0:
        return 0.0
    return (electrons * E_CHARGE) / FG_CAP_F


def volts_to_electrons(volts):
    if FG_CAP_F <= 0:
        return 0.0
    return (FG_CAP_F * volts) / E_CHARGE


def current_to_electrons(current_a, duration_s):
    return (current_a * duration_s) / E_CHARGE


def update_derived_values():
    global FG_CAP_F
    global ACTIVE_THRESHOLD_V, FG_MAX_V, WRITE_PRIME_V
    global ACTIVE_THRESHOLD_ELECTRONS, FG_MAX_ELECTRONS, WRITE_PRIME_ELECTRONS
    global PV_CURRENT_ON_A, PV_DARK_CURRENT_A, PV_READ_THRESHOLD_A
    global read_pulse_duration_s

    FG_CAP_F = FG_CAP_FF * 1e-15

    ACTIVE_THRESHOLD_V = ACTIVE_THRESHOLD_MV / 1000.0
    FG_MAX_V = FG_MAX_MV / 1000.0
    WRITE_PRIME_V = WRITE_PRIME_MV / 1000.0

    ACTIVE_THRESHOLD_ELECTRONS = volts_to_electrons(ACTIVE_THRESHOLD_V)
    FG_MAX_ELECTRONS = volts_to_electrons(FG_MAX_V)
    WRITE_PRIME_ELECTRONS = volts_to_electrons(WRITE_PRIME_V)

    PV_CURRENT_ON_A = PV_CURRENT_ON_NA * 1e-9
    PV_DARK_CURRENT_A = PV_DARK_CURRENT_FA * 1e-15
    PV_READ_THRESHOLD_A = PV_READ_THRESHOLD_NA * 1e-9

    read_pulse_duration_s = read_pulse_duration_ns * 1e-9


ACTIVE_THRESHOLD_ELECTRONS = 0.0
FG_MAX_ELECTRONS = 0.0
WRITE_PRIME_ELECTRONS = 0.0
update_derived_values()

# ----------------------------
# State arrays
# ----------------------------
fg_electrons = [[0.0 for _ in range(N)] for _ in range(N)]
pv_current_signal = [[0.0 for _ in range(N)] for _ in range(N)]

sram_row = [0 for _ in range(N)]
last_read_row = selected_read_row

row_flash = [0.0 for _ in range(N)]
col_flash = [0.0 for _ in range(N)]
cell_flash = [[0.0 for _ in range(N)] for _ in range(N)]

# Energy / event accounting
ops = 0
energy_prime_fj = 0.0
energy_drain_fj = 0.0
energy_light_fj = 0.0
energy_pv_feedback_fj = 0.0
energy_latch_fj = 0.0

E_PRIME_DRIVER_FJ = 2.0
E_DRAIN_DRIVER_FJ = 1.0
E_LIGHT_PULSE_FJ = 500.0
E_LATCH_FJ = 2.0

# Histories for selected cell
history_len = 430
hist_v_mv = deque([0.0] * history_len, maxlen=history_len)
hist_active = deque([0.0] * history_len, maxlen=history_len)
hist_pv_na = deque([0.0] * history_len, maxlen=history_len)
hist_latch = deque([0.0] * history_len, maxlen=history_len)

event_log = deque(maxlen=12)

# ----------------------------
# Colours
# ----------------------------
BG = (10, 13, 20)
PANEL = (20, 26, 38)
TEXT = (235, 238, 245)
DIM = (150, 160, 180)
BLUE = (80, 180, 255)
CYAN = (60, 220, 255)
GREEN = (80, 230, 120)
RED = (245, 80, 80)
YELLOW = (255, 210, 80)
ORANGE = (255, 150, 60)
PURPLE = (175, 120, 255)
GREY = (90, 100, 120)
WHITE = (250, 250, 255)

# ----------------------------
# Helpers
# ----------------------------
def clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def clamp_value(x, lo, hi):
    return max(lo, min(hi, x))


def draw_text(txt, x, y, font=FONT, colour=TEXT):
    surf = font.render(str(txt), True, colour)
    screen.blit(surf, (x, y))


def draw_centered(txt, rect, font=FONT, colour=TEXT):
    lines = str(txt).split("\n")
    total_h = len(lines) * font.get_height()
    y = rect.centery - total_h // 2
    for line in lines:
        surf = font.render(line, True, colour)
        x = rect.centerx - surf.get_width() // 2
        screen.blit(surf, (x, y))
        y += font.get_height()


def add_log(msg):
    event_log.appendleft(msg)


def cell_rect(r, c):
    x = GRID_X + c * (CELL + GAP)
    y = GRID_Y + r * (CELL + GAP)
    return pygame.Rect(x, y, CELL, CELL)


def active_transparency_from_electrons(electrons):
    v = electrons_to_volts(electrons)
    x = ACTIVE_STEEPNESS_PER_V * (v - ACTIVE_THRESHOLD_V)

    if x > 60:
        return 1.0
    if x < -60:
        return 0.0

    return 1.0 / (1.0 + math.exp(-x))


def pv_current_from_transparency(transparency):
    return PV_CURRENT_ON_A * LIGHT_POWER_REL * transparency


def logic_bit(r, c):
    return 1 if electrons_to_volts(fg_electrons[r][c]) >= ACTIVE_THRESHOLD_V else 0


def format_electrons(e):
    if e >= 1_000_000:
        return f"{e / 1_000_000:.2f}M e-"
    if e >= 1000:
        return f"{e / 1000:.2f}k e-"
    return f"{e:.1f} e-"


def format_current(a):
    aa = abs(a)
    if aa >= 1e-6:
        return f"{a * 1e6:.3f} µA"
    if aa >= 1e-9:
        return f"{a * 1e9:.3f} nA"
    if aa >= 1e-12:
        return f"{a * 1e12:.3f} pA"
    if aa >= 1e-15:
        return f"{a * 1e15:.3f} fA"
    return f"{a:.2e} A"


def format_energy_fj(fj):
    if fj >= 1_000_000:
        return f"{fj / 1_000_000:.3f} nJ"
    if fj >= 1000:
        return f"{fj / 1000:.3f} pJ"
    return f"{fj:.2f} fJ"


# ----------------------------
# Operations
# ----------------------------
def apply_read_pulse(row, source="READ", update_latch=True):
    """
    Physical row pulse.

    If update_latch=True:
        READ mode.
        PV feedback ON.
        SRAM/latch ON.

    If update_latch=False:
        REFRESH mode.
        PV feedback ON.
        SRAM/latch OFF.
        This means background refresh does not disturb the visible read buffer.
    """
    global ops, energy_light_fj, energy_pv_feedback_fj, energy_latch_fj
    global last_read_row, read_flash_timer

    if not global_light_enabled:
        add_log("Pulse blocked: light OFF")
        return

    ops += 1
    energy_light_fj += E_LIGHT_PULSE_FJ

    if update_latch:
        last_read_row = row

    read_flash_timer = read_flash_duration_visual

    for c in range(N):
        trans = active_transparency_from_electrons(fg_electrons[row][c])
        pv_current = pv_current_from_transparency(trans)

        # PV signal exists physically in both read and refresh modes.
        pv_current_signal[row][c] = pv_current

        # PV feedback/top-up is active in both read and refresh modes.
        added_e = current_to_electrons(pv_current, read_pulse_duration_s)

        old_e = fg_electrons[row][c]
        fg_electrons[row][c] = min(FG_MAX_ELECTRONS, fg_electrons[row][c] + added_e)
        actual_added_e = max(0.0, fg_electrons[row][c] - old_e)

        v = electrons_to_volts(fg_electrons[row][c])
        d_q = actual_added_e * E_CHARGE
        energy_pv_feedback_fj += (v * d_q) * 1e15

        # Latch/SRAM only updates during actual reads.
        # Background refresh and post-write refresh do NOT touch SRAM/latch.
        if update_latch:
            new_bit = 1 if pv_current >= PV_READ_THRESHOLD_A else 0
            if sram_row[c] != new_bit:
                energy_latch_fj += E_LATCH_FJ
            sram_row[c] = new_bit

    if update_latch:
        add_log(f"{source} row {row}: {''.join(str(b) for b in sram_row)}")
    else:
        if source != "BG":
            add_log(f"{source} row {row}: latch unchanged")


def background_refresh_step():
    """
    Cycles through rows and refreshes them one at a time.
    This does not update SRAM/latch.
    """
    global refresh_scan_row

    apply_read_pulse(refresh_scan_row, source="BG", update_latch=False)

    add_log(f"BG refresh row {refresh_scan_row}")

    refresh_scan_row += 1
    if refresh_scan_row >= N:
        refresh_scan_row = 0


def write_one_prime(r, c):
    """
    X/Y coincidence primes only selected cell.
    It only needs to push it above/near active threshold so PV feedback catches.
    Post-write refresh helps the 1 catch, but does not update SRAM/latch.
    """
    global ops, energy_prime_fj

    before = fg_electrons[r][c]
    fg_electrons[r][c] = min(FG_MAX_ELECTRONS, fg_electrons[r][c] + WRITE_PRIME_ELECTRONS)

    row_flash[r] = 1.0
    col_flash[c] = 1.0
    cell_flash[r][c] = 1.0

    ops += 1
    energy_prime_fj += E_PRIME_DRIVER_FJ

    # This is a write-support refresh, not a CPU read.
    # Therefore SRAM/latch should not update here.
    apply_read_pulse(r, source="POST-WRITE REFRESH", update_latch=False)

    after = fg_electrons[r][c]
    add_log(f"WRITE 1 ({r},{c}) +{format_electrons(after - before)}")


def write_zero_drain(r, c):
    """
    X/Y coincidence opens drain/reset path.
    Floating gate is hard drained to 0.
    This does not automatically update SRAM/latch.
    Press R to read the row afterward if desired.
    """
    global ops, energy_drain_fj

    before = fg_electrons[r][c]
    fg_electrons[r][c] = 0.0
    pv_current_signal[r][c] = 0.0

    row_flash[r] = 1.0
    col_flash[c] = 1.0
    cell_flash[r][c] = 1.0

    ops += 1
    energy_drain_fj += E_DRAIN_DRIVER_FJ

    add_log(f"WRITE 0 ({r},{c}) drained {format_electrons(before)}")


def random_noise():
    """
    Random weak disturbance, expressed in mV equivalent.
    Should normally fail unless thresholds are too low.
    """
    global ops, energy_prime_fj

    r = random.randrange(N)
    c = random.randrange(N)

    noise_mv = random.uniform(2.0, 18.0)
    noise_e = volts_to_electrons(noise_mv / 1000.0)

    fg_electrons[r][c] = min(FG_MAX_ELECTRONS, fg_electrons[r][c] + noise_e)

    cell_flash[r][c] = 0.8
    ops += 1
    energy_prime_fj += E_PRIME_DRIVER_FJ * 0.1

    add_log(f"NOISE ({r},{c}) +{noise_mv:.1f} mV")


def clear_all():
    global sram_row

    for r in range(N):
        for c in range(N):
            fg_electrons[r][c] = 0.0
            pv_current_signal[r][c] = 0.0
            cell_flash[r][c] = 0.0

    sram_row = [0 for _ in range(N)]
    add_log("All floating gates drained")


# ----------------------------
# Simulation update
# ----------------------------
def update_sim(dt):
    global auto_timer, read_flash_timer
    global refresh_scan_timer

    if paused:
        return

    # Floating gate leakage and PV signal visual decay.
    for r in range(N):
        for c in range(N):
            if fg_electrons[r][c] > 0:
                fg_electrons[r][c] = max(0.0, fg_electrons[r][c] - LEAKAGE_E_PER_SEC * dt)

            # Dark current is modelled only as read noise, not automatic FG charging.
            if PV_DARK_CURRENT_A > 0:
                pv_current_signal[r][c] = max(pv_current_signal[r][c], PV_DARK_CURRENT_A)

            pv_current_signal[r][c] *= 0.88
            cell_flash[r][c] *= 0.88

    for i in range(N):
        row_flash[i] *= 0.86
        col_flash[i] *= 0.86

    if read_flash_timer > 0:
        read_flash_timer = max(0.0, read_flash_timer - dt)

    # Auto selected-row read.
    # This is a real read, so it updates SRAM/latch.
    if auto_read and global_light_enabled:
        auto_timer += dt
        if auto_timer >= auto_interval:
            auto_timer = 0.0
            apply_read_pulse(selected_read_row, source="AUTO", update_latch=True)

    # Background refresh scanner.
    # This refreshes floating gates but does NOT update SRAM/latch.
    if background_refresh and global_light_enabled:
        refresh_scan_timer += dt
        if refresh_scan_timer >= refresh_scan_interval:
            refresh_scan_timer = 0.0
            background_refresh_step()

    # Selected cell histories.
    selected_e = fg_electrons[sel_r][sel_c]
    selected_v = electrons_to_volts(selected_e)
    selected_trans = active_transparency_from_electrons(selected_e)
    selected_pv_na = pv_current_signal[sel_r][sel_c] * 1e9
    selected_latch = sram_row[sel_c] if last_read_row == sel_r else 0

    hist_v_mv.append(selected_v * 1000.0)
    hist_active.append(selected_trans)
    hist_pv_na.append(selected_pv_na)
    hist_latch.append(float(selected_latch))


# ----------------------------
# Drawing
# ----------------------------
def draw_header():
    draw_text("LightRAM V4.2 - Non-Interfering Background Refresh", 28, 20, TITLE, WHITE)
    draw_text(
        "READ updates SRAM/latch. REFRESH only tops up floating gates and leaves latch unchanged.",
        30,
        58,
        FONT,
        DIM,
    )

    state = "1" if logic_bit(sel_r, sel_c) else "0"
    col = GREEN if state == "1" else RED
    box = pygame.Rect(1080, 20, 240, 62)
    pygame.draw.rect(screen, (18, 22, 32), box, border_radius=12)
    pygame.draw.rect(screen, col, box, 2, border_radius=12)
    draw_text(f"Selected ({sel_r},{sel_c})", box.x + 18, box.y + 12, SMALL, DIM)
    draw_text(f"LOGIC {state}", box.x + 18, box.y + 30, BIG, col)


def draw_matrix():
    draw_text("8×8 floating-gate LightRAM matrix", GRID_X, GRID_Y - 35, BIG, WHITE)
    draw_text(
        "blue row = selected/manual read row; purple marker = next background refresh row",
        GRID_X,
        GRID_Y - 10,
        SMALL,
        DIM,
    )

    # Selected read row visual.
    row_y = GRID_Y + selected_read_row * (CELL + GAP) + CELL // 2
    row_col = CYAN if read_flash_timer > 0 else (50, 90, 130)
    pygame.draw.line(
        screen,
        row_col,
        (GRID_X - 20, row_y),
        (GRID_X + N * (CELL + GAP) - GAP + 20, row_y),
        4,
    )

    # Background scan row marker.
    bg_y = GRID_Y + refresh_scan_row * (CELL + GAP) + CELL // 2
    pygame.draw.line(
        screen,
        PURPLE,
        (GRID_X - 30, bg_y),
        (GRID_X - 8, bg_y),
        5,
    )

    for r in range(N):
        for c in range(N):
            rect = cell_rect(r, c)

            e = fg_electrons[r][c]
            v = electrons_to_volts(e)
            v_mv = v * 1000.0
            trans = active_transparency_from_electrons(e)
            pv_a = pv_current_signal[r][c]
            bit = logic_bit(r, c)

            pygame.draw.rect(screen, (18, 23, 34), rect, border_radius=8)

            if bit:
                base = (20, int(70 + 130 * trans), 55)
            else:
                base = (70, 28, 34)

            if pv_a >= PV_READ_THRESHOLD_A:
                base = (
                    min(255, base[0] + 100),
                    min(255, base[1] + 100),
                    min(255, base[2] + 40),
                )

            inner = rect.inflate(-8, -8)
            pygame.draw.rect(screen, base, inner, border_radius=6)

            if r == sel_r and c == sel_c:
                border = CYAN
                bw = 4
            elif r == selected_read_row:
                border = BLUE
                bw = 2
            elif r == refresh_scan_row and background_refresh:
                border = PURPLE
                bw = 2
            elif row_flash[r] > 0.1 or col_flash[c] > 0.1:
                border = YELLOW
                bw = 2
            else:
                border = (70, 80, 100)
                bw = 1

            pygame.draw.rect(screen, border, rect, bw, border_radius=8)

            max_display = max(FG_MAX_ELECTRONS, 1.0)
            frac = clamp(e / max_display)
            bar = pygame.Rect(rect.x + 8, rect.bottom - 13, rect.width - 16, 6)
            pygame.draw.rect(screen, (10, 12, 18), bar, border_radius=3)
            fill = pygame.Rect(bar.x, bar.y, int(bar.width * frac), bar.height)
            pygame.draw.rect(screen, GREEN if bit else ORANGE, fill, border_radius=3)

            draw_text(str(bit), rect.x + 8, rect.y + 5, FONT, WHITE)
            draw_text(f"{v_mv:.0f}mV", rect.x + 20, rect.y + 8, SMALL, DIM)

            dot_col = YELLOW if pv_a >= PV_READ_THRESHOLD_A else GREY
            pygame.draw.circle(screen, dot_col, (rect.right - 11, rect.y + 12), 4)

    draw_text(f"manual row: {selected_read_row}", GRID_X, GRID_Y + N * (CELL + GAP) + 8, SMALL, BLUE)
    draw_text(f"BG next row: {refresh_scan_row}", GRID_X + 145, GRID_Y + N * (CELL + GAP) + 8, SMALL, PURPLE)
    draw_text("yellow dot = PV current above latch threshold", GRID_X + 285, GRID_Y + N * (CELL + GAP) + 8, SMALL, YELLOW)


def draw_cell_stack_panel():
    x, y, w, h = 610, 112, 435, 310
    panel = pygame.Rect(x, y, w, h)
    pygame.draw.rect(screen, PANEL, panel, border_radius=14)
    pygame.draw.rect(screen, (70, 85, 120), panel, 2, border_radius=14)

    draw_text("Selected Cell Stack", x + 18, y + 15, BIG, WHITE)

    e = fg_electrons[sel_r][sel_c]
    v = electrons_to_volts(e)
    v_mv = v * 1000.0
    trans = active_transparency_from_electrons(e)
    pv_a = pv_current_signal[sel_r][sel_c]
    bit = logic_bit(sel_r, sel_c)

    sx = x + 36
    sy = y + 64
    sw = 185
    layer_h = 35
    gap = 8

    layers = [
        ("LIGHT", CYAN),
        ("MASK", BLUE),
        ("ACTIVE LAYER", GREEN if trans > 0.5 else RED),
        ("FLOATING GATE", YELLOW),
        ("PV LAYER", YELLOW if pv_a >= PV_READ_THRESHOLD_A else GREY),
    ]

    for i, (name, col) in enumerate(layers):
        r = pygame.Rect(sx, sy + i * (layer_h + gap), sw, layer_h)
        pygame.draw.rect(screen, (18, 22, 32), r, border_radius=7)
        pygame.draw.rect(screen, col, r, 2, border_radius=7)
        draw_centered(name, r, SMALL, col)

    if bit and global_light_enabled:
        lx = sx + sw // 2
        for yy in range(sy - 10, sy + 4 * (layer_h + gap) + 25, 28):
            pygame.draw.line(screen, CYAN, (lx, yy), (lx, yy + 18), 3)
            pygame.draw.polygon(screen, CYAN, [(lx, yy + 20), (lx - 5, yy + 12), (lx + 5, yy + 12)])

    if pv_a >= PV_READ_THRESHOLD_A:
        pygame.draw.line(
            screen,
            GREEN,
            (sx + sw + 20, sy + 4 * (layer_h + gap) + 15),
            (sx + sw + 20, sy + 3 * (layer_h + gap) + 15),
            4,
        )
        pygame.draw.polygon(
            screen,
            GREEN,
            [
                (sx + sw + 20, sy + 3 * (layer_h + gap) + 5),
                (sx + sw + 12, sy + 3 * (layer_h + gap) + 17),
                (sx + sw + 28, sy + 3 * (layer_h + gap) + 17),
            ],
        )
        draw_text("PV top-up", sx + sw + 35, sy + 4 * (layer_h + gap) - 5, SMALL, GREEN)

    tx = x + 245
    draw_text(f"FG voltage: {v_mv:.2f} mV", tx, y + 65, FONT, YELLOW)
    draw_text(f"FG charge: {format_electrons(e)}", tx, y + 92, FONT, YELLOW)
    draw_text(f"Threshold: {ACTIVE_THRESHOLD_MV:.1f} mV", tx, y + 119, FONT, BLUE)
    draw_text(f"Active trans: {trans:.3f}", tx, y + 146, FONT, GREEN if trans > 0.5 else RED)
    draw_text(f"PV current: {format_current(pv_a)}", tx, y + 173, FONT, YELLOW if pv_a >= PV_READ_THRESHOLD_A else GREY)
    draw_text(f"Latch view: {sram_row[sel_c] if last_read_row == sel_r else '-'}", tx, y + 200, FONT, PURPLE)

    draw_text("Modes:", tx, y + 238, SMALL, CYAN)
    draw_text("READ: PV + latch ON", tx, y + 256, SMALL, DIM)
    draw_text("REFRESH: PV ON, latch OFF", tx, y + 274, SMALL, DIM)


def draw_controls_panel():
    x, y, w, h = 1070, 112, 250, 365
    panel = pygame.Rect(x, y, w, h)
    pygame.draw.rect(screen, PANEL, panel, border_radius=14)
    pygame.draw.rect(screen, (70, 85, 120), panel, 2, border_radius=14)

    draw_text("Controls", x + 18, y + 15, BIG, WHITE)

    lines = [
        "Arrows : select cell",
        "1      : write 1 / prime",
        "0      : write 0 / drain",
        "R      : read selected row",
        "A      : auto row read on/off",
        "B      : BG refresh on/off",
        "[ / ]  : BG slower/faster",
        "G      : global light on/off",
        "N      : random noise",
        "L / K  : leakage +/-",
        "P / O  : light power +/-",
        "T / Y  : threshold +/-",
        "F / D  : PV current +/-",
        "M / J  : FG capacitance +/-",
        "C      : clear all",
        "SPACE  : pause",
        "ESC    : quit",
    ]

    yy = y + 54
    for line in lines:
        draw_text(line, x + 18, yy, SMALL, TEXT)
        yy += 18

    draw_text(f"BG refresh: {'ON' if background_refresh else 'OFF'}", x + 18, y + h - 72, SMALL, GREEN if background_refresh else RED)
    draw_text(f"BG interval: {refresh_scan_interval:.2f}s", x + 18, y + h - 54, SMALL, CYAN)
    draw_text(f"Auto-read: {'ON' if auto_read else 'OFF'}", x + 18, y + h - 36, SMALL, GREEN if auto_read else RED)
    draw_text(f"Light: {'ON' if global_light_enabled else 'OFF'}", x + 18, y + h - 18, SMALL, CYAN if global_light_enabled else RED)


def draw_params_panel():
    x, y, w, h = 610, 440, 435, 190
    panel = pygame.Rect(x, y, w, h)
    pygame.draw.rect(screen, PANEL, panel, border_radius=14)
    pygame.draw.rect(screen, (70, 85, 120), panel, 2, border_radius=14)

    draw_text("Real-Unit Parameters", x + 18, y + 14, BIG, WHITE)

    full_cycle = refresh_scan_interval * N

    params = [
        ("FG capacitance", f"{FG_CAP_FF:.3f} fF", YELLOW),
        ("active threshold", f"{ACTIVE_THRESHOLD_MV:.1f} mV / {format_electrons(ACTIVE_THRESHOLD_ELECTRONS)}", BLUE),
        ("FG max", f"{FG_MAX_MV:.1f} mV / {format_electrons(FG_MAX_ELECTRONS)}", GREEN),
        ("write prime", f"{WRITE_PRIME_MV:.1f} mV / {format_electrons(WRITE_PRIME_ELECTRONS)}", ORANGE),
        ("FG leakage", f"{LEAKAGE_E_PER_SEC:.2f} e-/s", RED),
        ("PV full current", f"{PV_CURRENT_ON_NA:.2f} nA", CYAN),
        ("PV latch threshold", f"{PV_READ_THRESHOLD_NA:.2f} nA", YELLOW),
        ("read pulse", f"{read_pulse_duration_ns:.2f} ns", PURPLE),
        ("BG full cycle", f"{full_cycle:.2f} sec", PURPLE),
    ]

    yy = y + 50
    for name, val, col in params:
        draw_text(f"{name:18}", x + 18, yy, SMALL, DIM)
        draw_text(val, x + 190, yy, SMALL, col)
        yy += 15


def draw_energy_panel():
    x, y, w, h = 1070, 495, 250, 165
    panel = pygame.Rect(x, y, w, h)
    pygame.draw.rect(screen, PANEL, panel, border_radius=14)
    pygame.draw.rect(screen, (70, 85, 120), panel, 2, border_radius=14)

    total = energy_prime_fj + energy_drain_fj + energy_light_fj + energy_pv_feedback_fj + energy_latch_fj

    draw_text("Energy Model", x + 18, y + 14, BIG, WHITE)
    rows = [
        ("prime driver", energy_prime_fj),
        ("drain driver", energy_drain_fj),
        ("light pulses", energy_light_fj),
        ("PV stored", energy_pv_feedback_fj),
        ("latch", energy_latch_fj),
        ("TOTAL", total),
    ]

    yy = y + 48
    for name, val in rows:
        draw_text(f"{name:13}", x + 18, yy, SMALL, DIM)
        draw_text(format_energy_fj(val), x + 132, yy, SMALL, YELLOW if name == "TOTAL" else TEXT)
        yy += 17

    draw_text(f"ops: {ops}", x + 18, y + h - 20, SMALL, DIM)


def draw_sram_panel():
    x, y, w, h = 50, 675, 520, 120
    panel = pygame.Rect(x, y, w, h)
    pygame.draw.rect(screen, PANEL, panel, border_radius=14)
    pygame.draw.rect(screen, (70, 85, 120), panel, 2, border_radius=14)

    draw_text(f"SRAM / latch row buffer from last REAL read: row {last_read_row}", x + 18, y + 14, BIG, WHITE)

    bx = x + 28
    by = y + 60
    for i, bit in enumerate(sram_row):
        r = pygame.Rect(bx + i * 55, by, 42, 36)
        pygame.draw.rect(screen, (16, 20, 30), r, border_radius=7)
        pygame.draw.rect(screen, GREEN if bit else RED, r, 2, border_radius=7)
        draw_centered(str(bit), r, BIG, GREEN if bit else RED)

    draw_text("Background refresh does not change this buffer.", x + 18, y + 98, SMALL, DIM)


def draw_scope():
    x, y, w, h = 610, 650, 435, 160
    panel = pygame.Rect(x, y, w, h)
    pygame.draw.rect(screen, PANEL, panel, border_radius=14)
    pygame.draw.rect(screen, (70, 85, 120), panel, 2, border_radius=14)

    draw_text("Selected-cell scope", x + 18, y + 12, BIG, WHITE)
    scope = pygame.Rect(x + 20, y + 48, w - 40, h - 76)
    pygame.draw.rect(screen, (9, 12, 18), scope, border_radius=8)
    pygame.draw.rect(screen, (50, 60, 80), scope, 1, border_radius=8)

    max_mv = max(FG_MAX_MV, 1.0)
    th_frac = clamp(ACTIVE_THRESHOLD_MV / max_mv)
    th_y = scope.bottom - int(scope.height * th_frac)
    pygame.draw.line(screen, GREY, (scope.left, th_y), (scope.right, th_y), 1)

    def plot_scaled(hist, col, max_val):
        pts = []
        max_val = max(max_val, 1e-9)
        for i, val in enumerate(hist):
            frac = clamp(val / max_val)
            px = scope.left + int(i * scope.width / (history_len - 1))
            py = scope.bottom - int(scope.height * frac)
            pts.append((px, py))
        if len(pts) > 1:
            pygame.draw.lines(screen, col, False, pts, 2)

    plot_scaled(hist_v_mv, YELLOW, FG_MAX_MV)
    plot_scaled(hist_active, GREEN, 1.0)
    plot_scaled(hist_pv_na, CYAN, max(PV_CURRENT_ON_NA, 1.0))
    plot_scaled(hist_latch, PURPLE, 1.0)

    draw_text("yellow=mV", scope.left + 5, scope.bottom + 8, SMALL, YELLOW)
    draw_text("green=active", scope.left + 90, scope.bottom + 8, SMALL, GREEN)
    draw_text("cyan=PV nA", scope.left + 205, scope.bottom + 8, SMALL, CYAN)
    draw_text("purple=latch", scope.left + 318, scope.bottom + 8, SMALL, PURPLE)


def draw_log():
    x, y, w, h = 1070, 675, 250, 135
    panel = pygame.Rect(x, y, w, h)
    pygame.draw.rect(screen, PANEL, panel, border_radius=14)
    pygame.draw.rect(screen, (70, 85, 120), panel, 2, border_radius=14)

    draw_text("Event Log", x + 18, y + 12, BIG, WHITE)
    yy = y + 46
    for msg in list(event_log)[:6]:
        draw_text(msg[:30], x + 18, yy, SMALL, DIM)
        yy += 15


def draw_explanation():
    x, y, w, h = 50, 625, 520, 36
    pygame.draw.rect(screen, (14, 20, 30), (x, y, w, h), border_radius=10)
    pygame.draw.rect(screen, (60, 90, 130), (x, y, w, h), 1, border_radius=10)
    draw_text(
        "READ updates latch. REFRESH only tops up FG. This prevents refresh/read interference.",
        x + 14,
        y + 10,
        SMALL,
        CYAN,
    )


def draw():
    screen.fill(BG)
    draw_header()
    draw_matrix()
    draw_cell_stack_panel()
    draw_controls_panel()
    draw_params_panel()
    draw_energy_panel()
    draw_sram_panel()
    draw_scope()
    draw_log()
    draw_explanation()


# ----------------------------
# Input handling
# ----------------------------
def handle_key(key):
    global sel_r, sel_c, selected_read_row
    global auto_read, paused, global_light_enabled
    global background_refresh, refresh_scan_interval, refresh_scan_row
    global LEAKAGE_E_PER_SEC, LIGHT_POWER_REL, ACTIVE_THRESHOLD_MV
    global PV_CURRENT_ON_NA
    global FG_CAP_FF

    if key == pygame.K_ESCAPE:
        pygame.quit()
        sys.exit()

    elif key == pygame.K_UP:
        sel_r = max(0, sel_r - 1)
        selected_read_row = sel_r

    elif key == pygame.K_DOWN:
        sel_r = min(N - 1, sel_r + 1)
        selected_read_row = sel_r

    elif key == pygame.K_LEFT:
        sel_c = max(0, sel_c - 1)

    elif key == pygame.K_RIGHT:
        sel_c = min(N - 1, sel_c + 1)

    elif key == pygame.K_1:
        write_one_prime(sel_r, sel_c)

    elif key == pygame.K_0:
        write_zero_drain(sel_r, sel_c)

    elif key == pygame.K_r:
        apply_read_pulse(sel_r, source="MANUAL", update_latch=True)

    elif key == pygame.K_a:
        auto_read = not auto_read
        add_log(f"Auto-read {'ON' if auto_read else 'OFF'}")

    elif key == pygame.K_b:
        background_refresh = not background_refresh
        add_log(f"BG refresh {'ON' if background_refresh else 'OFF'}")

    elif key == pygame.K_RIGHTBRACKET:
        refresh_scan_interval = clamp_value(refresh_scan_interval - 0.05, 0.05, 10.0)
        add_log(f"BG interval {refresh_scan_interval:.2f}s")

    elif key == pygame.K_LEFTBRACKET:
        refresh_scan_interval = clamp_value(refresh_scan_interval + 0.05, 0.05, 10.0)
        add_log(f"BG interval {refresh_scan_interval:.2f}s")

    elif key == pygame.K_g:
        global_light_enabled = not global_light_enabled
        add_log(f"Global light {'ON' if global_light_enabled else 'OFF'}")

    elif key == pygame.K_n:
        random_noise()

    elif key == pygame.K_l:
        LEAKAGE_E_PER_SEC = clamp_value(LEAKAGE_E_PER_SEC + 5.0, 0.0, 10000.0)
        add_log(f"Leakage {LEAKAGE_E_PER_SEC:.1f} e-/s")

    elif key == pygame.K_k:
        LEAKAGE_E_PER_SEC = clamp_value(LEAKAGE_E_PER_SEC - 5.0, 0.0, 10000.0)
        add_log(f"Leakage {LEAKAGE_E_PER_SEC:.1f} e-/s")

    elif key == pygame.K_p:
        LIGHT_POWER_REL = clamp_value(LIGHT_POWER_REL + 0.10, 0.0, 5.0)
        add_log(f"Light power {LIGHT_POWER_REL:.2f}")

    elif key == pygame.K_o:
        LIGHT_POWER_REL = clamp_value(LIGHT_POWER_REL - 0.10, 0.0, 5.0)
        add_log(f"Light power {LIGHT_POWER_REL:.2f}")

    elif key == pygame.K_t:
        ACTIVE_THRESHOLD_MV = clamp_value(ACTIVE_THRESHOLD_MV + 5.0, 5.0, 500.0)
        update_derived_values()
        add_log(f"Threshold {ACTIVE_THRESHOLD_MV:.1f} mV")

    elif key == pygame.K_y:
        ACTIVE_THRESHOLD_MV = clamp_value(ACTIVE_THRESHOLD_MV - 5.0, 5.0, 500.0)
        update_derived_values()
        add_log(f"Threshold {ACTIVE_THRESHOLD_MV:.1f} mV")

    elif key == pygame.K_f:
        PV_CURRENT_ON_NA = clamp_value(PV_CURRENT_ON_NA + 10.0, 0.0, 10000.0)
        update_derived_values()
        add_log(f"PV current {PV_CURRENT_ON_NA:.1f} nA")

    elif key == pygame.K_d:
        PV_CURRENT_ON_NA = clamp_value(PV_CURRENT_ON_NA - 10.0, 0.0, 10000.0)
        update_derived_values()
        add_log(f"PV current {PV_CURRENT_ON_NA:.1f} nA")

    elif key == pygame.K_m:
        old_cap = FG_CAP_FF
        FG_CAP_FF = clamp_value(FG_CAP_FF + 0.1, 0.05, 20.0)
        update_derived_values()
        add_log(f"FG cap {old_cap:.2f}->{FG_CAP_FF:.2f} fF")

    elif key == pygame.K_j:
        old_cap = FG_CAP_FF
        FG_CAP_FF = clamp_value(FG_CAP_FF - 0.1, 0.05, 20.0)
        update_derived_values()
        add_log(f"FG cap {old_cap:.2f}->{FG_CAP_FF:.2f} fF")

    elif key == pygame.K_c:
        clear_all()

    elif key == pygame.K_SPACE:
        paused = not paused
        add_log(f"Paused {'YES' if paused else 'NO'}")


# ----------------------------
# Main
# ----------------------------
def main():
    add_log("LightRAM V4.2 started")
    add_log("BG refresh won't touch latch")
    add_log("Press R to read into SRAM")
    add_log("Press 1/0 to write")

    while True:
        dt = clock.tick(FPS) / 1000.0

        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                pygame.quit()
                sys.exit()

            elif event.type == pygame.KEYDOWN:
                handle_key(event.key)

        update_sim(dt)
        draw()
        pygame.display.flip()


if __name__ == "__main__":
    main()
