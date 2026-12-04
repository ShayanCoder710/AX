#!/usr/bin/env python3
"""
AX  -  top-down pixel dungeon brawler (single file, no assets)

You are Shayan, a hero with a wrist device (the "Morpher").  Fight through
dungeon floors full of locked rooms, smart robots and six overlords.
Transform into 5 alien forms, dodge-roll through bullets, pick upgrades, go
deeper.

Run:   pip install pygame   then   python game.py

CONTROLS
  W A S D ................... move
  Arrow keys ................ aim + auto-fire (aim follows your movement)
  J / Z ..................... attack (hold)
  K / X ..................... special move (costs energy)
  Shift / Space ............. dodge roll (invulnerable for a moment)
  1 2 3 4 5 ................. EMBER / BASALT / ZEPHYR / VOLT / GLACIA
  Q ......................... back to Shayan
  TAB / B ................... switch weapon (Shayan form)
  F ......................... talk to NPCs / open the shop
  P / Esc ................... pause   (S or F5 = save the game)
  E ......................... save and go to the menu
"""
import http.client
import json
import math
import os
import queue
import random
import re
import sys
import threading
import time
import urllib.parse
import array
from collections import deque

import pygame

SW, SH = 1280, 720
PX = 4                       # pixel scale (low-res canvas -> screen)
LW, LH = SW // PX, SH // PX  # 320 x 180 canvas
FPS = 60
T = 16                       # tile size in canvas pixels
RW, RH = 30, 17              # room size in tiles
RPW, RPH = RW * T, RH * T

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
FONTS_DIR = os.path.join(BASE_DIR, "fonts")
SAVES_DIR = os.path.join(BASE_DIR, "saves")
os.makedirs(SAVES_DIR, exist_ok=True)

pygame.mixer.pre_init(22050, -16, 1, 512)
pygame.init()
window = pygame.display.set_mode((SW, SH), pygame.RESIZABLE)
pygame.display.set_caption("AX")
screen = pygame.Surface((SW, SH))
fullscreen = False
canvas = pygame.Surface((LW, LH))
clock = pygame.time.Clock()
HI_FILE = os.path.join(SAVES_DIR, "ax_hiscore.txt")
SAVE_FILE = os.path.join(BASE_DIR, "save.json")
SETTINGS_FILE = os.path.join(SAVES_DIR, "ax_settings.json")
_OLD_SAVE = os.path.join(SAVES_DIR, "shayan_save.json")
if not os.path.isfile(SAVE_FILE) and os.path.isfile(_OLD_SAVE):
    with open(_OLD_SAVE, "rb") as _fh:
        _blob = _fh.read()
    with open(SAVE_FILE, "wb") as _fh2:
        _fh2.write(_blob)
    try:
        os.remove(_OLD_SAVE)
    except OSError:
        pass

VOL = 1.0


def load_settings():
    global VOL
    try:
        with open(SETTINGS_FILE, encoding="utf-8") as fh:
            VOL = clamp(float(json.load(fh).get("vol", 1.0)), 0.0, 1.0)
    except Exception:
        VOL = 1.0


def save_settings():
    try:
        with open(SETTINGS_FILE, "w", encoding="utf-8") as fh:
            json.dump({"vol": round(VOL, 2)}, fh)
    except Exception:
        pass

OUT = (14, 10, 24)
WHITE = (255, 255, 255)

_PIX_FONT_PATH = os.path.join(FONTS_DIR, "PixelifySans-Regular.ttf")


# ----------------------------------------------------------------- helpers
def clamp(v, a, b):
    return max(a, min(b, v))


_ci_cache = {}


def ci(c):
    c = tuple(c)
    ent = _ci_cache.get(c)
    if ent is None:
        ent = (int(clamp(c[0], 0, 255)), int(clamp(c[1], 0, 255)), int(clamp(c[2], 0, 255)))
        _ci_cache[c] = ent
        if len(_ci_cache) > 2000:
            _ci_cache.clear()
    return ent


_shade_cache = {}


def shade(c, k):
    c = tuple(c)
    key = (c, round(k * 64) / 64)
    ent = _shade_cache.get(key)
    if ent is None:
        ent = ci((c[0] * k, c[1] * k, c[2] * k))
        _shade_cache[key] = ent
        if len(_shade_cache) > 2000:
            _shade_cache.clear()
    return ent


def mix(a, b, t):
    return ci((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t))


def angdiff(a, b):
    return (a - b + math.pi) % (2 * math.pi) - math.pi


class KState:
    __slots__ = ("k",)

    def __init__(self, pressed=()):
        self.k = set(pressed)

    def __getitem__(self, i):
        return i in self.k


NET_KEYS = (
            pygame.K_w, pygame.K_a, pygame.K_s, pygame.K_d,
            pygame.K_j, pygame.K_z,
            pygame.K_LEFT, pygame.K_RIGHT, pygame.K_UP, pygame.K_DOWN,
            pygame.K_SPACE, pygame.K_LSHIFT, pygame.K_RSHIFT,
            pygame.K_1, pygame.K_2, pygame.K_3, pygame.K_4, pygame.K_5,
            pygame.K_q, pygame.K_e, pygame.K_TAB, pygame.K_b, pygame.K_f, pygame.K_k, pygame.K_x)

PARTY_COLORS = {0: (255, 255, 255), 1: (120, 255, 180), 2: (255, 205, 120), 3: (150, 190, 255)}

_fonts = {}
_pfonts = {}


def _pix(sz):
    if os.path.isfile(_PIX_FONT_PATH):
        try:
            f = pygame.font.Font(_PIX_FONT_PATH, max(6, int(round(sz * 0.8))))
            f.set_anti_alias(True)
            return f
        except Exception:
            pass
    return pygame.font.Font(None, sz)


def font(sz):
    key = sz
    if key not in _fonts:
        _fonts[key] = _pix(sz)
    return _fonts[key]


def pfont(sz):
    key = sz
    if key not in _pfonts:
        _pfonts[key] = _pix(sz)
    return _pfonts[key]


_text_cache = {}


def text(surf, s, sz, x, y, col=WHITE, center=False, right=False, shadow=True):
    col = tuple(col)
    key = (s, sz, col, shadow)
    ent = _text_cache.get(key)
    if ent is None:
        SS = 3
        f = font(sz * SS)
        img = f.render(s, True, col)
        img = pygame.transform.smoothscale(img, (max(1, img.get_width() // SS), max(1, img.get_height() // SS)))
        sh = None
        if shadow:
            shm = f.render(s, True, (0, 0, 0))
            shm = pygame.transform.smoothscale(shm, (max(1, shm.get_width() // SS), max(1, shm.get_height() // SS)))
            sh = shm
        ent = (img, sh)
        _text_cache[key] = ent
        if len(_text_cache) > 1200:
            _text_cache.clear()
    img, sh = ent
    r = img.get_rect()
    if center:
        r.center = (int(x), int(y))
    elif right:
        r.topright = (int(x), int(y))
    else:
        r.topleft = (int(x), int(y))
    if sh is not None:
        surf.blit(sh, (r.x + 2, r.y + 2))
    surf.blit(img, r)


def wrap(s, n):
    out, line = [], ""
    for w in s.split():
        if line and len(line) + len(w) + 1 > n:
            out.append(line.strip())
            line = ""
        line += w + " "
    if line.strip():
        out.append(line.strip())
    return out


_ptc = {}


def ptext(c, s, x, y, col=WHITE, size=13):
    col = tuple(col)
    key = (s, col, size)
    img = _ptc.get(key)
    if img is None:
        a = pfont(size).render(s, False, col)
        d = pfont(size).render(s, False, OUT)
        img = pygame.Surface((a.get_width() + 2, a.get_height() + 2), pygame.SRCALPHA)
        for ox, oy in ((0, 1), (2, 1), (1, 0), (1, 2)):
            img.blit(d, (ox, oy))
        img.blit(a, (1, 1))
        if len(_ptc) > 500:
            _ptc.clear()
        _ptc[key] = img
    c.blit(img, (int(x - img.get_width() / 2), int(y - img.get_height() / 2)))


_glow = {}


def glow(surf, x, y, r, col, a=200):
    r = max(2, int(r))
    col = tuple(col)
    a = min(255, int(round(a / 8) * 8))
    key = (r, col, a)
    s = _glow.get(key)
    if s is None:
        s = pygame.Surface((r * 2, r * 2))
        step = max(1, r // 10)
        for i in range(r, 0, -step):
            k = (1 - i / r) ** 1.6 * a / 255
            pygame.draw.circle(s, ci((col[0] * k, col[1] * k, col[2] * k)), (r, r), i)
        _glow[key] = s
        if len(_glow) > 500:
            _glow.clear()
    surf.blit(s, (int(x - r), int(y - r)), special_flags=pygame.BLEND_ADD)


def rect_o(c, col, x, y, w, h):
    pygame.draw.rect(c, OUT, (int(x) - 1, int(y) - 1, int(w) + 2, int(h) + 2))
    pygame.draw.rect(c, col, (int(x), int(y), int(w), int(h)))


def circ_o(c, col, x, y, r):
    pygame.draw.circle(c, OUT, (int(x), int(y)), int(r) + 1)
    pygame.draw.circle(c, col, (int(x), int(y)), int(r))


def line_o(c, col, p1, p2, w=2):
    a = (int(p1[0]), int(p1[1]))
    b = (int(p2[0]), int(p2[1]))
    pygame.draw.line(c, OUT, a, b, w + 2)
    pygame.draw.line(c, col, a, b, w)


_shadow_cache = {}


def shadow(c, x, y, scale=1.0):
    k = int(scale * 10)
    s = _shadow_cache.get(k)
    if s is None:
        w, h = max(4, int(14 * scale)), max(2, int(6 * scale))
        s = pygame.Surface((w, h), pygame.SRCALPHA)
        pygame.draw.ellipse(s, (0, 0, 0, 110), (0, 0, w, h))
        _shadow_cache[k] = s
    c.blit(s, (int(x - s.get_width() / 2), int(y - s.get_height() / 2)))


# ------------------------------------------------------------------ sounds
def make_sound(freq, dur=0.12, vol=0.25, kind="square", slide=0.0, noise=False):
    try:
        sr = 22050
        n = int(sr * dur)
        buf = array.array("h")
        ph = 0.0
        for i in range(n):
            t = i / n
            ph += (freq + slide * t) / sr
            if noise:
                v = random.uniform(-1, 1)
            elif kind == "square":
                v = 1 if (ph % 1) < 0.5 else -1
            elif kind == "saw":
                v = 2 * (ph % 1) - 1
            else:
                v = math.sin(ph * 2 * math.pi)
            buf.append(int(v * (1 - t) ** 1.5 * vol * 32767))
        return pygame.mixer.Sound(buffer=buf)
    except Exception:
        return None


SND = {}


def init_sounds():
    SND["shot"] = make_sound(420, 0.07, 0.14, "square", -200)
    SND["flame"] = make_sound(200, 0.06, 0.1, noise=True)
    SND["punch"] = make_sound(150, 0.1, 0.3, "saw", -80)
    SND["hit"] = make_sound(240, 0.06, 0.18, noise=True)
    SND["zap"] = make_sound(900, 0.12, 0.18, "square", -600)
    SND["boom"] = make_sound(90, 0.35, 0.4, noise=True)
    SND["morph"] = make_sound(200, 0.4, 0.3, "sine", 900)
    SND["unmorph"] = make_sound(900, 0.3, 0.25, "sine", -700)
    SND["hurt"] = make_sound(130, 0.25, 0.35, "saw", -60)
    SND["pickup"] = make_sound(700, 0.1, 0.18, "sine", 500)
    SND["die"] = make_sound(120, 0.2, 0.3, noise=True)
    SND["roll"] = make_sound(260, 0.15, 0.15, "sine", 200)
    SND["door"] = make_sound(110, 0.4, 0.3, "saw", -40)
    SND["boss"] = make_sound(70, 0.8, 0.4, "saw", 40)
    SND["block"] = make_sound(500, 0.06, 0.2, "square", 0)
    SND["alert"] = make_sound(380, 0.18, 0.2, "square", 150)
    SND["shotgun"] = make_sound(170, 0.16, 0.32, "saw", -110)
    SND["smg"] = make_sound(520, 0.04, 0.12, "square", -120)
    SND["rail"] = make_sound(1300, 0.22, 0.22, "saw", -1100)
    SND["rocket"] = make_sound(120, 0.22, 0.3, "saw", -60)
    SND["buy"] = make_sound(500, 0.16, 0.2, "sine", 450)
    SND["talk"] = make_sound(330, 0.05, 0.14, "square", 60)
    SND["switch"] = make_sound(480, 0.14, 0.22, "sine", 720)


def sfx(name):
    s = SND.get(name)
    if s:
        try:
            s.play()
        except Exception:
            pass


def apply_volume():
    for s in SND.values():
        if s:
            try:
                s.set_volume(VOL)
            except Exception:
                pass


def set_volume(v):
    global VOL
    VOL = clamp(round(float(v), 2), 0.0, 1.0)
    apply_volume()
    save_settings()


# ------------------------------------------------------------------- forms
FORMS = [
    dict(name="Shayan", col=(38, 64, 110), skin=(48, 74, 118), accent=(96, 165, 250), speed=1.15, armor=1.0,
         fire_cd=12, sp_cost=15, sp_cd=50, key="Q", desc="Pick-up weapons / Piercing charge shot",
         passive="TAB switches weapons"),
    dict(name="EMBER", col=(225, 85, 30), skin=(255, 170, 40), accent=(255, 225, 80), speed=1.2, armor=1.0,
         fire_cd=4, sp_cost=24, sp_cd=52, key="1", desc="Flamethrower / Fire nova",
         passive="Fire spreads between nearby foes"),
    dict(name="BASALT", col=(125, 116, 106), skin=(150, 140, 130), accent=(255, 160, 50), speed=0.92, armor=0.5,
         fire_cd=19, sp_cost=28, sp_cd=58, key="2", desc="Smash cone / Ground slam",
         passive="Immune to knockback"),
    dict(name="ZEPHYR", col=(40, 185, 170), skin=(30, 150, 140), accent=(240, 255, 255), speed=2.0, armor=1.2,
         fire_cd=5, sp_cost=16, sp_cd=34, key="3", desc="Rapid shots / Dash strike",
         passive="Roll recharges much faster"),
    dict(name="VOLT", col=(125, 90, 235), skin=(170, 130, 255), accent=(255, 255, 110), speed=1.35, armor=1.0,
         fire_cd=11, sp_cost=28, sp_cd=62, key="4", desc="Chain lightning / Storm",
         passive="Lightning chains to 4 targets"),
    dict(name="GLACIA", col=(110, 185, 235), skin=(190, 235, 255), accent=(235, 250, 255), speed=1.3, armor=0.85,
         fire_cd=9, sp_cost=26, sp_cd=56, key="5", desc="Ice shards / Deep freeze",
         passive="Frozen foes take +40% damage"),
]

BOSSES = [
    dict(name="VEXIS", col=(120, 175, 215), glow=(190, 235, 255), hp=1.0, spd=0.50,
         style="blink", sig="hexbolt",
         pool=("hexbolt", "ring", "spiral", "aimed"), summon=("grunt", "gunner", "swarmer"), summons=3),
    dict(name="MORROW", col=(60, 105, 150), glow=(110, 220, 255), hp=1.15, spd=0.42,
         style="caster", sig="meteor",
         pool=("meteor", "summon", "ring", "aimed"), summon=("grunt", "gunner", "spire"), summons=3),
    dict(name="KARGOS", col=(150, 95, 50), glow=(255, 175, 70), hp=1.35, spd=0.66,
         style="rush", sig="charge2", cdmg=26,
         pool=("charge2", "charge2", "ring", "aimed"), summon=("grunt", "grunt"), summons=2),
    dict(name="NYXARA", col=(75, 140, 185), glow=(160, 235, 255), hp=0.9, spd=0.55,
         style="kite", sig="lance",
         pool=("lance", "aimed", "ring", "summon"), summon=("stalker", "sniper", "swarmer"), summons=3),
    dict(name="THRENOD", col=(130, 60, 95), glow=(255, 130, 160), hp=1.25, spd=0.50,
         style="circle", sig="gale",
         pool=("gale", "aimed", "summon", "ring"), summon=("gunner", "stalker"), summons=3),
    dict(name="OBRIZ", col=(120, 100, 90), glow=(255, 210, 120), hp=1.5, spd=0.40,
         style="tank", sig="pound",
         pool=("pound", "aimed", "ring", "summon"), summon=("aegis", "grunt"), summons=3),
    dict(name="SILTOTH", col=(45, 100, 120), glow=(120, 235, 255), hp=1.4, spd=0.50,
         style="kite", sig="acid",
         pool=("acid", "spiral", "aimed", "summon"), summon=("spitter", "swarmer", "grunt"), summons=3),
    dict(name="KHORVAK", col=(206, 168, 96), glow=(255, 210, 120), hp=1.7, spd=0.34,
         style="tank", sig="pound", cdmg=30,
         pool=("pound", "aimed", "ring", "summon"), summon=("grunt", "swarmer"), summons=3),
    dict(name="STELLARA", col=(235, 216, 150), glow=(255, 232, 150), hp=1.5, spd=0.52,
         style="caster", sig="meteor",
         pool=("meteor", "ring", "aimed", "summon"), summon=("aegis", "mender"), summons=3),
    dict(name="MAGVETH", col=(150, 44, 34), glow=(255, 90, 40), hp=1.6, spd=0.44,
         style="rush", sig="charge2", cdmg=28,
         pool=("charge2", "aimed", "ring", "summon"), summon=("brute", "spitter"), summons=3),
    dict(name="VHALEK", col=(92, 70, 112), glow=(200, 150, 255), hp=1.15, spd=0.52,
         style="blink", sig="hexbolt",
         pool=("hexbolt", "ring", "spiral", "aimed"), summon=("swarmer", "gunner"), summons=3),
    dict(name="THORNRAVE", col=(58, 112, 62), glow=(140, 255, 120), hp=1.35, spd=0.62,
         style="rush", sig="charge2", cdmg=24,
         pool=("charge2", "ring", "aimed", "summon"), summon=("swarmer", "grunt"), summons=3),
    dict(name="VULKAR", col=(150, 82, 50), glow=(255, 150, 60), hp=1.6, spd=0.38,
         style="tank", sig="pound", cdmg=26,
         pool=("pound", "aimed", "ring", "summon"), summon=("brute", "gunner"), summons=3),
    dict(name="KRISTAN", col=(112, 172, 212), glow=(185, 235, 255), hp=1.2, spd=0.54,
         style="kite", sig="lance",
         pool=("lance", "aimed", "ring", "summon"), summon=("sniper", "swarmer"), summons=3),
    dict(name="DUNMAR", col=(172, 142, 92), glow=(240, 205, 120), hp=1.3, spd=0.50,
         style="circle", sig="gale",
         pool=("gale", "aimed", "summon", "ring"), summon=("gunner", "stalker"), summons=3),
    dict(name="NETHAR", col=(82, 52, 122), glow=(175, 115, 255), hp=1.4, spd=0.46,
         style="caster", sig="meteor",
         pool=("meteor", "ring", "aimed", "summon"), summon=("spire", "swarmer"), summons=3),
    dict(name="MYCAEL", col=(82, 182, 152), glow=(150, 255, 205), hp=1.45, spd=0.50,
         style="kite", sig="acid",
         pool=("acid", "spiral", "aimed", "summon"), summon=("spitter", "swarmer"), summons=3),
    dict(name="PELAGOR", col=(62, 122, 152), glow=(145, 225, 255), hp=1.5, spd=0.52,
         style="circle", sig="gale",
         pool=("gale", "ring", "aimed", "summon"), summon=("spitter", "swarmer"), summons=3),
    dict(name="CINDRA", col=(112, 102, 98), glow=(255, 140, 80), hp=1.5, spd=0.46,
         style="rush", sig="pound", cdmg=24,
         pool=("pound", "aimed", "ring", "summon"), summon=("boomer", "grunt"), summons=3),
    dict(name="VOLTHYR", col=(92, 72, 200), glow=(145, 95, 255), hp=1.3, spd=0.56,
         style="blink", sig="hexbolt",
         pool=("hexbolt", "spiral", "aimed", "ring"), summon=("hex", "swarmer"), summons=3),
    dict(name="VITRA", col=(122, 212, 232), glow=(185, 245, 255), hp=1.35, spd=0.52,
         style="kite", sig="lance",
         pool=("lance", "aimed", "ring", "summon"), summon=("gargoyle", "swarmer"), summons=3),
    dict(name="AURELON", col=(212, 172, 82), glow=(255, 228, 140), hp=1.6, spd=0.50,
         style="caster", sig="meteor",
         pool=("meteor", "ring", "aimed", "summon"), summon=("aegis", "sniper"), summons=3),
    dict(name="PYRRHAX", col=(182, 52, 40), glow=(255, 110, 50), hp=1.7, spd=0.44,
         style="rush", sig="charge2", cdmg=28,
         pool=("charge2", "aimed", "ring", "summon"), summon=("brute", "boomer"), summons=3),
]

WEAPONS = [
    dict(name="BLASTER", desc="Fast, reliable energy bolts", cd=12, col=(180, 220, 255), glow=(210, 235, 255), len=9),
    dict(name="SCATTER", desc="Shotgun: 7 pellets, huge close damage", cd=30, col=(190, 130, 70), glow=(255, 190, 90), len=10),
    dict(name="PULSE SMG", desc="Extremely fast, low damage per shot", cd=4, col=(120, 200, 150), glow=(130, 255, 170), len=8),
    dict(name="RAILGUN", desc="Slow, pierces every enemy in line", cd=46, col=(120, 120, 200), glow=(190, 150, 255), len=12),
    dict(name="ROCKET", desc="Explosive rockets, area damage", cd=40, col=(170, 90, 80), glow=(255, 120, 70), len=11),
    dict(name="SNIPER", desc="Long-ranged piercing railshot", cd=24, col=(90, 210, 150), glow=(150, 255, 190), len=12),
    dict(name="MINIGUN", desc="Rapid 3-way burst", cd=4, col=(224, 168, 92), glow=(255, 206, 132), len=9),
    dict(name="ORBIT", desc="Radial discharge around you", cd=34, col=(170, 110, 230), glow=(220, 160, 255), len=8),
]

RELICS = [
    dict(name="AEGIS CORE", desc="+30 max shield", col=(120, 200, 255), fx="shield"),
    dict(name="TITAN PLATE", desc="+35 max HP", col=(255, 130, 90), fx="hp"),
    dict(name="RUNNER GEL", desc="+15% move speed", col=(150, 255, 130), fx="speed"),
    dict(name="OVERCLOCK", desc="+18% fire rate", col=(255, 220, 90), fx="fire"),
    dict(name="ARC REACTOR", desc="+shield & energy regen", col=(200, 140, 255), fx="regen"),
]

MOUNT = dict(name="HOVER TANK", cd=22, dmg=34, spd=2.6, max_hp=720)

ALLY_MAX_FIGHTS = 4
PET_MAX_FIGHTS = 6

class _AllyTarget:
    def __init__(self, a):
        self._a = a
        self.x, self.y = a["x"], a["y"]
        self.vx, self.vy = a.get("vx", 0.0), a.get("vy", 0.0)
        self.kx, self.ky, self.aim = 0.0, 0.0, 0.0
        self.dmg_mult, self.form, self.leech = 1.0, 0, 0
        self.hp, self.max_hp = a.get("hp", 1), a.get("max_hp", a.get("hp", 1))
        self.shield, self.max_shield, self.inv, self.roll, self.dash = 0, 0, 0, 0, 0
    def hurt(self, g, dmg, sx, sy):
        if isinstance(self._a, dict):
            self._a["hp"] = self._a.get("hp", 1) - dmg
        return False
    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        return 0.0

ALLY_TYPES = {
    "angel": dict(name="ANGEL", col=(255, 245, 205), glow=(255, 235, 150), accent=(255, 210, 110),
                  fire="holy", cd=18, dmg=9, spd=4.4, ranged=True),
    "devil": dict(name="DEVIL", col=(150, 40, 34), glow=(255, 90, 60), accent=(255, 140, 60),
                  fire="hell", cd=30, dmg=19, spd=3.0, ranged=True),
    "wisp": dict(name="WISP", col=(150, 240, 255), glow=(120, 230, 255), accent=(220, 255, 255),
                 fire="bolt", cd=12, dmg=4, spd=5.0, ranged=True),
    "sprout": dict(name="SPROUT", col=(110, 215, 120), glow=(100, 210, 110), accent=(180, 255, 160),
                   fire="melee", cd=46, dmg=14, spd=4.2, ranged=False),
    "mech": dict(name="WARDEN MECH", col=(190, 195, 215), glow=(150, 175, 230), accent=(255, 200, 120),
                 fire="pierce", cd=24, dmg=12, spd=3.4, ranged=True),
    "knight": dict(name="KNIGHT", col=(150, 164, 196), glow=(140, 175, 235), accent=(255, 208, 120),
                   fire="gun", cd=26, dmg=13, spd=3.4, ranged=True),
    "frost": dict(name="FROST WYRM", col=(175, 230, 255), glow=(150, 220, 255), accent=(230, 250, 255),
                  fire="frost", cd=20, dmg=9, spd=3.8, ranged=True),
}
FIRE_STYLES = {
    "holy": dict(col=(255, 240, 170), kind="nova", w=5, sp=4.6),
    "hell": dict(col=(255, 110, 60), kind="blast", w=5, sp=4.0),
    "bolt": dict(col=(150, 235, 255), kind="bolt", w=2, sp=6.0),
    "pierce": dict(col=(255, 200, 120), kind="rail", w=4, sp=8.0),
    "frost": dict(col=(180, 235, 255), kind="frost", w=3, sp=5.0),
    "gun": dict(col=(255, 205, 90), kind="bolt", w=3, sp=7.2),
}
THEME_ALLY = {
    "INFERNO": "angel", "MOLTEN ABYSS": "angel", "ASHEN REACH": "knight",
    "CELESTIAL GARDEN": "devil", "GOLDEN SANCTUM": "angel",
    "GLACIER WASTE": "frost", "FROZEN CORE": "frost", "GLASS CAVERN": "frost", "SUNDERED TIDE": "frost",
    "CRYPT": "wisp", "VOID SPIRE": "wisp", "NEON DOME": "mech",
    "FORGE": "mech", "DUSTWORN DUNES": "mech",
    "OVERGROWN VAULT": "sprout", "FUNGAL DEPTHS": "sprout", "SUNKEN TEMPLE": "sprout",
}


def _weapon_slots(p):
    n = len(p.weapons)
    slot_w, slot_h, gap = 84, 74, 14
    total = n * slot_w + max(0, n - 1) * gap
    x0 = (SW - total) // 2
    yb = SH - 114
    return [(idx, pygame.Rect(x0 + j * (slot_w + gap), yb, slot_w, slot_h))
            for j, idx in enumerate(p.weapons)]


def _sc(rgb, k):
    return tuple(max(0, min(255, int(v * k))) for v in rgb[:3])


def _draw_weg_icon(s, widx, cx, cy):
    w = WEAPONS[widx]
    co = tuple(w["col"]); gl = tuple(w["glow"])
    dk = _sc(co, 0.45); lt = _sc(co, 1.75)
    if widx == 0:      # BLASTER - energy pistol/rifle: thick body, thin barrel, grip + trigger
        pygame.draw.rect(s, dk, (cx - 18, cy - 8, 20, 17), border_radius=4)
        pygame.draw.rect(s, co, (cx - 18, cy - 8, 20, 13), border_radius=4)
        pygame.draw.rect(s, lt, (cx - 16, cy - 8, 16, 3), border_radius=1)
        pygame.draw.rect(s, gl, (cx - 6, cy - 12, 5, 4), border_radius=1)
        pygame.draw.rect(s, co, (cx + 2, cy - 3, 24, 6), border_radius=2)
        pygame.draw.rect(s, gl, (cx + 24, cy - 4, 4, 9), border_radius=1)
        glow(s, cx + 27, cy, 7, gl, 170)
        pygame.draw.polygon(s, dk, [(cx - 11, cy + 8), (cx - 3, cy + 8), (cx - 5, cy + 20), (cx - 13, cy + 20)])
        pygame.draw.rect(s, (10, 10, 18), (cx - 2, cy + 7, 4, 4))
    elif widx == 1:    # SCATTER - pump shotgun: stock + receiver + fat barrel + choke
        pygame.draw.rect(s, dk, (cx - 26, cy - 5, 10, 12), border_radius=2)
        pygame.draw.rect(s, _sc(co, 0.7), (cx - 16, cy - 8, 18, 15), border_radius=4)
        pygame.draw.rect(s, _sc(co, 1.15), (cx - 16, cy - 8, 18, 8), border_radius=4)
        pygame.draw.rect(s, co, (cx + 2, cy - 4, 24, 8), border_radius=2)
        pygame.draw.rect(s, _sc(co, 1.3), (cx + 2, cy - 4, 24, 3), border_radius=1)
        pygame.draw.rect(s, _sc(co, 0.5), (cx + 2, cy + 4, 14, 5), border_radius=2)
        pygame.draw.polygon(s, dk, [(cx - 13, cy + 7), (cx - 5, cy + 7), (cx - 8, cy + 18), (cx - 15, cy + 18)])
        for pxx in (-7, 0, 7):
            pygame.draw.line(s, gl, (cx + 26, cy), (cx + 35, cy + pxx * 0.6), 2)
    elif widx == 2:    # PULSE SMG - compact body + top rail + magazine
        pygame.draw.rect(s, dk, (cx - 16, cy - 9, 18, 17), border_radius=4)
        pygame.draw.rect(s, co, (cx + 2, cy - 4, 20, 8), border_radius=3)
        pygame.draw.rect(s, lt, (cx - 14, cy - 9, 14, 4), border_radius=1)
        pygame.draw.rect(s, gl, (cx - 10, cy + 8, 5, 10), border_radius=2)
        pygame.draw.rect(s, _sc(co, 0.6), (cx - 2, cy + 6, 8, 8), border_radius=2)
        pygame.draw.rect(s, dk, (cx - 25, cy - 3, 9, 7), border_radius=2)
        glow(s, cx + 22, cy, 5, gl, 130)
        pygame.draw.circle(s, gl, (cx + 22, cy), 2)
    elif widx == 3:    # RAILGUN - handheld cannon: stock + grip + twin rails + core
        pygame.draw.rect(s, dk, (cx - 28, cy - 6, 10, 15), border_radius=2)
        pygame.draw.polygon(s, dk, [(cx - 22, cy + 8), (cx - 13, cy + 8), (cx - 16, cy + 20), (cx - 25, cy + 20)])
        pygame.draw.rect(s, (10, 10, 18), (cx - 19, cy + 7, 3, 4))
        for off in (-5, 5):
            pygame.draw.rect(s, co, (cx - 12, cy + off - 2, 34, 5), border_radius=1)
            pygame.draw.rect(s, lt, (cx - 12, cy + off - 2, 34, 2), border_radius=1)
        pygame.draw.line(s, gl, (cx - 12, cy), (cx + 24, cy), 3)
        for fxx in (-6, 0, 6):
            pygame.draw.line(s, gl, (cx - 18, cy + fxx), (cx - 10, cy + fxx), 2)
        glow(s, cx + 26, cy, 10, gl, 200)
        pygame.draw.circle(s, (255, 255, 255), (cx + 26, cy), 2)
    elif widx == 4:    # ROCKET - held launcher: fat tube + grip + warhead + muzzle
        pygame.draw.rect(s, dk, (cx - 20, cy - 7, 42, 15), border_radius=7)
        pygame.draw.rect(s, co, (cx - 20, cy - 7, 42, 10), border_radius=7)
        pygame.draw.rect(s, lt, (cx - 18, cy - 5, 38, 3), border_radius=1)
        pygame.draw.polygon(s, dk, [(cx - 10, cy + 7), (cx + 2, cy + 7), (cx + 0, cy + 19), (cx - 12, cy + 19)])
        pygame.draw.rect(s, (10, 10, 18), (cx - 6, cy + 6, 4, 4))
        pygame.draw.circle(s, gl, (cx + 14, cy), 7)
        pygame.draw.circle(s, _sc(co, 0.6), (cx + 14, cy), 4)
        pygame.draw.rect(s, dk, (cx + 20, cy - 6, 4, 12), border_radius=2)
    elif widx == 5:    # SNIPER - long scoped rifle
        pygame.draw.rect(s, dk, (cx - 16, cy - 2, 40, 5), border_radius=2)
        pygame.draw.rect(s, co, (cx - 16, cy - 1, 40, 3), border_radius=1)
        pygame.draw.rect(s, dk, (cx - 16, cy - 8, 16, 4), border_radius=1)
        pygame.draw.rect(s, gl, (cx - 14, cy - 7, 12, 2))
        pygame.draw.rect(s, co, (cx - 19, cy + 1, 7, 9), border_radius=1)
        pygame.draw.rect(s, co, (cx + 18, cy - 2, 4, 5), border_radius=1)
        pygame.draw.rect(s, gl, (cx + 20, cy - 1, 3, 2))
    elif widx == 6:    # MINIGUN - 3-barrel burst drum
        for r_ in (-3, 0, 3):
            pygame.draw.rect(s, dk, (cx - 12, cy + r_ - 1, 34, 3), border_radius=1)
            pygame.draw.rect(s, co, (cx - 12, cy + r_ - 1, 34, 2), border_radius=1)
        pygame.draw.rect(s, dk, (cx - 19, cy - 6, 9, 13), border_radius=2)
        pygame.draw.rect(s, co, (cx - 18, cy - 5, 7, 11), border_radius=2)
        pygame.draw.rect(s, co, (cx - 15, cy + 7, 6, 7), border_radius=1)
        pygame.draw.rect(s, gl, (cx + 21, cy - 4, 3, 3))
        pygame.draw.rect(s, gl, (cx + 21, cy + 1, 3, 3))
    else:              # ORBIT - radial discharge emitter
        for a_ in [i * 0.5236 for i in range(6)]:
            sx, sy = cx + int(math.cos(a_) * 17), cy + int(math.sin(a_) * 17)
            pygame.draw.circle(s, co, (sx, sy), 2)
            pygame.draw.circle(s, gl, (sx, sy), 1)
        pygame.draw.rect(s, dk, (cx - 10, cy - 9, 20, 18), border_radius=7)
        pygame.draw.rect(s, co, (cx - 8, cy - 7, 16, 14), border_radius=6)
        pygame.draw.circle(s, gl, (cx, cy), 5)
        pygame.draw.circle(s, (255, 255, 255), (cx, cy), 2)
        pygame.draw.rect(s, dk, (cx - 4, cy + 12, 8, 6), border_radius=1)


_ICON = {}


def _weapon_icon(widx):
    img = _ICON.get(widx)
    if img is None:
        ic = pygame.Surface((56, 40), pygame.SRCALPHA)
        ic.fill((0, 0, 0, 0))
        _draw_weg_icon(ic, widx, 28, 20)
        img = pygame.transform.scale(ic, (38, 27))
        _ICON[widx] = img
    return img


THEMES = [
    dict(f1=(46, 42, 68), f2=(52, 48, 76), grid=(38, 34, 58), cap=(28, 24, 46), face=(76, 66, 112),
         mortar=(52, 44, 82), torch=(255, 170, 70), name="CRYPT",
         amb=(130, 120, 165), ambtype=0, deco=(95, 85, 130), decotype=0),
    dict(f1=(36, 54, 50), f2=(42, 62, 58), grid=(30, 44, 42), cap=(22, 34, 32), face=(62, 100, 88),
         mortar=(40, 70, 62), torch=(140, 255, 170), name="OVERGROWN VAULT",
         amb=(105, 185, 115), ambtype=1, deco=(70, 130, 80), decotype=1),
    dict(f1=(64, 42, 42), f2=(72, 48, 46), grid=(50, 32, 34), cap=(40, 26, 28), face=(116, 66, 58),
         mortar=(82, 44, 40), torch=(255, 120, 60), name="FORGE",
         amb=(255, 140, 60), ambtype=2, deco=(125, 60, 28), decotype=2),
    dict(f1=(44, 60, 80), f2=(50, 68, 90), grid=(36, 50, 70), cap=(26, 38, 58), face=(82, 122, 164),
         mortar=(56, 86, 118), torch=(150, 220, 255), name="FROZEN CORE",
         amb=(225, 242, 255), ambtype=10, deco=(110, 155, 195), decotype=10,
         msh=(170, 205, 240), msh2=(232, 244, 255)),
    dict(f1=(78, 66, 46), f2=(86, 72, 50), grid=(60, 50, 34), cap=(44, 36, 24), face=(132, 108, 64),
         mortar=(96, 78, 44), torch=(255, 215, 90), name="SUNKEN TEMPLE",
         amb=(235, 205, 125), ambtype=0, deco=(150, 120, 60), decotype=2),
    dict(f1=(30, 26, 48), f2=(36, 30, 56), grid=(24, 20, 42), cap=(14, 10, 28), face=(62, 46, 100),
         mortar=(44, 30, 78), torch=(190, 110, 255), name="VOID SPIRE",
         amb=(190, 130, 255), ambtype=1, deco=(100, 70, 160), decotype=3),
    dict(f1=(22, 32, 28), f2=(26, 38, 33), grid=(15, 23, 20), cap=(10, 16, 14), face=(42, 70, 58),
         mortar=(30, 52, 44), torch=(120, 255, 210), name="FUNGAL DEPTHS",
         amb=(130, 240, 200), ambtype=4, deco=(70, 190, 150), decotype=4,
         msh=(110, 235, 215), msh2=(235, 115, 210)),
    dict(f1=(26, 44, 58), f2=(30, 50, 64), grid=(18, 32, 42), cap=(12, 22, 30), face=(48, 86, 106),
         mortar=(36, 66, 84), torch=(140, 220, 255), name="SUNDERED TIDE",
         amb=(150, 225, 255), ambtype=5, deco=(60, 150, 130), decotype=5),
    dict(f1=(34, 30, 34), f2=(40, 35, 39), grid=(24, 21, 25), cap=(18, 15, 19), face=(58, 50, 56),
         mortar=(42, 36, 42), torch=(255, 150, 70), name="ASHEN REACH",
         amb=(185, 150, 120), ambtype=3, deco=(120, 66, 40), decotype=2),
    dict(f1=(28, 22, 52), f2=(34, 27, 62), grid=(22, 17, 46), cap=(15, 11, 32), face=(58, 48, 104),
         mortar=(46, 36, 88), torch=(120, 255, 245), name="NEON DOME",
         amb=(140, 90, 255), ambtype=6, deco=(85, 65, 190), decotype=6),
    dict(f1=(22, 46, 62), f2=(28, 54, 72), grid=(16, 36, 50), cap=(10, 26, 38), face=(48, 96, 128),
         mortar=(34, 74, 100), torch=(160, 240, 255), name="GLASS CAVERN",
         amb=(150, 230, 255), ambtype=6, deco=(90, 185, 215), decotype=6),
    dict(f1=(58, 48, 30), f2=(66, 55, 36), grid=(44, 36, 22), cap=(34, 27, 17), face=(112, 90, 50),
         mortar=(86, 68, 38), torch=(255, 205, 80), name="GOLDEN SANCTUM",
         amb=(255, 195, 90), ambtype=2, deco=(205, 160, 60), decotype=2),
    dict(f1=(52, 26, 34), f2=(60, 30, 40), grid=(40, 20, 28), cap=(28, 14, 20), face=(96, 44, 58),
         mortar=(66, 32, 44), torch=(255, 90, 120), name="MOLTEN ABYSS",
         amb=(255, 110, 90), ambtype=2, deco=(230, 70, 60), decotype=2),
    dict(f1=(203, 178, 128), f2=(190, 164, 118), grid=(158, 136, 96), cap=(120, 98, 68), face=(160, 138, 100),
         mortar=(172, 150, 110), torch=(255, 175, 75), name="DUSTWORN DUNES",
         amb=(255, 205, 130), ambtype=7, deco=(176, 150, 100), decotype=7,
         msh=(235, 210, 158), msh2=(120, 96, 60)),
    dict(f1=(58, 24, 26), f2=(70, 32, 30), grid=(44, 18, 22), cap=(24, 10, 14), face=(102, 44, 42),
         mortar=(72, 28, 28), torch=(255, 100, 40), name="INFERNO",
         amb=(255, 95, 55), ambtype=8, deco=(165, 60, 38), decotype=8,
         msh=(255, 120, 40), msh2=(110, 20, 26)),
    dict(f1=(206, 212, 230), f2=(218, 224, 240), grid=(172, 182, 206), cap=(148, 156, 186), face=(194, 200, 222),
         mortar=(166, 174, 198), torch=(255, 240, 180), name="CELESTIAL GARDEN",
         amb=(255, 240, 190), ambtype=9, deco=(148, 128, 188), decotype=9,
         msh=(255, 235, 160), msh2=(240, 245, 255)),
    dict(f1=(214, 226, 242), f2=(224, 234, 248), grid=(176, 194, 216), cap=(146, 162, 188), face=(192, 210, 230),
         mortar=(168, 188, 214), torch=(190, 235, 255), name="GLACIER WASTE",
         amb=(244, 250, 255), ambtype=10, deco=(150, 185, 222), decotype=10,
         msh=(220, 236, 255), msh2=(248, 252, 255)),
]


def back_fx(c, x, y, form, aim, anim, moving, flash):
    if flash:
        return
    bk = -1 if math.cos(aim) >= 0 else 1
    sway = math.sin(anim * 0.2)
    if form == 0:      # Shayan's blue cape
        pts = [(x + bk * 2, y - 5)]
        for i in range(1, 5):
            lag = i * 1.4 if moving else i * 0.5
            pts.append((x + bk * (2 + i * 2 + lag), y - 5 + i * 0.8 + sway * i * 0.6))
        capes = [(40, 90, 200), (70, 130, 235), (120, 180, 250), (191, 219, 254)]
        for i in range(4):
            line_o(c, capes[i], pts[i], pts[i + 1], 2 if i < 3 else 1)
        if (anim // 10) % 2 == 0:
            pygame.draw.rect(c, (191, 219, 254), (int(pts[3][0]) + 1, int(pts[3][1]) - 1, 1, 1))
    elif form == 1 and moving:
        for i in range(3):
            pygame.draw.rect(c, (255, 150 + i * 30, 40), (x + bk * (5 + i * 3), y - 3 + (anim + i * 3) % 4 - 2, 2, 2))
    elif form == 3 and moving:
        for i in range(3):
            ly = y - 6 + i * 4
            pygame.draw.line(c, (220, 250, 255), (x + bk * 7, ly), (x + bk * (14 + i * 3), ly), 1)


def front_fx(c, x, y, form, aim, anim, moving, flash):
    if flash:
        return
    acc = FORMS[form]["accent"]
    if form == 0:
        glow(c, x, y - 1, 5, acc, 90)
    elif form == 1:
        for i in range(3):
            ph = (anim * 0.6 + i * 5) % 14
            pygame.draw.rect(c, (255, 200 - i * 30, 60), (x + int(math.sin(anim * 0.15 + i * 2.1) * 6), y - 10 - int(ph), 1, 1))
    elif form == 2:
        pulse = 0.6 + 0.4 * math.sin(anim * 0.12)
        cc = ci((255 * pulse, 150 * pulse, 40 * pulse))
        pygame.draw.line(c, cc, (x - 2, y - 3), (x, y), 1)
        pygame.draw.line(c, cc, (x, y), (x + 2, y - 2), 1)
        for s_ in (-1, 1):
            pygame.draw.polygon(c, (150, 140, 128), [(x + s_ * 6, y - 6), (x + s_ * 9, y - 4), (x + s_ * 7, y - 1), (x + s_ * 5, y - 3)])
            pygame.draw.rect(c, (210, 200, 190), (x + s_ * 7, y - 5, 1, 1))
    elif form == 4:
        for i in range(3):
            a = anim * 0.18 + i * 2.09
            pygame.draw.rect(c, (255, 255, 140), (x + int(math.cos(a) * 9), y - 4 + int(math.sin(a) * 5), 2, 2))
        if anim % 17 < 3:
            pygame.draw.lines(c, (255, 255, 160), False, [(x - 6, y - 8), (x - 3, y - 6), (x - 5, y - 3), (x - 2, y - 1)], 1)
    elif form == 5:
        for i in range(3):
            a = anim * 0.06 + i * 2.09
            qx, qy = x + int(math.cos(a) * 10), y - 5 + int(math.sin(a) * 4)
            pygame.draw.polygon(c, (235, 250, 255), [(qx, qy - 3), (qx + 2, qy), (qx, qy + 3), (qx - 2, qy)])
            glow(c, qx, qy, 5, (160, 225, 255), 70)


def draw_hero(c, x, y, form, aim, anim, moving, flash=False, rolling=0, weapon=0):
    f = FORMS[form]
    x, y = int(x), int(y)
    col = WHITE if flash else f["col"]
    dark = WHITE if flash else shade(f["col"], 0.6)
    skin = WHITE if flash else f["skin"]
    acc = f["accent"]
    cs, sn = math.cos(aim), math.sin(aim)
    face = 1 if cs >= 0 else -1
    front = sn > -0.35
    big = form == 2
    shadow(c, x, y + 6, 0.85 if form == 0 else (1.5 if big else 1.0))
    if rolling:
        r = 6 if big else 5
        circ_o(c, col, x, y + 1, r)
        a = anim * 0.7
        pygame.draw.line(c, acc, (x + int(math.cos(a) * r), y + 1 + int(math.sin(a) * r)),
                         (x - int(math.cos(a) * r), y + 1 - int(math.sin(a) * r)), 1)
        return
    bob = 1 if (moving and (anim // 6) % 2) else 0
    ls = 1 if (moving and (anim // 5) % 2) else 0
    lw_ = 3 if big else 2
    boot = WHITE if flash else shade(f["col"], 0.45)
    if form == 0:
        lx, rx = x - 2, x + 1
        ll = y + 2 - ls
        rl = y + 2 - ((1 - ls) if moving else 0)
        rect_o(c, dark, lx, ll, 2, 4)
        rect_o(c, dark, rx, rl, 2, 4)
        pygame.draw.rect(c, boot, (lx, ll + 3, 2, 1))
        pygame.draw.rect(c, boot, (rx, rl + 3, 2, 1))
        kp = WHITE if flash else shade(col, 0.95)
        pygame.draw.rect(c, kp, (lx, ll + 1, 2, 1))
        pygame.draw.rect(c, kp, (rx, rl + 1, 2, 1))
    else:
        rect_o(c, dark, x - 3 - (1 if big else 0), y + 2 - ls, lw_, 4)
        rect_o(c, dark, x + 1, y + 2 - ((1 - ls) if moving else 0), lw_, 4)
        pygame.draw.rect(c, boot, (x - 3 - (1 if big else 0), y + 5 - ls, lw_, 1))
        pygame.draw.rect(c, boot, (x + 1, y + 5 - ((1 - ls) if moving else 0), lw_, 1))
    tw = 12 if big else 8
    th = 9 if big else 7
    if form == 0 and not big:
        tw, th = 6, 8
    ty0 = y - 4 - bob - (1 if big else 0)
    back_fx(c, x, y, form, aim, anim, moving, flash)
    rect_o(c, col, x - tw // 2, ty0, tw, th)
    pygame.draw.rect(c, WHITE if flash else shade(f["col"], 0.75), (x - tw // 2 + 1, ty0 + th - 2, tw - 2, 2))
    pygame.draw.rect(c, acc, (x - tw // 2, ty0 + th // 2, tw, 1))
    if form == 0:
        pc = WHITE if flash else shade(col, 0.9)
        ed = WHITE if flash else shade(col, 0.6)
        pygame.draw.rect(c, pc, (x - tw // 2 - 1, ty0, 3, 2))
        pygame.draw.rect(c, pc, (x + tw // 2 - 2, ty0, 3, 2))
        pygame.draw.rect(c, ed, (x - tw // 2 - 1, ty0 + 2, 3, 1))
        pygame.draw.rect(c, ed, (x + tw // 2 - 2, ty0 + 2, 3, 1))
        pygame.draw.line(c, ed, (x - 2, ty0 + 1), (x + 1, ty0 + 4), 1)
        pygame.draw.rect(c, WHITE if flash else (147, 197, 253), (x - 1, ty0 + 1, 2, 2))
        glow(c, x, ty0 + 2, 6, (96, 165, 250), 80)
        pygame.draw.rect(c, WHITE if flash else shade(col, 0.45), (x - tw // 2, ty0 + th - 2, tw, 1))
        pygame.draw.rect(c, acc, (x - 1, ty0 + th - 2, 2, 1))
    if form == 1:
        pygame.draw.rect(c, acc, (x - 2, ty0 + 2, 1, 2))
        pygame.draw.rect(c, acc, (x + 1, ty0 + 4, 1, 2))
        glow(c, x - tw // 2 - 1, ty0 + 1, 7, (255, 140, 40), 60)
        glow(c, x + tw // 2 + 1, ty0 + 1, 7, (255, 140, 40), 60)
    elif form == 2:
        pygame.draw.line(c, acc, (x + 1, ty0 + 3), (x + 3, ty0 + 6), 1)
        pygame.draw.line(c, WHITE if flash else shade(f["col"], 0.5), (x - 3, ty0 + 2), (x - 2, ty0 + 5), 1)
    elif form == 3:
        wc = WHITE if flash else (235, 250, 255)
        for s_ in (-1, 1):
            pygame.draw.polygon(c, wc, [(x + s_ * (tw // 2 - 1), ty0 + 1), (x + s_ * (tw // 2 + 5), ty0 - 4),
                                        (x + s_ * (tw // 2 - 1), ty0 + 4)])
        glow(c, x, ty0 + 2, 10, (180, 240, 255), 50)
    elif form == 4:
        if (anim // 6) % 2 == 0:
            pygame.draw.line(c, acc, (x - 4, ty0 - 1), (x - 2, ty0 + 2), 1)
        else:
            pygame.draw.line(c, acc, (x + 4, ty0 - 2), (x + 2, ty0 + 3), 1)
        glow(c, x, ty0 + 2, 9, acc, 60)
    elif form == 5:
        fc = WHITE if flash else (235, 250, 255)
        pygame.draw.rect(c, fc, (x - 3, ty0 - 1, 1, 2))
        pygame.draw.rect(c, fc, (x + 2, ty0 - 2, 1, 2))
        glow(c, x, y + 5, 11, (170, 235, 255), 45)
    pygame.draw.rect(c, dark, (x - tw // 2 - 1, ty0 - 1, 2, 3))
    pygame.draw.rect(c, dark, (x + tw // 2 - 1, ty0 - 1, 2, 3))
    hy = y - 8 - bob - (2 if big else 0)
    hr = 5 if big else 4
    if form == 1:
        for i, dx in enumerate((-3, 0, 3)):
            fh = 4 + int(2 * math.sin(anim * 0.4 + i * 1.7)) + (2 if i == 1 else 0)
            pygame.draw.polygon(c, (255, 220, 60), [(x + dx - 2, hy - 2), (x + dx, hy - 3 - fh), (x + dx + 2, hy - 2)])
        glow(c, x, hy - 3, 12, (255, 150, 30), 140)
    elif form == 4:
        for dx in (-3, 0, 3):
            pygame.draw.polygon(c, acc, [(x + dx - 1, hy - 2), (x + dx, hy - 6 - (2 if dx == 0 else 0)), (x + dx + 1, hy - 2)])
    elif form == 5:
        for dx in (-3, 0, 3):
            pygame.draw.polygon(c, (235, 250, 255), [(x + dx - 1, hy - 2), (x + dx, hy - 7 + abs(dx) // 2), (x + dx + 1, hy - 2)])
    circ_o(c, skin, x, hy, hr)
    if form == 0:
        hc = WHITE if flash else (45, 70, 110)
        hl = WHITE if flash else shade(col, 0.95)
        pygame.draw.polygon(c, hc, [(x - 2, hy - 3), (x, hy - 6), (x + 2, hy - 3)])
        pygame.draw.rect(c, hc, (x - 4, hy - 4, 8, 2))
        pygame.draw.line(c, hl, (x - 2, hy - 2), (x + 1, hy - 2), 1)
        pygame.draw.rect(c, acc, (x - 3, hy + 3, 6, 1))
    elif form == 2:
        pygame.draw.line(c, acc, (x - 3, hy - 2), (x + 2, hy + 1), 1)
    elif form == 3:
        pygame.draw.rect(c, WHITE, (x - 3 + face, hy - 2, 7, 2))
    elif form == 4:
        pygame.draw.rect(c, WHITE if flash else (40, 30, 60), (x - 3 + face, hy - 1, 7, 2))
    if front:
        ex = face * 1
        if form == 0:
            sl = WHITE if flash else (147, 197, 253)
            pygame.draw.rect(c, sl, (x - 3 + ex, hy - 1, 2, 3))
            pygame.draw.rect(c, sl, (x + 1 + ex, hy - 1, 2, 3))
            glow(c, x - 1 + ex, hy, 5, (96, 165, 250), 70)
        else:
            pygame.draw.rect(c, WHITE, (x - 2 + ex, hy - 1, 2, 2))
            pygame.draw.rect(c, WHITE, (x + 1 + ex, hy - 1, 2, 2))
            pygame.draw.rect(c, OUT, (x - 1 + ex, hy, 1, 1))
            pygame.draw.rect(c, OUT, (x + 2 + ex, hy, 1, 1))
    sx_, sy_ = x + face * (tw // 2 - 1), y - 2 - bob
    hand = (sx_ + cs * 5, sy_ + sn * 5)
    line_o(c, dark, (sx_, sy_), hand, 2)
    wl = WEAPONS[weapon]["len"] if form == 0 else (9, 8, 0, 7, 10, 9)[form]
    if wl:
        tip = (hand[0] + cs * wl, hand[1] + sn * wl)
        if form == 0:
            wd_ = WEAPONS[weapon]
            line_o(c, wd_["col"], hand, tip, 4 if weapon in (1, 4) else 3)
            if weapon == 1:
                line_o(c, shade(wd_["col"], 0.7), (hand[0] + sn * 2, hand[1] - cs * 2), (tip[0] + sn * 2, tip[1] - cs * 2), 1)
            elif weapon == 3:
                pygame.draw.circle(c, wd_["glow"], (int((hand[0] + tip[0]) / 2), int((hand[1] + tip[1]) / 2)), 2)
            elif weapon == 4:
                circ_o(c, wd_["col"], tip[0], tip[1], 3)
            pygame.draw.circle(c, wd_["glow"], (int(tip[0]), int(tip[1])), 1)
            pygame.draw.rect(c, acc, (int(hand[0]) - 1, int(hand[1]) - 1, 2, 2))
        elif form == 1:
            line_o(c, (110, 60, 36), hand, tip, 3)
            glow(c, tip[0], tip[1], 7, (255, 150, 40), 160)
        elif form == 3:
            line_o(c, (230, 250, 255), hand, tip, 1)
        elif form == 4:
            line_o(c, (80, 70, 120), hand, tip, 2)
            circ_o(c, acc, tip[0], tip[1], 2)
            glow(c, tip[0], tip[1], 8, acc, 170)
        else:
            line_o(c, (170, 220, 250), hand, tip, 2)
            pygame.draw.polygon(c, WHITE, [(int(tip[0] + cs * 3), int(tip[1] + sn * 3)),
                                           (int(tip[0] - sn * 2), int(tip[1] + cs * 2)),
                                           (int(tip[0] + sn * 2), int(tip[1] - cs * 2))])
    circ_o(c, skin if form not in (2,) else acc, hand[0], hand[1], 4 if big else 2)
    if form == 2:
        circ_o(c, (110, 100, 92), x - tw // 2, y - 3 - bob, 3)
        circ_o(c, (110, 100, 92), x + tw // 2, y - 3 - bob, 3)
    glow(c, (sx_ + hand[0]) / 2, (sy_ + hand[1]) / 2, 7, acc, 150)
    front_fx(c, x, y, form, aim, anim, moving, flash)


# ------------------------------------------------------------------- rooms
T_FLOOR, T_WALL, T_PILLAR, T_CRATE, T_DOORC, T_DOORO, T_FACE = 0, 1, 2, 3, 4, 5, 6
T_LAVA = 8
T_GAS = 9
SOLID_P = frozenset((1, 2, 3, 4, 6))
SOLID_E = frozenset((1, 2, 3, 4, 5, 6, 8))
BLOCK_B = frozenset((1, 2, 3, 4, 6))
DIRS = {"N": (0, -1), "S": (0, 1), "W": (-1, 0), "E": (1, 0)}
OPP = {"N": "S", "S": "N", "W": "E", "E": "W"}
CX, CY = RW // 2, RH // 2


class Room:
    def __init__(self, gx, gy, kind, seed, doors):
        self.gx, self.gy, self.kind, self.seed = gx, gy, kind, seed
        self.rng = random.Random(seed)
        self.base = [[T_WALL] * RW for _ in range(RH)]
        for y in range(2, RH - 1):
            for x in range(1, RW - 1):
                self.base[y][x] = T_FLOOR
        for x in range(1, RW - 1):
            self.base[1][x] = T_FACE
        self.doors = {}
        for d in doors:
            if d == "N":
                cells = [(x, yy) for x in (CX - 1, CX, CX + 1) for yy in (0, 1)]
            elif d == "S":
                cells = [(x, RH - 1) for x in (CX - 1, CX, CX + 1)]
            elif d == "W":
                cells = [(0, y) for y in (CY - 1, CY, CY + 1)]
            else:
                cells = [(RW - 1, y) for y in (CY - 1, CY, CY + 1)]
            self.doors[d] = cells
            for (x, y) in cells:
                self.base[y][x] = 7
        self.t = [row[:] for row in self.base]
        self.visited = False
        self.state = "idle" if kind in ("combat", "boss", "elite") else "done"
        self.boss_variant = None
        self.timer = 0
        self.wave = 0
        self.waves_total = 2
        self.enemies = []
        self.spawnq = []
        self.pickups = []
        self.crate_hp = {}
        self.chest = None       # [x, y, opened]
        self.fountain = None    # [x, y, used]
        self.portal = None
        self.gas = []
        self.has_gas = False
        self.npc = None
        self.shop = None
        self.mount = None
        self.allys = []
        self.has_lava = False
        self.torches = []
        self.bg = None
        self._flow_key = None
        self._flow = None
        self.set_doors(self.state == "done")

    def set_doors(self, opened):
        for d, cells in self.doors.items():
            for (x, y) in cells:
                self.t[y][x] = T_DOORO if opened else T_DOORC

    # --- queries
    def tile_at(self, px, py):
        tx, ty = int(px // T), int(py // T)
        if tx < 0 or ty < 0 or tx >= RW or ty >= RH:
            return T_WALL
        return self.t[ty][tx]

    def box_hits(self, cx, cy, hw, hh, enemy=False):
        solid = SOLID_E if enemy else SOLID_P
        x0, x1 = int((cx - hw) // T), int((cx + hw - 0.01) // T)
        y0, y1 = int((cy - hh) // T), int((cy + hh - 0.01) // T)
        for ty in range(y0, y1 + 1):
            for tx in range(x0, x1 + 1):
                if tx < 0 or ty < 0 or tx >= RW or ty >= RH or self.t[ty][tx] in solid:
                    return True
        return False

    def los(self, x1, y1, x2, y2):
        d = math.hypot(x2 - x1, y2 - y1)
        n = int(d // 4) + 1
        for i in range(1, n):
            k = i / n
            if self.tile_at(x1 + (x2 - x1) * k, y1 + (y2 - y1) * k) in BLOCK_B:
                return False
        return True

    def lava_between(self, x1, y1, x2, y2):
        if not self.has_lava:
            return False
        n = int(math.hypot(x2 - x1, y2 - y1) // 5) + 1
        for i in range(1, n):
            k = i / n
            if self.tile_at(x1 + (x2 - x1) * k, y1 + (y2 - y1) * k) == T_LAVA:
                return True
        return False

    def flow(self, tx, ty):
        key = (tx, ty)
        if key == self._flow_key:
            return self._flow
        dist = [[-1] * RW for _ in range(RH)]
        if 0 <= tx < RW and 0 <= ty < RH:
            dist[ty][tx] = 0
            dq = deque([(tx, ty)])
            while dq:
                x, y = dq.popleft()
                d = dist[y][x]
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = x + dx, y + dy
                    if 0 <= nx < RW and 0 <= ny < RH and dist[ny][nx] < 0 and self.t[ny][nx] not in SOLID_E:
                        dist[ny][nx] = d + 1
                        dq.append((nx, ny))
        self._flow_key, self._flow = key, dist
        return dist

    def free_tiles(self):
        return [(x, y) for y in range(2, RH - 1) for x in range(1, RW - 1) if self.t[y][x] == T_FLOOR]

    # --- building
    def entry_tiles(self):
        res = []
        for d in self.doors:
            res.append({"N": (CX, 2), "S": (CX, RH - 2), "W": (1, CY), "E": (RW - 2, CY)}[d])
        return res

    def decorate(self, floor):
        rng = self.rng
        keep = set()
        for (ex, ey) in self.entry_tiles():
            for dx in range(-3, 4):
                for dy in range(-3, 4):
                    keep.add((ex + dx, ey + dy))
        for dx in range(-2, 3):
            for dy in range(-2, 3):
                keep.add((CX + dx, CY + dy))

        def put(x, y, w, h, tp):
            for yy in range(y, y + h):
                for xx in range(x, x + w):
                    if not (1 <= xx <= RW - 2 and 2 <= yy <= RH - 2) or (xx, yy) in keep or self.t[yy][xx] != T_FLOOR:
                        return False
            for yy in range(y, y + h):
                for xx in range(x, x + w):
                    self.t[yy][xx] = tp
                    if tp == T_CRATE:
                        self.crate_hp[(xx, yy)] = 3
            return True

        if self.kind == "combat":
            pat = rng.choice(["pillars", "pillars", "blocks", "lanes", "ring", "corners", "empty",
                              "lava", "river", "cross", "arena", "checker", "islands", "serpentine",
                              "gates", "craters", "maze"])
        elif self.kind == "boss":
            variant = boss_variant_for(floor)
            self.boss_variant = variant
            pat = "boss%d" % variant
        elif self.kind == "elite":
            pat = rng.choice(["corners", "arena", "lava", "checker", "craters", "gates"])
        else:
            pat = "empty"
        if pat == "pillars":
            for _ in range(rng.randint(4, 7)):
                put(rng.randint(3, RW - 6), rng.randint(4, RH - 5), 2, 2, T_PILLAR)
        elif pat == "blocks":
            for _ in range(rng.randint(3, 4)):
                if rng.random() < 0.5:
                    put(rng.randint(3, RW - 11), rng.randint(4, RH - 4), rng.randint(5, 8), 1, T_PILLAR)
                else:
                    put(rng.randint(3, RW - 5), rng.randint(4, RH - 9), 1, rng.randint(3, 5), T_PILLAR)
        elif pat == "lanes":
            for yy in (6, RH - 6):
                gap = rng.randint(6, RW - 12)
                for xx in range(5, RW - 5):
                    if not (gap <= xx <= gap + 3):
                        put(xx, yy, 1, 1, T_PILLAR)
        elif pat == "ring":
            for xx in range(CX - 4, CX + 5):
                for yy in (CY - 3, CY + 3):
                    if (xx + yy) % 3 != 0:
                        put(xx, yy, 1, 1, T_CRATE)
            for yy in range(CY - 2, CY + 3):
                for xx in (CX - 4, CX + 4):
                    if (xx + yy) % 3 != 0:
                        put(xx, yy, 1, 1, T_CRATE)
        elif pat == "corners":
            for (xx, yy) in ((4, 4), (RW - 6, 4), (4, RH - 6), (RW - 6, RH - 6)):
                put(xx, yy, 2, 2, T_PILLAR)
        elif pat == "lava":
            for _ in range(rng.randint(3, 4)):
                put(rng.randint(3, RW - 8), rng.randint(4, RH - 7), rng.randint(3, 5), rng.randint(2, 3), T_LAVA)
            for _ in range(2):
                put(rng.randint(3, RW - 5), rng.randint(4, RH - 5), 1, 1, T_PILLAR)
        elif pat == "river":
            ry = rng.choice((5, RH - 6))
            g1 = rng.randint(5, 11)
            g2 = rng.randint(17, RW - 8)
            for xx in range(2, RW - 2):
                if g1 <= xx <= g1 + 2 or g2 <= xx <= g2 + 2:
                    continue
                put(xx, ry, 1, 1, T_LAVA)
        elif pat == "cross":
            for xx in range(3, RW - 3):
                if rng.random() < 0.8 and abs(xx - CX) > 2:
                    put(xx, CY, 1, 1, T_PILLAR)
            for yy in range(3, RH - 2):
                if rng.random() < 0.8 and abs(yy - CY) > 2:
                    put(CX, yy, 1, 1, T_PILLAR)
        elif pat == "arena":
            for xx in range(CX - 7, CX + 8):
                for yy in (CY - 4, CY + 4):
                    if xx != CX and (xx + yy) % 2 == 0:
                        put(xx, yy, 1, 1, T_PILLAR)
            for yy in range(CY - 3, CY + 4):
                for xx in (CX - 7, CX + 7):
                    if yy != CY and (xx + yy) % 2 == 0:
                        put(xx, yy, 1, 1, T_PILLAR)
        elif pat == "checker":
            for xx in range(4, RW - 4, 3):
                for yy in range(4, RH - 3, 3):
                    put(xx, yy, 1, 1, T_PILLAR)
        elif pat == "islands":
            for _ in range(rng.randint(4, 6)):
                put(rng.randint(3, RW - 7), rng.randint(4, RH - 6), 2, 2, T_PILLAR)
            for _ in range(2):
                put(rng.randint(4, RW - 5), rng.randint(4, RH - 5), 1, 1, T_GAS)
        elif pat == "serpentine":
            for xx in range(4, 16):
                put(xx, 5, 1, 1, T_PILLAR)
            for xx in range(14, RW - 4):
                put(xx, 10, 1, 1, T_PILLAR)
            put(8, 8, 1, 1, T_GAS)
            put(RW - 9, 8, 1, 1, T_GAS)
        elif pat == "gates":
            for yy in range(4, 13):
                if not (7 <= yy <= 8):
                    put(9, yy, 1, 1, T_PILLAR)
                if not (8 <= yy <= 9):
                    put(RW - 10, yy, 1, 1, T_PILLAR)
            put(CX - 4, 5, 1, 1, T_GAS)
            put(CX + 4, 11, 1, 1, T_GAS)
        elif pat == "craters":
            put(5, 4, 4, 3, T_LAVA)
            put(RW - 9, 10, 4, 3, T_LAVA)
            put(CX - 4, CY - 4, 2, 2, T_PILLAR)
            put(CX + 3, CY + 3, 2, 2, T_PILLAR)
            for _ in range(2):
                put(rng.randint(3, RW - 5), rng.randint(4, RH - 5), 1, 1, T_GAS)
        elif pat == "maze":
            for xx in range(5, 18, 4):
                if rng.random() < 0.85:
                    put(xx, rng.randint(4, 7), 1, 3, T_PILLAR)
            for yy in range(10, 14, 2):
                if rng.random() < 0.85:
                    put(rng.randint(13, RW - 7), yy, 3, 1, T_PILLAR)
            for xx in range(6, RW - 4, 5):
                if rng.random() < 0.6:
                    put(xx, rng.randint(9, 11), 1, 1, T_PILLAR)
            put(4, 12, 1, 1, T_GAS)
            put(RW - 5, 5, 1, 1, T_GAS)
        elif pat == "boss0":
            for (xx, yy) in ((6, 4), (22, 4), (6, 11), (22, 11)):
                put(xx, yy, 2, 2, T_PILLAR)
            for (xx, yy) in ((11, 5), (18, 11)):
                put(xx, yy, 1, 1, T_PILLAR)
            put(14, 12, 1, 1, T_CRATE)
            put(13, 5, 1, 1, T_CRATE)
        elif pat == "boss1":
            for (xx, yy) in ((5, 4), (24, 5), (8, 12), (21, 11), (15, 3)):
                put(xx, yy, 2, 1, T_PILLAR)
            for (xx, yy) in ((7, 8), (22, 8), (15, 12)):
                put(xx, yy, 1, 1, T_GAS)
            put(10, 5, 2, 1, T_LAVA)
            put(18, 11, 2, 1, T_LAVA)
        elif pat == "boss2":
            for xx in list(range(4, 13)) + list(range(17, 26)):
                put(xx, 5, 1, 1, T_PILLAR)
                put(xx, 11, 1, 1, T_PILLAR)
            put(14, 4, 2, 1, T_CRATE)
            put(14, 12, 2, 1, T_CRATE)
            put(5, 8, 1, 1, T_GAS)
            put(24, 8, 1, 1, T_GAS)
        elif pat == "boss3":
            for i in range(20):
                a = i * math.pi / 10
                xx = int(round(15 + 5 * math.cos(a)))
                yy = int(round(8 + 3 * math.sin(a)))
                if i in (8, 9):
                    continue
                put(xx, yy, 1, 1, T_PILLAR)
            put(13, 6, 1, 1, T_CRATE)
            put(17, 10, 1, 1, T_CRATE)
        elif pat == "boss4":
            for i in range(24):
                a = i * math.pi / 12
                xx = int(round(15 + 3 * 1.7 * math.cos(a)))
                yy = int(round(8 + 3 * math.sin(a)))
                if i % 6 != 3:
                    put(xx, yy, 1, 1, T_PILLAR)
            for i in range(24):
                a = i * math.pi / 12
                xx = int(round(15 + 6 * 1.7 * math.cos(a)))
                yy = int(round(8 + 6 * math.sin(a)))
                if i % 8 != 4:
                    put(xx, yy, 1, 1, T_PILLAR)
            for (xx, yy) in ((15, 4), (15, 12)):
                put(xx, yy, 1, 1, T_GAS)
        elif pat == "boss5":
            for (xx, yy) in ((4, 4), (24, 4), (4, 11), (24, 11)):
                put(xx, yy, 2, 2, T_PILLAR)
            for (xx, yy) in ((11, 6), (18, 6), (11, 10), (18, 10)):
                put(xx, yy, 1, 1, T_CRATE)
            for (xx, yy) in ((8, 8), (21, 8)):
                put(xx, yy, 1, 1, T_GAS)
        elif pat == "boss6":
            put(5, 5, 3, 2, T_LAVA)
            put(20, 9, 3, 2, T_LAVA)
            put(13, 11, 4, 1, T_LAVA)
            for (xx, yy) in ((9, 3), (18, 3)):
                put(xx, yy, 2, 2, T_PILLAR)
            put(15, 4, 1, 1, T_GAS)
        elif pat == "boss7":
            for (xx, yy) in ((6, 4), (22, 4), (6, 12), (22, 12), (13, 3), (13, 14)):
                put(xx, yy, 2, 2, T_PILLAR)
            for _ in range(3):
                put(rng.randint(9, 20), rng.randint(6, 11), 1, 1, T_CRATE)
            put(9, 13, 1, 1, T_GAS)
        elif pat == "boss8":
            for (xx, yy) in ((23, 9), (21, 13), (15, 13), (9, 13), (7, 9), (9, 5), (15, 5), (21, 5)):
                put(xx, yy, 1, 1, T_PILLAR)
            for (xx, yy) in ((11, 4), (19, 4), (11, 14), (19, 14)):
                put(xx, yy, 1, 1, T_CRATE)
        elif pat == "boss9":
            put(11, 7, 8, 4, T_LAVA)
            for (xx, yy) in ((5, 4), (24, 4), (5, 13), (24, 13), (14, 4), (14, 14)):
                put(xx, yy, 2, 2, T_PILLAR)
            for (xx, yy) in ((9, 8), (20, 8), (9, 11), (20, 11)):
                put(xx, yy, 1, 1, T_LAVA)
            put(8, 6, 1, 1, T_GAS)
            put(21, 12, 1, 1, T_GAS)
        elif pat == "boss10":
            for (xx, yy) in ((5, 4), (23, 4), (5, 12), (23, 12)):
                put(xx, yy, 2, 2, T_PILLAR)
            for (xx, yy) in ((10, 6), (19, 6), (14, 5), (14, 11), (9, 10), (20, 10)):
                put(xx, yy, 1, 1, T_PILLAR)
            put(13, 8, 2, 1, T_CRATE)
            put(17, 4, 1, 1, T_GAS)
            put(8, 12, 1, 1, T_GAS)
        elif pat == "boss11":
            for (xx, yy) in ((4, 4), (24, 4), (4, 13), (24, 13), (9, 6), (20, 11)):
                put(xx, yy, 2, 2, T_PILLAR)
            for (xx, yy) in ((14, 4), (14, 13), (7, 9), (22, 9)):
                put(xx, yy, 1, 1, T_PILLAR)
            put(12, 8, 2, 1, T_CRATE)
            put(17, 6, 1, 1, T_GAS)
        elif pat == "boss12":
            put(5, 5, 3, 2, T_LAVA)
            put(20, 9, 3, 2, T_LAVA)
            for (xx, yy) in ((9, 4), (18, 4), (9, 12), (18, 12)):
                put(xx, yy, 2, 2, T_PILLAR)
            put(14, 4, 1, 1, T_CRATE)
            put(14, 12, 1, 1, T_GAS)
        elif pat == "boss13":
            for i in range(16):
                a = i * math.pi / 8
                xx = int(round(14 + 6 * math.cos(a)))
                yy = int(round(8 + 4 * math.sin(a)))
                if i % 4 != 2:
                    put(xx, yy, 1, 1, T_PILLAR)
            for i in range(8):
                a = i * math.pi / 4
                xx = int(round(14 + 3 * math.cos(a)))
                yy = int(round(8 + 2 * math.sin(a)))
                put(xx, yy, 1, 1, T_PILLAR)
            put(14, 4, 1, 1, T_CRATE)
        elif pat == "boss14":
            for xx in list(range(4, 11)) + list(range(18, 26)):
                put(xx, 5, 1, 1, T_PILLAR)
                put(xx, 11, 1, 1, T_PILLAR)
            for (xx, yy) in ((4, 8), (25, 8)):
                put(xx, yy, 1, 1, T_PILLAR)
            put(14, 4, 2, 1, T_CRATE)
            put(14, 12, 2, 1, T_CRATE)
            put(12, 8, 1, 1, T_GAS)
        elif pat == "boss15":
            for i in range(12):
                a = i * math.pi / 6
                xx = int(round(14 + 5 * math.cos(a)))
                yy = int(round(8 + 3 * math.sin(a)))
                if i % 3 != 0:
                    put(xx, yy, 1, 1, T_PILLAR)
            for i in range(6):
                a = i * math.pi / 3 + 0.5
                xx = int(round(14 + 8 * math.cos(a)))
                yy = int(round(8 + 5 * math.sin(a)))
                put(xx, yy, 1, 1, T_PILLAR)
            put(10, 5, 1, 1, T_GAS)
            put(19, 11, 1, 1, T_GAS)
        elif pat == "boss16":
            for (xx, yy) in ((5, 5), (23, 5), (7, 11), (21, 11), (13, 4), (16, 13)):
                put(xx, yy, 2, 1, T_PILLAR)
            for (xx, yy) in ((10, 8), (19, 8)):
                put(xx, yy, 1, 1, T_GAS)
            put(14, 8, 2, 1, T_CRATE)
            put(9, 5, 1, 1, T_GAS)
        elif pat == "boss17":
            ry = 8
            for xx in range(2, RW - 2):
                if 8 <= xx <= 11 or 17 <= xx <= 20:
                    continue
                put(xx, ry - 1, 1, 1, T_LAVA)
                put(xx, ry + 1, 1, 1, T_LAVA)
            for (xx, yy) in ((8, 8), (19, 8)):
                put(xx, yy, 1, 1, T_PILLAR)
            put(6, 5, 1, 1, T_CRATE)
            put(22, 11, 1, 1, T_CRATE)
        elif pat == "boss18":
            for (xx, yy) in ((5, 4), (23, 4), (5, 13), (23, 13)):
                put(xx, yy, 2, 2, T_PILLAR)
            for (xx, yy) in ((10, 7), (19, 7), (14, 11)):
                put(xx, yy, 1, 1, T_PILLAR)
            put(12, 5, 2, 1, T_LAVA)
            put(15, 11, 2, 1, T_LAVA)
            put(9, 12, 1, 1, T_GAS)
        elif pat == "boss19":
            for xx in (5, 9, 14, 19, 24):
                put(xx, 4, 1, 1, T_PILLAR)
                put(xx, 13, 1, 1, T_PILLAR)
            for yy in (6, 11):
                put(5, yy, 1, 1, T_PILLAR)
                put(24, yy, 1, 1, T_PILLAR)
            put(13, 8, 2, 1, T_CRATE)
            put(14, 5, 1, 1, T_GAS)
        elif pat == "boss20":
            for i in range(8):
                a = i * math.pi / 4
                xx = int(round(14 + 5 * math.cos(a)))
                yy = int(round(8 + 5 * math.sin(a)))
                put(xx, yy, 1, 1, T_PILLAR)
            for i in range(8):
                a = i * math.pi / 4 + 0.4
                xx = int(round(14 + 9 * math.cos(a)))
                yy = int(round(8 + 4 * math.sin(a)))
                put(xx, yy, 1, 1, T_PILLAR)
            put(14, 8, 1, 1, T_CRATE)
            put(10, 5, 1, 1, T_GAS)
        elif pat == "boss21":
            for xx in range(8, 21):
                for yy in (5, 11):
                    if xx in (13, 14, 15):
                        continue
                    put(xx, yy, 1, 1, T_PILLAR)
            for (xx, yy) in ((8, 8), (20, 8)):
                put(xx, yy, 1, 1, T_PILLAR)
            put(14, 4, 1, 1, T_CRATE)
            put(14, 12, 1, 1, T_CRATE)
            put(11, 8, 1, 1, T_GAS)
        elif pat == "boss22":
            put(10, 6, 9, 5, T_LAVA)
            for (xx, yy) in ((4, 4), (24, 4), (4, 13), (24, 13)):
                put(xx, yy, 2, 2, T_PILLAR)
            for (xx, yy) in ((9, 4), (20, 4), (9, 13), (20, 13)):
                put(xx, yy, 1, 1, T_PILLAR)
            put(7, 8, 1, 1, T_GAS)
            put(22, 9, 1, 1, T_GAS)
        if self.kind in ("combat", "boss", "elite"):
            for _ in range(rng.randint(2, 5)):
                put(rng.randint(2, RW - 3), rng.randint(3, RH - 3), 1, 1, T_CRATE)
        # make sure every free tile is reachable; fill pockets
        start = (CX, CY)
        seen = {start}
        dq = deque([start])
        while dq:
            x, y = dq.popleft()
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                nx, ny = x + dx, y + dy
                if (nx, ny) not in seen and 0 <= nx < RW and 0 <= ny < RH and self.t[ny][nx] in (T_FLOOR, T_DOORO, T_DOORC, T_GAS):
                    seen.add((nx, ny))
                    dq.append((nx, ny))
        for (x, y) in self.free_tiles():
            if (x, y) not in seen:
                self.t[y][x] = T_PILLAR
        self.has_lava = any(T_LAVA in row for row in self.t)
        self.gas = [(x, y) for y in range(RH) for x in range(RW) if self.t[y][x] == T_GAS]
        self.has_gas = bool(self.gas)
        # torches on the north wall face
        for x in range(4, RW - 3, 6):
            if abs(x - CX) > 2:
                self.torches.append((x, 1))
        if self.kind == "treasure":
            self.chest = [CX * T + 8, CY * T + 8, False]
        elif self.kind == "fountain":
            self.fountain = [CX * T + 8, CY * T + 8, False]
            self.mount = dict(x=(CX + 6) * T + 8, y=(CY + 5) * T + 8, boarded=False, rider=None, cd=0)
        elif self.kind == "shop":
            self.npc = dict(kind="merchant", name="Rostam", x=CX * T + 8, y=(CY - 2) * T + 8)
        elif self.kind == "elite":
            self.mount = dict(x=(CX + 6) * T + 8, y=(CY + 5) * T + 8, boarded=False, rider=None, cd=0)
        if self.kind == "start":
            self.npc = dict(kind="guide", name="Sohrab", x=(CX + 3) * T + 8, y=(CY - 2) * T + 8)

    def bake(self, th):
        bg = pygame.Surface((RPW, RPH))
        bg.fill(th["cap"])
        for y in range(RH):
            for x in range(RW):
                tp = self.base[y][x]
                px, py = x * T, y * T
                h = (x * 73856093 ^ y * 19349663 ^ self.seed) & 0xFFFF
                if tp == T_FLOOR:
                    dc = th.get("deco", (80, 80, 100))
                    dt = th.get("decotype", 0)
                    if dt == 7:
                        col = th["f1"]
                        pygame.draw.rect(bg, col, (px, py, T, T))
                        for gi in range(6):
                            ry_ = py + ((h >> gi * 2 + 3) & 15)
                            rx_ = px + ((h >> gi * 2) & 15)
                            amp = 1 + ((h >> (gi * 2 + 1)) & 1)
                            pygame.draw.line(bg, shade(col, 0.86), (rx_, ry_ + amp), (rx_ + 5, ry_ - amp), 1)
                            pygame.draw.line(bg, shade(col, 1.14), (rx_ + 7, ry_ + amp + 1), (rx_ + 11, ry_ + 1), 1)
                        for gi in range(4):
                            sx_ = px + ((h >> gi * 3 + 1) & 15)
                            sy_ = py + ((h >> gi * 3 + 4) & 15)
                            pygame.draw.rect(bg, shade(col, 0.7), (sx_, sy_, 1, 1))
                        if h % 9 == 0:
                            kx_ = px + h % 12
                            ky_ = py + h % 11
                            pygame.draw.ellipse(bg, th.get("msh2", (120, 96, 60)), (kx_, ky_, 3, 2))
                            pygame.draw.ellipse(bg, shade(th.get("msh2", (120, 96, 60)), 1.4), (kx_ + 1, ky_ - 1, 2, 1))
                        if h % 11 == 0:
                            dx_ = px + h % 10
                            dy_ = py + h % 9
                            mc = th.get("msh", (235, 210, 158))
                            for bi in range(3):
                                pygame.draw.line(bg, shade(mc, 0.85), (dx_ + bi, dy_), (dx_ + bi, dy_ - 3), 1)
                    else:
                        col = th["f1"] if (x + y) % 2 == 0 else th["f2"]
                        pygame.draw.rect(bg, col, (px, py, T, T))
                        pygame.draw.rect(bg, th["grid"], (px, py, T, 1))
                        pygame.draw.rect(bg, th["grid"], (px, py, 1, T))
                    if y == 2:
                        pygame.draw.rect(bg, shade(col, 0.82), (px, py, T, 3))
                    if y == RH - 3:
                        pygame.draw.rect(bg, shade(col, 0.7), (px, py + T - 3, T, 3))
                    if x == 1:
                        pygame.draw.rect(bg, shade(col, 0.82), (px, py, 3, T))
                    if x == RW - 2:
                        pygame.draw.rect(bg, shade(col, 0.82), (px + T - 3, py, 3, T))
                    if dt != 7 and h % 9 == 0:
                        pygame.draw.line(bg, th["grid"], (px + 3, py + 4), (px + 8, py + 8), 1)
                        pygame.draw.line(bg, th["grid"], (px + 8, py + 8), (px + 10, py + 13), 1)
                    elif dt != 7 and h % 13 == 0:
                        pygame.draw.rect(bg, th["grid"], (px + 5, py + 6, 2, 2))
                        pygame.draw.rect(bg, th["grid"], (px + 11, py + 10, 1, 1))
                    if (h % 29 == 0) or (dt in (4, 5, 6, 7, 8, 9, 10) and h % 11 == 0):
                        if dt == 0:
                            pygame.draw.line(bg, dc, (px + 4 + h % 5, py + 5), (px + 8 + h % 4, py + 9), 1)
                            pygame.draw.line(bg, dc, (px + 8 + h % 4, py + 9), (px + 10 + h % 3, py + 6), 1)
                        elif dt == 1:
                            pygame.draw.rect(bg, dc, (px + 3 + h % 6, py + 6 + h % 4, 3, 2))
                            pygame.draw.rect(bg, shade(dc, 1.4), (px + 6 + h % 6, py + 4 + h % 4, 2, 2))
                        elif dt == 2:
                            pygame.draw.line(bg, dc, (px + 3, py + 3 + h % 5), (px + 10, py + 8 + h % 4), 1)
                            pygame.draw.line(bg, shade(dc, 0.6), (px + 10, py + 8 + h % 4), (px + 12, py + 12), 1)
                        elif dt == 4:
                            mx = px + 3 + h % 7
                            my = py + 4 + h % 5
                            mc = th.get("msh", (110, 235, 215)) if h % 2 else th.get("msh2", (235, 115, 210))
                            pygame.draw.rect(bg, (26, 48, 40), (mx, my + 2, 1, 3))
                            pygame.draw.rect(bg, shade(mc, 0.75), (mx - 2, my - 1, 5, 3))
                            pygame.draw.rect(bg, mc, (mx - 2, my - 1, 5, 1))
                            pygame.draw.rect(bg, shade(mc, 1.7), (mx, my, 1, 1))
                        elif dt == 5:
                            kx = px + 2 + h % 9
                            kl = 5 + h % 8
                            pygame.draw.line(bg, shade(dc, 0.6), (kx, py + T - 2), (kx + 2, py + T - 2 - kl // 2), 1)
                            pygame.draw.line(bg, shade(dc, 1.15), (kx + 1, py + T - 2), (kx + 3, py + T - 2 - kl), 1)
                            if h % 5 == 0:
                                pygame.draw.rect(bg, shade(dc, 2.0), (kx + 2, py + T - 4 - kl, 2, 2))
                        elif dt == 6:
                            nx_ = px + 2 + h % 8
                            ny_ = py + 3 + h % 9
                            pygame.draw.rect(bg, shade(dc, 0.55), (nx_, ny_, 4, 1))
                            pygame.draw.rect(bg, shade(dc, 0.55), (nx_ + 4, ny_, 1, 3))
                            pygame.draw.rect(bg, dc, (nx_ + 4, ny_ + 3, 3, 1))
                            pygame.draw.rect(bg, shade(dc, 0.55), (nx_ + 7, ny_ + 4, 3, 1))
                            if h % 3 == 0:
                                pygame.draw.rect(bg, shade(dc, 2.4), (nx_ + 4, ny_ + 4, 2, 2))
                        elif dt == 7:
                            gx2 = px + 2 + h % 10
                            gy2 = py + 5 + h % 8
                            for bi in range(3):
                                pygame.draw.line(bg, shade(dc, 0.9 + 0.25 * (bi % 2)), (gx2 + bi, gy2), (gx2 + bi, gy2 - 3), 1)
                            if h % 3 == 0:
                                mc = th.get("msh2", (120, 96, 60))
                                pygame.draw.ellipse(bg, mc, (gx2 + 4, gy2 - 4, 3, 2))
                                pygame.draw.ellipse(bg, shade(mc, 1.4), (gx2 + 5, gy2 - 5, 2, 1))
                            elif h % 5 == 0:
                                fc = th.get("msh", (235, 210, 158))
                                pygame.draw.rect(bg, shade(fc, 0.85), (gx2 + 6, gy2 - 2, 2, 2))
                        elif dt == 8:
                            cx_ = px + 2 + h % 9
                            cy_ = py + 2 + h % 9
                            if h % 5 == 0:
                                mc = th.get("msh", (255, 120, 40)) if h % 2 else th.get("msh2", (110, 20, 26))
                                pygame.draw.circle(bg, mc, (cx_ + 4, cy_ + 4), 3, 1)
                                pygame.draw.circle(bg, shade(mc, 0.5), (cx_ + 4, cy_ + 4), 1)
                            else:
                                pygame.draw.line(bg, shade(dc, 0.7), (cx_, cy_), (cx_ + 4, cy_ + 5), 1)
                                pygame.draw.line(bg, shade(dc, 0.55), (cx_ + 4, cy_ + 5), (cx_ + 7, cy_ + 3), 1)
                                if h % 4 == 0:
                                    pygame.draw.rect(bg, shade(dc, 1.6), (cx_ + 4, cy_ + 5, 1, 2))
                        elif dt == 9:
                            cx_ = px + 2 + h % 9
                            cy_ = py + 3 + h % 8
                            if h % 4 == 0:
                                mc = th.get("msh", (255, 235, 160))
                                pygame.draw.circle(bg, mc, (cx_ + 3, cy_ + 3), 2, 1)
                                for i in range(4):
                                    a_ = i * math.pi / 2 + 0.78
                                    pygame.draw.line(bg, shade(mc, 0.9), (cx_ + 3 + int(math.cos(a_) * 3), cy_ + 3 + int(math.sin(a_) * 3)),
                                                     (cx_ + 3 + int(math.cos(a_) * 5), cy_ + 3 + int(math.sin(a_) * 5)), 1)
                            else:
                                mc2 = th.get("msh2", (240, 245, 255))
                                pygame.draw.line(bg, shade(dc, 0.9), (cx_, cy_ + 1), (cx_ + 5, cy_ + 3), 1)
                                pygame.draw.line(bg, mc2, (cx_ + 1, cy_ + 4), (cx_ + 6, cy_ + 5), 1)
                        elif dt == 10:
                            cx_ = px + 2 + h % 9
                            cy_ = py + 2 + h % 8
                            if h % 5 == 0:
                                ic = th.get("msh", (220, 236, 255))
                                for ii in range(3):
                                    ll = 4 + (h % 3) + ii
                                    pygame.draw.polygon(bg, shade(ic, 0.85 + 0.1 * ii),
                                                        [(cx_ + ii * 2, cy_), (cx_ + ii * 2 + 1, cy_ + ll), (cx_ + ii * 2 + 2, cy_)])
                            elif h % 3 == 0:
                                sn = th.get("msh2", (248, 252, 255))
                                pygame.draw.ellipse(bg, shade(sn, 0.92), (cx_, cy_ + 4, 6, 4))
                                pygame.draw.ellipse(bg, sn, (cx_ + 1, cy_ + 4, 4, 3))
                                pygame.draw.rect(bg, shade(dc, 0.9), (cx_ + 1, cy_ + 3, 4, 1))
                            else:
                                pygame.draw.line(bg, shade(dc, 0.9), (cx_, cy_), (cx_ + 4, cy_ + 3), 1)
                                pygame.draw.line(bg, shade(dc, 0.7), (cx_ + 4, cy_ + 3), (cx_ + 7, cy_ + 1), 1)
                        else:
                            pygame.draw.line(bg, dc, (px + 4 + h % 4, py + 4 + h % 5), (px + 10, py + 8 + h % 3), 1)
                            pygame.draw.line(bg, dc, (px + 10, py + 8 + h % 3), (px + 5 + h % 4, py + 11), 1)
                elif tp == T_FACE:
                    pygame.draw.rect(bg, th["face"], (px, py, T, T))
                    for ry in (5, 11):
                        pygame.draw.rect(bg, th["mortar"], (px, py + ry, T, 1))
                    off = 8 if y % 2 == 0 else 0
                    pygame.draw.rect(bg, th["mortar"], (px + off, py, 1, 5))
                    pygame.draw.rect(bg, th["mortar"], (px + (off + 8) % T, py + 6, 1, 5))
                    pygame.draw.rect(bg, shade(th["face"], 0.6), (px, py + T - 3, T, 3))
                    pygame.draw.rect(bg, shade(th["face"], 1.25), (px, py, T, 1))
                elif tp == 7:
                    pygame.draw.rect(bg, shade(th["f1"], 0.45), (px, py, T, T))
                    pygame.draw.rect(bg, th["face"], (px, py, 1, T))
                    pygame.draw.rect(bg, th["face"], (px + T - 1, py, 1, T))
                elif tp == T_WALL:
                    face = th["face"]
                    pygame.draw.rect(bg, shade(face, 0.42), (px, py, T, T))
                    for ry in (4, 11):
                        pygame.draw.rect(bg, shade(face, 0.28), (px, py + ry, T, 1))
                    off = 8 if y % 2 == 0 else 0
                    pygame.draw.rect(bg, shade(face, 0.28), (px + off, py, 1, 4))
                    pygame.draw.rect(bg, shade(face, 0.28), (px + (off + 8) % T, py + 5, 1, 6))
                    pygame.draw.rect(bg, shade(face, 0.6), (px, py, T, 1))
                    pygame.draw.rect(bg, shade(face, 0.26), (px, py + T - 2, T, 2))
                else:
                    pygame.draw.rect(bg, th["cap"], (px, py, T, T))
                    if (h % 7) == 0:
                        pygame.draw.rect(bg, shade(th["cap"], 1.3), (px + 4, py + 5, 3, 2))
                    if y == RH - 1:
                        pygame.draw.rect(bg, shade(th["cap"], 1.7), (px, py, T, 2))
                    if x == 0 and 2 <= y < RH - 1:
                        pygame.draw.rect(bg, shade(th["cap"], 1.7), (px + T - 2, py, 2, T))
                    if x == RW - 1 and 2 <= y < RH - 1:
                        pygame.draw.rect(bg, shade(th["cap"], 1.7), (px, py, 2, T))
        # room-kind floor marks
        mid = (CX * T + 8, CY * T + 8)
        bdt = th.get("decotype", 0)
        if self.kind == "start":
            pygame.draw.circle(bg, th["grid"], mid, 38, 2)
            pygame.draw.circle(bg, th["grid"], mid, 22, 1)
        elif self.kind == "treasure":
            pygame.draw.circle(bg, (150, 120, 40), mid, 36, 2)
            pygame.draw.circle(bg, (110, 90, 30), mid, 26, 1)
        elif self.kind == "fountain":
            pygame.draw.circle(bg, (50, 110, 150), mid, 36, 2)
        elif self.kind == "shop":
            pygame.draw.rect(bg, (96, 44, 58), (mid[0] - 22, mid[1] - 40, 44, 84))
            pygame.draw.rect(bg, (200, 160, 70), (mid[0] - 22, mid[1] - 40, 44, 84), 2)
            pygame.draw.circle(bg, (60, 140, 90), mid, 40, 2)
        elif self.kind == "boss":
            bv = self.boss_variant if self.boss_variant is not None else 0
            bdef = BOSSES[bv % len(BOSSES)]
            bcol = bdef["col"]
            bglow = bdef["glow"]
            dark = shade(bcol, 0.45)
            if bv == 7:
                for rr in (78, 58, 38):
                    for a in range(15, 360, 30):
                        x0 = mid[0] + int(math.cos(math.radians(a)) * rr)
                        y0 = mid[1] + int(math.sin(math.radians(a)) * rr)
                        x1 = mid[0] + int(math.cos(math.radians(a + 18)) * rr)
                        y1 = mid[1] + int(math.sin(math.radians(a + 18)) * rr)
                        pygame.draw.line(bg, bcol, (x0, y0), (x1, y1), 2)
                pygame.draw.ellipse(bg, bglow, (mid[0] - 18, mid[1] - 18, 36, 36), 2)
                pygame.draw.circle(bg, shade(bglow, 0.9), (mid[0], mid[1]), 7)
                for a in range(0, 360, 45):
                    x0 = mid[0] + int(math.cos(math.radians(a)) * 24)
                    y0 = mid[1] + int(math.sin(math.radians(a)) * 24)
                    x1 = mid[0] + int(math.cos(math.radians(a)) * 34)
                    y1 = mid[1] + int(math.sin(math.radians(a)) * 34)
                    pygame.draw.line(bg, shade(bglow, 0.8), (x0, y0), (x1, y1), 2)
            elif bv == 8:
                for rr in (84, 54, 30):
                    pygame.draw.ellipse(bg, shade(bcol, 0.7), (mid[0] - rr, mid[1] - rr, rr * 2, rr * 2), 1)
                for i in range(24):
                    ang = math.radians(i * 15)
                    pygame.draw.circle(bg, shade(bglow, 0.95),
                                       (mid[0] + int(math.cos(ang) * 54), mid[1] + int(math.sin(ang) * 54)), 2)
                ray = []
                for i in range(24):
                    ang = math.radians(-90 + i * 15)
                    rr = 46 if i % 2 == 0 else 24
                    ray.append((mid[0] + int(math.cos(ang) * rr), mid[1] + int(math.sin(ang) * rr)))
                pygame.draw.polygon(bg, bglow, ray, 1)
                for i in range(6):
                    ang = math.radians(i * 60)
                    pygame.draw.circle(bg, bglow, (mid[0] + int(math.cos(ang) * 84), mid[1] + int(math.sin(ang) * 84)), 3)
                pygame.draw.circle(bg, (255, 250, 220), (mid[0], mid[1]), 6)
            elif bv == 9:
                pygame.draw.ellipse(bg, shade(bcol, 0.6), (mid[0] - 84, mid[1] - 84, 168, 168), 2)
                pygame.draw.ellipse(bg, shade(bcol, 0.5), (mid[0] - 66, mid[1] - 66, 132, 132), 1)
                hept = []
                for i in range(14):
                    ang = math.radians(-90 + i * (360 / 14))
                    rr = 58 if i % 2 == 0 else 30
                    hept.append((mid[0] + int(math.cos(ang) * rr), mid[1] + int(math.sin(ang) * rr)))
                pygame.draw.polygon(bg, bglow, hept, 2)
                penta = []
                for i in range(10):
                    ang = math.radians(90 + i * 36)
                    rr = 26 if i % 2 == 0 else 10
                    penta.append((mid[0] + int(math.cos(ang) * rr), mid[1] + int(math.sin(ang) * rr)))
                pygame.draw.polygon(bg, shade(bglow, 0.9), penta, 1)
                pygame.draw.arc(bg, bglow, (mid[0] - 18, mid[1] - 26, 14, 24), 0.5 * math.pi, 1.0 * math.pi, 2)
                pygame.draw.arc(bg, bglow, (mid[0] + 4, mid[1] - 26, 14, 24), 0.0 * math.pi, 0.5 * math.pi, 2)
                pygame.draw.circle(bg, shade(bglow, 0.8), (mid[0] - 7, mid[1] - 7), 3)
                pygame.draw.circle(bg, shade(bglow, 0.8), (mid[0] + 7, mid[1] - 7), 3)
            if bv == 0:
                for tri in (0, math.pi):
                    poly = [(mid[0] + int(math.cos(tri + i * 2.094) * 42), mid[1] + int(math.sin(tri + i * 2.094) * 42)) for i in range(3)]
                    pygame.draw.polygon(bg, bcol, poly)
                    pygame.draw.polygon(bg, bglow, poly, 1)
                for (xx, yy) in ((mid[0] - 52, mid[1] - 30), (mid[0] + 52, mid[1] + 30)):
                    pygame.draw.circle(bg, bcol, (xx, yy), 8, 1)
                    pygame.draw.circle(bg, bglow, (xx, yy), 3)
                pygame.draw.circle(bg, bglow, mid, 6)
            elif bv == 1:
                pygame.draw.circle(bg, bcol, mid, 54, 2)
                pygame.draw.circle(bg, shade(bcol, 0.7), mid, 40, 1)
                for i in range(4):
                    a = i * math.pi / 2 + 0.785
                    pygame.draw.circle(bg, shade(bcol, 0.6), (mid[0] + int(math.cos(a) * 66), mid[1] + int(math.sin(a) * 66)), 6, 1)
                for i in range(6):
                    a = i * math.pi / 3
                    pygame.draw.line(bg, bcol, (mid[0] + int(math.cos(a) * 40), mid[1] + int(math.sin(a) * 40)),
                                     (mid[0] + int(math.cos(a) * 54), mid[1] + int(math.sin(a) * 54)), 1)
                pygame.draw.circle(bg, bglow, mid, 12, 2)
                pygame.draw.circle(bg, bglow, mid, 5)
            elif bv == 2:
                for off in (-34, 0, 34):
                    pts = [(mid[0] + off - 22, mid[1] - 34 + off // 2), (mid[0] + off + 22, mid[1] + off), (mid[0] + off - 22, mid[1] + 34 + off // 2)]
                    pygame.draw.lines(bg, bcol, False, pts, 2)
                    pygame.draw.lines(bg, bglow, False, [(p[0] + 4, p[1]) for p in pts], 1)
                for yy in range(mid[1] - 40, mid[1] + 41, 8):
                    pygame.draw.line(bg, dark, (mid[0] - 60, yy), (mid[0] - 40, yy), 1)
                pygame.draw.circle(bg, bglow, mid, 8, 2)
            elif bv == 3:
                for i in range(4):
                    a = i * math.pi / 4 + 0.4
                    pygame.draw.line(bg, bcol, (mid[0] + int(math.cos(a) * 54), mid[1] + int(math.sin(a) * 54)),
                                     (mid[0] - int(math.cos(a) * 54), mid[1] - int(math.sin(a) * 54)), 2)
                pygame.draw.polygon(bg, bglow, [(mid[0], mid[1] - 16), (mid[0] + 16, mid[1]), (mid[0], mid[1] + 16), (mid[0] - 16, mid[1])], 2)
                pygame.draw.circle(bg, bcol, mid, 4)
            elif bv == 4:
                for r in (16, 30, 46):
                    pygame.draw.arc(bg, bcol, (mid[0] - r, mid[1] - r, r * 2, r * 2), 0.4 * 3.14159, 1.6 * 3.14159, 2)
                    pygame.draw.arc(bg, dark, (mid[0] - r, mid[1] - r, r * 2, r * 2), 1.5 * 3.14159, 2.7 * 3.14159, 1)
                pygame.draw.ellipse(bg, bcol, (mid[0] - 10, mid[1] - 6, 20, 12), 2)
                pygame.draw.circle(bg, bglow, mid, 4)
            elif bv == 5:
                for r in (54, 38, 24):
                    pygame.draw.circle(bg, bcol, mid, r, 3)
                for i in range(8):
                    a = i * math.pi / 4
                    pygame.draw.line(bg, shade(bcol, 0.7), (mid[0] + int(math.cos(a) * 54), mid[1] + int(math.sin(a) * 54)),
                                     (mid[0] + int(math.cos(a) * 66), mid[1] + int(math.sin(a) * 66)), 1)
                pygame.draw.circle(bg, bglow, mid, 10, 2)
            elif bv == 10:
                for r in (54, 34):
                    pygame.draw.circle(bg, bcol, mid, r, 2)
                pygame.draw.line(bg, bglow, (mid[0], mid[1] - 40), (mid[0], mid[1] + 40), 2)
                pygame.draw.line(bg, bglow, (mid[0] - 26, mid[1] - 14), (mid[0] + 26, mid[1] - 14), 2)
                for (xx, yy) in ((mid[0] - 44, mid[1] - 30), (mid[0] + 44, mid[1] + 30)):
                    pygame.draw.circle(bg, shade(bglow, 0.9), (xx, yy), 4, 1)
            elif bv == 11:
                for r in (52, 34, 18):
                    pygame.draw.ellipse(bg, bcol, (mid[0] - r, mid[1] - int(r * 0.7), r * 2, int(r * 1.4)), 2)
                for a in range(0, 360, 60):
                    x0 = mid[0] + int(math.cos(math.radians(a)) * 52)
                    y0 = mid[1] + int(math.sin(math.radians(a)) * 36)
                    x1 = mid[0] + int(math.cos(math.radians(a + 20)) * 66)
                    y1 = mid[1] + int(math.sin(math.radians(a + 20)) * 46)
                    pygame.draw.line(bg, shade(bcol, 0.8), (x0, y0), (x1, y1), 1)
                    pygame.draw.circle(bg, bglow, (x1, y1), 2)
            elif bv == 12:
                pygame.draw.polygon(bg, bcol, [(mid[0] - 30, mid[1] + 20), (mid[0] + 30, mid[1] + 20),
                                                (mid[0] + 18, mid[1] - 20), (mid[0] - 18, mid[1] - 20)], 2)
                pygame.draw.line(bg, bglow, (mid[0], mid[1] - 44), (mid[0], mid[1] - 20), 3)
                for a in range(0, 360, 45):
                    x0 = mid[0] + int(math.cos(math.radians(a)) * 58)
                    y0 = mid[1] + int(math.sin(math.radians(a)) * 58)
                    x1 = mid[0] + int(math.cos(math.radians(a)) * 48)
                    y1 = mid[1] + int(math.sin(math.radians(a)) * 48)
                    pygame.draw.line(bg, dark, (x0, y0), (x1, y1), 1)
                pygame.draw.circle(bg, bglow, mid, 8, 2)
            elif bv == 13:
                for a in range(0, 360, 60):
                    ar = math.radians(a)
                    pygame.draw.line(bg, bcol, (mid[0], mid[1]),
                                     (mid[0] + int(math.cos(ar) * 54), mid[1] + int(math.sin(ar) * 54)), 2)
                    for f in (34, 44):
                        for s in (-1, 1):
                            ba = ar + s * 0.5
                            pygame.draw.line(bg, shade(bcol, 1.3),
                                             (mid[0] + int(math.cos(ar) * f), mid[1] + int(math.sin(ar) * f)),
                                             (mid[0] + int(math.cos(ba) * f), mid[1] + int(math.sin(ba) * f)), 1)
                pygame.draw.circle(bg, bglow, mid, 6, 1)
            elif bv == 14:
                pygame.draw.rect(bg, bcol, (mid[0] - 34, mid[1] - 44, 68, 88), 2)
                for yy in (mid[1] - 44, mid[1] + 44):
                    for xx in (mid[0] - 34, mid[0] + 34):
                        pygame.draw.rect(bg, bglow, (xx - 6, yy - 6, 12, 12), 1)
                pygame.draw.line(bg, bglow, (mid[0] - 20, mid[1] - 20), (mid[0] + 20, mid[1] + 20), 2)
                pygame.draw.line(bg, bglow, (mid[0] + 20, mid[1] - 20), (mid[0] - 20, mid[1] + 20), 2)
                pygame.draw.circle(bg, dark, mid, 12, 2)
            elif bv == 15:
                pygame.draw.circle(bg, shade(bcol, 0.5), mid, 50, 2)
                for i in range(24):
                    a = i * math.pi / 12
                    rr = 50 if i % 2 else 30
                    pygame.draw.line(bg, bcol, (mid[0] + int(math.cos(a) * 30), mid[1] + int(math.sin(a) * 30)),
                                     (mid[0] + int(math.cos(a + 0.3) * rr), mid[1] + int(math.sin(a + 0.3) * rr)), 1)
                for i in range(8):
                    a = i * math.pi / 4 + 0.4
                    pygame.draw.circle(bg, bglow, (mid[0] + int(math.cos(a) * 62), mid[1] + int(math.sin(a) * 62)), 2)
                pygame.draw.circle(bg, dark, mid, 14, 2)
            elif bv == 16:
                for r in (52, 34, 18):
                    pygame.draw.ellipse(bg, shade(bcol, 1.1 + r * 0.004), (mid[0] - r, mid[1] - int(r * 0.6), r * 2, int(r * 1.2)), 1)
                for i in range(10):
                    a = i * math.pi / 5
                    pygame.draw.circle(bg, bglow, (mid[0] + int(math.cos(a) * 44), mid[1] + int(math.sin(a) * 30)), 2)
                pygame.draw.circle(bg, bcol, (mid[0] - 20, mid[1] + 18), 8, 1)
                pygame.draw.circle(bg, bcol, (mid[0] + 22, mid[1] + 14), 6, 1)
            elif bv == 17:
                for yy in (-30, -12, 6, 24):
                    pts = []
                    for xx in range(-58, 59, 6):
                        pts.append((mid[0] + xx, mid[1] + yy + int(math.sin((xx + yy) * 0.15) * 8)))
                    pygame.draw.lines(bg, bcol, False, pts, 2)
                for (xx, yy) in ((mid[0] - 40, mid[1] - 24), (mid[0] + 34, mid[1] + 10)):
                    pygame.draw.circle(bg, bglow, (xx, yy), 5, 1)
            elif bv == 18:
                for off in (-40, 0, 40):
                    pygame.draw.lines(bg, bcol, False,
                                      [(mid[0] + off - 14, mid[1] - 30), (mid[0] + off, mid[1]), (mid[0] + off + 14, mid[1] - 30)], 2)
                    pygame.draw.circle(bg, bglow, (mid[0] + off, mid[1]), 4, 1)
                for r in (56, 40):
                    pygame.draw.circle(bg, dark, mid, r, 1)
            elif bv == 19:
                pts = [(mid[0] + 10, mid[1] - 46), (mid[0] - 14, mid[1] - 8), (mid[0] + 2, mid[1] - 4), (mid[0] - 8, mid[1] + 46)]
                pygame.draw.lines(bg, bcol, False, pts, 3)
                pygame.draw.lines(bg, bglow, False, pts, 1)
                for (xx, yy) in ((mid[0] - 44, mid[1] - 30), (mid[0] + 44, mid[1] + 30)):
                    pygame.draw.rect(bg, shade(bcol, 1.4), (xx - 6, yy - 6, 12, 12), 1)
            elif bv == 20:
                for i in range(6):
                    a = i * math.pi / 3
                    pygame.draw.line(bg, bcol, (mid[0] + int(math.cos(a) * 54), mid[1] + int(math.sin(a) * 54)),
                                     (mid[0] - int(math.cos(a) * 54), mid[1] - int(math.sin(a) * 54)), 2)
                for i in range(6):
                    a = i * math.pi / 3 + 0.52
                    pygame.draw.line(bg, shade(bcol, 1.3), (mid[0], mid[1]),
                                     (mid[0] + int(math.cos(a) * 34), mid[1] + int(math.sin(a) * 34)), 1)
                pygame.draw.circle(bg, bglow, mid, 7, 1)
            elif bv == 21:
                for r in (58, 44, 30):
                    pygame.draw.circle(bg, shade(bcol, 0.9 + r * 0.004), mid, r, 2)
                for i in range(12):
                    a = i * math.pi / 6
                    pygame.draw.line(bg, bglow, (mid[0] + int(math.cos(a) * 44), mid[1] + int(math.sin(a) * 44)),
                                     (mid[0] + int(math.cos(a) * 58), mid[1] + int(math.sin(a) * 58)), 1)
                pygame.draw.circle(bg, bglow, mid, 10, 2)
            elif bv == 22:
                for r in (58, 42, 26):
                    for a in range(0, 360, 30):
                        x0 = mid[0] + int(math.cos(math.radians(a)) * r)
                        y0 = mid[1] + int(math.sin(math.radians(a)) * r)
                        x1 = mid[0] + int(math.cos(math.radians(a + 24)) * r)
                        y1 = mid[1] + int(math.sin(math.radians(a + 24)) * r)
                        pygame.draw.line(bg, shade(bcol, 0.8), (x0, y0), (x1, y1), 2)
                flame = [(mid[0], mid[1] - 34), (mid[0] + 18, mid[1] - 10), (mid[0] + 9, mid[1] + 26),
                         (mid[0], mid[1] + 34), (mid[0] - 9, mid[1] + 26), (mid[0] - 18, mid[1] - 10)]
                pygame.draw.polygon(bg, bglow, flame, 2)
                pygame.draw.circle(bg, bglow, mid, 8)
            else:
                for yy in (-40, -20, 20, 40):
                    pts = []
                    for xx in range(-60, 61, 6):
                        pts.append((mid[0] + xx, mid[1] + yy + int(math.sin((xx + yy) * 0.22) * 6)))
                    pygame.draw.lines(bg, bcol, False, pts, 1)
                for (xx, yy) in ((mid[0] - 40, mid[1] - 8), (mid[0] + 30, mid[1] + 14), (mid[0] - 10, mid[1] + 34)):
                    pygame.draw.circle(bg, bglow, (xx, yy), 5, 1)
                pygame.draw.circle(bg, bcol, mid, 12, 2)
        elif self.kind == "elite":
            if bdt == 7:
                pygame.draw.circle(bg, (168, 138, 90), mid, 44, 2)
                for i in range(8):
                    a = i * math.pi / 4
                    pygame.draw.line(bg, (148, 120, 76), (mid[0] + int(math.cos(a) * 32), mid[1] + int(math.sin(a) * 32)),
                                     (mid[0] + int(math.cos(a) * 44), mid[1] + int(math.sin(a) * 44)), 1)
                pygame.draw.circle(bg, (235, 210, 158), mid, 11, 1)
                pygame.draw.circle(bg, (200, 168, 110), mid, 5)
            elif bdt == 8:
                pygame.draw.circle(bg, (78, 22, 26), mid, 44, 2)
                for i in range(6):
                    a = i * math.pi / 3
                    pygame.draw.line(bg, (210, 85, 45), (mid[0] + int(math.cos(a) * 32), mid[1] + int(math.sin(a) * 32)),
                                     (mid[0] + int(math.cos(a) * 44), mid[1] + int(math.sin(a) * 44)), 1)
                pygame.draw.circle(bg, (255, 110, 40), mid, 11, 1)
                pygame.draw.circle(bg, (255, 200, 90), mid, 5)
            elif bdt == 9:
                pygame.draw.circle(bg, (235, 205, 120), mid, 44, 2)
                for i in range(8):
                    a = i * math.pi / 4
                    pygame.draw.line(bg, (255, 235, 150), (mid[0] + int(math.cos(a) * 32), mid[1] + int(math.sin(a) * 32)),
                                     (mid[0] + int(math.cos(a) * 44), mid[1] + int(math.sin(a) * 44)), 1)
                pygame.draw.circle(bg, (255, 240, 180), mid, 11, 1)
                pygame.draw.circle(bg, (255, 255, 230), mid, 5)
            else:
                pygame.draw.circle(bg, (190, 155, 60), mid, 46, 2)
                pygame.draw.circle(bg, (120, 95, 35), mid, 32, 1)
                for i in range(6):
                    a = i * math.pi / 3
                    pygame.draw.line(bg, (120, 95, 35), (mid[0] + int(math.cos(a) * 32), mid[1] + int(math.sin(a) * 32)),
                                     (mid[0] + int(math.cos(a) * 46), mid[1] + int(math.sin(a) * 46)), 1)
        elif self.kind == "hub":
            pygame.draw.circle(bg, (232, 202, 112), mid, 42, 2)
            pygame.draw.circle(bg, (150, 130, 70), mid, 28, 1)
            for i in range(4):
                a = i * math.pi / 2
                pygame.draw.line(bg, (150, 130, 70), (mid[0] + int(math.cos(a) * 28), mid[1] + int(math.sin(a) * 28)),
                                 (mid[0] + int(math.cos(a) * 42), mid[1] + int(math.sin(a) * 42)), 1)
            pygame.draw.circle(bg, (255, 235, 170), mid, 5)
        for (tx, ty) in self.torches:
            px, py = tx * T + 8, ty * T + 4
            pygame.draw.rect(bg, OUT, (px - 2, py + 2, 4, 6))
            pygame.draw.rect(bg, (120, 90, 60), (px - 1, py + 3, 2, 4))
        self.bg = bg

    def hit_crate(self, g, tx, ty, dmg):
        hp = self.crate_hp.get((tx, ty))
        if hp is None:
            return
        hp -= 1 if dmg < 25 else 2
        sfx("hit")
        g.burst(tx * T + 8, ty * T + 8, (190, 140, 80), 6, 1.6, 22, 2, 0.05)
        if hp <= 0:
            self.t[ty][tx] = T_FLOOR
            del self.crate_hp[(tx, ty)]
            g.burst(tx * T + 8, ty * T + 8, (190, 140, 80), 14, 2.2, 30, 2, 0.08)
            self._flow_key = None
            g.drop_loot(tx * T + 8, ty * T + 8, coins=random.randint(1, 3), small=True)
        else:
            self.crate_hp[(tx, ty)] = hp

    def decal(self, x, y, r, col=(0, 0, 0, 80)):
        if self.bg is None:
            return
        d = pygame.Surface((int(r * 2), int(r * 2)), pygame.SRCALPHA)
        pygame.draw.circle(d, col, (int(r), int(r)), int(r))
        self.bg.blit(d, (int(x - r), int(y - r)))


def move_ent(room, e, vx, vy, enemy):
    nx = e.x + vx
    if not room.box_hits(nx, e.y, e.hw, e.hh, enemy):
        e.x = nx
    ny = e.y + vy
    if not room.box_hits(e.x, ny, e.hw, e.hh, enemy):
        e.y = ny


# ------------------------------------------------------------------ player
class Player:
    def __init__(self, name="Shayan"):
        self.name = name
        self.pid = 0
        self.x, self.y = RPW / 2, RPH / 2
        self.vx = self.vy = self.kx = self.ky = 0.0
        self.hw = self.hh = 4
        self.rad = 5
        self.aim = 0.0
        self.form = 0
        self.max_hp, self.hp = 100, 100
        self.max_shield, self.shield = 40, 40
        self.shield_t = 0
        self.max_energy, self.energy = 100, 100.0
        self.regen, self.drain = 9.0, 6.5
        self.dmg_mult = 1.0
        self.speed_mult = 1.0
        self.guard = 1.0
        self.leech = 0
        self.fire_mult = 1.0
        self.pierce = 0
        self.crit = 0.05
        self.magnet = 0
        self.forge = 0
        self.buff = None
        self.buff_t = 0
        self.inv = self.fire_cd = self.sp_cd = self.roll = self.roll_cd = self.morph_cd = self.flash = 0
        self.roll_dx = self.roll_dy = 0.0
        self.dash = 0
        self.dash_hit = set()
        self.weapons = [0]
        self.weapon = 0
        self.wswitch = 0
        self.roll_cd_max = 52
        self.anim = 0
        self.moving = False
        self.flip = 0
        self.trail = []
        self.pet = None
        self.relics = []
        self.relic = -1
        self.mounted = None

    def _relic_stat(self, idx, on):
        r = RELICS[idx]
        s = 1 if on else -1
        fx = r["fx"]
        if fx == "shield":
            self.max_shield += 30 * s
            self.shield = max(0, min(self.max_shield, self.shield + (30 if on else 0)))
        elif fx == "hp":
            self.max_hp += 35 * s
            self.hp = max(0, min(self.max_hp, self.hp + (35 if on else 0)))
        elif fx == "speed":
            self.speed_mult += 0.15 * s
        elif fx == "fire":
            self.fire_mult -= 0.18 * s

    def gain_relic(self, g):
        idx = random.randrange(len(RELICS))
        if idx not in self.relics:
            self.relics.append(idx)
        if self.relic < 0:
            self.relic = idx
            self._relic_stat(idx, True)
        g.float_text(self.x, self.y - 22, "RELIC: " + RELICS[idx]["name"], RELICS[idx]["col"])
        g.burst(self.x, self.y, RELICS[idx]["col"], 16, 2.0, 28, 2, 0.01)
        sfx("switch")

    def cycle_relic(self, g):
        if not self.relics:
            g.float_text(self.x, self.y - 18, "NO RELIC", (200, 200, 230))
            sfx("block")
            return
        i = (self.relics.index(self.relic) + 1) % len(self.relics) if self.relic in self.relics else 0
        if self.relic >= 0:
            self._relic_stat(self.relic, False)
        self.relic = self.relics[i]
        self._relic_stat(self.relic, True)
        g.float_text(self.x, self.y - 18, RELICS[self.relic]["name"], RELICS[self.relic]["col"])
        sfx("switch")

    def gain_companion(self, g, kind):
        if kind == "ally":
            cand = [x for x in (g.room.allys or []) if not x.get("dead") and not x.get("caged")]
            if cand:
                ra = cand[0]
                ra["max_hp"] += 40
                ra["hp"] = ra["max_hp"]
                g.float_text(self.x, self.y - 22, "%s BUFFED" % ra["name"], (180, 235, 255))
            else:
                g.summon_ally()
        else:
            if self.pet:
                self.pet["pow"] = self.pet.get("pow", 1.0) + 0.2
                g.float_text(self.x, self.y - 22, "PIP FEROUS!", (96, 165, 250))
                return
            self.pet = g._make_pet(self.x, self.y + 14)
            g.float_text(self.x, self.y - 24, "PIP JOINS!", (96, 165, 250))
        g.burst(self.x, self.y, (150, 210, 255), 18, 2.2, 30, 2, 0.01)
        sfx("pickup")

    def eff_dmg(self):
        return self.dmg_mult * (1.25 if self.buff == "SURGE" else 1.0)

    def update(self, g, keys):
        f = FORMS[self.form]
        self.anim += 1
        for a in ("inv", "fire_cd", "sp_cd", "roll", "roll_cd", "morph_cd", "flash", "wswitch"):
            v = getattr(self, a)
            if v > 0:
                setattr(self, a, v - 1)
        if self.form == 0:
            self.energy = min(self.max_energy, self.energy + self.regen / 60)
        else:
            self.energy -= self.drain / 60
            if self.energy <= 0:
                self.energy = 0
                self.revert(g, forced=True)
                f = FORMS[0]
        if self.shield_t > 0:
            self.shield_t -= 1
        elif self.shield < self.max_shield:
            self.shield = min(self.max_shield, self.shield + 0.14)
        if self.buff_t > 0:
            self.buff_t -= 1
            if self.buff_t <= 0:
                self.buff = None
            elif self.buff == "BULWARK":
                self.shield = min(self.max_shield, self.shield + 0.5)

        mx = (1 if keys[pygame.K_d] else 0) - (1 if keys[pygame.K_a] else 0)
        my = (1 if keys[pygame.K_s] else 0) - (1 if keys[pygame.K_w] else 0)
        n = math.hypot(mx, my)
        if n:
            mx, my = mx / n, my / n
        ax = (1 if keys[pygame.K_RIGHT] else 0) - (1 if keys[pygame.K_LEFT] else 0)
        ay = (1 if keys[pygame.K_DOWN] else 0) - (1 if keys[pygame.K_UP] else 0)
        firing = bool(keys[pygame.K_j] or keys[pygame.K_z])
        if ax or ay:
            self.aim = math.atan2(ay, ax)
            firing = True
        else:
            if math.hypot(self.vx, self.vy) > 0.3:
                self.aim += angdiff(math.atan2(self.vy, self.vx), self.aim) * 0.45
            self.aim = g.aim_assist(self.x, self.y, self.aim)
        if firing:
            self.aim = g.aim_assist(self.x, self.y, self.aim)

        if self.roll > 0:
            vx, vy = self.roll_dx * 2.9, self.roll_dy * 2.9
        elif self.dash > 0:
            self.dash -= 1
            vx, vy = math.cos(self.aim_lock) * 5.2, math.sin(self.aim_lock) * 5.2
            self.trail.append((self.x, self.y))
            for e in g.room.enemies:
                if not e.dead and id(e) not in self.dash_hit and math.hypot(e.x - self.x, e.y - self.y) < e.rad + 8:
                    self.dash_hit.add(id(e))
                    e.hurt(g, 26 * self.eff_dmg(), self.aim_lock, 4, 20)
                    g.shake = max(g.shake, 4)
            g.burst(self.x, self.y, f["accent"], 2, 0.8, 14, 2, 0)
        else:
            spd = f["speed"] * self.speed_mult * (1.3 if self.buff == "SWIFT" else 1.0)
            if self.mounted:
                spd = MOUNT["spd"]
            self.vx += (mx * spd - self.vx) * 0.3
            self.vy += (my * spd - self.vy) * 0.3
            vx, vy = self.vx, self.vy
        if len(self.trail) > 0 and (self.dash <= 0 or len(self.trail) > 7):
            self.trail.pop(0)
        move_ent(g.room, self, vx + self.kx, vy + self.ky, False)
        self.kx *= 0.8
        self.ky *= 0.8
        self.moving = math.hypot(vx, vy) > 0.25
        if self.mounted:
            g.mount_cannon(self)
        if self.moving and self.anim % 14 == 0 and self.roll <= 0:
            g.burst(self.x, self.y + 5, (170, 170, 190), 1, 0.4, 14, 1, 0)
        if self.roll <= 0 and g.room.tile_at(self.x, self.y + 3) == T_LAVA:
            if self.inv == 0 and self.dash <= 0:
                if self.hurt(g, 7, self.x, self.y - 8):
                    g.burst(self.x, self.y, (255, 140, 40), 10, 1.6, 22, 2, 0.02)
            if self.anim % 5 == 0:
                g.burst(self.x, self.y + 4, (255, 150, 40), 1, 0.8, 14, 2, -0.02)

        if firing and self.fire_cd <= 0 and self.roll <= 0 and self.dash <= 0:
            self.shoot(g)
            base_cd = WEAPONS[self.weapon]["cd"] if self.form == 0 else f["fire_cd"]
            self.fire_cd = max(2, int(base_cd * self.fire_mult * (0.7 if self.buff == "FRENZY" else 1.0)))

        # doors / room edges
        tx, ty = int(self.x // T), int(self.y // T)
        if 0 <= tx < RW and 0 <= ty < RH and g.room.t[ty][tx] == T_DOORO:
            if ty == 0:
                g.change_room("N")
            elif ty == RH - 1:
                g.change_room("S")
            elif tx == 0:
                g.change_room("W")
            elif tx == RW - 1:
                g.change_room("E")

    # ---- actions
    def start_roll(self, g, keys):
        if self.roll > 0 or self.roll_cd > 0 or self.dash > 0:
            return
        mx = (1 if keys[pygame.K_d] else 0) - (1 if keys[pygame.K_a] else 0)
        my = (1 if keys[pygame.K_s] else 0) - (1 if keys[pygame.K_w] else 0)
        n = math.hypot(mx, my)
        if n == 0:
            mx, my = math.cos(self.aim), math.sin(self.aim)
        else:
            mx, my = mx / n, my / n
        self.roll_dx, self.roll_dy = mx, my
        self.roll = 15
        self.roll_cd = self.roll_cd_max = 34 if self.form == 3 else 52
        self.inv = max(self.inv, 17)
        sfx("roll")
        g.burst(self.x, self.y + 4, (190, 190, 210), 5, 1.0, 16, 2, 0)

    def hurt(self, g, dmg, sx, sy):
        if self.inv > 0 or self.roll > 0 or self.dash > 0 or g.state != "play":
            return False
        dmg = max(1.0, dmg * FORMS[self.form]["armor"] * self.guard)
        shown = dmg
        if self.mounted is not None and not self.mounted.get("broken"):
            mh = self.mounted.get("hp", MOUNT["max_hp"]) - dmg
            self.mounted["hp"] = mh
            if mh <= 0:
                g.break_mount(self.mounted, self)
        self.shield_t = 190
        if self.shield > 0:
            ab = min(self.shield, dmg)
            self.shield -= ab
            dmg -= ab
        if dmg > 0:
            self.hp -= dmg
        self.inv = 42
        self.flash = 8
        a = math.atan2(self.y - sy, self.x - sx)
        kbm = 0.0 if self.form == 2 else 1.0
        self.kx += math.cos(a) * 2.2 * kbm
        self.ky += math.sin(a) * 2.2 * kbm
        g.shake = max(g.shake, 7)
        g.combo = 0
        g.burst(self.x, self.y, (255, 80, 80), 8, 1.8, 26, 2, 0.02)
        g.float_text(self.x, self.y - 14, "-%d" % shown, (255, 100, 100))
        sfx("hurt")
        if self.hp <= 0:
            self.hp = 0
            g.on_player_death(self)
        return True

    def transform(self, g, idx):
        if idx == self.form:
            self.revert(g)
            return
        if self.morph_cd > 0:
            g.float_text(self.x, self.y - 16, "COOLING", (255, 150, 80))
            return
        cost = 25 if self.form == 0 else 10
        if self.energy < cost + 5:
            g.float_text(self.x, self.y - 16, "NO ENERGY", (120, 200, 255))
            return
        self.energy -= cost
        self.form = idx
        f = FORMS[idx]
        g.fx.append(dict(t="ring", x=self.x, y=self.y, r=4, maxr=45, life=22, max=22, col=f["accent"]))
        g.flash = 9
        g.burst(self.x, self.y, f["accent"], 26, 2.6, 34, 2, 0.01)
        g.float_text(self.x, self.y - 18, f["name"] + "!", f["accent"])
        sfx("morph")

    def revert(self, g, forced=False):
        if self.form == 0:
            return
        f = FORMS[self.form]
        self.form = 0
        self.morph_cd = 180 if forced else 30
        g.fx.append(dict(t="ring", x=self.x, y=self.y, r=4, maxr=35, life=16, max=16, col=f["accent"]))
        g.burst(self.x, self.y, f["col"], 16, 2.0, 28, 2, 0.02)
        if forced:
            g.float_text(self.x, self.y - 18, "OVERHEATED!", (255, 120, 80))
        sfx("unmorph")

    def shoot(self, g):
        f = FORMS[self.form]
        a = self.aim
        d = self.eff_dmg()
        acc = f["accent"]
        mx_, my_ = self.x + math.cos(a) * 8, self.y + math.sin(a) * 8 - 1
        crit = random.random() < self.crit
        cm = 2.0 if crit else 1.0
        if self.form == 0:
            w = self.weapon
            d *= 1 + 0.2 * getattr(self, "forge", 0)
            wg = WEAPONS[w]["glow"]
            if w == 0:
                g.fire_bullet(mx_, my_, a + random.uniform(-0.03, 0.03), 4.8, 9 * d * cm, "p", acc, 2, 60,
                              self.pierce, "bolt", crit=crit)
                sfx("shot")
            elif w == 1:
                for i in range(7):
                    g.fire_bullet(mx_, my_, a + (i - 3) * 0.085 + random.uniform(-0.03, 0.03), random.uniform(3.6, 4.4),
                                  5.0 * d * cm, "p", wg, 2, 24, self.pierce, "bolt", crit=crit)
                self.kx -= math.cos(a) * 0.9
                self.ky -= math.sin(a) * 0.9
                g.shake = max(g.shake, 2)
                sfx("shotgun")
            elif w == 2:
                g.fire_bullet(mx_, my_, a + random.uniform(-0.09, 0.09), 5.4, 3.4 * d * cm, "p", wg, 2, 42,
                              self.pierce, "bolt", crit=crit)
                sfx("smg")
            elif w == 3:
                g.fire_bullet(mx_, my_, a, 9.0, 48 * d * cm, "p", wg, 3, 46, 99, "blast", crit=crit)
                g.bolt(mx_, my_, mx_ + math.cos(a) * 70, my_ + math.sin(a) * 70, wg, 1)
                g.shake = max(g.shake, 3)
                sfx("rail")
            elif w == 4:
                g.fire_bullet(mx_, my_, a, 2.9, 30 * d * cm, "p", wg, 3, 80, 0, "rocket", crit=crit)
                self.kx -= math.cos(a) * 0.7
                self.ky -= math.sin(a) * 0.7
                sfx("rocket")
            elif w == 5:
                g.fire_bullet(mx_, my_, a, 11.0, 34 * d * cm, "p", wg, 3, 40, 99, "blast", crit=crit)
                g.bolt(mx_, my_, mx_ + math.cos(a) * 132, my_ + math.sin(a) * 132, wg, 1)
                g.shake = max(g.shake, 2)
                sfx("rail")
            elif w == 6:
                for i in range(3):
                    g.fire_bullet(mx_, my_, a + (i - 1) * 0.13 + random.uniform(-0.05, 0.05), random.uniform(4.4, 5.4),
                                  2.7 * d * cm, "p", wg, 2, 42, 0, "bolt", crit=crit)
                self.kx -= math.cos(a) * 0.5
                self.ky -= math.sin(a) * 0.5
                sfx("smg")
            elif w == 7:
                for i in range(12):
                    oa = a + i * (math.pi * 2 / 12)
                    g.fire_bullet(self.x, self.y, oa, 4.6, 5.5 * d * cm, "p", wg, 2, 40, 0, "bolt", crit=crit)
                g.shake = max(g.shake, 3)
                g.bolt(self.x, self.y, self.x + math.cos(a) * 30, self.y + math.sin(a) * 30, wg, 1)
                sfx("zap")
        elif self.form == 1:
            for _ in range(2):
                g.fire_bullet(mx_, my_, a + random.uniform(-0.26, 0.26), random.uniform(2.3, 3.0), 6.5 * d * cm, "p",
                              (255, random.randint(110, 210), 40), 3, 22, 99, "flame", crit=crit, burn=True)
            sfx("flame")
        elif self.form == 2:
            g.melee(self, a, 34, 1.3, 42 * d * cm, 3.8, 16)
            self.kx += math.cos(a) * 0.8
            self.ky += math.sin(a) * 0.8
            sfx("punch")
        elif self.form == 3:
            self.flip = 1 - self.flip
            off = 3 if self.flip else -3
            ox, oy = -math.sin(a) * off, math.cos(a) * off
            g.fire_bullet(mx_ + ox, my_ + oy, a + random.uniform(-0.05, 0.05), 5.6, 7.5 * d * cm, "p", acc, 2, 34,
                          self.pierce, "bolt", crit=crit)
            sfx("shot")
        elif self.form == 4:
            g.zap(self, a, d * cm)
            sfx("zap")
        else:
            g.fire_bullet(mx_, my_, a, 4.6, 13 * d * cm, "p", (170, 235, 255), 3, 55, 1 + self.pierce, "ice",
                          crit=crit, freeze=40)
            sfx("zap")
        g.fx.append(dict(t="flash", x=mx_, y=my_, r=5, life=4, max=4, col=acc))

    def special(self, g):
        f = FORMS[self.form]
        if self.sp_cd > 0 or self.roll > 0:
            return
        if self.energy < f["sp_cost"] + (1 if self.form else 0):
            g.float_text(self.x, self.y - 16, "NO ENERGY", (120, 200, 255))
            return
        self.energy -= f["sp_cost"]
        self.sp_cd = f["sp_cd"]
        d = self.dmg_mult
        a = self.aim
        acc = f["accent"]
        if self.form == 0:
            g.fire_bullet(self.x + math.cos(a) * 8, self.y + math.sin(a) * 8, a, 5.0, 40 * d, "p", (130, 235, 255), 6, 70,
                          4 + self.pierce, "blast")
            sfx("zap")
        elif self.form == 1:
            g.fx.append(dict(t="ring", x=self.x, y=self.y, r=6, maxr=72, life=22, max=22, col=(255, 150, 40)))
            g.fx.append(dict(t="ring", x=self.x, y=self.y, r=3, maxr=50, life=16, max=16, col=(255, 240, 120)))
            for e in g.room.enemies:
                if not e.dead and math.hypot(e.x - self.x, e.y - self.y) < 72 + e.rad:
                    e.hurt(g, 52 * d, math.atan2(e.y - self.y, e.x - self.x), 4.0, 24, burn=True)
            g.clear_enemy_bullets(self.x, self.y, 72)
            g.burst(self.x, self.y, (255, 150, 40), 40, 3.2, 38, 3, 0)
            g.shake = max(g.shake, 6)
            sfx("boom")
        elif self.form == 2:
            g.fx.append(dict(t="ring", x=self.x, y=self.y, r=6, maxr=58, life=20, max=20, col=(190, 160, 110)))
            for e in g.room.enemies:
                if not e.dead and math.hypot(e.x - self.x, e.y - self.y) < 58 + e.rad:
                    e.hurt(g, 66 * d, math.atan2(e.y - self.y, e.x - self.x), 5.0, 45)
            g.clear_enemy_bullets(self.x, self.y, 58)
            g.burst(self.x, self.y, (180, 160, 120), 30, 2.8, 30, 3, 0.05)
            g.room.decal(self.x, self.y, 14)
            g.shake = max(g.shake, 10)
            sfx("boom")
        elif self.form == 3:
            self.dash = 14
            self.aim_lock = a
            self.dash_hit = set()
            self.inv = max(self.inv, 18)
            sfx("roll")
        elif self.form == 4:
            g.flash = 6
            for e in g.room.enemies:
                if not e.dead and e.spawn_t <= 0:
                    g.bolt(e.x + random.randint(-12, 12), e.y - 90, e.x, e.y, (255, 255, 130), 2)
                    e.hurt(g, 46 * d, None, 0, 50)
            g.shake = max(g.shake, 7)
            sfx("boom")
        else:
            g.fx.append(dict(t="ring", x=self.x, y=self.y, r=6, maxr=88, life=24, max=24, col=(170, 235, 255)))
            g.fx.append(dict(t="ring", x=self.x, y=self.y, r=3, maxr=60, life=18, max=18, col=WHITE))
            for e in g.room.enemies:
                if not e.dead and math.hypot(e.x - self.x, e.y - self.y) < 88 + e.rad:
                    e.hurt(g, 30 * d, None, 0, 0)
                    e.freeze(150)
            g.clear_enemy_bullets(self.x, self.y, 88)
            g.burst(self.x, self.y, (200, 240, 255), 40, 3.0, 38, 2, 0.02)
            g.shake = max(g.shake, 5)
            sfx("boom")

    def add_weapon(self, g, idx):
        if idx not in self.weapons:
            self.weapons.append(idx)
        self.weapon = idx
        w = WEAPONS[idx]
        g.float_text(self.x, self.y - 24, w["name"] + "!", w["glow"])
        g.burst(self.x, self.y, w["glow"], 18, 2.2, 30, 2, 0.01)
        sfx("pickup")

    def next_weapon(self, g):
        if len(self.weapons) < 2:
            g.float_text(self.x, self.y - 18, "NO OTHER WEAPON", (200, 200, 230))
            return
        self.weapon = self.weapons[(self.weapons.index(self.weapon) + 1) % len(self.weapons)]
        self.fire_cd = max(self.fire_cd, 8)
        w = WEAPONS[self.weapon]
        g.float_text(self.x, self.y - 18, w["name"], w["glow"])
        sfx("block")

    def select_weapon(self, g, idx):
        if idx not in self.weapons or idx == self.weapon:
            return
        self.weapon = idx
        self.fire_cd = max(self.fire_cd, 8)
        self.wswitch = 14
        w = WEAPONS[idx]
        g.float_text(self.x, self.y - 18, w["name"], w["glow"])
        g.burst(self.x, self.y, w["glow"], 14, 1.8, 28, 2, 0.01)
        sfx("switch")

    aim_lock = 0.0

    def draw(self, c, X, Y):
        f = FORMS[self.form]
        for i, (tx, ty) in enumerate(self.trail):
            glow(c, tx - (self.x - X), ty - (self.y - Y), 8, f["accent"], 60 + i * 10)
        if self.inv > 0 and self.roll <= 0 and self.dash <= 0 and (self.inv // 3) % 2 == 0:
            return
        if self.form != 0:
            glow(c, X, Y, 18, f["accent"], 70)
        draw_hero(c, X, Y, self.form, self.aim, self.anim, self.moving and self.mounted is None, self.flash > 0 and self.flash % 2 == 0,
                  self.roll > 0 or self.dash > 0, self.weapon)


# ----------------------------------------------------------------- enemies
ETYPES = {
    "grunt":   dict(hp=24, spd=0.72, hw=4, rad=6, val=60, touch=9, cost=1.0),
    "gunner":  dict(hp=20, spd=0.55, hw=4, rad=6, val=90, touch=5, cost=1.5),
    "stalker": dict(hp=18, spd=0.95, hw=4, rad=6, val=120, touch=8, cost=2.0),
    "boomer":  dict(hp=16, spd=1.05, hw=4, rad=6, val=80, touch=0, cost=1.5),
    "spire":   dict(hp=40, spd=0.0, hw=6, rad=8, val=150, touch=0, cost=2.5),
    "aegis":   dict(hp=42, spd=0.95, hw=5, rad=8, val=200, touch=10, cost=3.0),
    "mender":  dict(hp=22, spd=0.85, hw=4, rad=6, val=150, touch=0, cost=2.0),
    "swarmer": dict(hp=8, spd=1.25, hw=3, rad=4, val=40, touch=4, cost=1.8),
    "sniper":  dict(hp=20, spd=0.85, hw=4, rad=6, val=170, touch=0, cost=2.5),
    "brute":   dict(hp=120, spd=0.42, hw=7, rad=10, val=320, touch=13, cost=4.5),
    "wraith":  dict(hp=64, spd=0.55, hw=4, rad=9, val=260, touch=0, cost=3.5),
    "spitter": dict(hp=46, spd=0.5, hw=5, rad=8, val=240, touch=4, cost=2.8),
    "warden":  dict(hp=74, spd=0.0, hw=7, rad=12, val=340, touch=0, cost=4.0),
    "hex":     dict(hp=46, spd=0.30, hw=7, rad=12, val=300, touch=6, cost=3.8),
    "gargoyle": dict(hp=44, spd=2.25, hw=8, rad=11, val=320, touch=13, cost=3.6),
    "bomber":  dict(hp=34, spd=1.15, hw=4, rad=6, val=140, touch=16, cost=2.2),
    "shocker": dict(hp=40, spd=0.30, hw=5, rad=8, val=220, touch=6, cost=3.0),
    "stinger": dict(hp=22, spd=1.35, hw=4, rad=6, val=190, touch=5, cost=2.4),
    "golem":   dict(hp=74, spd=0.55, hw=7, rad=10, val=320, touch=13, cost=4.2),
    "boss":    dict(hp=650, spd=0.5, hw=10, rad=14, val=3000, touch=14, cost=0),
    "dummy":   dict(hp=90, spd=0.0, hw=5, rad=7, val=0, touch=0, cost=1.0),
}
FLOOR_POOLS = {
    1: [("grunt", 4), ("gunner", 3), ("swarmer", 2)],
    2: [("stalker", 3), ("boomer", 3), ("gunner", 2), ("swarmer", 2)],
    3: [("aegis", 3), ("sniper", 3), ("spire", 2)],
    4: [("aegis", 3), ("sniper", 2), ("spire", 2), ("mender", 2)],
    5: [("brute", 3), ("bomber", 3), ("stalker", 2)],
    6: [("brute", 3), ("bomber", 2), ("spitter", 2), ("mender", 2)],
}
def biome_of(f):
    if f in (11, 12):
        return "desert"
    if f in (3, 4):
        return "celestial"
    if f in (5, 6):
        return "inferno"
    return None

FLOOR_MODS = [
    dict(name="QUIET STRETCH", note="A breath before the storm", d=0.85, h=0.85, s=1.0, budget=0.8,
         pool=[("grunt", 2), ("gunner", 2)], reward="heal"),
    dict(name="SWARM SURGE", note="The floor writhes with swarms", d=0.9, h=0.9, s=1.25, budget=1.35,
         pool=[("swarmer", 4), ("stinger", 3)], reward="coins"),
    dict(name="IRON GATES", note="Armored heavies, slow and brutal", d=1.25, h=1.7, s=0.85, budget=1.0,
         pool=[("golem", 3), ("aegis", 2), ("brute", 2)], reward="relic"),
    dict(name="EMBER GROUND", note="The floor burns, fast and mean", d=1.2, h=0.95, s=1.2, budget=1.1,
         pool=[("bomber", 3), ("spitter", 2), ("stalker", 2)], reward="coins"),
    dict(name="RECKLESS RUSH", note="Everything hunts you, fast", d=1.4, h=1.0, s=1.35, budget=1.15,
         pool=[("stalker", 3), ("boomer", 3)], reward="power"),
    dict(name="ELITE HUNT", note="Elites in packs, huge payouts", d=1.5, h=1.3, s=1.1, budget=1.25,
         pool=[("warden", 2), ("gargoyle", 2)], reward="coins"),
    dict(name="GIFT GARDEN", note="Easy pickings, bonus awaits", d=0.8, h=0.85, s=1.0, budget=0.8,
         pool=[("grunt", 2), ("mender", 2)], reward="relic"),
    dict(name="THE GAUNTLET", note="No mercy, endless brutes", d=1.55, h=1.5, s=1.2, budget=1.3,
         pool=[("brute", 3), ("warden", 2), ("hex", 1)], reward="power"),
]
def floor_mod(f):
    return FLOOR_MODS[(f - 1) % len(FLOOR_MODS)]

BOSS_BIOME = {"desert": 7, "celestial": 8, "inferno": 9}
THEME_BOSS = [10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 0, 1, 2, 3]
CYCLE_THEMES = [6, 7, 8, 9, 10, 11, 12, 0, 1, 2, 3, 4, 5, 16]
WIN_FLOOR = 50
TRAIN_STEPS = [
    ("MOVE", "MOVE WITH  WASD / ARROWS"),
    ("FIRE", "AIM WITH ARROWS AND HOLD J TO SHOOT"),
    ("ROLL", "DODGE WITH SHIFT OR SPACE"),
    ("MORPH", "TAKE AN ALIEN FORM WITH 1 2 3 4 5"),
    ("SPECIAL", "USE YOUR SPECIAL WITH X"),
    ("KILL", "SHOOT DOWN THE TRAINING DUMMY"),
    ("SHOP", "TALK TO MERCHANT ROSTAM - PRESS F WHEN NEAR"),
    ("UPGRADE", "OPEN THE CHEST - PICK 1 OF 3 UPGRADES"),
    ("ALLY", "THE BIOME ALLY (ANGEL) FIGHTS FOR YOU IN THIS ROOM"),
    ("PET", "PIP, YOUR LITTLE WATER BUD, POUNCES ON FOES - IT NEVER DIES"),
    ("MOUNT", "WALK TO THE HOVER TANK - PRESS G TO RIDE - HP DROPS WHEN IT'S HIT"),
    ("RELIC", "PRESS V TO CYCLE YOUR EQUIPPED RELIC"),
    ("CHEATSHEET", "STUDY THE FORM & WEAPON REFERENCE (ENTER to continue)"),
    ("GUIDE", "PRESS K FOR THE FULL KEY GUIDE"),
    ("PAUSE", "PRESS P TO PAUSE, P AGAIN TO RESUME"),
    ("DONE", "ALL OBJECTIVES COMPLETE"),
]

def cycle_theme(f):
    return CYCLE_THEMES[((f - 7) // 2) % len(CYCLE_THEMES)]

def boss_variant_for(f):
    if f in (1, 2):
        return THEME_BOSS[cycle_theme(11)]
    bm = biome_of(f)
    if bm in BOSS_BIOME:
        return BOSS_BIOME[bm]
    return THEME_BOSS[cycle_theme(f)]

CYCLE_PAL = {
    0:  dict(body=(104, 96, 150),  dark=(58, 52, 96),  limb=(134, 124, 180), acc=(196, 182, 240), glow=(150, 132, 232), eye=(236, 224, 255)),
    1:  dict(body=(88, 150, 74),   dark=(48, 78, 40),  limb=(120, 182, 92),  acc=(198, 236, 140), glow=(120, 206, 86),  eye=(236, 255, 196)),
    2:  dict(body=(168, 118, 96),  dark=(84, 56, 48),  limb=(200, 150, 120), acc=(255, 180, 90),  glow=(255, 140, 60),  eye=(255, 208, 130)),
    3:  dict(body=(150, 196, 236), dark=(84, 120, 170),limb=(196, 228, 255), acc=(236, 250, 255), glow=(176, 220, 255), eye=(255, 255, 255)),
    4:  dict(body=(150, 150, 110), dark=(76, 76, 56),  limb=(182, 182, 140), acc=(224, 214, 150), glow=(196, 196, 148), eye=(244, 236, 184)),
    5:  dict(body=(96, 66, 150),   dark=(50, 32, 82),  limb=(128, 86, 180),  acc=(206, 150, 255), glow=(156, 90, 236),  eye=(240, 196, 255)),
    6:  dict(body=(96, 178, 128),  dark=(50, 96, 64),  limb=(134, 198, 156), acc=(196, 244, 206), glow=(124, 216, 156), eye=(234, 255, 224)),
    7:  dict(body=(64, 146, 168),  dark=(32, 76, 96),  limb=(96, 176, 196),  acc=(154, 230, 248), glow=(96, 186, 216),  eye=(216, 252, 255)),
    8:  dict(body=(126, 126, 138), dark=(64, 64, 74),  limb=(158, 158, 170), acc=(214, 158, 98),  glow=(168, 148, 128), eye=(232, 194, 128)),
    9:  dict(body=(158, 76, 208),  dark=(86, 40, 138), limb=(208, 118, 244), acc=(255, 98, 226),  glow=(226, 90, 255),  eye=(255, 156, 255)),
    10: dict(body=(126, 196, 222), dark=(64, 116, 148),limb=(166, 230, 250), acc=(230, 255, 255), glow=(156, 230, 255), eye=(255, 255, 255)),
    11: dict(body=(222, 182, 86),  dark=(140, 108, 48),limb=(250, 216, 128), acc=(255, 240, 176), glow=(250, 210, 98),  eye=(255, 252, 228)),
    12: dict(body=(206, 86, 56),   dark=(116, 44, 34), limb=(240, 138, 78),  acc=(255, 198, 98),  glow=(255, 118, 56),  eye=(255, 218, 130)),
    16: dict(body=(206, 226, 248), dark=(150, 180, 214),limb=(232, 246, 255), acc=(255, 255, 255), glow=(190, 226, 255), eye=(150, 200, 255)),
}

def enemy_pal_of(f):
    if f in (1, 2):
        return CYCLE_PAL[cycle_theme(11)]
    if f in (11, 12):
        return None
    if f >= 7:
        return CYCLE_PAL[cycle_theme(f)]
    return None


DIRS8 = ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (1, -1), (-1, 1), (-1, -1))


class Enemy:
    def __init__(self, kind, x, y, floor, elite=False, mini=False, variant=0):
        d = ETYPES[kind]
        self.kind = kind
        self.x, self.y = x, y
        self.hw = self.hh = d["hw"]
        self.rad = d["rad"] + (1 if elite else 0)
        self.touch = d["touch"]
        self.val = d["val"]
        self.elite = elite
        mod = floor_mod(floor)
        hs = (1 + 0.5 * (floor - 1)) * mod["h"]
        self.hp = self.max_hp = d["hp"] * hs * (1.8 if elite else 1.0)
        self.speed = d["spd"] * (1 + 0.05 * (floor - 1)) * mod["s"] * (1.15 if elite else 1.0)
        self.dscale = (1 + 0.25 * (floor - 1)) * mod["d"]
        self.cdscale = 0.8 if elite else 1.0
        self.floor = floor
        self.mini = mini
        self.variant = variant
        self.name = None
        if kind == "boss":
            b = BOSSES[variant % len(BOSSES)]
            cyc = (floor - 1) // len(BOSSES)
            romans = ("II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII")
            self.name = b["name"] + ("" if cyc == 0 else " " + (romans[cyc - 1] if cyc < len(romans) else str(cyc + 1)))
            self.bpool = b["pool"]
            self.bsummon = b["summon"]
            self.bsummons = b["summons"]
            self.bcol = b["col"]
            self.bglow = b["glow"]
            self.bstyle = b.get("style", "wander")
            self.cdmg = b.get("cdmg", 20)
            self.pounce = 0
            self.pcd = 0
            self.bink = random.randint(50, 95)
            hpf = b["hp"] * (0.55 if mini else 1.0)
            self.hp = self.max_hp = d["hp"] * hs * hpf
            self.speed = b["spd"] * (1 + 0.05 * (floor - 1)) * mod["s"] * (1.15 if mini else 1.0)
            self.dscale = (1 + 0.25 * (floor - 1)) * mod["d"] * (0.85 if mini else 1.0)
            self.touch = 10 if mini else d["touch"]
            self.rad = int(d["rad"] * 0.8) if mini else d["rad"]
            self.hw = self.hh = int(d["hw"] * 0.8) if mini else d["hw"]
        self.kx = self.ky = 0.0
        self.flash = self.stun = self.frozen = self.burn = 0
        self.t = random.randint(0, 300)
        self.state = "move"
        self.st = 0
        self.face = random.uniform(0, 6.28)
        self.touch_cd = 0
        self.atk_cd = random.randint(30, 90)
        self.dead = False
        self.spawn_t = 16
        self.inv_t = 0
        self.strafe = random.choice((-1, 1))
        self.flank = random.uniform(-0.6, 0.6)
        self.lock = 0.0
        self.shots = 0
        self.phase = 1
        self.last = ""
        self.pat = 0.0
        self.wbase = 0.0
        self.block_fx = 0
        self.dash_v = (0.0, 0.0)

    # ---- damage
    def freeze(self, n):
        if self.dead or self.kind == "boss":
            return
        self.stun = max(self.stun, n)
        self.frozen = max(self.frozen, n)

    def hurt(self, g, dmg, dirang=None, kb=0.0, stun=0, burn=False, freeze=0, crit=False):
        if self.dead or self.spawn_t > 0 or self.inv_t > 0:
            return
        if self.kind == "wraith" and self.state == "phase":
            self.inv_t = 0
            return
        blocked = False
        if self.kind == "aegis" and dirang is not None and abs(angdiff(self.face, dirang + math.pi)) < 1.0 and self.frozen <= 0:
            blocked = True
            dmg *= 0.12
            self.block_fx = 6
            g.burst(self.x + math.cos(self.face) * 10, self.y + math.sin(self.face) * 10, (200, 230, 255), 4, 1.5, 12, 1, 0)
            sfx("block")
        if self.frozen > 0 and not blocked:
            dmg *= 1.4
            g.burst(self.x, self.y, (225, 247, 255), 3, 1.4, 14, 1, 0)
        dmg = max(0.5, dmg)
        self.hp -= dmg
        self.flash = 5
        if dirang is not None and kb:
            w = {"boss": 0.06, "aegis": 0.5, "spire": 0.0, "brute": 0.3, "sniper": 0.8,
                "warden": 0.0, "wraith": 0.8, "spitter": 1.0}.get(self.kind, 1.0)
            self.kx += math.cos(dirang) * kb * w * (0.3 if blocked else 1.0)
            self.ky += math.sin(dirang) * kb * w * (0.3 if blocked else 1.0)
        if self.kind != "boss" and not blocked:
            if stun:
                self.stun = max(self.stun, stun)
                if self.state in ("wind", "aim", "fuse"):
                    self.state, self.st = "move", 0
            if burn:
                self.burn = 120
            if freeze:
                self.freeze(freeze)
        if not blocked:
            g.float_text(self.x + random.randint(-4, 4), self.y - self.rad - 6, str(int(dmg)),
                         (255, 170, 60) if crit else (255, 240, 160))
            g.burst(self.x, self.y, (255, 220, 130), 3, 1.6, 14, 1, 0)
        g.score += int(dmg * g.mult())
        g.add_combo()
        g.hitstop = max(g.hitstop, 1 if dmg < 18 else 3)
        sfx("hit")
        if self.hp <= 0:
            self.die(g)

    def die(self, g, silent=False):
        if self.dead:
            return
        self.dead = True
        g.kills += 1
        col = (255, 160, 60)
        g.burst(self.x, self.y, col, 18 if self.kind != "boss" else 60, 2.6, 34, 2, 0.04)
        g.burst(self.x, self.y, (90, 90, 110), 8, 1.8, 30, 2, 0.08)
        g.fx.append(dict(t="ring", x=self.x, y=self.y, r=3, maxr=26 if self.kind != "boss" else 70, life=14, max=14, col=(255, 210, 120)))
        g.room.decal(self.x, self.y, 7 if self.kind != "boss" else 16)
        sfx("die" if self.kind != "boss" else "boom")
        if silent:
            return
        if self.kind == "bomber":
            g.explode(self.x, self.y, 52, 14 * self.dscale)
        g.score += int(self.val * g.mult())
        p = g.nearest_player(self.x, self.y)
        if p.leech:
            p.hp = min(p.max_hp, p.hp + p.leech)
        if self.kind == "boss":
            g.shake = max(g.shake, 14)
            g.hitstop = 14
            g.flash = 12
            g.boss_defeated(self)
            return
        g.shake = max(g.shake, 3)
        coins = random.randint(2, 4) + (6 if self.elite else 0)
        g.drop_loot(self.x, self.y, coins=coins, small=False, elite=self.elite)

    # ---- ai helpers
    def walk(self, g, vx, vy):
        room = g.room
        sx = sy = 0.0
        for o in room.enemies:
            if o is not self and not o.dead:
                dx, dy = self.x - o.x, self.y - o.y
                dd = dx * dx + dy * dy
                if 0 < dd < 169:
                    dd = math.sqrt(dd)
                    sx += dx / dd * (13 - dd) * 0.05
                    sy += dy / dd * (13 - dd) * 0.05
        move_ent(room, self, vx + sx, vy + sy, True)

    def path_vec(self, g, tx=None, ty=None):
        p = g.nearest_player(self.x, self.y)
        tx = p.x if tx is None else tx
        ty = p.y if ty is None else ty
        room = g.room
        if room.los(self.x, self.y, tx, ty) and math.hypot(tx - self.x, ty - self.y) < 140 \
                and not room.lava_between(self.x, self.y, tx, ty):
            d = math.hypot(tx - self.x, ty - self.y) or 1
            return (tx - self.x) / d, (ty - self.y) / d
        dist = room.flow(int(tx // T), int(ty // T))
        etx, ety = int(self.x // T), int(self.y // T)
        if not (0 <= etx < RW and 0 <= ety < RH):
            return 0.0, 0.0
        best = dist[ety][etx]
        if best < 0:
            return 0.0, 0.0
        pick = None
        for dx, dy in DIRS8:
            nx, ny = etx + dx, ety + dy
            if not (0 <= nx < RW and 0 <= ny < RH) or dist[ny][nx] < 0 or dist[ny][nx] >= best:
                continue
            if dx and dy and (room.t[ety][nx] in SOLID_E or room.t[ny][etx] in SOLID_E):
                continue
            if pick is None or dist[ny][nx] < pick[0]:
                pick = (dist[ny][nx], nx, ny)
        if pick is None:
            d = math.hypot(tx - self.x, ty - self.y) or 1
            return (tx - self.x) / d, (ty - self.y) / d
        cx_, cy_ = pick[1] * T + 8, pick[2] * T + 8
        d = math.hypot(cx_ - self.x, cy_ - self.y) or 1
        return (cx_ - self.x) / d, (cy_ - self.y) / d

    def away_vec(self, g):
        p = g.nearest_player(self.x, self.y)
        room = g.room
        best, bv = -1e9, (0.0, 0.0)
        for i in range(16):
            a = i * math.pi / 8
            vx, vy = math.cos(a), math.sin(a)
            lx, ly = self.x + vx * 14, self.y + vy * 14
            if room.box_hits(lx, ly, self.hw, self.hh, True):
                continue
            sc = math.hypot(lx - p.x, ly - p.y) + random.random() * 0.5
            wall = 0
            for k in (1, 2):
                if room.box_hits(self.x + vx * 14 * (1 + k * 0.6), self.y + vy * 14 * (1 + k * 0.6), self.hw, self.hh, True):
                    wall += 6
            sc -= wall
            if sc > best:
                best, bv = sc, (vx, vy)
        return bv

    def predict(self, p, spd):
        d = math.hypot(p.x - self.x, p.y - self.y)
        t = d / max(0.1, spd)
        px, py = p.x + p.vx * t * 0.8, p.y + p.vy * t * 0.8
        return math.atan2(py - self.y, px - self.x)

    # ---- update
    def update(self, g):
        p = g.nearest_player(self.x, self.y)
        room = g.room
        self.t += 1
        if self.spawn_t > 0:
            self.spawn_t -= 1
            return
        for a in ("flash", "touch_cd", "atk_cd", "inv_t", "block_fx"):
            v = getattr(self, a)
            if v > 0:
                setattr(self, a, v - 1)
        if self.burn > 0:
            self.burn -= 1
            if self.burn % 15 == 0:
                self.hp -= 2.0 * p.dmg_mult
                self.flash = 3
                g.burst(self.x, self.y - 3, (255, 150, 40), 2, 0.8, 14, 1, -0.02)
                if p.form == 1:
                    for o in room.enemies:
                        if o is not self and not o.dead and o.burn <= 0 and math.hypot(o.x - self.x, o.y - self.y) < 24:
                            o.burn = 90
                if self.hp <= 0:
                    self.die(g)
                    return
        if abs(self.kx) + abs(self.ky) > 0.05:
            move_ent(room, self, self.kx, self.ky, True)
            self.kx *= 0.82
            self.ky *= 0.82
        if self.stun > 0:
            self.stun -= 1
            if self.frozen > 0:
                self.frozen -= 1
            return
        dx, dy = p.x - self.x, p.y - self.y
        dist = math.hypot(dx, dy)
        if self.state not in ("dash", "charge"):
            tgt = math.atan2(dy, dx)
            if self.kind == "aegis":
                self.face += clamp(angdiff(tgt, self.face), -0.035, 0.035)
            else:
                self.face = tgt
        getattr(self, "ai_" + self.kind)(g, p, room, dx, dy, dist)
        if self.touch > 0 and self.touch_cd == 0 and self.state not in ("recover",):
            mult = 1.5 if self.state in ("dash", "charge") else 1.0
            dealt = False
            if dist < self.rad + 5:
                dealt = p.hurt(g, self.touch * self.dscale * mult, self.x, self.y) or dealt
            for a_ in (room.allys or []):
                if a_.get("dead") or a_.get("caged"):
                    continue
                if math.hypot(a_["x"] - self.x, a_["y"] - self.y) < self.rad + 7:
                    a_["hp"] -= self.touch * self.dscale * mult
                    g.burst(a_["x"], a_["y"], ALLY_TYPES[a_["type"]]["glow"], 5, 1.5, 16, 2, 0)
                    dealt = True
                    break
            if dealt:
                self.touch_cd = 50

    # ---- individual ai
    def ai_grunt(self, g, p, room, dx, dy, dist):
        if self.state == "move":
            vx, vy = self.path_vec(g)
            if dist < 90 and room.los(self.x, self.y, p.x, p.y):
                a = math.atan2(vy, vx) + self.flank * max(0, (dist - 24) / 70)
                vx, vy = math.cos(a), math.sin(a)
            self.walk(g, vx * self.speed, vy * self.speed)
            if dist < 38 and self.atk_cd == 0 and room.los(self.x, self.y, p.x, p.y):
                self.state, self.st = "wind", 0
        elif self.state == "wind":
            self.st += 1
            if self.st >= 20:
                a = self.predict(p, 2.6)
                self.dash_v = (math.cos(a) * 2.7, math.sin(a) * 2.7)
                self.state, self.st = "dash", 0
        elif self.state == "dash":
            self.st += 1
            move_ent(room, self, self.dash_v[0], self.dash_v[1], True)
            if self.st >= 11:
                if self.floor >= 2 and self.shots == 0 and random.random() < 0.3:
                    self.shots = 1
                    self.state, self.st = "wind", 8
                else:
                    self.shots = 0
                    self.state, self.st = "recover", 0
        elif self.state == "recover":
            self.st += 1
            if self.st > 28:
                self.state = "move"
                self.atk_cd = int(random.randint(60, 110) * self.cdscale)

    def ai_dummy(self, g, p, room, dx, dy, dist):
        if self.t % 45 == 0:
            self.wbase = random.uniform(0, 6.283)
        self.walk(g, math.cos(self.wbase) * 0.26, math.sin(self.wbase) * 0.26)

    def ai_gunner(self, g, p, room, dx, dy, dist):
        los = room.los(self.x, self.y, p.x, p.y)
        if self.state == "move":
            if dist < 62:
                vx, vy = self.away_vec(g)
                sp = self.speed * 1.15
            elif dist > 125 or not los:
                vx, vy = self.path_vec(g)
                sp = self.speed
            else:
                a = self.face + math.pi / 2 * self.strafe
                vx, vy = math.cos(a), math.sin(a)
                sp = self.speed * 0.8
                if room.box_hits(self.x + vx * 10, self.y + vy * 10, self.hw, self.hh, True) or self.t % 110 == 0:
                    self.strafe *= -1
            self.walk(g, vx * sp, vy * sp)
            if self.atk_cd == 0 and los and dist < 165:
                self.state, self.st = "aim", 0
                sfx("alert")
        elif self.state == "aim":
            self.st += 1
            if self.st < 14:
                self.lock = self.predict(p, 1.9)
            if self.st >= 26:
                self.state, self.st = "burst", 0
                self.shots = 3 + (1 if self.elite else 0) + (1 if self.floor >= 4 else 0)
        elif self.state == "burst":
            self.st += 1
            if self.st % 7 == 1 and self.shots > 0:
                g.enemy_shot(self, self.lock + random.uniform(-0.04, 0.04), 1.9, 7)
                if self.floor >= 3 and self.shots == 2:
                    for o_ in (-0.22, 0.22):
                        g.enemy_shot(self, self.lock + o_, 1.7, 6)
                self.shots -= 1
            if self.shots == 0 and self.st > 22:
                self.state = "move"
                self.atk_cd = int(random.randint(70, 115) * self.cdscale)

    def ai_stalker(self, g, p, room, dx, dy, dist):
        if self.state == "move":
            behind = p.aim + math.pi + self.flank
            tx, ty = p.x + math.cos(behind) * 46, p.y + math.sin(behind) * 46
            if room.box_hits(tx, ty, 4, 4, True):
                tx, ty = p.x, p.y
            vx, vy = self.path_vec(g, tx, ty)
            self.walk(g, vx * self.speed, vy * self.speed)
            if dist < 85 and self.atk_cd == 0 and room.los(self.x, self.y, p.x, p.y):
                self.state, self.st = "wind", 0
                sfx("alert")
        elif self.state == "wind":
            self.st += 1
            self.lock = self.predict(p, 3.8)
            if self.st >= 22:
                self.dash_v = (math.cos(self.lock) * 3.8, math.sin(self.lock) * 3.8)
                self.state, self.st = "dash", 0
        elif self.state == "dash":
            self.st += 1
            move_ent(room, self, self.dash_v[0], self.dash_v[1], True)
            if self.st % 2 == 0:
                g.burst(self.x, self.y, (180, 100, 255), 1, 0.3, 12, 2, 0)
            if self.st >= 14:
                self.state, self.st = "recover", 0
        elif self.state == "recover":
            self.st += 1
            if self.st > 30:
                self.state = "move"
                self.atk_cd = int(random.randint(50, 90) * self.cdscale)
                self.flank = random.uniform(-0.9, 0.9)

    def ai_boomer(self, g, p, room, dx, dy, dist):
        if self.state == "move":
            vx, vy = self.path_vec(g)
            self.walk(g, vx * self.speed, vy * self.speed)
            if dist < 32:
                self.state, self.st = "fuse", 0
                sfx("alert")
        else:
            self.st += 1
            vx, vy = self.path_vec(g)
            self.walk(g, vx * self.speed * 0.6, vy * self.speed * 0.6)
            if self.st >= 42:
                g.explode(self.x, self.y, 34, 20 * self.dscale)
                self.die(g, silent=True)

    def ai_bomber(self, g, p, room, dx, dy, dist):
        if self.state == "move":
            vx, vy = self.path_vec(g)
            self.walk(g, vx * self.speed, vy * self.speed)
            if dist < 150 and self.atk_cd == 0:
                self.state, self.st = "wind", 0
                sfx("alert")
        elif self.state == "wind":
            self.st += 1
            self.walk(g, 0, 0)
            self.lock = self.predict(p, 1.7)
            if self.st >= 20:
                self.state, self.st = "dash", 0
        else:
            self.st += 1
            vx, vy = math.cos(self.lock), math.sin(self.lock)
            self.walk(g, vx * self.speed * 4.2, vy * self.speed * 4.2)
            g.burst(self.x, self.y, (255, 170, 60), 1, 1.2, 16, 1, 0)
            if self.st >= 14:
                self.state = "move"
                self.atk_cd = int(150 * self.cdscale)

    def ai_spire(self, g, p, room, dx, dy, dist):
        self.st += 1
        cyc = 60 if self.floor < 3 else 48
        k = self.st % cyc
        if k == cyc - 12:
            self.state = "wind"
            self.lock = self.predict(p, 1.7)
        elif k == 0 and self.st > 0:
            self.state = "move"
            if (self.st // cyc) % 2 == 0 and room.los(self.x, self.y, p.x, p.y):
                for off in (-0.24, -0.08, 0.08, 0.24):
                    g.enemy_shot(self, self.lock + off, 2.0, 8)
            else:
                n = 14 + (2 if self.elite else 0)
                for i in range(n):
                    g.enemy_shot(self, self.pat + i * 2 * math.pi / n, 1.5, 7)
                self.pat += 0.24

    def ai_aegis(self, g, p, room, dx, dy, dist):
        if self.state == "move":
            vx, vy = self.path_vec(g)
            self.walk(g, vx * self.speed, vy * self.speed)
            if dist < 64 and self.atk_cd == 0:
                self.state, self.st = "wind", 0
                self.lock = math.atan2(dy, dx)
                sfx("alert")
        elif self.state == "wind":
            self.st += 1
            nx_ = self.x + math.cos(self.lock) * 1.7
            ny_ = self.y + math.sin(self.lock) * 1.7
            if not room.box_hits(nx_, ny_, self.hw, self.hh, True):
                self.x, self.y = nx_, ny_
            if self.st >= 14:
                g.fx.append(dict(t="ring", x=self.x, y=self.y, r=6, maxr=40, life=12, max=12, col=(255, 205, 90)))
                a = math.atan2(p.y - self.y, p.x - self.x)
                if math.hypot(p.x - self.x, p.y - self.y) < 42 and abs(angdiff(a, self.lock)) < 1.5:
                    p.kx += math.cos(a) * 3.4
                    p.ky += math.sin(a) * 3.4
                    p.hurt(g, 24 * self.dscale, self.x, self.y)
                g.shake = max(g.shake, 5)
                self.state, self.st = "recover", 0
        elif self.state == "recover":
            self.st += 1
            if self.st > 16:
                self.state = "move"
                self.atk_cd = int(random.randint(26, 44) * self.cdscale)

    def ai_mender(self, g, p, room, dx, dy, dist):
        if dist < 105:
            vx, vy = self.away_vec(g)
            self.walk(g, vx * self.speed * 1.15, vy * self.speed * 1.15)
        elif dist > 160:
            vx, vy = self.path_vec(g)
            self.walk(g, vx * self.speed * 0.9, vy * self.speed * 0.9)
        else:
            a = self.face + math.pi / 2 * self.strafe
            self.walk(g, math.cos(a) * 0.55, math.sin(a) * 0.55)
        if self.atk_cd == 0:
            self.atk_cd = int(68 * self.cdscale)
            hurt = [o for o in room.enemies if o is not self and not o.dead and o.kind != "boss"
                    and o.hp < o.max_hp * 0.75 and math.hypot(o.x - self.x, o.y - self.y) < 170]
            if hurt:
                o = min(hurt, key=lambda e: e.hp / e.max_hp)
                o.hp = min(o.max_hp, o.hp + o.max_hp * 0.3)
                g.fx.append(dict(t="beam", x1=self.x, y1=self.y, x2=o.x, y2=o.y, life=14, max=14, col=(120, 255, 150)))
                g.burst(o.x, o.y, (120, 255, 150), 8, 1.2, 22, 2, -0.03)
                g.float_text(o.x, o.y - 12, "+", (120, 255, 150))
            elif room.los(self.x, self.y, p.x, p.y) and dist < 200:
                pr = self.predict(p, 1.6)
                g.enemy_shot(self, pr - 0.1, 1.6, 8)
                g.enemy_shot(self, pr + 0.1, 1.6, 8)

    def ai_swarmer(self, g, p, room, dx, dy, dist):
        vx, vy = self.path_vec(g)
        a = math.atan2(vy, vx) + math.sin(self.t * 0.15 + self.flank * 5) * 0.5
        sp = self.speed * (1.35 if dist < 60 else 1.0)
        self.walk(g, math.cos(a) * sp, math.sin(a) * sp)

    def ai_sniper(self, g, p, room, dx, dy, dist):
        los = room.los(self.x, self.y, p.x, p.y)
        if self.state == "move":
            if dist < 95:
                vx, vy = self.away_vec(g)
                sp = self.speed * 1.5
            elif dist > 170 or not los:
                vx, vy = self.path_vec(g)
                sp = self.speed
            else:
                a = self.face + math.pi / 2 * self.strafe
                vx, vy = math.cos(a), math.sin(a)
                sp = self.speed * 0.6
                if room.box_hits(self.x + vx * 10, self.y + vy * 10, self.hw, self.hh, True) or self.t % 120 == 0:
                    self.strafe *= -1
            self.walk(g, vx * sp, vy * sp)
            if self.atk_cd == 0 and los and dist < 230:
                self.state, self.st = "aim", 0
                sfx("alert")
        elif self.state == "aim":
            self.st += 1
            if self.st < 32:
                self.lock = self.predict(p, 3.4)
            if self.st >= 40:
                for off in (-0.14, 0.0, 0.14):
                    g.enemy_shot(self, self.lock + off, 3.4, 11, (255, 240, 120), 3)
                g.shake = max(g.shake, 3)
                sfx("rail")
                self.state, self.st = "recover", 0
        elif self.state == "recover":
            self.st += 1
            if self.st > 16:
                self.state = "move"
                self.atk_cd = int(random.randint(48, 72) * self.cdscale)

    def ai_brute(self, g, p, room, dx, dy, dist):
        if self.state == "move":
            vx, vy = self.path_vec(g)
            self.walk(g, vx * self.speed, vy * self.speed)
            if dist < 46 and self.atk_cd == 0:
                self.state, self.st = "wind", 0
                sfx("alert")
        elif self.state == "wind":
            self.st += 1
            if self.st >= 34:
                rr = 44
                g.fx.append(dict(t="ring", x=self.x, y=self.y, r=4, maxr=rr, life=14, max=14, col=(255, 140, 80)))
                g.shake = max(g.shake, 8)
                sfx("boom")
                if dist < rr + 4:
                    p.hurt(g, 20 * self.dscale, self.x, self.y)
                if self.floor >= 4:
                    for i in range(8):
                        g.enemy_shot(self, i * math.pi / 4 + self.t * 0.01, 1.3, 7)
                self.state, self.st = "recover", 0
        elif self.state == "recover":
            self.st += 1
            if self.st > 36:
                self.state = "move"
                self.atk_cd = int(random.randint(50, 90) * self.cdscale)

    def ai_wraith(self, g, p, room, dx, dy, dist):
        los = room.los(self.x, self.y, p.x, p.y)
        if self.state == "move":
            if dist < 95:
                vx, vy = self.away_vec(g)
                sp = self.speed * 1.15
            elif dist > 150 or not los:
                vx, vy = self.path_vec(g)
                sp = self.speed
            else:
                a = self.face + math.pi / 2 * self.strafe
                vx, vy = math.cos(a), math.sin(a)
                sp = self.speed * 0.9
                if room.box_hits(self.x + vx * 12, self.y + vy * 12, self.hw, self.hh, True) or self.t % 100 == 0:
                    self.strafe *= -1
            self.walk(g, vx * sp, vy * sp)
            if self.atk_cd == 0 and dist < 240:
                self.state, self.st = "phase", 0
        elif self.state == "phase":
            self.st += 1
            if self.st >= 16:
                self.state, self.st = "wind", 0
                self.lock = self.predict(p, 2.2)
        elif self.state == "wind":
            self.st += 1
            if self.st < 14:
                self.lock = self.predict(p, 2.2)
            if self.st >= 22:
                self.state, self.st = "cast", 0
                self.shots = 3
        elif self.state == "cast":
            self.st += 1
            if self.st % 8 == 2 and self.shots > 0:
                g.enemy_soul(self, self.lock + random.uniform(-0.3, 0.3), 7)
                sfx("zap")
                self.shots -= 1
            if self.shots == 0 and self.st > 26:
                self.state, self.st = "move", 0
                self.atk_cd = int(random.randint(130, 190) * self.cdscale)

    def ai_hex(self, g, p, room, dx, dy, dist):
        if self.state == "move":
            a = self.face + math.pi / 2 * self.strafe
            vx, vy = math.cos(a), math.sin(a)
            if room.box_hits(self.x + vx * 12, self.y + vy * 12, self.hw, self.hh, True) or self.t % 130 == 0:
                self.strafe *= -1
            self.walk(g, vx * self.speed, vy * self.speed)
            if self.atk_cd == 0 and dist < 140:
                self.state, self.st = "wind", 0
                sfx("alert")
        elif self.state == "wind":
            self.st += 1
            if self.st >= 34:
                base = self.predict(p, 1.3)
                for i in range(4):
                    g.enemy_shot(self, base + i * math.pi * 2 / 4, 2.1, 5, (140, 225, 255))
                g.burst(self.x, self.y, (150, 230, 255), 6, 1.6, 18, 1, 0)
                sfx("zap")
                self.state, self.st = "move", 0
                self.atk_cd = int(random.randint(150, 215) * self.cdscale)

    def ai_gargoyle(self, g, p, room, dx, dy, dist):
        if self.state == "move":
            vx, vy = self.path_vec(g)
            sp = self.speed if dist > 70 else self.speed * 0.65
            self.walk(g, vx * sp, vy * sp)
            if self.atk_cd == 0 and 80 < dist < 165:
                self.state, self.st = "wind", 0
        elif self.state == "wind":
            self.st += 1
            if self.st < 18:
                self.lock = self.predict(p, 1.8)
            if self.st >= 26:
                self.dash_v = (math.cos(self.lock) * 5.4, math.sin(self.lock) * 5.4)
                self.state, self.st = "charge", 0
                sfx("alert")
        elif self.state == "charge":
            self.st += 1
            nx, ny = self.x + self.dash_v[0], self.y + self.dash_v[1]
            hit_wall = room.box_hits(nx, self.y, self.hw, self.hh, True) or room.box_hits(self.x, ny, self.hw, self.hh, True)
            if not hit_wall:
                self.x, self.y = nx, ny
                g.burst(self.x, self.y, (255, 150, 90), 2, 0.8, 10, 1, 0)
            if hit_wall or self.st >= 19:
                self.state, self.st = "move", 0
                self.atk_cd = int(random.randint(80, 130) * self.cdscale)

    def ai_spitter(self, g, p, room, dx, dy, dist):
        los = room.los(self.x, self.y, p.x, p.y)
        if self.state == "move":
            if dist < 90:
                vx, vy = self.away_vec(g)
                sp = self.speed * 1.2
            elif dist > 140 or not los:
                vx, vy = self.path_vec(g)
                sp = self.speed
            else:
                a = self.face + math.pi / 2 * self.strafe
                vx, vy = math.cos(a), math.sin(a)
                sp = self.speed * 0.7
                if room.box_hits(self.x + vx * 10, self.y + vy * 10, self.hw, self.hh, True) or self.t % 110 == 0:
                    self.strafe *= -1
            self.walk(g, vx * sp, vy * sp)
            if self.atk_cd == 0 and los and dist < 200:
                self.state, self.st = "wind", 0
                sfx("alert")
        elif self.state == "wind":
            self.st += 1
            if self.st < 18:
                self.lock = self.predict(p, 2.6)
            if self.st >= 26:
                self.state, self.st = "cast", 0
                self.shots = 2 + (1 if self.elite else 0) + (1 if self.floor >= 6 else 0)
        elif self.state == "cast":
            self.st += 1
            if self.st % 10 == 4 and self.shots > 0:
                tx_ = p.x + p.vx * 22
                ty_ = p.y + p.vy * 22
                g.enemy_arc(self, math.atan2(ty_ - self.y, tx_ - self.x), 9)
                sfx("zap")
                self.shots -= 1
            if self.shots == 0 and self.st > 34:
                self.state, self.st = "move", 0
                self.atk_cd = int(random.randint(90, 140) * self.cdscale)

    def warden_beam(self):
        if self.state == "sweep":
            return self.lock, True
        if self.state == "idle":
            return self.face + 0.85 * math.sin(self.st * 0.045), False
        return self.lock, False

    def ai_warden(self, g, p, room, dx, dy, dist):
        if self.state in ("move", ""):
            self.state, self.st = "idle", 0
        if self.state == "idle":
            self.st += 1
            if self.st >= 70:
                if random.random() < 0.34:
                    self.state, self.st = "radial", 0
                else:
                    self.state, self.st = "sweep", 0
        elif self.state == "sweep":
            self.st += 1
            if self.st == 2:
                self.wbase = self.predict(p, 1.6)
                g.fx.append(dict(t="flash", x=self.x, y=self.y, r=26, life=8, max=8, col=(150, 230, 255)))
                sfx("alert")
            self.lock = self.wbase + self.strafe * min(math.pi * 0.8, max(0, self.st - 2) * math.pi * 0.8 / 64)
            if self.st % 12 == 6:
                bx, by = math.cos(self.lock), math.sin(self.lock)
                for q in g.alive_players():
                    rx, ry = q.x - self.x, q.y - self.y
                    if 6 < rx * bx + ry * by < 150 and abs(rx * by - ry * bx) < 7:
                        q.hurt(g, 5 * self.dscale, self.x, self.y)
            if self.st > 66:
                self.state, self.st = "recover", 0
        elif self.state == "radial":
            self.st += 1
            if self.st == 12:
                n = 8
                for i in range(n):
                    g.enemy_shot(self, self.pat + i * 2 * math.pi / n, 1.35, 5)
                self.pat += 0.25
                sfx("zap")
            if self.st % 8 == 4 and self.st < 84:
                for k_ in (0, math.pi):
                    g.enemy_shot(self, self.pat + k_, 1.15, 5)
                self.pat += 0.5
            if self.st > 90:
                self.state, self.st = "recover", 0
        elif self.state == "recover":
            self.st += 1
            if self.st > 40:
                self.state, self.st = "idle", 0

    def ai_shocker(self, g, p, room, dx, dy, dist):
        los = room.los(self.x, self.y, p.x, p.y)
        if self.state == "move":
            if dist < 68:
                vx, vy = self.away_vec(g)
                self.walk(g, vx * self.speed, vy * self.speed)
            elif dist > 150:
                vx, vy = self.path_vec(g)
                self.walk(g, vx * self.speed, vy * self.speed)
            if self.atk_cd == 0 and los and dist < 175:
                self.state, self.st = "wind", 0
                sfx("alert")
        elif self.state == "wind":
            self.st += 1
            if self.st >= 26:
                self.state, self.st = "fire", 0
                for i in range(8):
                    g.enemy_shot(self, i * (math.pi * 2 / 8) + self.t * 0.01, 1.6, 5, (190, 220, 255))
                g.shake = max(g.shake, 3)
                sfx("boom")
        elif self.state == "fire":
            self.st += 1
            if self.st > 12:
                self.state = "move"
                self.atk_cd = int(random.randint(100, 145) * self.cdscale)

    def ai_stinger(self, g, p, room, dx, dy, dist):
        los = room.los(self.x, self.y, p.x, p.y)
        if self.state == "move":
            if dist < 82:
                vx, vy = self.away_vec(g)
                self.walk(g, vx * self.speed, vy * self.speed)
            elif dist > 155:
                vx, vy = self.path_vec(g)
                self.walk(g, vx * self.speed, vy * self.speed)
            else:
                a = self.face + math.pi / 2 * self.strafe
                vx, vy = math.cos(a), math.sin(a)
                self.walk(g, vx * self.speed * 0.6, vy * self.speed * 0.6)
                if room.box_hits(self.x + vx * 10, self.y + vy * 10, self.hw, self.hh, True):
                    self.strafe *= -1
            if self.atk_cd == 0 and los and dist < 185:
                self.state, self.st = "aim", 0
                sfx("alert")
        elif self.state == "aim":
            self.st += 1
            if self.st < 10:
                self.lock = self.predict(p, 1.5)
            if self.st >= 16:
                for i in range(3):
                    g.enemy_shot(self, self.lock + (i - 1) * 0.18, 2.4, 5, (255, 225, 120))
                self.state, self.st = "recover", 0
        elif self.state == "recover":
            self.st += 1
            if self.st > 22:
                self.state = "move"
                self.atk_cd = int(random.randint(58, 90) * self.cdscale)

    def ai_golem(self, g, p, room, dx, dy, dist):
        if self.state == "move":
            vx, vy = self.path_vec(g)
            self.walk(g, vx * self.speed, vy * self.speed)
            if dist < 80 and self.atk_cd == 0 and room.los(self.x, self.y, p.x, p.y):
                self.state, self.st = "wind", 0
                sfx("alert")
        elif self.state == "wind":
            self.st += 1
            self.lock = self.predict(p, 3.2)
            if self.st >= 26:
                self.dash_v = (math.cos(self.lock) * 4.6, math.sin(self.lock) * 4.6)
                self.state, self.st = "charge", 0
                g.shake = max(g.shake, 2)
        elif self.state == "charge":
            self.st += 1
            move_ent(room, self, self.dash_v[0], self.dash_v[1], True)
            if self.st % 2 == 0:
                g.burst(self.x, self.y, (220, 180, 90), 1, 0.4, 16, 2, 0)
            if self.st >= 16:
                self.state, self.st = "recover", 0
        elif self.state == "recover":
            self.st += 1
            if self.st > 28:
                self.state = "move"
                self.atk_cd = int(random.randint(85, 125) * self.cdscale)

    def ai_boss(self, g, p, room, dx, dy, dist):
        if self.state in ("move", ""):
            self.state, self.st = "idle", 0
        hpf = self.hp / self.max_hp
        ph = 1 if hpf > 0.66 else (2 if hpf > 0.33 else 3)
        if ph > self.phase:
            self.phase = ph
            self.state, self.st = "roar", 0
            self.inv_t = 55
            g.clear_enemy_bullets(self.x, self.y, 999)
            g.fx.append(dict(t="ring", x=self.x, y=self.y, r=10, maxr=130, life=30, max=30, col=(255, 80, 200)))
            a = math.atan2(p.y - self.y, p.x - self.x)
            p.kx += math.cos(a) * 3
            p.ky += math.sin(a) * 3
            g.shake = max(g.shake, 10)
            g.float_text(self.x, self.y - 26, "ENRAGED!", (255, 90, 200))
            sfx("boss")
        self.st += 1
        if self.state == "roar":
            if self.st > 55:
                self.state, self.st = "idle", 0
        elif self.state == "idle":
            los = room.los(self.x, self.y, p.x, p.y)
            ph = self.phase
            stl = getattr(self, "bstyle", "wander")
            dash = False
            sp = self.speed * (1 + 0.15 * ph)
            if stl == "rush":
                vx, vy = self.path_vec(g)
                sp = self.speed * (1 + 0.2 * ph)
            elif stl == "kite":
                if dist < 115 or not los:
                    vx, vy = self.away_vec(g)
                    sp = self.speed * 1.1
                elif dist > 240:
                    vx, vy = self.path_vec(g)
                else:
                    a = self.face + math.pi / 2 * self.strafe
                    vx, vy = math.cos(a), math.sin(a)
                    sp = self.speed * 0.85
                    if room.box_hits(self.x + vx * 12, self.y + vy * 12, self.hw, self.hh, True) or self.t % 120 == 0:
                        self.strafe *= -1
            elif stl == "circle":
                a = self.face + math.pi / 2 * self.strafe
                vx, vy = math.cos(a), math.sin(a)
                sp = self.speed * 0.9
                if dist < 85:
                    vx, vy = self.away_vec(g)
                    sp = self.speed * 1.1
                elif dist > 155:
                    vx, vy = math.cos(self.face), math.sin(self.face)
                    sp = self.speed
                if self.t % 170 == 0:
                    self.strafe *= -1
            elif stl == "caster":
                if dist < 145:
                    vx, vy = self.away_vec(g)
                    sp = self.speed * 0.85
                elif dist > 260:
                    vx, vy = self.path_vec(g)
                else:
                    vx, vy = 0.0, 0.0
                    sp = 0.0
            elif stl == "blink":
                vx, vy = 0.0, 0.0
                sp = 0.0
                self.bink -= 1
                if self.bink <= 0:
                    self.bink = random.randint(55, 95)
                    a = math.atan2(p.y - self.y, p.x - self.x) + random.choice((-1, 1)) * random.uniform(0.9, 1.7)
                    bx_, by_ = p.x + math.cos(a) * 46, p.y + math.sin(a) * 46
                    if not room.box_hits(bx_, by_, self.hw, self.hh, True):
                        g.burst(self.x, self.y, self.bglow, 8, 1.2, 14, 1, 0)
                        self.x, self.y = bx_, by_
                        g.burst(self.x, self.y, self.bglow, 8, 1.2, 14, 1, 0)
                        g.fx.append(dict(t="ring", x=bx_, y=by_, r=4, maxr=22, life=12, max=12, col=self.bglow))
                        self.face = math.atan2(p.y - self.y, p.x - self.x)
            elif stl == "tank":
                if self.pcd > 0:
                    self.pcd -= 1
                if self.pounce > 0:
                    self.pounce -= 1
                    dash = True
                    vx, vy = math.cos(self.lock), math.sin(self.lock)
                    sp = self.speed * 2.6
                else:
                    vx, vy = self.path_vec(g)
                    sp = self.speed * 0.8
                    if dist < 115 and self.st > 36 and self.pcd <= 0:
                        nx_, ny_ = p.x + p.vx * 18, p.y + p.vy * 18
                        self.lock = math.atan2(ny_ - self.y, nx_ - self.x)
                        self.pounce = 22
                        self.pcd = 110
            else:
                if dist < 62:
                    vx, vy = self.away_vec(g)
                elif dist > 110 or not los:
                    vx, vy = self.path_vec(g)
                else:
                    a = self.face + math.pi / 2 * self.strafe
                    vx, vy = math.cos(a), math.sin(a)
                    if self.t % 140 == 0:
                        self.strafe *= -1
            if dash:
                move_ent(room, self, vx * sp, vy * sp, True)
            else:
                self.walk(g, vx * sp, vy * sp)
            if self.st > max(16, 40 - ph * 8):
                uniq = []
                for atk in self.bpool:
                    if atk not in uniq:
                        uniq.append(atk)
                pool = uniq[: {1: 2, 2: 3, 3: 4}[ph]] or uniq
                pool = [x for x in pool if x != self.last] or pool
                if len([e for e in room.enemies if not e.dead]) > 5 and "summon" in pool:
                    pool.remove("summon")
                self.state = random.choice(pool)
                self.last = self.state
                self.st = 0
                self.lock = math.atan2(dy, dx)
                sfx("alert")
        elif self.state == "ring":
            if self.st in (12, 34, 56):
                n = 14 + 2 * ph
                for i in range(n):
                    g.enemy_shot(self, self.pat + i * 2 * math.pi / n, 1.0 + 0.1 * ph, 8)
                self.pat += 0.22
                sfx("zap")
            if self.st > 78:
                self.state, self.st = "idle", 0
        elif self.state == "aimed":
            if self.st < 22:
                self.lock = self.predict(p, 2.0)
            if self.st in (28, 38, 48) or (ph >= 3 and self.st in (58, 66)):
                n = 5 if ph < 2 else 7
                for i in range(n):
                    g.enemy_shot(self, self.lock + (i - n // 2) * 0.17, 2.0, 8)
                sfx("zap")
            if self.st > 78:
                self.state, self.st = "idle", 0
        elif self.state == "charge":
            if self.st < 32:
                self.lock = self.predict(p, 3.2)
            elif self.st < 62:
                vx, vy = math.cos(self.lock) * 3.3, math.sin(self.lock) * 3.3
                nx0, ny0 = self.x, self.y
                move_ent(room, self, vx, vy, True)
                if abs(self.x - nx0) + abs(self.y - ny0) < 0.5:
                    for i in range(10):
                        g.enemy_shot(self, i * 2 * math.pi / 10, 1.3, 7)
                    g.shake = max(g.shake, 8)
                    self.state, self.st = "recover", 0
                if self.st % 2 == 0:
                    g.burst(self.x, self.y, (255, 120, 220), 1, 0.4, 14, 3, 0)
            else:
                self.state, self.st = "recover", 0
        elif self.state == "charge2":
            if self.st == 1:
                self.lock = self.predict(p, 3.0)
            if 1 < self.st < 30 or 34 < self.st < 60:
                nx0, ny0 = self.x, self.y
                move_ent(room, self, math.cos(self.lock) * 3.7, math.sin(self.lock) * 3.7, True)
                if abs(self.x - nx0) + abs(self.y - ny0) < 0.5:
                    for i in range(12):
                        g.enemy_shot(self, i * 2 * math.pi / 12, 1.5, 8)
                    g.shake = max(g.shake, 10)
                    self.state, self.st = "recover", 0
                if self.st % 2 == 0:
                    g.burst(self.x, self.y, (255, 150, 60), 1, 0.5, 14, 3, 0)
            elif self.st == 30:
                nx_, ny_ = p.x + p.vx * 26, p.y + p.vy * 26
                self.lock = math.atan2(ny_ - self.y, nx_ - self.x) + self.strafe * random.uniform(0.6, 1.0)
            if self.st >= 60:
                self.state, self.st = "recover", 0
        elif self.state == "recover":
            if self.st > 30:
                self.state, self.st = "idle", 0
        elif self.state == "hexbolt":
            if self.st in (26, 42, 58):
                a = self.predict(p, 2.4)
                g.enemy_soul(self, a + random.uniform(-0.25, 0.25), 12)
                g.enemy_soul(self, a + math.pi + random.uniform(-0.2, 0.2), 10)
                sfx("zap")
            if self.st > 74:
                self.state, self.st = "idle", 0
        elif self.state == "meteor":
            if self.st in (20, 34, 48):
                tx_ = p.x + p.vx * 26
                ty_ = p.y + p.vy * 26
                g.enemy_meteor(self, tx_, ty_)
                sfx("zap")
            if self.st > 64:
                self.state, self.st = "idle", 0
        elif self.state == "lance":
            if self.st < 34:
                self.lock = self.predict(p, 2.6)
            if self.st == 34:
                for i in range(3):
                    g.enemy_lance(self, self.lock + (i - 1) * 0.07, 11)
                sfx("zap")
            if self.st > 48:
                self.state, self.st = "idle", 0
        elif self.state == "gale":
            if self.st % 3 == 0 and self.st < 90:
                for k_ in (0, math.pi, math.pi / 2):
                    g.enemy_shot(self, self.pat + k_, 1.15, 7)
                self.pat += 0.34
                for q in g.alive_players():
                    a2 = math.atan2(self.y - q.y, self.x - q.x)
                    q.vx += math.cos(a2) * 0.12
                    q.vy += math.sin(a2) * 0.12
            if self.st > 104:
                self.state, self.st = "idle", 0
        elif self.state == "pound":
            if self.st == 30:
                a = math.atan2(p.y - self.y, p.x - self.x)
                p.kx += math.cos(a) * 3.6
                p.ky += math.sin(a) * 3.6
                g.shake = max(g.shake, 14)
                g.fx.append(dict(t="ring", x=self.x, y=self.y, r=10, maxr=90, life=18, max=18, col=self.bglow))
                for q in g.alive_players():
                    if q.hp > 0 and math.hypot(q.x - self.x, q.y - self.y) < 78:
                        q.hurt(g, 16 * self.dscale, self.x, self.y)
                for i in range(12):
                    g.enemy_shot(self, i * 2 * math.pi / 12, 1.5, 7)
                sfx("boom")
            if self.st > 46:
                self.state, self.st = "idle", 0
        elif self.state == "acid":
            if self.st % 8 == 4 and self.st < 44:
                tx_ = p.x + p.vx * 20 + random.uniform(-70, 70)
                ty_ = p.y + p.vy * 20 + random.uniform(-70, 70)
                g.enemy_arc(self, math.atan2(ty_ - self.y, tx_ - self.x), 9)
                sfx("zap")
            if self.st > 56:
                self.state, self.st = "idle", 0
        elif self.state == "summon":
            if self.st == 14:
                kinds = list(self.bsummon)
                if self.floor >= 2 and "stalker" not in kinds:
                    kinds.append("stalker")
                n = max(1, self.bsummons)
                for i in range(n):
                    a = self.t + i * 2 * math.pi / n
                    sx_, sy_ = self.x + math.cos(a) * 40, self.y + math.sin(a) * 40
                    if not room.box_hits(sx_, sy_, 5, 5, True):
                        g.queue_spawn(random.choice(kinds), sx_, sy_, 12, False)
            if self.st > 52:
                self.state, self.st = "idle", 0
        elif self.state == "spiral":
            if self.st % 3 == 0 and self.st < 108:
                for k in (0, math.pi):
                    g.enemy_shot(self, self.pat + k, 1.2, 7)
                self.pat += 0.3
            if self.st > 120:
                self.state, self.st = "idle", 0
        if self.state == "charge" and 32 <= self.st < 62 and self.touch_cd == 0 and dist < self.rad + 6:
            if p.hurt(g, 20 * self.dscale, self.x, self.y):
                self.touch_cd = 40
        if self.state == "charge2" and ((2 <= self.st < 30) or (34 <= self.st < 60)) and self.touch_cd == 0 and dist < self.rad + 6:
            if p.hurt(g, self.cdmg * self.dscale, self.x, self.y):
                self.touch_cd = 40

    # ---- drawing
    def draw(self, c, X, Y, g):
        k = self.kind
        fl = self.flash > 0 and self.flash % 2 == 1

        def C(col):
            return WHITE if fl else col

        t = self.t
        X, Y = int(X), int(Y)
        if self.spawn_t > 0:
            glow(c, X, Y, 14, (255, 255, 255), 160)
            if self.spawn_t % 4 < 2:
                return
        face = self.face
        cs, sn = math.cos(face), math.sin(face)
        if self.elite:
            glow(c, X, Y, 18, (255, 210, 70), 110)
        mv = (t // 6) % 2
        bm = biome_of(self.floor)
        P = enemy_pal_of(self.floor)
        if k == "grunt" and bm == "desert":
            shadow(c, X, Y + 6)
            rect_o(c, C((150, 120, 78)), X - 3, Y + 2 - mv, 2, 4)
            rect_o(c, C((150, 120, 78)), X + 1, Y + 2 - (1 - mv), 2, 4)
            wd = 0
            if self.state == "wind":
                wd = 1 if t % 4 < 2 else 0
            rect_o(c, C((196, 168, 110) if not wd else (235, 200, 130)), X - 5, Y - 5, 10, 8)
            for s_ in (-1, 1):
                line_o(c, C((120, 95, 55)), (X + s_ * 5, Y - 3), (X + s_ * 8, Y - 6), 1)
                line_o(c, C((120, 95, 55)), (X + s_ * 5, Y + 1), (X + s_ * 8, Y + 3), 1)
            pygame.draw.rect(c, C((160, 130, 85)), (X - 4, Y - 9, 8, 5))
            for s_ in (-1, 1):
                pygame.draw.line(c, C((232, 210, 160)), (X + s_ * 3, Y - 9), (X + s_ * 4, Y - 12), 1)
                pygame.draw.line(c, C((232, 210, 160)), (X + s_ * 1, Y - 9), (X + s_ * 1, Y - 11), 1)
            pygame.draw.rect(c, C((55, 38, 20)), (X - 3 + int(cs * 1.5), Y - 7, 2, 2))
            pygame.draw.rect(c, C((55, 38, 20)), (X + 2 + int(cs * 1.5), Y - 7, 2, 2))
            glow(c, X, Y - 1, 5, (255, 180, 80), 50)
            if self.state == "wind":
                pygame.draw.line(c, (255, 170, 70), (X, Y), (X + int(cs * 30), Y + int(sn * 30)), 1)
        elif k == "grunt":
            shadow(c, X, Y + 6)
            ll = P["limb"] if P else (90, 30, 40)
            bb = P["body"] if P else (210, 70, 80)
            dd = P["dark"] if P else (125, 32, 48)
            aa = P["acc"] if P else (240, 130, 130)
            ee = P["eye"] if P else (255, 60, 60)
            gg = P["glow"] if P else (255, 120, 50)
            rect_o(c, C(ll), X - 3, Y + 2 - mv, 2, 4)
            rect_o(c, C(ll), X + 1, Y + 2 - (1 - mv), 2, 4)
            wd = 0
            if self.state == "wind":
                wd = 1 if t % 4 < 2 else 0
            rect_o(c, C(bb) if not wd else (255, 200, 80), X - 5, Y - 5, 10, 8)
            rect_o(c, C(dd), X - 4, Y - 9, 8, 5)
            pygame.draw.rect(c, (255, 240, 200), (X - 3 + int(cs * 1.5), Y - 8, 6, 2))
            pygame.draw.rect(c, ee, (X - 1 + int(cs * 2.5), Y - 8, 2, 2))
            pygame.draw.rect(c, C(aa), (X - 4, Y - 5, 8, 1))
            pygame.draw.rect(c, C(gg), (X - 1, Y - 1, 2, 2))
            glow(c, X, Y - 1, 5, gg, 50)
            rect_o(c, C(ll), X - 8, Y - 3 + mv, 2, 4)
            rect_o(c, C(ll), X + 6, Y - 3 + (1 - mv), 2, 4)
            line_o(c, C((120, 120, 140)), (X, Y - 9), (X, Y - 12), 1)
            glow(c, X, Y - 12, 6, ee, 200)
            if self.state == "wind":
                pygame.draw.line(c, gg, (X, Y), (X + int(cs * 30), Y + int(sn * 30)), 1)
        elif k == "gunner" and bm == "desert":
            shadow(c, X, Y + 6)
            rect_o(c, C((150, 120, 78)), X - 3, Y + 2 - mv, 2, 4)
            rect_o(c, C((150, 120, 78)), X + 1, Y + 2 - (1 - mv), 2, 4)
            rect_o(c, C((180, 150, 96)), X - 4, Y - 5, 8, 8)
            pygame.draw.line(c, C((140, 110, 68)), (X + 4, Y - 3), (X + 7, Y - 7), 1)
            pygame.draw.line(c, C((140, 110, 68)), (X + 7, Y - 7), (X + 5, Y - 10), 1)
            pygame.draw.circle(c, C((255, 150, 60)), (X + 5, Y - 10), 1)
            for s_ in (-1, 1):
                pygame.draw.rect(c, C((215, 185, 125)), (X + s_ * 5 - 1, Y - 8, 2, 2))
            gl = 8
            line_o(c, C((130, 105, 60)), (X + cs * 3, Y - 1 + sn * 3), (X + cs * gl, Y - 1 + sn * gl), 3)
            if self.state == "aim":
                ang = self.lock if self.st >= 14 else face
                col = (255, 180, 80) if self.st >= 14 else (255, 220, 130)
                pygame.draw.line(c, col, (X, Y), (X + int(math.cos(ang) * 130), Y + int(math.sin(ang) * 130)), 1)
                glow(c, X + cs * gl, Y + sn * gl, 8, col, 200)
        elif k == "gunner":
            shadow(c, X, Y + 6)
            ll = P["limb"] if P else (40, 70, 110)
            bb = P["body"] if P else (70, 130, 200)
            dd = P["dark"] if P else (50, 90, 150)
            rect_o(c, C(ll), X - 3, Y + 2 - mv, 2, 4)
            rect_o(c, C(ll), X + 1, Y + 2 - (1 - mv), 2, 4)
            rect_o(c, C(bb), X - 4, Y - 5, 8, 8)
            rect_o(c, C(dd), X - 4, Y - 9, 8, 5)
            pygame.draw.rect(c, (140, 240, 255), (X - 3 + int(cs * 1.5), Y - 8, 6, 2))
            pygame.draw.rect(c, C(P["acc"] if P else (140, 200, 255)), (X - 4, Y - 5, 8, 1))
            pygame.draw.rect(c, C((35, 60, 100)), (X - 3, Y - 2, 6, 2))
            gl = 8
            line_o(c, C(P["limb"] if P else (90, 96, 120)), (X + cs * 3, Y - 1 + sn * 3), (X + cs * gl, Y - 1 + sn * gl), 3)
            if self.state == "aim":
                ang = self.lock if self.st >= 14 else face
                col = (P["glow"] if P else (255, 60, 60)) if self.st >= 14 else (P["acc"] if P else (255, 190, 80))
                pygame.draw.line(c, col, (X, Y), (X + int(math.cos(ang) * 130), Y + int(math.sin(ang) * 130)), 1)
                glow(c, X + cs * gl, Y + sn * gl, 8, col, 200)
        elif k == "stalker" and bm == "desert":
            shadow(c, X, Y + 6)
            if self.state == "dash":
                glow(c, X, Y, 14, (255, 170, 70), 160)
            pts = [(X, Y - 9), (X + 5, Y - 1), (X, Y + 5), (X - 5, Y - 1)]
            pygame.draw.polygon(c, OUT, [(px_ + (1 if px_ > X else -1 if px_ < X else 0), py_ + (1 if py_ > Y - 1 else -1)) for px_, py_ in pts])
            pygame.draw.polygon(c, C((190, 158, 100)), pts)
            pygame.draw.polygon(c, C((225, 195, 135)), [(X, Y - 7), (X + 3, Y), (X, Y + 3), (X - 3, Y)])
            pygame.draw.rect(c, (255, 160, 70), (X - 3 + int(cs * 1.5), Y - 4, 6, 2))
            tx_ = X + int(math.sin(t * 0.25) * 4)
            line_o(c, C((140, 110, 68)), (X, Y + 5), (tx_, Y + 8), 1)
            pygame.draw.rect(c, (255, 150, 60), (tx_ - 1, Y + 8, 2, 2))
            for s_ in (-1, 1):
                line_o(c, C((150, 120, 70)), (X + s_ * 3, Y - 1), (X + s_ * 8 + cs * 2, Y + 4 + sn * 2 - (3 if self.state == "wind" else 0)), 1)
            if self.state == "wind":
                pygame.draw.line(c, (255, 180, 80), (X, Y), (X + int(math.cos(self.lock) * 50), Y + int(math.sin(self.lock) * 50)), 1)
        elif k == "stalker" and bm == "inferno":
            shadow(c, X, Y + 6)
            if self.state == "dash":
                glow(c, X, Y, 14, (255, 90, 50), 160)
            pts = [(X, Y - 9), (X + 5, Y - 1), (X, Y + 5), (X - 5, Y - 1)]
            pygame.draw.polygon(c, OUT, [(px_ + (1 if px_ > X else -1 if px_ < X else 0), py_ + (1 if py_ > Y - 1 else -1)) for px_, py_ in pts])
            pygame.draw.polygon(c, C((165, 55, 55)), pts)
            pygame.draw.rect(c, (255, 160, 60), (X - 3 + int(cs * 1.5), Y - 4, 6, 2))
            for s_ in (-1, 1):
                pygame.draw.polygon(c, C((235, 210, 160)), [(X + s_ * 3, Y - 8), (X + s_ * 7, Y - 13), (X + s_ * 1, Y - 9)])
            tx_ = X + int(math.sin(t * 0.25) * 4)
            line_o(c, C((130, 45, 40)), (X, Y + 5), (tx_, Y + 8), 1)
            pygame.draw.rect(c, (255, 90, 40), (tx_ - 1, Y + 8, 2, 2))
            for s_ in (-1, 1):
                line_o(c, C((200, 90, 60)), (X + s_ * 3, Y - 1), (X + s_ * 8 + cs * 2, Y + 4 + sn * 2 - (3 if self.state == "wind" else 0)), 1)
            if self.state == "wind":
                pygame.draw.line(c, (255, 110, 60), (X, Y), (X + int(math.cos(self.lock) * 50), Y + int(math.sin(self.lock) * 50)), 1)
        elif k == "stalker":
            shadow(c, X, Y + 6)
            bb = P["body"] if P else (120, 60, 190)
            aa = P["acc"] if P else (255, 80, 120)
            gg = P["glow"] if P else (170, 90, 255)
            if self.state == "dash":
                glow(c, X, Y, 14, gg, 160)
            pts = [(X, Y - 9), (X + 5, Y - 1), (X, Y + 5), (X - 5, Y - 1)]
            pygame.draw.polygon(c, OUT, [(px_ + (1 if px_ > X else -1 if px_ < X else 0), py_ + (1 if py_ > Y - 1 else -1)) for px_, py_ in pts])
            pygame.draw.polygon(c, C(bb), pts)
            pygame.draw.rect(c, aa, (X - 3 + int(cs * 1.5), Y - 4, 6, 2))
            line_o(c, C(P["limb"] if P else (170, 90, 220)), (X, Y + 5), (X + int(math.sin(t * 0.25) * 4), Y + 8), 1)
            for s in (-1, 1):
                line_o(c, C(P["dark"] if P else (200, 200, 230)), (X + s * 3, Y - 1), (X + s * 8 + cs * 2, Y + 4 + sn * 2 - (3 if self.state == "wind" else 0)), 1)
            if self.state == "wind":
                pygame.draw.line(c, aa, (X, Y), (X + int(math.cos(self.lock) * 50), Y + int(math.sin(self.lock) * 50)), 1)
        elif k == "boomer" and bm == "desert":
            shadow(c, X, Y + 6)
            capc = (190, 158, 100) if self.state != "fuse" or t % 8 < 4 else (245, 230, 190)
            pygame.draw.ellipse(c, C(capc), (X - 7, Y - 9, 14, 8))
            pygame.draw.ellipse(c, C(shade(capc, 0.75)), (X - 7, Y - 4, 14, 2))
            pygame.draw.rect(c, C((220, 195, 150)), (X - 3, Y - 3, 7, 7))
            pygame.draw.rect(c, C((180, 155, 110)), (X - 3, Y - 3, 2, 7))
            pygame.draw.rect(c, C((245, 235, 210)), (X - 4, Y - 8, 2, 2))
            pygame.draw.rect(c, C((245, 235, 210)), (X + 2, Y - 7, 2, 2))
            pygame.draw.rect(c, (70, 45, 25), (X - 3 + int(cs * 1.5), Y - 1, 2, 2))
            pygame.draw.rect(c, (70, 45, 25), (X + 1 + int(cs * 1.5), Y - 1, 2, 2))
            line_o(c, C((150, 120, 80)), (X, Y - 9), (X + 1, Y - 12), 1)
            glow(c, X + 1, Y - 12, 6, (255, 190, 90), 220)
            if self.state == "fuse":
                rr = int(34 * min(1.0, self.st / 42))
                pygame.draw.circle(c, (255, 170, 70), (X, Y), 34, 1)
                pygame.draw.circle(c, (255, 220, 140), (X, Y), max(2, rr), 1)
        elif k == "boomer":
            shadow(c, X, Y + 6)
            r = 6 + (1 if (self.state == "fuse" and t % 6 < 3) else 0)
            bb = P["body"] if P else (255, 150, 40)
            body = bb if self.state != "fuse" or t % 8 < 4 else (255, 240, 200)
            circ_o(c, C(body), X, Y, r)
            pygame.draw.rect(c, C(P["dark"] if P else (190, 80, 30)), (X - 3, Y - 1, 7, 2))
            pygame.draw.rect(c, (255, 240, 200), (X - 2, Y - 4, 2, 2))
            pygame.draw.rect(c, (60, 20, 10), (X - 3 + int(cs * 1.5), Y - 2, 6, 2))
            pygame.draw.rect(c, (255, 255, 255), (X - 3 + int(cs * 1.5), Y - 2, 2, 1))
            line_o(c, C(P["limb"] if P else (120, 90, 60)), (X, Y - r), (X + 2, Y - r - 3), 1)
            glow(c, X + 2, Y - r - 3, 6, P["glow"] if P else (255, 220, 80), 220)
            if self.state == "fuse":
                rr = int(34 * min(1.0, self.st / 42))
                pygame.draw.circle(c, P["glow"] if P else (255, 70, 50), (X, Y), 34, 1)
                pygame.draw.circle(c, P["body"] if P else (255, 120, 60), (X, Y), max(2, rr), 1)
        elif k == "bomber" and bm == "inferno":
            shadow(c, X, Y + 6, 0.9)
            charging = self.state == "dash"
            body = (255, 120, 50) if charging else ((255, 80, 60) if (self.state == "wind" and t % 6 < 3) else (150, 50, 45))
            for s_ in (-1, 1):
                wing = int(math.sin(t * 0.4 + s_) * 1)
                pygame.draw.polygon(c, C((90, 30, 30)), [(X + s_ * 4, Y - 2), (X + s_ * (9 + wing), Y - 8 - wing), (X + s_ * 6, Y + 1)])
            circ_o(c, C(body), X, Y, 6)
            circ_o(c, C(shade(body, 0.6)), X, Y + 2, 3)
            for s_ in (-1, 1):
                pygame.draw.polygon(c, C((235, 200, 150)), [(X + s_ * 2, Y - 6), (X + s_ * 5, Y - 10), (X + s_ * 1, Y - 7)])
            pygame.draw.rect(c, (255, 240, 180) if charging else (255, 220, 160), (X - 3 + int(cs * 1.5), Y - 2, 6, 1))
            pygame.draw.rect(c, (255, 60, 30), (X - 3 + int(cs * 1.5), Y, 6, 1))
            tx_ = X + int(math.sin(t * 0.3) * 3)
            line_o(c, C((110, 35, 30)), (X, Y + 6), (tx_, Y + 9), 1)
            pygame.draw.rect(c, (255, 110, 40), (tx_ - 1, Y + 8, 2, 2))
            glow(c, X, Y + 1, 5 + (3 if charging else 0), (255, 120, 50), 230)
            if charging:
                pygame.draw.circle(c, (255, 90, 40), (X - int(cs * 5), Y - int(sn * 5)), 7, 1)
            if self.state == "wind":
                rr = int(46 * min(1.0, self.st / 20))
                pygame.draw.line(c, (255, 90, 40), (X, Y), (X + int(math.cos(self.lock) * rr), Y + int(math.sin(self.lock) * rr)), 1)
        elif k == "bomber":
            shadow(c, X, Y + 6, 0.9)
            charging = self.state == "dash"
            bb = P["body"] if P else (200, 70, 60)
            body = (P["acc"] if P else (255, 200, 90)) if charging else ((P["glow"] if P else (255, 120, 60)) if (self.state == "wind" and t % 6 < 3) else bb)
            for s_ in (-1, 1):
                line_o(c, C(P["limb"] if P else (150, 60, 50)), (X + s_ * 4, Y - 2), (X + s_ * 8, Y - 6 - (2 if charging else 0)), 2)
            circ_o(c, C(body), X, Y, 6)
            circ_o(c, C(shade(body, 0.6)), X, Y + 2, 3)
            pygame.draw.rect(c, (255, 240, 180) if charging else (255, 255, 220), (X - 3 + int(cs * 1.5), Y - 2, 6, 1))
            pygame.draw.rect(c, P["eye"] if P else (255, 90, 60), (X - 3 + int(cs * 1.5), Y, 6, 1))
            line_o(c, C(P["acc"] if P else (255, 190, 80)), (X + 1, Y - 6), (X + 2, Y - 9), 1)
            glow(c, X + 2, Y - 9, 5 + (2 if charging else 0), P["glow"] if P else (255, 220, 90), 230)
            if charging:
                pygame.draw.circle(c, P["body"] if P else (255, 160, 60), (X - int(cs * 5), Y - int(sn * 5)), 7, 1)
            if self.state == "wind":
                rr = int(46 * min(1.0, self.st / 20))
                pygame.draw.line(c, P["glow"] if P else (255, 140, 60), (X, Y), (X + int(math.cos(self.lock) * rr), Y + int(math.sin(self.lock) * rr)), 1)
        elif k == "spire" and bm == "celestial":
            shadow(c, X, Y + 8, 1.4)
            pygame.draw.ellipse(c, C((150, 130, 90)), (X - 11, Y + 4, 22, 5))
            pygame.draw.ellipse(c, C((235, 200, 120)), (X - 9, Y + 5, 18, 3))
            rect_o(c, C((250, 210, 110)), X - 5, Y - 10, 10, 12)
            pygame.draw.rect(c, C((255, 235, 160)), (X - 3, Y - 9, 6, 10))
            for s_ in (-1, 1):
                pygame.draw.polygon(c, C((235, 185, 80)), [(X + s_ * 5, Y - 8), (X + s_ * 12, Y - 12), (X + s_ * 8, Y - 3)])
                pygame.draw.polygon(c, C((255, 230, 150)), [(X + s_ * 4, Y - 2), (X + s_ * 10, Y - 5), (X + s_ * 8, Y + 1)])
            for fx_, fy_, fc in ((X - 3, Y - 6, (255, 190, 60)), (X + 1, Y - 6, (255, 140, 90)), (X - 3, Y - 4, (90, 170, 255)), (X + 1, Y - 4, (110, 230, 160))):
                pygame.draw.rect(c, C(fc), (fx_, fy_, 2, 2))
            ang = self.lock if self.state == "wind" else face
            line_o(c, C((255, 245, 200)), (X, Y - 4), (X + math.cos(ang) * 10, Y - 4 + math.sin(ang) * 10), 3)
            glow(c, X, Y - 5, 9, (255, 200, 90) if self.state == "wind" else (255, 230, 140), 200)
            if self.state == "wind":
                pygame.draw.circle(c, (255, 140, 90), (X, Y - 4), 14, 1)
        elif k == "spire":
            shadow(c, X, Y + 8, 1.4)
            pygame.draw.ellipse(c, C(P["dark"] if P else (45, 45, 65)), (X - 10, Y + 4, 20, 5))
            pygame.draw.ellipse(c, C(P["dark"] if P else (70, 70, 100)), (X - 8, Y + 5, 16, 3))
            rect_o(c, C(P["body"] if P else (90, 90, 110)), X - 7, Y - 3, 14, 9)
            rect_o(c, C(P["dark"] if P else (60, 60, 80)), X - 5, Y - 8, 10, 6)
            pygame.draw.rect(c, C(P["acc"] if P else (120, 120, 150)), (X - 5, Y - 8, 10, 1))
            ang = self.lock if self.state == "wind" else face
            line_o(c, C(P["acc"] if P else (130, 130, 160)), (X, Y - 4), (X + math.cos(ang) * 10, Y - 4 + math.sin(ang) * 10), 3)
            glow(c, X, Y - 5, 9, P["glow"] if P else ((255, 80, 120) if self.state == "wind" else (255, 180, 80)), 200)
            if self.state == "wind":
                pygame.draw.circle(c, P["glow"] if P else (255, 80, 80), (X, Y - 4), 14, 1)
        elif k == "aegis" and bm == "celestial":
            shadow(c, X, Y + 7, 1.3)
            rot = t * 0.05
            for sc_ in (13, 11):
                pts = [(X + math.cos(rot + i * math.pi / 2) * sc_, Y - 1 + math.sin(rot + i * math.pi / 2) * sc_) for i in range(4)]
                pygame.draw.polygon(c, (150, 110, 45) if sc_ == 13 else C((255, 220, 130)), pts)
            rot2 = -rot * 0.7 + 0.78
            for sc_ in (7, 5):
                pts = [(X + math.cos(rot2 + i * math.pi / 2) * sc_, Y - 1 + math.sin(rot2 + i * math.pi / 2) * sc_) for i in range(4)]
                pygame.draw.polygon(c, (170, 130, 60) if sc_ == 7 else C((235, 200, 110)), pts)
            for i in range(4):
                fa = rot * 0.6 + i * math.pi / 2
                pygame.draw.rect(c, C((255, 240, 160)), (X + int(math.cos(fa) * 10) - 1, Y - 1 + int(math.sin(fa) * 10) - 1, 2, 2))
            circ_o(c, C((255, 250, 220)), X, Y - 1, 3)
            pygame.draw.rect(c, C((120, 90, 40)), (X - 1, Y - 2, 2, 2))
            col = (255, 255, 255) if self.block_fx > 0 else (255, 210, 90)
            if self.frozen > 0:
                col = (150, 190, 220)
            for i in range(3):
                a_ = face + (i - 1) * 0.7
                pygame.draw.line(c, col, (X + math.cos(a_) * 9, Y - 1 + math.sin(a_) * 9), (X + math.cos(a_) * 15, Y - 1 + math.sin(a_) * 15), 2)
            glow(c, X, Y - 1, 10, (255, 220, 110), 130)
            if self.state == "wind":
                pygame.draw.circle(c, (255, 120, 90), (X + int(cs * 14), Y + int(sn * 14)), 4 + self.st // 6, 1)
        elif k == "aegis":
            shadow(c, X, Y + 7, 1.3)
            ll = P["limb"] if P else (80, 80, 100)
            bb = P["body"] if P else (130, 140, 170)
            dd = P["dark"] if P else (90, 100, 130)
            rect_o(c, C(ll), X - 4, Y + 2 - mv, 3, 5)
            rect_o(c, C(ll), X + 1, Y + 2 - (1 - mv), 3, 5)
            rect_o(c, C(bb), X - 6, Y - 6, 12, 10)
            pygame.draw.rect(c, C(shade(bb, 1.35)), (X - 6, Y - 6, 12, 1))
            rect_o(c, C(dd), X - 4, Y - 11, 8, 6)
            pygame.draw.rect(c, C(shade(dd, 1.45)), (X - 1, Y - 13, 2, 3))
            pygame.draw.rect(c, P["acc"] if P else (255, 200, 80), (X - 3 + int(cs * 1.5), Y - 9, 6, 2))
            col = (255, 255, 255) if self.block_fx > 0 else (P["glow"] if P else (140, 210, 255))
            if self.frozen > 0:
                col = (90, 120, 150)
            pts = [(X + math.cos(face + a) * 12, Y - 1 + math.sin(face + a) * 12) for a in (-1.0, -0.5, 0.0, 0.5, 1.0)]
            for i in range(4):
                line_o(c, col, pts[i], pts[i + 1], 3)
            if self.state == "wind":
                pygame.draw.circle(c, (255, 90, 70), (X + int(cs * 14), Y + int(sn * 14)), 4 + self.st // 6, 1)
        elif k == "mender" and bm == "celestial":
            bob = int(math.sin(t * 0.1) * 2)
            shadow(c, X, Y + 8, 0.8)
            glow(c, X, Y + bob, 14, (255, 225, 130), 110)
            pygame.draw.circle(c, C((255, 220, 110)), (X, Y - 9 + bob), 3, 1)
            for s_ in (-1, 1):
                wing = (t // 2) % 3
                pygame.draw.polygon(c, C((240, 195, 90)), [(X + s_ * 3, Y - 4 + bob), (X + s_ * (8 + wing), Y - 8 - wing + bob), (X + s_ * 5, Y + bob)])
            circ_o(c, C((255, 252, 230)), X, Y + bob, 5)
            pygame.draw.rect(c, C((255, 215, 110)), (X - 1, Y - 3 + bob, 2, 6))
            pygame.draw.rect(c, C((255, 215, 110)), (X - 3, Y - 1 + bob, 6, 2))
            for i in range(4):
                a = t * 0.08 + i * 1.57
                pygame.draw.rect(c, (255, 220, 120), (X + int(math.cos(a) * 7), Y + bob + int(math.sin(a) * 4), 2, 2))
            pygame.draw.rect(c, WHITE, (X - 1, Y - 1 + bob, 2, 2))
            glow(c, X, Y + bob, 7, (255, 245, 200), 140)
        elif k == "mender" and bm == "inferno":
            bob = int(math.sin(t * 0.1) * 2)
            shadow(c, X, Y + 8, 0.8)
            glow(c, X, Y + bob, 14, (255, 80, 50), 110)
            for s_ in (-1, 1):
                wing = (t // 2) % 3
                pygame.draw.polygon(c, C((120, 40, 40)), [(X + s_ * 3, Y - 3 + bob), (X + s_ * (7 + wing), Y - 6 - wing + bob), (X + s_ * 5, Y + bob)])
            circ_o(c, C((180, 55, 50)), X, Y + bob, 5)
            pygame.draw.rect(c, C((90, 25, 25)), (X - 1, Y - 3 + bob, 2, 6))
            pygame.draw.rect(c, C((90, 25, 25)), (X - 3, Y - 1 + bob, 6, 2))
            for i in range(4):
                a = t * 0.08 + i * 1.57
                pygame.draw.rect(c, (255, 120, 60), (X + int(math.cos(a) * 7), Y + bob + int(math.sin(a) * 4), 2, 2))
            pygame.draw.circle(c, (255, 90, 50), (X, Y - 8 + bob), 3, 1)
            pygame.draw.rect(c, WHITE, (X - 1, Y - 1 + bob, 2, 2))
            glow(c, X, Y + bob, 7, (255, 120, 80), 140)
        elif k == "mender":
            bob = int(math.sin(t * 0.1) * 2)
            shadow(c, X, Y + 8, 0.8)
            glow(c, X, Y + bob, 14, P["glow"] if P else (90, 255, 140), 110)
            circ_o(c, C(P["body"] if P else (70, 200, 120)), X, Y + bob, 5)
            pygame.draw.rect(c, WHITE, (X - 1, Y - 3 + bob, 2, 6))
            pygame.draw.rect(c, WHITE, (X - 3, Y - 1 + bob, 6, 2))
            for i in range(4):
                a = t * 0.08 + i * 1.57
                pygame.draw.rect(c, P["acc"] if P else (160, 255, 190), (X + int(math.cos(a) * 7), Y + bob + int(math.sin(a) * 4), 2, 2))
            pygame.draw.rect(c, WHITE, (X - 1, Y - 1 + bob, 2, 2))
            glow(c, X, Y + bob, 7, P["glow"] if P else (200, 255, 220), 140)
        elif k == "swarmer" and bm == "desert":
            shadow(c, X, Y + 4, 0.6)
            for s_ in (-1, 1):
                line_o(c, C((230, 205, 150)), (X + s_ * 2, Y - 2), (X + s_ * 4, Y - 5), 1)
            circ_o(c, C((200, 170, 110)), X, Y, 3)
            pygame.draw.rect(c, C((240, 220, 165)), (X - 1, Y - 2, 2, 2))
            pygame.draw.rect(c, (255, 130, 60), (X - 2 + int(cs), Y, 1, 1))
            pygame.draw.rect(c, (255, 130, 60), (X + 1 + int(cs), Y, 1, 1))
        elif k == "swarmer":
            shadow(c, X, Y + 4, 0.6)
            fl_ = 2 + (t // 2) % 3
            for s_ in (-1, 1):
                line_o(c, C(P["acc"] if P else (200, 240, 150)), (X + s_ * 2, Y - 2), (X + s_ * (4 + fl_), Y - 5 - fl_ // 2), 1)
            circ_o(c, C(P["body"] if P else (110, 190, 70)), X, Y, 3)
            pygame.draw.rect(c, P["eye"] if P else (255, 70, 70), (X - 2 + int(cs), Y - 1, 1, 1))
            pygame.draw.rect(c, P["eye"] if P else (255, 70, 70), (X + 1 + int(cs), Y - 1, 1, 1))
            pygame.draw.rect(c, C(P["dark"] if P else (70, 130, 50)), (X - 1, Y + 1, 3, 1))
        elif k == "sniper" and bm == "celestial":
            shadow(c, X, Y + 6)
            for s_ in (-1, 1):
                wing = int(math.sin(t * 0.2 + s_) * 2)
                pygame.draw.polygon(c, C((235, 180, 80)), [(X + s_ * 3, Y - 7), (X + s_ * (13 + wing // 2), Y - 14 - wing), (X + s_ * 9, Y - 3)])
                pygame.draw.polygon(c, C((255, 235, 160)), [(X + s_ * 3, Y - 4), (X + s_ * (11 - wing // 2), Y - 9), (X + s_ * 8, Y - 1)])
                pygame.draw.polygon(c, C((250, 225, 150)), [(X + s_ * 4, Y + 1), (X + s_ * (10 - wing // 2), Y - 2), (X + s_ * 7, Y + 4)])
            rect_o(c, C((255, 250, 230)), X - 2, Y - 10, 5, 13)
            rect_o(c, C((255, 220, 120)), X - 1, Y - 9, 3, 8)
            pygame.draw.rect(c, C((235, 180, 80)), (X - 4, Y - 10, 3, 3))
            pygame.draw.rect(c, C((235, 180, 80)), (X + 2, Y - 10, 3, 3))
            pygame.draw.circle(c, C((255, 230, 130)), (X, Y - 14), 3, 1)
            glow(c, X, Y - 4, 10, (255, 230, 140), 160)
            la = self.lock if (self.state == "aim" and self.st > 0) else face
            tipx, tipy = X + math.cos(la) * 14, Y - 4 + math.sin(la) * 14
            line_o(c, C((235, 190, 90)), (X + cs * 2, Y - 4 + sn * 2), (tipx, tipy), 2)
            if self.state == "aim":
                col = (255, 255, 200) if self.st >= 40 else (255, 220, 110)
                pygame.draw.line(c, col, (X, Y - 4), (X + int(math.cos(la) * 240), Y - 4 + int(math.sin(la) * 240)), 1)
                glow(c, tipx, tipy, 7, col, 200)
        elif k == "sniper":
            shadow(c, X, Y + 6)
            ll = P["limb"] if P else (60, 50, 90)
            bb = P["body"] if P else (110, 90, 170)
            dd = P["dark"] if P else (80, 64, 130)
            rect_o(c, C(ll), X - 3, Y + 2 - mv, 2, 4)
            rect_o(c, C(ll), X + 1, Y + 2 - (1 - mv), 2, 4)
            rect_o(c, C(bb), X - 4, Y - 6, 8, 9)
            rect_o(c, C(dd), X - 4, Y - 10, 8, 6)
            pygame.draw.polygon(c, C(dd), [(X - 5, Y - 9), (X, Y - 15), (X + 5, Y - 9)])
            pygame.draw.rect(c, P["acc"] if P else (255, 230, 90), (X - 3 + int(cs * 1.5), Y - 8, 6, 2))
            la = self.lock if (self.state == "aim" and self.st > 0) else face
            tipx, tipy = X + math.cos(la) * 14, Y - 2 + math.sin(la) * 14
            line_o(c, C(P["dark"] if P else (70, 70, 90)), (X + cs * 2, Y - 2 + sn * 2), (tipx, tipy), 2)
            if self.state == "aim":
                col = (P["glow"] if P else (255, 60, 60)) if self.st >= 40 else (P["acc"] if P else (255, 220, 100))
                pygame.draw.line(c, col, (X, Y - 2), (X + int(math.cos(la) * 240), Y - 2 + int(math.sin(la) * 240)), 1)
                glow(c, tipx, tipy, 7, col, 200)
        elif k == "brute" and bm == "inferno":
            shadow(c, X, Y + 9, 1.7)
            wind = self.state == "wind"
            rect_o(c, C((80, 30, 30)), X - 6, Y + 3 - mv, 4, 6)
            rect_o(c, C((80, 30, 30)), X + 2, Y + 3 - (1 - mv), 4, 6)
            rect_o(c, C((255, 120, 50) if (wind and t % 4 < 2) else (165, 55, 45)), X - 8, Y - 8, 16, 13)
            pygame.draw.rect(c, C((230, 90, 50)), (X - 8, Y - 8, 16, 2))
            rect_o(c, C((130, 40, 35)), X - 5, Y - 14, 10, 7)
            pygame.draw.rect(c, (255, 200, 80), (X - 4 + int(cs * 1.5), Y - 12, 8, 2))
            for s_ in (-1, 1):
                pygame.draw.polygon(c, C((240, 190, 140)), [(X + s_ * 5, Y - 13), (X + s_ * 9, Y - 20), (X + s_ * 3, Y - 14)])
            up = self.st // 4 if wind else 0
            for s_ in (-1, 1):
                rect_o(c, C((140, 45, 40)), X + s_ * 10 - 2, Y - 8 - up, 4, 10)
                circ_o(c, C((100, 30, 30)), X + s_ * 10, Y + 3 - up, 3)
            line_o(c, C((110, 35, 35)), (X + 6, Y + 4), (X + 10, Y + 7), 1)
            pygame.draw.rect(c, (255, 100, 40), (X + 9, Y + 6, 2, 2))
            glow(c, X, Y - 2, 8, (255, 90, 40), 70)
            if wind:
                pygame.draw.circle(c, (255, 60, 40), (X, Y), 44, 1)
                pygame.draw.circle(c, (255, 140, 60), (X, Y), max(2, int(44 * min(1.0, self.st / 34))), 1)
        elif k == "brute":
            shadow(c, X, Y + 9, 1.7)
            wind = self.state == "wind"
            ll = P["limb"] if P else (70, 46, 40)
            bb = P["body"] if P else (190, 90, 60)
            dd = P["dark"] if P else (120, 54, 40)
            gg = P["glow"] if P else (255, 120, 60)
            rect_o(c, C(ll), X - 6, Y + 3 - mv, 4, 6)
            rect_o(c, C(ll), X + 2, Y + 3 - (1 - mv), 4, 6)
            rect_o(c, C((P["acc"] if P else (255, 210, 90)) if (wind and t % 4 < 2) else bb), X - 8, Y - 8, 16, 13)
            pygame.draw.rect(c, C(P["limb"] if P else (230, 140, 100)), (X - 8, Y - 8, 16, 2))
            rect_o(c, C(dd), X - 5, Y - 14, 10, 7)
            pygame.draw.rect(c, P["acc"] if P else (255, 230, 120), (X - 4 + int(cs * 1.5), Y - 12, 8, 2))
            pygame.draw.polygon(c, C((240, 230, 210)), [(X - 5, Y - 13), (X - 9, Y - 19), (X - 3, Y - 14)])
            pygame.draw.polygon(c, C((240, 230, 210)), [(X + 5, Y - 13), (X + 9, Y - 19), (X + 3, Y - 14)])
            up = self.st // 4 if wind else 0
            for s_ in (-1, 1):
                rect_o(c, C(P["body"] if P else (150, 70, 50)), X + s_ * 10 - 2, Y - 8 - up, 4, 10)
                circ_o(c, C(P["dark"] if P else (110, 50, 40)), X + s_ * 10, Y + 3 - up, 3)
            glow(c, X, Y - 2, 8, gg, 70)
            if wind:
                pygame.draw.circle(c, P["glow"] if P else (255, 90, 60), (X, Y), 44, 1)
                pygame.draw.circle(c, P["body"] if P else (255, 160, 90), (X, Y), max(2, int(44 * min(1.0, self.st / 34))), 1)
        elif k == "wraith":
            phasing = self.state == "phase"
            bob = math.sin(t * 0.12 + self.flank * 9) * 2
            Y2 = Y + int(bob)
            for i in range(3):
                wx_ = X - int(cs * (4 + i * 4))
                wy_ = Y2 + 4 + int(sn * (4 + i * 4))
                glow(c, wx_, wy_, 5, P["glow"] if P else (160, 120, 255), 80 - i * 22)
            if phasing:
                glow(c, X, Y2 - 2, 10, P["glow"] if P else (170, 130, 255), 55)
                pygame.draw.circle(c, ci((P["dark"] if P else (110, 80, 190)) if (0.5 + 0.5 * math.sin(t * 0.3)) > 0.75 else (P["dark"] if P else (80, 60, 140))), (X, Y2 - 2), 6, 1)
                if t % 6 < 3:
                    pygame.draw.rect(c, P["acc"] if P else (230, 215, 255), (X - 2, Y2 - 4, 2, 2))
                    pygame.draw.rect(c, P["acc"] if P else (230, 215, 255), (X + 1, Y2 - 4, 2, 2))
            else:
                pygame.draw.polygon(c, C(P["dark"] if P else (110, 80, 190)), [(X, Y2 - 8), (X + 5, Y2 + 1), (X + 3, Y2 + 6), (X, Y2 + 4), (X - 3, Y2 + 6), (X - 5, Y2 + 1)])
                pygame.draw.polygon(c, C(P["body"] if P else (150, 120, 235)), [(X, Y2 - 7), (X + 3, Y2), (X, Y2 + 3), (X - 3, Y2)])
                pygame.draw.rect(c, P["acc"] if P else (230, 240, 255), (X - 2 + int(cs * 1.2), Y2 - 4, 1, 2))
                pygame.draw.rect(c, P["acc"] if P else (230, 240, 255), (X + 1 + int(cs * 1.2), Y2 - 4, 1, 2))
                glow(c, X, Y2 - 2, 9, P["glow"] if P else (170, 130, 255), 130)
                if self.state == "wind":
                    pygame.draw.line(c, P["acc"] if P else (200, 160, 255), (X, Y2), (X + int(math.cos(self.lock) * 60), Y2 + int(math.sin(self.lock) * 60)), 1)
                if self.state == "cast":
                    pygame.draw.circle(c, P["acc"] if P else (210, 180, 255), (X, Y2 - 6), max(2, 3 + self.st % 8), 1)
        elif k == "spitter" and bm == "inferno":
            shadow(c, X, Y + 6, 1.2)
            w = self.state == "wind"
            sac = 4 + (2 if w else (1 if (t // 8) % 2 else 0))
            bodyc = C((200, 80, 55) if (w and t % 4 < 2) else (150, 55, 50))
            pygame.draw.rect(c, C((90, 35, 35)), (X - 4, Y + 2, 9, 4))
            pygame.draw.ellipse(c, bodyc, (X - 6, Y - 5, 12, 10))
            for s_ in (-1, 1):
                pygame.draw.polygon(c, C((230, 180, 120)), [(X + s_ * 3, Y - 5), (X + s_ * 7, Y - 9), (X + s_ * 1, Y - 6)])
            pygame.draw.circle(c, C((255, 140, 60)), (X, Y - 1), sac)
            glow(c, X, Y - 1, sac + 4, (255, 110, 40), 150 if w else 80)
            for s_ in (-1, 1):
                line_o(c, C((90, 35, 30)), (X + s_ * 5, Y + 3), (X + s_ * 8, Y + 6 - mv), 1)
            pygame.draw.rect(c, (255, 230, 180), (X - 2, Y - 4 + int(cs), 4, 1))
            if w:
                pygame.draw.circle(c, (255, 90, 50), (X, Y), max(3, int(10 + self.st * 0.4)), 1)
        elif k == "spitter":
            shadow(c, X, Y + 6, 1.2)
            w = self.state == "wind"
            sac = 4 + (2 if w else (1 if (t // 8) % 2 else 0))
            bb = P["body"] if P else (90, 160, 70)
            bodyc = C((P["acc"] if P else (140, 210, 90)) if (w and t % 4 < 2) else bb)
            rect_o(c, C(P["dark"] if P else (60, 110, 55)), X - 4, Y + 2, 9, 4)
            pygame.draw.ellipse(c, bodyc, (X - 6, Y - 5, 12, 10))
            pygame.draw.ellipse(c, C(P["acc"] if P else (120, 200, 90)), (X - 3, Y - 8, 6, 5))
            pygame.draw.circle(c, C(P["acc"] if P else (190, 240, 100)), (X, Y - 1), sac)
            glow(c, X, Y - 1, sac + 4, P["glow"] if P else (160, 255, 90), 150 if w else 80)
            pygame.draw.polygon(c, C(P["dark"] if P else (70, 120, 60)),
                               [(X + int(cs * 6) - 2, Y + int(sn * 6) + 2),
                                (X + int(cs * 10), Y + int(sn * 10)),
                                (X + int(cs * 6) + 2, Y + int(sn * 6) + 4)])
            for s_ in (-1, 1):
                line_o(c, C(P["dark"] if P else (50, 95, 45)), (X + s_ * 5, Y + 3), (X + s_ * 8, Y + 6 - mv), 1)
            pygame.draw.rect(c, P["acc"] if P else (240, 255, 200), (X - 2, Y - 4 + int(cs), 4, 1))
            if w:
                pygame.draw.circle(c, P["acc"] if P else (200, 255, 120), (X, Y), max(3, int(10 + self.st * 0.4)), 1)
        elif k == "warden":
            shadow(c, X, Y + 7, 1.5)
            pygame.draw.polygon(c, C(P["dark"] if P else (60, 70, 90)),
                                [(X - 9, Y + 6), (X - 5, Y + 2), (X + 5, Y + 2), (X + 9, Y + 6), (X + 5, Y + 8), (X - 5, Y + 8)])
            pygame.draw.ellipse(c, C(P["body"] if P else (85, 95, 120)), (X - 7, Y - 5, 14, 11))
            ba, active = self.warden_beam()
            hx, hy = X + math.cos(ba) * 5, Y - 4 + math.sin(ba) * 5
            pygame.draw.circle(c, C(P["acc"] if P else (120, 135, 165)), (int(hx), int(hy)), 4)
            for s_ in (-0.5, 0.0, 0.5):
                a_ = ba + s_
                pygame.draw.circle(c, C(P["acc"] if P else (160, 175, 205)), (int(X + math.cos(a_) * 9), int(Y - 4 + math.sin(a_) * 9)), 2)
            if active:
                bx2, by2 = X + math.cos(ba) * 150, Y - 4 + math.sin(ba) * 150
                glow(c, X, Y - 4, 24, P["glow"] if P else (140, 230, 255), 90)
                pygame.draw.line(c, P["glow"] if P else (90, 190, 240), (int(hx), int(hy)), (int(bx2), int(by2)), 3)
                pygame.draw.line(c, P["acc"] if P else (235, 250, 255), (int(hx), int(hy)), (int(bx2), int(by2)), 1)
                if self.st % 6 < 3:
                    fx_ = int(hx + math.cos(ba + 1.5708) * 4)
                    fy_ = int(hy + math.sin(ba + 1.5708) * 4)
                    pygame.draw.circle(c, P["acc"] if P else (200, 245, 255), (fx_, fy_), 2)
            else:
                glow(c, X, Y - 4, 12, P["glow"] if P else (110, 200, 255), 60)
                pygame.draw.line(c, ci(P["body"] if P else (70, 150, 200)), (int(hx), int(hy)),
                                 (int(X + math.cos(ba) * 90), int(Y - 4 + math.sin(ba) * 90)), 1)
        elif k == "hex":
            shadow(c, X, Y + 6, 1.1)
            rot = t * 0.05 * self.strafe
            pts = [(X + int(math.cos(rot + i * math.pi / 3) * 9), Y + int(math.sin(rot + i * math.pi / 3) * 9)) for i in range(6)]
            w2 = self.state == "wind"
            pygame.draw.polygon(c, C(P["dark"] if P else (34, 52, 92)), pts)
            pygame.draw.polygon(c, C(P["body"] if P else (90, 150, 235)), pts, 2)
            for i in range(6):
                pygame.draw.line(c, C(P["acc"] if P else (60, 100, 170)), pts[i], pts[(i + 1) % 6], 1)
            core = 4 + (2 if w2 else 0) + (1 if t % 20 < 10 else 0)
            circ_o(c, C(P["acc"] if P else (220, 240, 255)), X, Y, core)
            glow(c, X, Y, 14, P["glow"] if P else (140, 225, 255), 170 if w2 else 80)
            if w2:
                ring = max(2, int(14 - self.st * 0.35))
                pygame.draw.circle(c, P["acc"] if P else (170, 235, 255), (X, Y), ring, 1)
                for i in range(5):
                    aa = rot * 2 + i * math.pi * 2 / 5
                    pygame.draw.rect(c, P["acc"] if P else (240, 250, 255), (X + int(math.cos(aa) * 11) - 1, Y + int(math.sin(aa) * 11) - 1, 2, 2))
        elif k == "gargoyle":
            shadow(c, X, Y + 6, 1.3)
            wing = math.sin(t * 0.35) * 3
            charging = self.state == "charge"
            for s_ in (-1, 1):
                pygame.draw.polygon(c, C((P["body"] if P else (120, 60, 50)) if charging else (P["dark"] if P else (80, 45, 45))),
                                    [(X + s_ * 4, Y - 3), (X + s_ * (10 + wing), Y - 8 - wing), (X + s_ * (9 + wing), Y - 2 - wing // 2)])
                pygame.draw.polygon(c, C((P["limb"] if P else (160, 85, 65)) if charging else (P["dark"] if P else (110, 62, 52))),
                                    [(X + s_ * 4, Y - 3), (X + s_ * (7 + wing), Y - 6 - wing // 2), (X + s_ * 5, Y - 1)])
            pygame.draw.ellipse(c, C(P["body"] if P else (140, 75, 55)), (X - 4, Y - 5, 9, 10))
            pygame.draw.ellipse(c, C(P["acc"] if P else (185, 110, 80)), (X - 3, Y - 4, 7, 7))
            pygame.draw.polygon(c, C(P["limb"] if P else (200, 140, 90)), [(X - 2, Y + 4), (X, Y + 7), (X + 2, Y + 4)])
            pygame.draw.rect(c, (P["eye"] if P else (255, 220, 90)) if charging else (P["glow"] if P else (255, 120, 60)), (X - 2 + int(cs), Y - 3, 1, 2))
            pygame.draw.rect(c, (P["eye"] if P else (255, 220, 90)) if charging else (P["glow"] if P else (255, 120, 60)), (X + 1 + int(cs), Y - 3, 1, 2))
            if self.state == "wind":
                a = self.lock
                pygame.draw.line(c, (P["acc"] if P else (255, 200, 80)) if self.st % 6 < 3 else (P["glow"] if P else (255, 90, 60)), (X, Y),
                                  (X + int(math.cos(a) * 40), Y + int(math.sin(a) * 40)), 1)
                glow(c, X, Y, 10, P["glow"] if P else (255, 140, 60), 120)
            if charging:
                glow(c, X, Y, 16, P["body"] if P else (255, 150, 60), 150)
        elif k == "shocker":
            charging = self.state in ("wind", "fire")
            body = P["body"] if P else (96, 120, 200)
            dark = P["dark"] if P else (54, 66, 120)
            acc = P["acc"] if P else (150, 200, 255)
            gl = P["glow"] if P else (190, 220, 255)
            shadow(c, X, Y + 6, 1.1)
            pygame.draw.ellipse(c, C(dark), (X - 10, Y + 4, 20, 6))
            rect_o(c, C(body), X - 7, Y - 8, 14, 13)
            pygame.draw.rect(c, C(shade(body, 1.35)), (X - 7, Y - 8, 14, 3))
            for a_ in [i * 0.7854 for i in range(4)]:
                pygame.draw.rect(c, C(acc), (X + int(math.cos(a_) * 9) - 1, Y - 1 + int(math.sin(a_) * 9) - 1, 2, 2))
            pygame.draw.circle(c, C(gl) if charging else C(body), (X, Y - 1), 5 if charging else 4)
            pygame.draw.circle(c, C(gl), (X, Y - 1), 2)
            if charging:
                pygame.draw.circle(c, C(gl), (X, Y - 1), 9 + (self.st % 12), 1)
                glow(c, X, Y - 1, 13, gl, 160)
        elif k == "stinger":
            bob = math.sin(t * 0.25) * 2
            wing = (t // 2) % 3
            body = P["body"] if P else (180, 90, 60)
            dark = P["dark"] if P else (110, 55, 40)
            acc = P["acc"] if P else (255, 200, 120)
            gl = P["glow"] if P else (255, 150, 90)
            ey = P["eye"] if P else (255, 230, 140)
            shadow(c, X, Y + 5, 0.8)
            for s_ in (-1, 1):
                pygame.draw.polygon(c, C(shade(body, 0.9)),
                                    [(X + s_ * 3, Y - 3 + bob), (X + s_ * (9 + wing), Y - 7 - wing + bob), (X + s_ * 6, Y + bob)])
            circ_o(c, C(body), X, Y + bob, 5)
            pygame.draw.rect(c, C(acc), (X - 1, Y - 4 + bob, 2, 3))
            pygame.draw.polygon(c, C(gl), [(X + int(cs * 5), Y + int(sn * 5) + bob - 2),
                                            (X + int(cs * 11), Y + int(sn * 11) + bob),
                                            (X + int(cs * 5), Y + int(sn * 5) + bob + 2)])
            pygame.draw.rect(c, C(ey), (X - 2, Y - 1 + bob, 1, 2))
            pygame.draw.rect(c, C(ey), (X + 1, Y - 1 + bob, 1, 2))
        elif k == "golem":
            charging = self.state == "charge"
            body = P["body"] if P else (110, 100, 120)
            dark = P["dark"] if P else (64, 58, 78)
            acc = P["acc"] if P else (170, 150, 190)
            gl = P["glow"] if P else (210, 150, 120)
            legp = (t // 6) % 2
            shadow(c, X, Y + 8, 1.4)
            rect_o(c, C(dark), X - 6, Y + 2 - legp, 4, 6)
            rect_o(c, C(dark), X + 2, Y + 2 - (1 - legp), 4, 6)
            rect_o(c, C(body), X - 8, Y - 8, 16, 14)
            pygame.draw.rect(c, C(shade(body, 1.35)), (X - 8, Y - 8, 16, 3))
            pygame.draw.ellipse(c, C(dark), (X - 5, Y - 13, 10, 7))
            pygame.draw.rect(c, C(gl) if charging else C(acc), (X - 3 + int(cs * 1.5), Y - 11, 6, 2))
            for s_ in (-1, 1):
                arm = 4 + (self.st % 3 if charging else 0)
                line_o(c, C(body), (X + s_ * 7, Y - 4), (X + s_ * (7 + arm), Y + (6 if charging else 2)), 2)
            if self.state == "wind":
                a = self.lock
                pygame.draw.line(c, C(gl), (X, Y), (X + int(math.cos(a) * 44), Y + int(math.sin(a) * 44)), 1)
                glow(c, X, Y, 10, gl, 130)
            if charging:
                glow(c, X, Y, 18, gl, 160)
        elif k == "dummy":
            shadow(c, X, Y + 7, 1.4)
            pygame.draw.rect(c, C((120, 90, 55)), (X - 2, Y - 6, 4, 12))
            for s_ in (-1, 1):
                line_o(c, C((120, 90, 55)), (X + s_ * 4, Y - 5), (X + s_ * 9, Y - 9), 2)
            circ_o(c, C((150, 230, 255)), X, Y - 9, 7)
            pygame.draw.circle(c, C((40, 70, 90)), (X, Y - 9), 4)
            pygame.draw.circle(c, C((255, 255, 255)), (X, Y - 9), 1)
            glow(c, X, Y - 9, 12, (120, 220, 255), 60)
        else:
            self.draw_boss(c, X, Y, g, C)
        if self.elite and self.kind != "boss":
            cy_ = Y - int(self.rad) - 15
            pygame.draw.rect(c, (255, 215, 70), (X - 4, cy_ + 2, 8, 2))
            for dx_ in (-4, 0, 4):
                pygame.draw.rect(c, (255, 215, 70), (X + dx_ - 1, cy_ - 1, 2, 3))
            glow(c, X, cy_ + 2, 8, (255, 200, 60), 80)
        if self.frozen > 0:
            ov = pygame.Surface((int(self.rad * 2 + 4), int(self.rad * 2 + 6)), pygame.SRCALPHA)
            ov.fill((150, 220, 255, 120))
            c.blit(ov, (X - int(self.rad) - 2, Y - int(self.rad) - 4))
            pygame.draw.rect(c, (225, 247, 255), (X - int(self.rad) - 2, Y - int(self.rad) - 4, int(self.rad * 2 + 4), int(self.rad * 2 + 6)), 1)
        if self.burn > 0 and t % 3 == 0:
            g.parts.append([self.x + random.randint(-3, 3), self.y - 3, 0, -0.5, 14, 14, (255, 160, 40), 2, -0.02])
        if self.hp < self.max_hp and k != "boss":
            bw = max(14, int(self.rad * 2 + 4))
            pygame.draw.rect(c, OUT, (X - bw // 2 - 1, Y - int(self.rad) - 11, bw + 2, 4))
            pygame.draw.rect(c, (255, 80, 80), (X - bw // 2, Y - int(self.rad) - 10, max(1, int(bw * self.hp / self.max_hp)), 2))

    def draw_boss(self, c, X, Y, g, C):
        t = self.t
        v = self.variant % len(BOSSES)
        base = self.bcol
        glowc = self.bglow
        m = 0.72 if self.mini else 1.0
        cs, sn = math.cos(self.face), math.sin(self.face)
        bob = int(math.sin(t * 0.08) * 1.5)
        shadow(c, X, Y + 15, 3.2 * m)
        glow(c, X, Y - 2, int(36 * m), glowc, 70 if self.state in ("idle", "recover") else 120)
        if v == 1:
            fp = int(math.sin(t * 0.22) * 3)
            for s_ in (-1, 1):
                pygame.draw.polygon(c, C(shade(base, 1.35)),
                                    [(X + s_ * 5, Y - 6 + bob), (X + s_ * int(17 * m), Y - 15 + bob - fp),
                                     (X + s_ * int(14 * m), Y + 2 + bob)])
        mv = (t // 8) % 2
        lg = int(6 * m)
        lh = int(8 * m)
        if v == 5:
            lg, lh = int(8 * m), int(10 * m)
        rect_o(c, C(shade(base, 0.6)), X - int(9 * m), Y + 6 - mv, lg, lh)
        rect_o(c, C(shade(base, 0.6)), X + int(3 * m), Y + 6 - (1 - mv), lg, lh)
        bw, bh = int(26 * m), int(18 * m)
        rect_o(c, C(base), X - bw // 2, Y - 9 + bob, bw, bh)
        pygame.draw.rect(c, C(shade(base, 1.25)), (X - bw // 2, Y - 9 + bob, bw, 2))
        aw, ah = int(8 * m), int(12 * m)
        rect_o(c, C(shade(base, 1.25)), X - bw // 2 - 5, Y - 12 + bob, aw, ah)
        rect_o(c, C(shade(base, 1.25)), X + bw // 2 - 3, Y - 12 + bob, aw, ah)
        hw_, hh_ = int(16 * m), int(11 * m)
        hx, hy = X - hw_ // 2, Y - 20 + bob
        rect_o(c, C(shade(base, 0.8)), hx, hy, hw_, hh_)
        if v == 0:
            for s_ in (-1, 1):
                pygame.draw.polygon(c, C((190, 230, 255)), [(X + s_ * int(4 * m), hy), (X + s_ * int(11 * m), hy - int(12 * m)),
                                                              (X + s_ * int(7 * m), hy + 3)])
                pygame.draw.line(c, C((230, 248, 255)), (X + s_ * int(3 * m), hy + hh_), (X + s_ * int(6 * m), hy + hh_ + 5), 1)
            oa = t * 0.09
            for s_ in (0, math.pi):
                ox_, oy_ = int(X + math.cos(oa + s_) * 13 * m), int(hy - 2 + math.sin(oa + s_) * 5)
                pygame.draw.circle(c, C((190, 235, 255)), (ox_, oy_), 2)
                glow(c, ox_, oy_, 5, glowc, 150)
        elif v == 1:
            for s_ in (-1, 1):
                pygame.draw.rect(c, C(shade(base, 1.45)), (X + s_ * int(10 * m) - 1, hy - 5, 3, 6))
                glow(c, X + s_ * int(10 * m), hy - 5, 6, glowc, 150)
        elif v == 2:
            pygame.draw.polygon(c, C((255, 235, 190)), [(hx + 1, hy + hh_ - 1), (hx - 3, hy + hh_ + 5), (hx + 4, hy + hh_ - 1)])
            pygame.draw.polygon(c, C((255, 235, 190)), [(hx + hw_ - 1, hy + hh_ - 1), (hx + hw_ + 3, hy + hh_ + 5),
                                                           (hx + hw_ - 4, hy + hh_ - 1)])
            for i in range(3):
                pygame.draw.line(c, C((200, 50, 40)), (X - 2 + i * 2, hy), (X - 2 + i * 2 + 2, hy - int(8 * m)), 2)
        elif v == 3:
            pygame.draw.polygon(c, C((220, 245, 255)),
                               [(X + int(cs * 3) - 3, hy + 2), (X + int(cs * 11), hy + int(sn * 5)),
                                (X + int(cs * 3) + 3, hy + 5)])
            for s_ in (-1, 0, 1):
                pygame.draw.polygon(c, C((220, 245, 255)),
                                    [(X + s_ * int(5 * m) - 2, hy), (X + s_ * int(5 * m), hy - int(6 * m)),
                                     (X + s_ * int(5 * m) + 2, hy)])
            glow(c, X, hy - 4, 8, glowc, 110)
        elif v == 4:
            for i in range(4):
                dx_ = hx + 1 + i * (hw_ - 2) // 3
                pygame.draw.polygon(c, C(glowc), [(dx_ - 1, hy + hh_), (dx_ + 1, hy + hh_), (dx_, hy + hh_ + 4)])
            sa = t * 0.05
            pygame.draw.arc(c, C(glowc), (X - int(12 * m), Y - int(4 * m), int(24 * m), int(12 * m)), sa, sa + 2.0, 1)
        elif v == 5:
            rect_o(c, C(shade(base, 1.35)), X - bw // 2 - 9, Y - 15 + bob, aw + 4, ah + 2)
            rect_o(c, C(shade(base, 1.35)), X + bw // 2 + 5, Y - 15 + bob, aw + 4, ah + 2)
            for i in range(4):
                dx_ = hx + 2 + i * (hw_ - 4) // 3
                pygame.draw.polygon(c, C(shade(base, 0.55)), [(dx_ - 1, hy + hh_), (dx_, hy + hh_ + 5), (dx_ + 1, hy + hh_)])
            glow(c, X + int(6 * m), hy + hh_, 7, glowc, 90)
        elif v == 7:
            for s_ in (-1, 1):
                pygame.draw.polygon(c, C(shade(base, 1.35)),
                                    [(X + s_ * int(3 * m), hy - int(2 * m)), (X + s_ * int(12 * m), hy - int(15 * m)),
                                     (X + s_ * int(6 * m), hy + int(2 * m))])
                pygame.draw.line(c, C((150, 100, 40)), (X + s_ * int(6 * m), hy + int(4 * m)), (X + s_ * int(12 * m), hy + int(11 * m)), 2)
            for i in range(4):
                pygame.draw.rect(c, C(glowc), (X - int(5 * m) + i * int(3 * m), hy + hh_ + 1, 2, 2))
            glow(c, X, hy - int(4 * m), 10, glowc, 130)
        elif v == 8:
            for s_ in (-1, 1):
                for yy, ll in ((-16, 34), (-10, 28), (-4, 22)):
                    pygame.draw.polygon(c, C((255, 224, 150)),
                                        [(X + s_ * int(6 * m), Y + yy + bob),
                                         (X + s_ * int(ll * m), Y + yy - 5 + bob),
                                         (X + s_ * int(6 * m), Y + yy + 7 + bob)])
            pygame.draw.ellipse(c, C((255, 220, 130)), (X - int(13 * m), hy - int(13 * m), int(26 * m), int(26 * m)), 1)
            pygame.draw.ellipse(c, C((255, 244, 200)), (X - int(8 * m), hy - int(8 * m), int(16 * m), int(16 * m)), 1)
            for i in range(8):
                a = t * 0.04 + i * math.pi / 4
                pygame.draw.circle(c, C((255, 250, 220)), (int(X + math.cos(a) * 10 * m), int(hy - 1 + math.sin(a) * 10 * m)), 1)
            glow(c, X, hy - 2, 12, glowc, 150)
        elif v == 9:
            for s_ in (-1, 1):
                fl = int(math.sin(t * 0.16 + s_) * 3)
                pygame.draw.polygon(c, C(shade(base, 0.5)),
                                    [(X + s_ * int(8 * m), Y - 9 + bob),
                                     (X + s_ * int(30 * m), Y - 17 + bob - fl),
                                     (X + s_ * int(25 * m), Y - 3 + bob + fl),
                                     (X + s_ * int(12 * m), Y + 2 + bob)])
                pygame.draw.line(c, C(shade(base, 0.72)), (X + s_ * int(8 * m), Y - 7 + bob),
                                 (X + s_ * int(27 * m), Y - 15 + bob - fl), 1)
            for s_ in (-1, 1):
                pygame.draw.arc(c, C((38, 24, 32)),
                                (X + s_ * int(6 * m) - int(8 * m), hy - int(14 * m), int(16 * m), int(16 * m)),
                                0.15 * math.pi, 0.95 * math.pi, 2)
                pygame.draw.polygon(c, C(shade(base, 1.25)),
                                    [(X + s_ * int(4 * m), hy), (X + s_ * int(9 * m), hy - int(13 * m)),
                                     (X + s_ * int(6 * m), hy)])
            pygame.draw.line(c, C((255, 100, 30)), (X - int(6 * m), hy), (X + int(6 * m), hy), 1)
            for i in range(3):
                pygame.draw.line(c, C(shade(base, 0.42)), (X - int(3 * m) + i * 2, hy + hh_ - 1),
                                 (X - int(3 * m) + i * 2 + 2, hy + hh_ + 4), 1)
            for s_ in (-1, 1):
                pygame.draw.line(c, C((255, 130, 45)), (X + s_ * int(3 * m), Y - 3 + bob),
                                 (X + s_ * int(7 * m), Y + 5 + bob), 1)
            pygame.draw.line(c, C((228, 206, 168)), (X + int(14 * m), Y + 2 + bob), (X + int(14 * m), Y - 9 + bob), 1)
            pygame.draw.polygon(c, C((255, 150, 55)),
                                [(X + int(14 * m), Y - 9 + bob), (X + int(11 * m), Y - 12 + bob),
                                 (X + int(17 * m), Y - 12 + bob)])
            glow(c, X, hy + hh_, 11, glowc, 150)
        elif v == 10:
            for s_ in (-1, 1):
                pygame.draw.line(c, C(shade(base, 1.5)), (X + s_ * int(3 * m), hy), (X + s_ * int(9 * m), hy - int(11 * m)), 2)
                pygame.draw.line(c, C(shade(base, 1.5)), (X + s_ * int(6 * m), hy), (X + s_ * int(12 * m), hy - int(6 * m)), 2)
            pygame.draw.ellipse(c, C((28, 38, 30)), (X - int(6 * m), hy + 2, int(12 * m), int(6 * m)))
            for s_ in (-1, 1):
                pygame.draw.circle(c, C(glowc), (X + s_ * int(3 * m), hy + 4), 2)
            for i in range(3):
                a = t * 0.05 + i * 2.1
                pygame.draw.circle(c, C(shade(glowc, 1.2)), (int(X + math.cos(a) * 8 * m), int(hy - int(6 * m) + math.sin(a) * 3)), 1)
            glow(c, X, hy - 2, 10, glowc, 130)
        elif v == 11:
            for s_ in (-1, 1):
                for i in range(4):
                    pygame.draw.line(c, C((58, 150, 58)), (X + s_ * int((2 + i * 2) * m), hy - int(2 * m)),
                                     (X + s_ * int((5 + i * 2) * m), hy - int(4 * m) - i), 2)
            pygame.draw.polygon(c, C((130, 220, 95)), [(X, hy - int(13 * m)), (X + 3, hy - int(6 * m)), (X - 3, hy - int(6 * m))])
            glow(c, X, hy - 3, 8, glowc, 110)
        elif v == 12:
            for s_ in (-1, 1):
                rect_o(c, C(shade(base, 1.4)), X + s_ * int(9 * m) - 3, hy - int(7 * m), 6, 9)
            for i in range(4):
                pygame.draw.rect(c, C((255, 200, 120)), (X - int(5 * m) + i * int(3 * m), hy - int(7 * m), 1, 2))
            pygame.draw.line(c, C((255, 140, 55)), (X - int(5 * m), hy + hh_ - 1), (X + int(5 * m), hy + hh_ - 1), 1)
            pygame.draw.polygon(c, C(shade(base, 0.5)), [(X - int(4 * m), Y - 4 + bob), (X, Y + 6 + bob), (X + int(4 * m), Y - 4 + bob)])
            glow(c, X, hy + hh_, 9, glowc, 130)
        elif v == 13:
            for s_ in (-1, 1):
                for i in range(3):
                    pygame.draw.polygon(c, C((210, 245, 255)),
                                        [(X + s_ * int((3 + i * 2) * m), hy), (X + s_ * int((5 + i * 2) * m), hy - int(12 * m)),
                                         (X + s_ * int((5 + i * 2) * m), hy)])
            for i in range(4):
                pygame.draw.line(c, C((180, 230, 255)), (X + (i - 2) * 3, hy + hh_), (X + (i - 2) * 4, hy + hh_ + 5), 1)
            glow(c, X, hy - 3, 9, glowc, 120)
        elif v == 14:
            for s_ in (-1, 1):
                for i in range(3):
                    pygame.draw.line(c, C(shade(base, 0.6)), (X + s_ * int(4 * m), hy + int(3 * m)),
                                     (X + s_ * int(15 * m), hy + int((6 - i * 2) * m)), 2)
            pygame.draw.polygon(c, C((20, 30, 25)), [(X - int(7 * m), hy + int(4 * m)), (X, hy + int(11 * m)), (X + int(7 * m), hy + int(4 * m))])
            for i in range(5):
                pygame.draw.line(c, C((200, 230, 200)), (X + (i - 2) * int(2 * m), hy + int(5 * m)),
                                 (X + (i - 2) * int(2 * m) + 1, hy + int(7 * m)), 1)
            pygame.draw.polygon(c, C(shade(base, 1.4)), [(X - int(3 * m), hy), (X, hy - int(11 * m)), (X + int(3 * m), hy)])
            glow(c, X, hy + int(4 * m), 9, glowc, 130)
        elif v == 15:
            for i in range(6):
                a = t * 0.06 + i * math.pi / 3
                pygame.draw.circle(c, C((150, 100, 220)), (int(X + math.cos(a) * 11 * m), int(hy - int(3 * m) + math.sin(a) * 6)), 3)
                pygame.draw.circle(c, C((240, 210, 255)), (int(X + math.cos(a) * 11 * m), int(hy - int(3 * m) + math.sin(a) * 6)), 1)
            pygame.draw.ellipse(c, C((15, 5, 30)), (X - int(6 * m), hy - int(5 * m), int(12 * m), int(10 * m)))
            pygame.draw.circle(c, C((230, 180, 255)), (X, hy - int(3 * m)), 4)
            pygame.draw.circle(c, C((28, 10, 48)), (X, hy - int(3 * m)), 2)
            glow(c, X, hy - int(3 * m), 11, glowc, 160)
        elif v == 16:
            pygame.draw.ellipse(c, C((110, 210, 170)), (X - int(9 * m), hy - int(11 * m), int(18 * m), int(11 * m)))
            pygame.draw.ellipse(c, C((70, 140, 110)), (X - int(6 * m), hy - int(6 * m), int(12 * m), int(5 * m)))
            for i in range(4):
                a = t * 0.04 + i * 1.9
                pygame.draw.circle(c, C((205, 255, 225)), (int(X + math.cos(a) * 9 * m), int(hy - int(9 * m) + math.sin(a) * 4)), 1)
            pygame.draw.circle(c, C((220, 255, 235)), (X, hy - 3), 2)
            glow(c, X, hy - 3, 9, glowc, 120)
        elif v == 17:
            for s_ in (-1, 1):
                for i in range(3):
                    pygame.draw.polygon(c, C(shade(base, 1.2 + i * 0.15)),
                                        [(X + s_ * int((4 + i * 2) * m), hy - int(4 * m)),
                                         (X + s_ * int((7 + i * 2) * m), hy - int(4 * m) - 3 - i),
                                         (X + s_ * int((4 + i * 2) * m), hy - int(4 * m) + 2)])
            for s_ in (-1, 1):
                pygame.draw.line(c, C((185, 240, 255)), (X + s_ * int(3 * m), hy + int(5 * m)), (X + s_ * int(10 * m), hy + int(9 * m)), 1)
            pygame.draw.polygon(c, C(shade(base, 0.6)), [(X - int(5 * m), hy + hh_ - 1), (X, hy + hh_ + 4), (X + int(5 * m), hy + hh_ - 1)])
            glow(c, X, hy - 2, 8, glowc, 120)
        elif v == 18:
            for s_ in (-1, 1):
                for i in range(3):
                    pygame.draw.polygon(c, C((70, 58, 52)), [(X + s_ * int((3 + i * 2) * m), hy),
                                                               (X + s_ * int((5 + i * 2) * m), hy - int(8 * m)),
                                                               (X + s_ * int((5 + i * 2) * m), hy)])
            for i in range(4):
                pygame.draw.rect(c, C((255, 130, 60)), (X - int(4 * m) + i * int(2 * m), hy - int(4 * m), 1, 2))
            for i in range(3):
                pygame.draw.line(c, C((255, 90, 40)), (X - int(4 * m) + i * int(3 * m), Y + 3 + bob), (X - int(4 * m) + i * int(3 * m) + 1, Y + 6 + bob), 1)
            glow(c, X, hy + hh_, 9, glowc, 130)
        elif v == 19:
            for s_ in (-1, 1):
                for i in range(3):
                    pygame.draw.line(c, C((200, 160, 255)), (X + s_ * int(3 * m), hy + int(3 * m)),
                                     (X + s_ * int((6 + i * 2) * m) + s_ * i, hy - int(4 * m)), 1)
                pygame.draw.polygon(c, C((230, 210, 255)), [(X + s_ * int(2 * m), hy - int(10 * m)), (X + s_ * int(7 * m), hy - int(4 * m)), (X + s_ * int(2 * m), hy - int(3 * m))])
            pygame.draw.circle(c, C((240, 225, 255)), (X, hy - 4), 2)
            glow(c, X, hy - 2, 9, glowc, 150)
        elif v == 20:
            for s_ in (-1, 1):
                for i in range(2):
                    pygame.draw.polygon(c, C((190, 245, 255)), [(X + s_ * int((2 + i * 3) * m), hy - int(3 * m)),
                                                                   (X + s_ * int((7 + i * 3) * m), hy - int(10 * m)),
                                                                   (X + s_ * int((5 + i * 2) * m), hy)])
                pygame.draw.line(c, C((235, 255, 255)), (X + s_ * int(4 * m), hy - int(9 * m)), (X + s_ * int(6 * m), hy - int(2 * m)), 1)
            pygame.draw.circle(c, C((235, 255, 255)), (X, hy - 4), 2)
            glow(c, X, hy - 3, 9, glowc, 130)
        elif v == 21:
            for s_ in (-1, 1):
                for i, ll in enumerate((26, 20)):
                    pygame.draw.polygon(c, C((255, 228, 150)),
                                        [(X + s_ * int(5 * m), Y - 12 + bob),
                                         (X + s_ * int(ll * m), Y - 14 + bob - i * 2),
                                         (X + s_ * int(5 * m), Y - 4 + bob)])
            pygame.draw.ellipse(c, C((255, 235, 160)), (X - int(11 * m), hy - int(11 * m), int(22 * m), int(22 * m)), 1)
            for i in range(6):
                a = i * math.pi / 3
                pygame.draw.line(c, C(glowc), (X + int(math.cos(a) * 4 * m), hy + int(math.sin(a) * 4 * m)),
                                 (X + int(math.cos(a) * 9 * m), hy + int(math.sin(a) * 9 * m)), 1)
            glow(c, X, hy - 3, 10, glowc, 150)
        elif v == 22:
            for s_ in (-1, 1):
                for i in range(2):
                    pygame.draw.polygon(c, C((255, 120, 55)),
                                        [(X + s_ * int((3 + i * 2) * m), hy), (X + s_ * int((8 + i * 3) * m), hy - int(13 * m)),
                                         (X + s_ * int((8 + i * 2) * m), hy + 2)])
                for i in range(3):
                    pygame.draw.line(c, C((255, 80, 30)), (X + s_ * int((3 + i * 2) * m), Y - 2 + bob),
                                     (X + s_ * int((5 + i * 2) * m), Y + 4 + bob), 1)
            pygame.draw.polygon(c, C(shade(base, 0.5)), [(X - int(5 * m), hy + hh_ - 1), (X, hy + hh_ + 4), (X + int(5 * m), hy + hh_ - 1)])
            glow(c, X, hy + hh_, 11, glowc, 160)
        else:
            for s_ in (-1, 1):
                pygame.draw.line(c, C(shade(base, 0.45)), (X + s_ * int(4 * m), hy + hh_ - 1),
                                 (X + s_ * int(7 * m), hy + hh_ + 4), 2)
            pygame.draw.circle(c, C((170, 235, 90)), (X + int(cs * 6) + 2, hy + hh_ + (t // 8) % 4), 1)
            glow(c, X + int(6 * m), hy + hh_, 7, glowc, 90)
        for ex in (-int(4 * m), int(3 * m)):
            pygame.draw.rect(c, WHITE, (X + ex + int(cs * 1.5), Y - 16 + bob, int(3 * m), int(3 * m)))
            pygame.draw.rect(c, glowc, (X + ex + 1 + int(cs * 2), Y - 15 + bob, 1, 2))
        pygame.draw.rect(c, C(shade(base, 0.55)), (X - int(5 * m), Y - 3 + bob, int(10 * m), 2))
        circ_o(c, C(glowc), X, Y - 1 + bob, int(3 * m) + (1 if t % 20 < 10 else 0))
        glow(c, X, Y - 1 + bob, int(12 * m), glowc, 230)
        if self.state in ("aimed",) and self.st < 28:
            pygame.draw.line(c, (255, 70, 70), (X, Y), (X + int(math.cos(self.lock) * 150), Y + int(math.sin(self.lock) * 150)), 1)
        if self.state == "charge" and self.st < 32:
            ex_, ey_ = X + int(math.cos(self.lock) * 150), Y + int(math.sin(self.lock) * 150)
            pygame.draw.line(c, (255, 70, 70) if (t // 3) % 2 == 0 else (255, 200, 80), (X, Y), (ex_, ey_), 2)
        if self.state == "charge2" and (self.st < 30 or 34 <= self.st < 60):
            ex_, ey_ = X + int(math.cos(self.lock) * 150), Y + int(math.sin(self.lock) * 150)
            pygame.draw.line(c, (255, 150, 60) if (t // 3) % 2 == 0 else (255, 90, 40), (X, Y), (ex_, ey_), 2)
        if self.state == "lance" and self.st < 34:
            pygame.draw.line(c, (150, 235, 255), (X, Y), (X + int(math.cos(self.lock) * 220), Y + int(math.sin(self.lock) * 220)), 1)
        if self.state == "gale":
            for i in range(3):
                aa = self.pat + i * 2 * math.pi / 3
                pygame.draw.arc(c, C(glowc), (X - int(16 * m), Y - int(16 * m), int(32 * m), int(32 * m)), aa, aa + 1.2, 1)
        if self.state == "pound" and self.st < 30:
            rr = 12 + int(66 * self.st / 30)
            pygame.draw.circle(c, (255, 210, 120), (X, Y + 4), rr, 2)
        if self.inv_t > 0:
            pygame.draw.circle(c, WHITE, (X, Y), int(22 * m) + 4, 1)
        if self.mini:
            for s_ in (-1, 1):
                pygame.draw.rect(c, (255, 215, 70), (X + s_ * int(16 * m) - 1, Y - int(24 * m), 3, 2))


# -------------------------------------------------------------------- game
UPGRADES = [
    ("VITALITY", "+30 max HP and heal 40", (90, 230, 110)),
    ("POWER", "+20% damage", (255, 120, 70)),
    ("FORGE", "Weapon Lv up: +20% weapon damage (stacks)", (255, 180, 80)),
    ("MORPH CORE", "+30 max energy, refill", (90, 200, 255)),
    ("EFFICIENCY", "Aliens drain 25% less energy, human recharge +30%", (130, 160, 255)),
    ("AGILITY", "+12% movement speed", (120, 255, 220)),
    ("ARMOR", "+25 max shield and -10% damage taken", (200, 200, 230)),
    ("LEECH", "Heal 3 HP on every kill", (255, 90, 140)),
    ("RAPID FIRE", "+15% fire rate", (255, 220, 90)),
    ("PIERCING", "Shots pierce one more enemy", (200, 160, 255)),
    ("CRITICAL", "+12% crit chance (double damage)", (255, 170, 60)),
    ("MAGNET", "Pickups are pulled to you, stronger with stacks", (120, 220, 255)),
]

BUFFS = {
    "FRENZY": dict(col=(255, 220, 90), desc="+35% fire rate for 30s"),
    "SURGE": dict(col=(255, 100, 80), desc="+25% damage for 30s"),
    "SWIFT": dict(col=(120, 255, 220), desc="+30% speed for 30s"),
    "BULWARK": dict(col=(120, 190, 255), desc="+shield and shield regen for 30s"),
}


class Game:
    def __init__(self):
        self.state = "menu"
        self.t = 0
        self.hi = 0
        self.pressed = set()
        try:
            with open(HI_FILE) as fh:
                self.hi = int(fh.read().strip())
        except Exception:
            pass
        self.vig = pygame.Surface((LW, LH), pygame.SRCALPHA)
        for yy in range(LH):
            for xx in range(LW):
                dx, dy = (xx - LW / 2) / (LW / 2), (yy - LH / 2) / (LH / 2)
                d = math.sqrt(dx * dx * 0.9 + dy * dy * 1.1)
                a = int(clamp((d - 0.55) * 230, 0, 190))
                if a:
                    self.vig.set_at((xx, yy), (6, 4, 14, a))
        self.fade_surf = pygame.Surface((SW, SH))
        self.menu_room = None
        self.toast_t = 0
        self.toast_txt = ""
        self.menu_msg = ""
        self.cont_ask = False
        self.save_info = self.read_save_info()
        self.coop = False
        self.mode = "solo"
        self.host = None
        self.client = None
        self.my_pid = 0
        self.host_ip = None
        self.host_room_code = ""
        self.host_pending = False
        self.seq = 0
        self.world_ready = False
        self.jf = 0
        self.jaddr = ""
        self.jroom = ""
        self.jname = "P%d" % random.randint(2, 99)
        self.jmsg = ""
        self.reset()

    def reset(self):
        self.floor = 1
        self.players = [Player()]
        self.player = self.players[0]
        self.player.pet = self._make_pet(self.player.x, self.player.y + 14)
        self.remote_state = {}
        self.remote_prev = {}
        self.net_key = None
        self.bullets, self.parts, self.texts, self.fx = [], [], [], []
        self.score = 0
        self.coins = 0
        self.kills = 0
        self.combo = 0
        self.combo_t = 0
        self.best_combo = 0
        self.boss_kills = 0
        self.shake = 0
        self.hitstop = 0
        self.flash = 0
        self.fade = 0
        self.banner = 0
        self.banner_txt = ""
        self.upgrades = []
        self.after_choose = "none"
        self.camx = self.camy = 0.0
        self.floor_seed = random.randrange(1 << 30)
        self.dialog = None
        self.help = False
        self.tip_i = 0
        self.shop_msg = ""
        self.training = False
        self.train_step = 0
        self.train_x0 = self.train_y0 = 0
        self.train_fired = self.train_rolled = self.train_morphed = self.train_special = 0
        self.train_killed = 0
        self.train_dummy_gone = False
        self.train_respawn = 0
        self.train_shop = self.train_upgrade = self.train_pause = self.train_help = 0
        self.train_ally = self.train_pet = self.train_mount = self.train_relic = 0
        self.gen_floor()

    # ---- floor generation
    def gen_floor(self):
        fn = self.floor
        if fn in (11, 12):
            th_i = 13
        elif fn <= 2:
            th_i = 8
        elif fn <= 4:
            th_i = 15
        elif fn <= 6:
            th_i = 14
        else:
            th_i = cycle_theme(fn)
        self.theme = THEMES[th_i]
        random.seed(self.floor_seed)
        chain = [((0, 0), (1, 0)), ((1, 0), (1, -1)), ((1, -1), (1, -2)), ((1, 0), (2, 0)),
                 ((2, 0), (3, 0)), ((3, 0), (4, 0)), ((1, 0), (1, 1)), ((1, 1), (1, 2))]
        extras = []
        if self.floor >= 4:
            extras.append(((2, 0), (2, 1)))
        if self.floor >= 6:
            extras.append(((1, 2), (0, 2)))
        if self.floor >= 8:
            extras.append(((1, -2), (2, -2)))
        alln = chain + extras
        edges = {frozenset(e) for e in alln}
        nbrs = {}
        for e in alln:
            nbrs.setdefault(e[0], []).append(e[1])
            nbrs.setdefault(e[1], []).append(e[0])
        order = [chain[0][0]]
        seen = {chain[0][0]}
        dq = deque([chain[0][0]])
        while dq:
            a = dq.popleft()
            for b in nbrs.get(a, []):
                if b not in seen:
                    seen.add(b)
                    order.append(b)
                    dq.append(b)
        kinds = {(0, 0): "start", (1, 0): "hub", (4, 0): "boss"}
        rest = [k for k in order if k not in ((0, 0), (1, 0), (4, 0))]
        random.shuffle(rest)
        if rest:
            kinds[rest.pop()] = "treasure"
        if rest:
            kinds[rest.pop()] = "fountain"
        if rest and self.floor >= 2:
            kinds[rest.pop()] = "shop"
        if rest and self.floor >= 3:
            kinds[rest.pop()] = "elite"
        if rest and self.floor >= 7:
            kinds[rest.pop()] = "elite"
        for k in rest:
            kinds[k] = "combat"
        self.rooms = {}
        for (gx, gy) in order:
            doors = [d for d, (dx, dy) in DIRS.items() if frozenset(((gx, gy), (gx + dx, gy + dy))) in edges]
            r = Room(gx, gy, kinds[(gx, gy)], random.randint(0, 99999), doors)
            r.decorate(self.floor)
            if r.kind == "combat":
                r.waves_total = 2 + (1 if self.floor >= 2 else 0) + (1 if self.floor >= 5 else 0)
            elif r.kind in ("boss", "elite"):
                r.waves_total = 1
            self.rooms[(gx, gy)] = r
        ally_room = None
        for k in order:
            if self.rooms[k].kind == "combat":
                ally_room = self.rooms[k]
                break
        if ally_room is not None:
            ally_room.allys = []
            base_x, base_y = 3 * T + 18, 3 * T + 18
            al = self._make_ally(base_x, base_y, self.theme)
            al["caged"] = True
            al["price"] = random.choice([0, int(12 + 4 * self.floor), int(22 + 6 * self.floor)])
            ally_room.allys.append(al)
        self.boss_variant = boss_variant_for(self.floor)
        self.ambient = []
        vt = self.theme["ambtype"]
        for i in range(20):
            x_, y_ = random.uniform(0, RPW), random.uniform(0, RPH)
            if vt == 0:
                vx_, vy_ = random.uniform(-0.05, 0.05), random.uniform(-0.05, 0.05)
            elif vt == 1:
                vx_, vy_ = random.uniform(-0.06, 0.06), random.uniform(-0.28, -0.1)
            elif vt == 2:
                vx_, vy_ = random.uniform(-0.08, 0.08), random.uniform(0.12, 0.3)
            elif vt == 4:
                vx_, vy_ = random.uniform(-0.09, 0.09), random.uniform(-0.14, -0.05)
            elif vt == 5:
                vx_, vy_ = random.uniform(-0.05, 0.05), random.uniform(-0.32, -0.16)
            elif vt == 6:
                vx_, vy_ = random.uniform(-0.07, 0.07), random.uniform(-0.18, -0.05)
            elif vt == 7:
                vx_, vy_ = random.uniform(-0.28, 0.28), random.uniform(-0.05, 0.12)
            elif vt == 8:
                vx_, vy_ = random.uniform(-0.16, 0.16), random.uniform(-0.55, -0.25)
            elif vt == 9:
                vx_, vy_ = random.uniform(-0.04, 0.04), random.uniform(0.06, 0.14)
            elif vt == 10:
                vx_, vy_ = random.uniform(-0.22, 0.22), random.uniform(0.35, 0.72)
            else:
                vx_, vy_ = random.uniform(-0.1, 0.1), random.uniform(0.15, 0.35)
            sz = 2 if vt in (4, 5, 6, 7, 8, 9, 10) else 1
            self.ambient.append([x_, y_, vx_, vy_, random.uniform(0, 6.28), sz])
        random.seed()
        self.room = self.rooms[(0, 0)]
        self.enter_room(None, first=True)

    def change_room(self, d):
        dx, dy = DIRS[d]
        nxt = self.rooms.get((self.room.gx + dx, self.room.gy + dy))
        if nxt is None:
            return
        self.room = nxt
        self.enter_room(OPP[d])

    def enter_room(self, arrive, first=False):
        r = self.room
        p = self.player
        if r.bg is None:
            r.bake(self.theme)
        if arrive == "S":
            p.x, p.y = CX * T + 8, (RH - 2) * T + 8
        elif arrive == "N":
            p.x, p.y = CX * T + 8, 2 * T + 8
        elif arrive == "W":
            p.x, p.y = 1 * T + 8, CY * T + 8
        elif arrive == "E":
            p.x, p.y = (RW - 2) * T + 8, CY * T + 8
        elif first:
            p.x, p.y = CX * T + 8, CY * T + 8
        p.vx = p.vy = p.kx = p.ky = 0
        for i, q in enumerate(self.players):
            if q is None:
                continue
            if i > 0:
                q.x, q.y = p.x + 8 + i * 4, p.y
                q.vx = q.vy = q.kx = q.ky = 0
            if q.hp <= 0:
                q.hp, q.shield, q.energy = q.max_hp, q.max_shield, q.max_energy
                q.form = 0
                q.roll = q.dash = 0
                q.inv = 60
        self.bullets = []
        for q in self.players:
            if q is not None:
                carried = q.mounted
                q.mounted = None
                if q.pet:
                    q.pet["x"], q.pet["y"] = q.x, q.y + 22
                if carried and not carried.get("broken"):
                    m2 = dict(carried)
                    m2["x"], m2["y"] = clamp(q.x, 24, RPW - 24), clamp(q.y, 24, RPH - 24)
                    m2["boarded"] = True
                    m2["rider"] = q
                    r.mount = m2
                    q.mounted = m2
        self.fx = []
        self.dialog = None
        r._flow_key = None
        self.snap_camera()
        self.fade = 14
        newly = not r.visited
        r.visited = True
        if r.state == "idle":
            r.state = "intro"
            r.timer = 55
            r.set_doors(False)
            sfx("door")
            if r.kind in ("boss", "elite"):
                self.show_banner("WARNING - ELITE" if r.kind == "elite" else "WARNING - OVERLORD")
                sfx("boss")
            else:
                self.show_banner("ROOM LOCKED")
        elif newly and first and self.floor >= 1:
            fm = floor_mod(self.floor)
            self.show_banner("FLOOR %d · %s" % (self.floor, fm["name"]))
            self.toast_txt = fm["note"]
            self.toast_t = 150
        elif newly and r.kind == "hub":
            self.show_banner("THE CROSSROADS - ALL PATHS MEET HERE")
        elif newly and r.kind == "treasure":
            self.show_banner("TREASURE ROOM")
        elif newly and r.kind == "fountain":
            self.show_banner("HEALING FOUNTAIN")
        elif newly and r.kind == "shop":
            self.show_banner("MERCHANT ROSTAM")
        _al = [x for x in (r.allys or []) if not x.get("dead")]
        if _al:
            self.show_banner("%s STOOD BY YOU" % _al[0]["name"].upper())

    def show_banner(self, s):
        self.banner = 110
        self.banner_txt = s

    def snap_camera(self):
        p = self.local_player()
        self.camx = clamp(p.x - LW / 2, 0, RPW - LW)
        self.camy = clamp(p.y - LH / 2, 0, RPH - LH)

    # ---- party
    def alive_players(self):
        return [p for p in self.players if p is not None and p.hp > 0]

    def nearest_player(self, x, y):
        alive = self.alive_players()
        best, bd = None, 1e18
        for p in alive:
            dd = (p.x - x) * (p.x - x) + (p.y - y) * (p.y - y)
            if dd < bd:
                best, bd = p, dd
        a_ = None
        ad = 1e9
        for aa in (self.room.allys if self.room else []) or []:
            if aa.get("dead") or aa.get("caged"):
                continue
            dd2 = (aa["x"] - x) * (aa["x"] - x) + (aa["y"] - y) * (aa["y"] - y)
            if dd2 < ad:
                a_, ad = aa, dd2
        if a_ is not None and ad < bd:
            best = _AllyTarget(a_)
        return best if best is not None else self.players[0]

    def local_player(self):
        if self.mode == "client":
            for p in self.players:
                if p is not None and p.pid == self.my_pid:
                    return p
        return self.players[0]

    def add_player(self, name, pid):
        while len(self.players) <= pid:
            self.players.append(None)
        p = Player(str(name)[:16] or ("P%d" % pid))
        p.pid = pid
        q = self.local_player()
        p.x, p.y = q.x + 14, q.y
        self.players[pid] = p
        self.burst(p.x, p.y, (120, 255, 180), 16, 2.0, 20, 2, 0)
        sfx("pickup")
        return p

    def remove_player(self, pid):
        for i in range(1, len(self.players)):
            p = self.players[i]
            if p is not None and p.pid == pid:
                self.players[i] = None
                self.remote_state.pop(pid, None)
                self.remote_prev.pop(pid, None)
                return p.name
        return None

    # ---- helpers
    def mult(self):
        return min(4.0, 1 + self.combo * 0.1)

    def add_combo(self):
        self.combo += 1
        self.combo_t = 170
        self.best_combo = max(self.best_combo, self.combo)

    def burst(self, x, y, col, n=10, spd=2.0, life=28, size=2, grav=0.05):
        for _ in range(n):
            a = random.uniform(0, 6.283)
            v = random.uniform(0.3, 1) * spd
            self.parts.append([x, y, math.cos(a) * v, math.sin(a) * v, life * random.uniform(0.6, 1), life, col,
                               max(1, int(size * random.uniform(0.6, 1.3))), grav])

    def float_text(self, x, y, s, col):
        self.texts.append([x, y, s, 42, col])

    def bolt(self, x1, y1, x2, y2, col, th=1):
        pts = [(x1, y1)]
        n = 6
        for i in range(1, n):
            k = i / n
            pts.append((x1 + (x2 - x1) * k + random.randint(-4, 4), y1 + (y2 - y1) * k + random.randint(-4, 4)))
        pts.append((x2, y2))
        self.fx.append(dict(t="bolt", pts=pts, life=8, max=8, col=col, th=th))

    def fire_bullet(self, x, y, ang, spd, dmg, owner, col, r=2, life=60, pierce=0, kind="bolt", **extra):
        b = dict(x=x, y=y, vx=math.cos(ang) * spd, vy=math.sin(ang) * spd, ang=ang, dmg=dmg, owner=owner, col=col,
                 r=r, life=life, pierce=pierce, kind=kind, hit=set())
        b.update(extra)
        self.bullets.append(b)

    def enemy_shot(self, e, ang, spd, dmg, col=(255, 90, 150), r=2):
        spd *= 1 + 0.04 * (self.floor - 1)
        self.fire_bullet(e.x + math.cos(ang) * 6, e.y + math.sin(ang) * 6, ang, spd, dmg * e.dscale, "e", col, r, 220, 0, "orb")

    def enemy_soul(self, e, ang, dmg):
        spd = 1.45 * (1 + 0.04 * (self.floor - 1))
        self.fire_bullet(e.x + math.cos(ang) * 5, e.y + math.sin(ang) * 5, ang, spd, dmg * e.dscale, "e",
                         (185, 130, 255), 3, 300, 0, "soul", homing=True)

    def enemy_arc(self, e, ang, dmg):
        sp = 1.9 * (1 + 0.04 * (self.floor - 1))
        self.fire_bullet(e.x + math.cos(ang) * 8, e.y + math.sin(ang) * 8, ang, sp, dmg * e.dscale, "e",
                         (170, 235, 90), 3, 120, 0, "acid",
                         vx=sp * math.cos(ang) * 0.8, vy=-2.0, g=0.095)

    def enemy_meteor(self, e, tx_, ty_):
        ang = math.atan2(ty_ - e.y, tx_ - e.x)
        d_ = max(24.0, math.hypot(tx_ - e.x, ty_ - e.y))
        sp = 1.5 * (1 + 0.04 * (self.floor - 1))
        self.fire_bullet(e.x + math.cos(ang) * 6, e.y + math.sin(ang) * 6, ang, sp, 14 * e.dscale, "e",
                         (255, 180, 90), 5, int(d_ / sp) + 30, 0, "meteor")

    def enemy_lance(self, e, ang, dmg):
        sp = 3.4 * (1 + 0.04 * (self.floor - 1))
        self.fire_bullet(e.x + math.cos(ang) * 9, e.y + math.sin(ang) * 9, ang, sp, dmg * e.dscale, "e",
                         (150, 235, 255), 3, 240, 0, "lance")

    def acid_splash(self, x, y):
        self.burst(x, y, (150, 230, 90), 10, 1.8, 22, 2, -0.02)
        self.fx.append(dict(t="toxin", x=x, y=y, r=24, life=320, max=320, col=(110, 220, 90)))
        sfx("boom")

    def gas_state(self, tx, ty):
        off = ((tx * 73856093) ^ (ty * 19349663) ^ self.room.seed) & 0xFFFF
        ph = (self.t + off) % 240
        if ph >= 220:
            return 2, (ph - 220) / 20
        if ph >= 196:
            return 1, (ph - 196) / 24
        return 0, 0.0

    def update_gas(self):
        r = self.room
        if r.has_gas:
            for (tx, ty) in r.gas:
                ph, _ = self.gas_state(tx, ty)
                if ph == 2:
                    cx_, cy_ = tx * T + 8, ty * T + 8
                    for q in self.players:
                        if q is None or q.hp <= 0 or q.inv > 0:
                            continue
                        if math.hypot(q.x - cx_, q.y - cy_) < 24:
                            q.hurt(self, 9, cx_, cy_)
                            self.burst(q.x, q.y, (255, 200, 90), 8, 1.8, 20, 2, 0.02)
                    for e in r.enemies:
                        if not e.dead and e.kind != "boss" and math.hypot(e.x - cx_, e.y - cy_) < 20 and e.inv_t <= 0:
                            e.hurt(self, 5)
                            e.inv_t = 24
        for f_ in self.fx:
            if f_["t"] != "toxin" or f_["life"] % 30:
                continue
            for q in self.players:
                if q is None or q.hp <= 0 or q.inv > 0:
                    continue
                if math.hypot(q.x - f_["x"], q.y - f_["y"]) < f_["r"]:
                    q.hurt(self, 3, f_["x"], f_["y"])

    def clear_enemy_bullets(self, x, y, r):
        for b in self.bullets:
            if b["owner"] == "e" and math.hypot(b["x"] - x, b["y"] - y) < r:
                b["life"] = 0
                self.burst(b["x"], b["y"], b["col"], 3, 1.2, 12, 1, 0)

    def aim_assist(self, x, y, aim):
        best, ba = None, 0.0
        for e in self.room.enemies:
            if e.dead or e.spawn_t > 0 or (e.kind == "wraith" and e.state == "phase"):
                continue
            a = math.atan2(e.y - y, e.x - x)
            d = abs(angdiff(a, aim))
            dist = math.hypot(e.x - x, e.y - y)
            if d < 0.35 and dist < 160 and (best is None or d < best) and self.room.los(x, y, e.x, e.y):
                best, ba = d, a
        return ba if best is not None else aim

    def melee(self, p, a, reach, half, dmg, kb, stun):
        hit = 0
        self.fx.append(dict(t="slash", x=p.x, y=p.y, a=a, reach=reach, half=half, life=8, max=8, col=FORMS[p.form]["accent"]))
        for e in self.room.enemies:
            if e.dead or e.spawn_t > 0:
                continue
            ea = math.atan2(e.y - p.y, e.x - p.x)
            if math.hypot(e.x - p.x, e.y - p.y) < reach + e.rad and abs(angdiff(ea, a)) < half:
                e.hurt(self, dmg, ea, kb, stun)
                hit += 1
        for b in self.bullets:
            if b["owner"] == "e" and math.hypot(b["x"] - p.x, b["y"] - p.y) < reach + 4 and abs(angdiff(math.atan2(b["y"] - p.y, b["x"] - p.x), a)) < half:
                b["life"] = 0
                self.score += 5
                self.burst(b["x"], b["y"], (255, 200, 120), 3, 1.2, 12, 1, 0)
        for ty in range(max(0, int((p.y - reach) // T)), min(RH, int((p.y + reach) // T) + 1)):
            for tx in range(max(0, int((p.x - reach) // T)), min(RW, int((p.x + reach) // T) + 1)):
                if self.room.t[ty][tx] == T_CRATE:
                    ea = math.atan2(ty * T + 8 - p.y, tx * T + 8 - p.x)
                    if math.hypot(tx * T + 8 - p.x, ty * T + 8 - p.y) < reach + 8 and abs(angdiff(ea, a)) < half:
                        self.room.hit_crate(self, tx, ty, dmg)
        if hit:
            self.shake = max(self.shake, 4)
        return hit

    def zap(self, p, a, dm):
        hx, hy = p.x + math.cos(a) * 8, p.y + math.sin(a) * 8
        cands = [e for e in self.room.enemies if not e.dead and e.spawn_t <= 0
                 and math.hypot(e.x - p.x, e.y - p.y) < 130 and abs(angdiff(math.atan2(e.y - p.y, e.x - p.x), a)) < 0.45
                 and self.room.los(p.x, p.y, e.x, e.y)]
        if not cands:
            self.bolt(hx, hy, hx + math.cos(a) * 55, hy + math.sin(a) * 55, (255, 255, 120))
            return
        cur = min(cands, key=lambda e: math.hypot(e.x - p.x, e.y - p.y))
        px, py = hx, hy
        used = []
        dmg = 18 * dm
        for _ in range(4):
            self.bolt(px, py, cur.x, cur.y, (255, 255, 120))
            cur.hurt(self, dmg, math.atan2(cur.y - py, cur.x - px), 1.5, 8)
            used.append(cur)
            dmg *= 0.75
            px, py = cur.x, cur.y
            nxt = [e for e in self.room.enemies if not e.dead and e not in used and e.spawn_t <= 0
                   and math.hypot(e.x - px, e.y - py) < 58]
            if not nxt:
                break
            cur = min(nxt, key=lambda e: math.hypot(e.x - px, e.y - py))

    def player_explode(self, x, y, r, dmg):
        self.fx.append(dict(t="ring", x=x, y=y, r=3, maxr=r, life=12, max=12, col=(255, 160, 60)))
        self.fx.append(dict(t="flash", x=x, y=y, r=r * 0.6, life=6, max=6, col=(255, 220, 140)))
        self.burst(x, y, (255, 170, 60), 22, 2.8, 30, 2, 0.02)
        self.burst(x, y, (80, 70, 80), 8, 1.6, 34, 3, 0.04)
        self.room.decal(x, y, r * 0.45)
        self.shake = max(self.shake, 5)
        sfx("boom")
        for e in self.room.enemies:
            if not e.dead and e.spawn_t <= 0:
                d = math.hypot(e.x - x, e.y - y)
                if d < r + e.rad:
                    e.hurt(self, dmg * (1.0 if d < r * 0.5 else 0.65), math.atan2(e.y - y, e.x - x), 3.0, 18)
        for ty in range(max(0, int((y - r) // T)), min(RH, int((y + r) // T) + 1)):
            for tx in range(max(0, int((x - r) // T)), min(RW, int((x + r) // T) + 1)):
                if self.room.t[ty][tx] == T_CRATE and math.hypot(tx * T + 8 - x, ty * T + 8 - y) < r + 6:
                    self.room.hit_crate(self, tx, ty, dmg)

    def explode(self, x, y, r, dmg):
        self.fx.append(dict(t="ring", x=x, y=y, r=3, maxr=r, life=12, max=12, col=(255, 140, 50)))
        self.fx.append(dict(t="flash", x=x, y=y, r=r * 0.6, life=6, max=6, col=(255, 220, 140)))
        self.burst(x, y, (255, 170, 60), 24, 2.8, 30, 2, 0.02)
        self.burst(x, y, (80, 70, 80), 10, 1.6, 36, 3, 0.04)
        self.room.decal(x, y, r * 0.5)
        self.shake = max(self.shake, 7)
        sfx("boom")
        for q in self.alive_players():
            if math.hypot(q.x - x, q.y - y) < r + 3:
                q.hurt(self, dmg, x, y)

    def drop_buff(self, x, y):
        name = random.choice(list(BUFFS))
        self.room.pickups.append(dict(x=x, y=y, vx=0, vy=0, kind="buff", buff=name, life=1000))

    def drop_loot(self, x, y, coins=2, small=False, elite=False):
        r = self.room
        for _ in range(coins):
            a = random.uniform(0, 6.28)
            r.pickups.append(dict(x=x, y=y, vx=math.cos(a) * random.uniform(0.5, 1.8), vy=math.sin(a) * random.uniform(0.5, 1.8),
                                  kind="coin", life=1200))
        roll = random.random()
        if not small and (roll < 0.12 or (elite and roll < 0.6)):
            r.pickups.append(dict(x=x, y=y, vx=1, vy=0.5, kind="hp", life=1200))
        elif not small and roll < 0.30:
            r.pickups.append(dict(x=x, y=y, vx=-1, vy=0.5, kind="en", life=1200))
        if not small and roll < 0.40:
            r.pickups.append(dict(x=x, y=y, vx=0, vy=-0.4, kind=random.choice(["ally", "pet", "relic"]), life=1500))
        if elite:
            self.drop_buff(x, y)
            r.pickups.append(dict(x=x, y=y, vx=0.7, vy=-0.4, kind=random.choice(["ally", "pet"]), life=1500))
            r.pickups.append(dict(x=x, y=y, vx=-0.7, vy=-0.4, kind="relic", life=1500))

    # ---- rooms flow
    def queue_spawn(self, kind, x, y, delay, elite):
        self.room.spawnq.append([x, y, kind, delay, elite])

    def make_wave(self, idx):
        f = self.floor
        if f in FLOOR_POOLS:
            pool = list(FLOOR_POOLS[f])
        else:
            pool = [("grunt", 3), ("gunner", 3), ("swarmer", 2)]
            if f >= 2:
                pool += [("stalker", 2), ("boomer", 2), ("bomber", 2)]
            if f >= 3:
                pool += [("aegis", 2), ("spire", 1), ("sniper", 2)]
            if f >= 4:
                pool += [("mender", 2), ("brute", 2)]
            if f >= 5:
                pool += [("spitter", 2)]
            if f >= 6:
                pool += [("wraith", 2), ("spitter", 1)]
            if f >= 7:
                pool += [("warden", 2)]
            if f >= 10:
                pool += [("hex", 2)]
            if f >= 11:
                pool += [("gargoyle", 2)]
            if f >= 12:
                pool += [("shocker", 2), ("stinger", 2)]
            if f >= 14:
                pool += [("golem", 2), ("shocker", 1)]
        mod = floor_mod(f)
        pool = pool + list(mod["pool"])
        budget = (6 + f * 3 + idx * 1.8 + random.randint(0, 2)) * mod.get("budget", 1.0)
        kinds = []
        guard = 0
        while budget > 0.9 and len(kinds) < 16 and guard < 80:
            guard += 1
            opts = [(k, w) for (k, w) in pool if ETYPES[k]["cost"] <= budget]
            if not opts:
                break
            tot = sum(w for _, w in opts)
            r = random.uniform(0, tot)
            for k, w in opts:
                r -= w
                if r <= 0:
                    kinds.extend(["swarmer"] * 3 if k == "swarmer" else [k])
                    budget -= ETYPES[k]["cost"]
                    break
        return kinds

    def pick_spawn_pos(self, avoid):
        room = self.room
        ps = [q for q in self.players if q is not None]
        tiles = room.free_tiles()
        random.shuffle(tiles)
        for lim in (95, 60, 0):
            for (x, y) in tiles[:80]:
                px, py = x * T + 8, y * T + 8
                if any(math.hypot(px - q.x, py - q.y) < lim for q in ps):
                    continue
                if any(math.hypot(px - ax, py - ay) < 18 for ax, ay in avoid):
                    continue
                return px, py
        return CX * T + 8, CY * T + 8

    def start_wave(self):
        r = self.room
        r.wave += 1
        r.state = "fight"
        for a in (r.allys or []):
            if not a.get("dead") and not a.get("caged"):
                a["fights"] += 1
        for q in self.players:
            if q is not None and q.pet:
                q.pet["fights"] += 1
        used = []
        if r.kind in ("boss", "elite"):
            mini = r.kind == "elite"
            var = self.boss_variant
            b = BOSSES[var]
            e = Enemy("boss", CX * T + 8, CY * T + 8 - 40, self.floor, mini=mini, variant=var)
            r.enemies.append(e)
            e.spawn_t = 26
            self.show_banner(b["name"])
            if mini:
                for i in range(3):
                    x_, y_ = self.pick_spawn_pos(used)
                    used.append((x_, y_))
                    self.queue_spawn(random.choice(["grunt", "gunner", "stalker"]), x_, y_, 30 + i * 25, True)
            kinds = []
        else:
            kinds = self.make_wave(r.wave - 1)
            self.show_banner("WAVE %d / %d" % (r.wave, r.waves_total))
        for i, k in enumerate(kinds):
            x, y = self.pick_spawn_pos(used)
            used.append((x, y))
            elite = k != "swarmer" and random.random() < min(0.3, 0.04 * self.floor + 0.02 * r.wave)
            self.queue_spawn(k, x, y, 20 + i * 9, elite)

    def clear_room(self):
        r = self.room
        r.state = "done"
        r.set_doors(True)
        sfx("door")
        self.score += 250 * self.floor
        ap = self.alive_players()
        p0 = ap[0] if ap else self.player
        self.float_text(p0.x, p0.y - 22, "ROOM CLEARED", (255, 240, 130))
        if r.kind == "combat":
            self.drop_loot(CX * T + 8, CY * T + 8, coins=random.randint(6, 10), small=False)
        for q in ap:
            if q.pet:
                q.pet["fights"] = q.pet.get("fights", 0) + 1
        for a in (r.allys or []):
            if not a.get("dead") and not a.get("caged"):
                a["fights"] = a.get("fights", 0) + 1

    def boss_defeated(self, boss):
        r = self.room
        for e in r.enemies:
            if e is not boss and not e.dead:
                e.die(self, silent=True)
        r.spawnq = []
        self.clear_enemy_bullets(0, 0, 9999)
        r.portal = [CX * T + 8, CY * T + 8]
        self.boss_kills += 1
        if boss.mini:
            self.score += 1000 * self.floor
            self.drop_loot(boss.x, boss.y, coins=12, small=False, elite=True)
        else:
            self.score += 2000 * self.floor
            self.drop_loot(boss.x, boss.y, coins=22, small=False, elite=True)
        self.show_banner(boss.name + " DEFEATED")

    def spawn_enemy(self, kind, x, y, elite):
        e = Enemy(kind, x, y, self.floor, elite)
        self.room.enemies.append(e)
        self.fx.append(dict(t="ring", x=x, y=y, r=2, maxr=14, life=12, max=12, col=(255, 255, 255)))

    def floor_complete(self):
        self.upgrades = random.sample(UPGRADES, 3)
        self.after_choose = "next"
        self.state = "choose"

    def give_upgrade(self, name):
        for p in (self.alive_players() or [self.player]):
            if name == "VITALITY":
                p.max_hp += 30
                p.hp = min(p.max_hp, p.hp + 40)
            elif name == "POWER":
                p.dmg_mult += 0.2
            elif name == "FORGE":
                p.forge = getattr(p, "forge", 0) + 1
            elif name == "MORPH CORE":
                p.max_energy += 30
                p.energy = p.max_energy
            elif name == "EFFICIENCY":
                p.drain *= 0.75
                p.regen *= 1.3
            elif name == "AGILITY":
                p.speed_mult += 0.12
            elif name == "ARMOR":
                p.max_shield += 25
                p.shield = p.max_shield
                p.guard *= 0.9
            elif name == "LEECH":
                p.leech += 3
            elif name == "RAPID FIRE":
                p.fire_mult *= 0.85
            elif name == "PIERCING":
                p.pierce += 1
            elif name == "CRITICAL":
                p.crit += 0.12
            elif name == "MAGNET":
                p.magnet = getattr(p, "magnet", 0) + 1

    def apply_upgrade(self, i):
        if self.state != "choose":
            return
        name = self.upgrades[i][0]
        self.give_upgrade(name)
        p = self.local_player()
        self.float_text(p.x, p.y - 22, name + "!", self.upgrades[i][2])
        self.state = "play"
        if self.training:
            self.train_upgrade = 1
            self.after_choose = "none"
            return
        if self.after_choose == "next":
            if self.floor >= WIN_FLOOR:
                self.state = "victory"
            else:
                self._advance_next_floor()
        self.after_choose = "none"

    def _advance_next_floor(self):
        cleared = floor_mod(self.floor)
        rw = cleared.get("reward")
        self.floor += 1
        for q in self.players:
            if q is not None:
                q.hp = min(q.max_hp, q.hp + q.max_hp * 0.3)
                q.shield = q.max_shield
        p = self.local_player()
        bonus = 250 + 90 * self.floor
        if rw == "relic":
            p.max_hp += 12
            p.hp = p.max_hp
            bonus += 150
        elif rw == "power":
            p.dmg_mult += 0.15
            bonus += 100
        elif rw == "coins":
            bonus += 400
        else:
            p.hp = p.max_hp
        self.floor_seed = random.randrange(1 << 30)
        self.gen_floor()
        self.score += bonus
        self.show_banner("FLOOR %d CLEARED · %s + %d" % (self.floor - 1, (rw or "BONUS").upper(), bonus))
        self.burst(CX * T + 8, CY * T + 8, (255, 220, 120), 26, 3.2, 42, 2, -0.01)
        if self.mode == "solo":
            self.save_game(auto=True)
        self.state = "play"

    def on_player_death(self, p):
        if len(self.alive_players()):
            self.toast_txt = p.name.upper() + " FELL - RETURNS NEXT ROOM"
            self.toast_t = 200
            return
        self.game_over()

    def game_over(self):
        self.state = "over"
        self.burst(self.player.x, self.player.y, (255, 200, 100), 40, 3.0, 40, 2)
        sfx("boom")
        if self.score > self.hi:
            self.hi = int(self.score)
            try:
                with open(HI_FILE, "w") as fh:
                    fh.write(str(self.hi))
            except Exception:
                pass

    # ---- npcs and shop
    TIPS = [
        "Welcome, Shayan! Hold the arrow keys to aim and fire at the same time.",
        "Roll with SHIFT to dodge bullets. A roll even lets you cross lava safely!",
        "Press 1-5 to morph. Alien forms drain energy, but hit much harder.",
        "Press TAB to switch weapons while you are in your Shayan form.",
        "Coins are useful now! Find the merchant Rostam and spend them.",
        "Open the pause menu and press S (or press F5) to save your game.",
        "Boss and elite rooms lock their doors. Clear every wave to open them.",
        "Frozen enemies take extra damage. GLACIA loves to shatter things.",
        "Snipers glow before they shoot. Roll right when the line turns red!",
        "Treasure chests hide new weapons. Look for the golden room.",
    ]

    def near_npc(self):
        n = self.room.npc
        if not n:
            return None
        for p in self.alive_players():
            if math.hypot(p.x - n["x"], p.y - n["y"]) < 28:
                return n
        return None

    def interact(self):
        # caged ally? (free after clearing the room, or buy with coins before)
        caged = [a for a in (self.room.allys or []) if a.get("caged") and not a.get("dead")]
        if caged:
            p0 = (self.alive_players() or [self.player])[0]
            near, nd = None, 1e9
            for a in caged:
                d = math.hypot(p0.x - a["x"], p0.y - a["y"])
                if d < nd:
                    near, nd = a, d
            if near is not None and nd < 32:
                cleared = self.room.state == "done"
                price = near.get("price", 0)
                if cleared:
                    self._free_caged_ally(near)
                    return
                if price > 0:
                    total = sum(q.coins for q in self.players if q is not None)
                    if total < price:
                        self.dialog = dict(name="CAGE", text="CLEAR THE ROOM, OR BUY FOR %d COINS" % price, t=110)
                        return
                    for q in self.players:
                        if price <= 0:
                            break
                        if q is not None and q.coins > 0:
                            take = min(q.coins, price)
                            q.coins -= take
                            price -= take
                    sfx("pickup")
                    self._free_caged_ally(near)
                    return
                self.dialog = dict(name="CAGE", text="CLEAR THE ROOM TO UNLOCK IT", t=110)
                return
        n = self.near_npc()
        if not n:
            return
        sfx("talk")
        if n["kind"] == "guide":
            tip = self.TIPS[self.tip_i % len(self.TIPS)]
            self.tip_i += 1
            self.dialog = dict(name=n["name"], text=tip, t=420)
        else:
            if self.room.shop is None:
                self.room.shop = self.make_shop()
            self.shop_msg = "Welcome, Shayan! What do you need today?"
            self.state = "shop"

    def make_shop(self):
        owned = set()
        for q in (self.alive_players() or [self.player]):
            owned.update(q.weapons)
        sc = 1 + 0.12 * (self.floor - 1)
        items = [
            dict(kind="hp", name="MEDKIT", desc="Heal 50% of your max HP", price=int(25 * sc), sold=False, data=None),
            dict(kind="en", name="ENERGY CELL", desc="Refill your morph energy", price=int(20 * sc), sold=False, data=None),
        ]
        unowned = [w for w in range(len(WEAPONS)) if w not in owned]
        if unowned:
            w = random.choice(unowned)
            items.append(dict(kind="weapon", name=WEAPONS[w]["name"], desc=WEAPONS[w]["desc"],
                              price=int(55 * sc), sold=False, data=w))
        else:
            items.append(dict(kind="shield", name="SHIELD CORE", desc="+20 max shield", price=int(45 * sc), sold=False, data=None))
        u = random.choice(UPGRADES)
        items.append(dict(kind="upgrade", name=u[0], desc=u[1], price=int(60 * sc), sold=False, data=u))
        return items

    def buy(self, i):
        shop = self.room.shop or []
        if i >= len(shop):
            return
        it = shop[i]
        ps = self.alive_players() or [self.player]
        if it["sold"]:
            self.shop_msg = "That one is sold out."
            return
        if self.coins < it["price"]:
            self.shop_msg = "Not enough coins, friend."
            sfx("block")
            return
        self.coins -= it["price"]
        it["sold"] = True
        k = it["kind"]
        if k == "hp":
            for q in ps:
                q.hp = min(q.max_hp, q.hp + q.max_hp * 0.5)
        elif k == "en":
            for q in ps:
                q.energy = q.max_energy
        elif k == "weapon":
            for q in ps:
                q.add_weapon(self, it["data"])
        elif k == "shield":
            for q in ps:
                q.max_shield += 20
                q.shield = q.max_shield
        elif k == "upgrade":
            self.give_upgrade(it["data"][0])
            self.float_text(ps[0].x, ps[0].y - 22, it["data"][0] + "!", it["data"][2])
        self.shop_msg = "Pleasure doing business!"
        sfx("buy")

    # ---- save / load
    def room_payload(self):
        r = self.room
        p = self.player
        rms = {}
        for kk, rm in self.rooms.items():
            if rm.visited or rm.state != "idle":
                rms["%d,%d" % (kk[0], kk[1])] = [rm.state, rm.wave, rm.waves_total, 1 if rm.visited else 0]
        return dict(v=2, room=[r.gx, r.gy],
                    vis=[[a, b] for a, b in (kk for kk, rm in self.rooms.items() if rm.visited)],
                    rms=rms,
                    crate=[[a, b, c] for (a, b), c in r.crate_hp.items()],
                    chest=r.chest, fountain=r.fountain, portal=r.portal,
                    npc=dict(r.npc) if r.npc else None,
                    shop=r.shop,
                    spawnq=[list(s) for s in r.spawnq],
                    enemies=[self.net_enemy(e) for e in r.enemies],
                    pk=[dict(x=round(k["x"], 1), y=round(k["y"], 1), vx=round(k["vx"], 2),
                             vy=round(k["vy"], 2), kn=k["kind"], lf=k["life"], bf=k.get("buff")) for k in r.pickups],
                    ally=[dict(a) for a in (r.allys or [])] if r.allys else None,
                    mount=dict(r.mount) if r.mount else None,
                    px=round(p.x, 1), py=round(p.y, 1), pform=p.form,
                    hi=self.hi)

    def snapshot(self):
        p = self.player
        base = dict(version=1, hero="Shayan", floor=self.floor, floor_seed=self.floor_seed, score=int(self.score),
                    coins=self.coins, kills=self.kills, boss_kills=self.boss_kills, best_combo=self.best_combo,
                    player=dict(max_hp=p.max_hp, hp=p.hp, max_shield=p.max_shield, shield=p.shield,
                                max_energy=p.max_energy, energy=p.energy, regen=p.regen, drain=p.drain,
                                dmg_mult=p.dmg_mult, speed_mult=p.speed_mult, guard=p.guard, leech=p.leech,
                                fire_mult=p.fire_mult, pierce=p.pierce, crit=p.crit, magnet=getattr(p, "magnet", 0),
                                forge=getattr(p, "forge", 0), buff=getattr(p, "buff"), buff_t=getattr(p, "buff_t", 0),
                                weapons=list(p.weapons), weapon=p.weapon,
                                relics=list(p.relics), relic=int(p.relic),
                                pet=dict(p.pet) if p.pet else None))
        if self.state in ("play", "pause", "shop"):
            base.update(self.room_payload())
        return base

    def save_game(self, auto=False, quiet=False):
        if self.training:
            return False
        try:
            data = self.snapshot()
            tmp = SAVE_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2)
            os.replace(tmp, SAVE_FILE)
            self.save_info = dict(floor=data["floor"], score=data["score"])
            if not quiet:
                self.toast_txt = "AUTOSAVED" if auto else "GAME SAVED"
                self.toast_t = 120
            return True
        except Exception:
            if not quiet:
                self.toast_txt = "SAVE FAILED"
                self.toast_t = 120
            return False

    def save_on_exit(self):
        if self.state in ("play", "pause", "shop") and self.mode == "solo":
            self.save_game(quiet=True)

    def read_save_info(self):
        try:
            with open(SAVE_FILE, encoding="utf-8") as fh:
                d = json.load(fh)
            return dict(floor=int(d["floor"]), score=int(d["score"]))
        except Exception:
            return None

    def _restore_rooms(self, d):
        seen = set(tuple(v) for v in d.get("vis", []))
        for kk, rm in self.rooms.items():
            rm.visited = kk in seen
        for key, entry in d.get("rms", {}).items():
            gx, gy = (int(x) for x in key.split(","))
            rm = self.rooms.get((gx, gy))
            if rm is None:
                continue
            st, wave, wt, vis = entry[0], int(entry[1]), int(entry[2]), bool(entry[3])
            if st in ("idle", "intro", "fight", "done"):
                rm.state, rm.wave, rm.waves_total, rm.visited = st, wave, wt, vis
                if st in ("intro", "fight"):
                    rm.set_doors(False)
                elif st == "done":
                    rm.set_doors(True)
                rm.timer = 55 if st == "intro" else 0
        r = self.rooms.get(tuple(d["room"]))
        if r is None:
            r = self.rooms[(0, 0)]
        self.room = r
        if r.bg is None:
            r.bake(self.theme)
        r.crate_hp = {(a, b): c for a, b, c in d.get("crate", [])}
        r.chest, r.fountain, r.portal = d.get("chest"), d.get("fountain"), d.get("portal")
        r.npc = d.get("npc")
        r.shop = d.get("shop")
        ma = d.get("ally")
        r.allys = []
        items = ma if isinstance(ma, list) else ([ma] if ma else [])
        for ma in items:
            base_ally = self._make_ally(ma.get("home_x", ma.get("x", CX * T + 40)), ma.get("home_y", ma.get("y", CY * T + 40)))
            for kk in ("type", "name", "hp", "max_hp", "x", "y", "home_x", "home_y",
                       "aim", "cd", "anim", "fights", "dead", "fire", "cd0", "dmg", "spd", "ranged", "caged", "price"):
                if kk in ma:
                    base_ally[kk] = ma[kk]
            r.allys.append(base_ally)
        mm = d.get("mount")
        if mm:
            r.mount = self._mount_obj(mm.get("x", CX * T + 8), mm.get("y", CY * T + 8))
            r.mount.update(mm)
        r.spawnq = [list(s) for s in d.get("spawnq", [])]
        r.enemies = [self.client_enemy(e) for e in d.get("enemies", [])]
        r.pickups = [dict(x=a["x"], y=a["y"], vx=a["vx"], vy=a["vy"], kind=a["kn"], life=a["lf"], buff=a.get("bf")) for a in d.get("pk", [])]
        p = self.player
        p.x, p.y = float(d.get("px", CX * T + 8)), float(d.get("py", CY * T + 8))
        p.vx = p.vy = p.kx = p.ky = 0
        p.form = int(d.get("pform", 0))
        self.hi = int(d.get("hi", self.hi))
        self.snap_camera()

    def load_game(self):
        try:
            with open(SAVE_FILE, encoding="utf-8") as fh:
                d = json.load(fh)
            pd = d["player"]
            floor = max(1, int(d["floor"]))
            seed = int(d["floor_seed"])
            vals = {}
            for key, cast in (("max_hp", int), ("max_shield", int), ("max_energy", int), ("regen", float),
                              ("drain", float), ("dmg_mult", float), ("speed_mult", float), ("guard", float),
                              ("leech", int), ("fire_mult", float), ("pierce", int), ("crit", float),
                              ("magnet", int), ("forge", int)):
                vals[key] = cast(pd.get(key, 0))
            vals["buff"] = pd.get("buff")
            vals["buff_t"] = int(pd.get("buff_t", 0))
            hp, shield, energy = float(pd["hp"]), float(pd["shield"]), float(pd["energy"])
            weapons = [int(w) for w in pd["weapons"] if 0 <= int(w) < len(WEAPONS)] or [0]
            weapon = int(pd["weapon"])
            if weapon not in weapons:
                weapon = weapons[0]
            score, coins = int(d["score"]), int(d["coins"])
            kills, bosses, bestc = int(d["kills"]), int(d["boss_kills"]), int(d["best_combo"])
        except Exception:
            self.menu_msg = "No valid save file found"
            self.save_info = None
            return False
        self.reset()
        self.floor, self.floor_seed = floor, seed
        self.score, self.coins, self.kills, self.boss_kills, self.best_combo = score, coins, kills, bosses, bestc
        p = self.player
        for key, v in vals.items():
            setattr(p, key, v)
        p.hp = clamp(hp, 1, p.max_hp)
        p.shield = clamp(shield, 0, p.max_shield)
        p.energy = clamp(energy, 0, p.max_energy)
        p.weapons, p.weapon = weapons, weapon
        p.relics = [int(r) for r in pd.get("relics", []) if 0 <= int(r) < len(RELICS)]
        p.relic = int(pd.get("relic", -1)) if p.relics else -1
        if p.relic >= 0 and p.relic not in p.relics:
            p.relic = p.relics[0] if p.relics else -1
        if p.relic >= 0:
            p._relic_stat(p.relic, True)
        pt = pd.get("pet")
        if pt:
            p.pet = self._make_pet(float(pt.get("x", p.x)), float(pt.get("y", p.y)))
            for kk in ("hp", "max_hp", "pounces", "fights", "dead", "pow"):
                if kk in pt:
                    p.pet[kk] = pt[kk]
        self.gen_floor()
        if d.get("v") == 2:
            self._restore_rooms(d)
            self.show_banner("RESUMED  -  FLOOR %d" % floor)
        self.menu_msg = ""
        self.state = "play"
        self.toast_txt = "GAME LOADED  -  FLOOR %d" % floor
        self.toast_t = 150
        return True

    # ---- events
    def start_game(self):
        party = [(q.name, q.pid) for q in self.players if q is not None]
        self.reset()
        for nm, pid in party[1:]:
            self.add_player(nm, pid)
        self.state = "play"

    def start_training(self):
        self.mode = "solo"
        self.coop = False
        self.host = None
        self.client = None
        self.reset()
        self.training = True
        self.train_step = 0
        self.train_fired = self.train_rolled = self.train_morphed = self.train_special = 0
        self.train_killed = 0
        self.train_dummy_gone = False
        self.train_respawn = 0
        self.train_shop = self.train_upgrade = self.train_pause = self.train_help = 0
        self.train_ally = self.train_pet = self.train_mount = self.train_relic = 0
        self._make_training_floor()
        self.state = "play"
        self.help = False
        p = self.player
        self.train_x0, self.train_y0 = p.x, p.y
        self.show_banner("TRAINING - " + TRAIN_STEPS[0][1])

    def _make_training_floor(self):
        self.floor = 1
        self.theme = THEMES[13]
        r = Room(0, 0, "combat", 424242, [])
        r.decorate(1)
        r.visited = True
        r.state = "done"
        r.wave = 0
        r.waves_total = 0
        self.rooms = {(0, 0): r}
        self.room = r
        self.ambient = []
        self.enter_room(None, first=True)
        r.enemies = []
        r.state = "done"
        r.npc = dict(kind="merchant", name="Rostam", x=22 * T + 8, y=12 * T + 8)
        r.chest = [7 * T + 8, 5 * T + 8, False]
        r.mount = self._mount_obj(24 * T + 8, 13 * T + 8)
        r.allys = [self._make_ally(16 * T + 8, 13 * T + 8, {"name": "INFERNO"})]
        p = self.player
        p.pet = self._make_pet(p.x, p.y + 14)
        p.relics = [0, 1, 2]
        p.relic = 0
        p._relic_stat(0, True)
        self._spawn_dummy()

    def _spawn_dummy(self):
        e = Enemy("dummy", int(CX * T + 70), int(CY * T - 6), 1)
        e.hp = e.max_hp = 90
        e.spawn_t = 0
        e.is_dummy = True
        self.room.enemies.append(e)
        self.burst(e.x, e.y, (150, 230, 255), 10, 1.4, 20, 2, 0.02)

    def _train_tick(self):
        p = self.player
        r = self.room
        if p.hp < 25:
            p.hp = 25
            p.shield = max(p.shield, p.max_shield * 0.4)
        if p.fire_cd > 0:
            self.train_fired = 1
        if p.roll > 0:
            self.train_rolled = 1
        if p.form != 0:
            self.train_morphed = 1
        if p.sp_cd > 0:
            self.train_special = 1
        if self.state == "shop":
            self.train_shop = 1
        if self.state == "pause":
            self.train_pause = 1
        if self.help:
            self.train_help = 1
        if any(e.is_dummy for e in r.enemies):
            self.train_dummy_gone = False
        else:
            if not self.train_dummy_gone:
                self.train_dummy_gone = True
                self.train_killed = 1
                self.float_text(p.x, p.y - 20, "TARGET DOWN!", (255, 230, 120))
            self.train_respawn -= 1
            if self.train_respawn <= 0:
                self._spawn_dummy()
                self.train_respawn = 120
        sid = TRAIN_STEPS[self.train_step][0]
        ok = {
            "MOVE": math.hypot(p.x - self.train_x0, p.y - self.train_y0) > 26,
            "FIRE": self.train_fired,
            "ROLL": self.train_rolled,
            "MORPH": self.train_morphed,
            "SPECIAL": self.train_special,
            "KILL": self.train_killed,
            "SHOP": self.train_shop,
            "UPGRADE": self.train_upgrade,
            "ALLY": any((a.get("shots", 0) >= 1 and not a.get("dead")) for a in (r.allys or [])),
            "PET": p.pet and p.pet.get("pounces", 0) >= 1,
            "MOUNT": r.mount and r.mount.get("boarded_once", False),
            "RELIC": self.train_relic,
            "GUIDE": self.train_help,
            "PAUSE": self.train_pause,
        }.get(sid, False)
        if ok and self.train_step < len(TRAIN_STEPS) - 1:
            self.train_step += 1
            nxt = TRAIN_STEPS[self.train_step]
            self.show_banner("TRAINING COMPLETE!" if nxt[0] == "DONE" else ("NOW: " + nxt[1]))

    def _train_ack(self):
        sid = TRAIN_STEPS[self.train_step][0]
        if sid == "CHEATSHEET" and self.train_step < len(TRAIN_STEPS) - 1:
            self.train_step += 1
            self.show_banner("TRAINING COMPLETE!" if TRAIN_STEPS[self.train_step][0] == "DONE"
                             else ("NOW: " + TRAIN_STEPS[self.train_step][1]))

    def _exit_training(self):
        self.training = False
        self.help = False
        self.reset()
        self.state = "menu"

    def key_action(self, p, k, ks):
        if k == pygame.K_x:
            p.special(self)
        elif k in (pygame.K_SPACE, pygame.K_LSHIFT, pygame.K_RSHIFT):
            p.start_roll(self, ks)
        elif k in (pygame.K_1, pygame.K_2, pygame.K_3, pygame.K_4, pygame.K_5):
            p.transform(self, k - pygame.K_1 + 1)
        elif k == pygame.K_q:
            p.revert(self)
        elif k == pygame.K_e:
            p.transform(self, p.form % 5 + 1)
        elif k in (pygame.K_TAB, pygame.K_b):
            p.next_weapon(self)
        elif k == pygame.K_f:
            self.interact()
        elif k == pygame.K_g:
            self.toggle_mount(p)
            if self.training and p.mounted is not None:
                self.train_mount = 1
        elif k == pygame.K_v:
            p.cycle_relic(self)
            if self.training:
                self.train_relic = 1

    def adjust_volume(self, delta):
        global VOL
        set_volume(VOL + delta)
        self.toast_txt = "SOUND %d%%" % int(round(VOL * 100))
        self.toast_t = 60

    def remote_keydown(self, i, k, ks):
        p = self.players[i]
        if self.state == "choose" and k in (pygame.K_1, pygame.K_2, pygame.K_3):
            self.apply_upgrade(k - pygame.K_1)
        elif self.state == "shop" and k in (pygame.K_1, pygame.K_2, pygame.K_3, pygame.K_4):
            self.buy(k - pygame.K_1)
        elif self.state == "play":
            self.key_action(p, k, ks)

    def event(self, ev):
        if ev.type == pygame.KEYDOWN:
            self.pressed.add(ev.key)
            k = ev.key
            if self.state == "menu":
                if self.cont_ask:
                    if k in (pygame.K_RETURN, pygame.K_SPACE):
                        self.cont_ask = False
                        self.load_game()
                    elif k == pygame.K_n:
                        self.cont_ask = False
                        self.start_game()
                    elif k == pygame.K_BACKSPACE:
                        self.cont_ask = False
                elif k in (pygame.K_RETURN, pygame.K_SPACE):
                    if self.mode == "solo" and self.read_save_info() is not None:
                        self.save_info = self.read_save_info()
                        self.cont_ask = True
                    else:
                        self.start_game()
                elif k == pygame.K_c:
                    if self.mode == "solo":
                        self.start_training()
                    else:
                        self.menu_msg = "TRAINING IS SOLO ONLY"
                elif k == pygame.K_h:
                    self.start_host()
                elif k == pygame.K_j:
                    self.start_join()
                elif k in (pygame.K_EQUALS, pygame.K_PLUS):
                    self.adjust_volume(0.1)
                elif k == pygame.K_MINUS:
                    self.adjust_volume(-0.1)
                elif k == pygame.K_ESCAPE:
                    pygame.quit()
                    sys.exit()
            elif self.state == "play":
                if self.mode == "client":
                    if k == pygame.K_ESCAPE:
                        self.leave_client()
                    return
                p = self.player
                if self.training:
                    if k == pygame.K_ESCAPE:
                        self._exit_training()
                    elif k == pygame.K_t:
                        self.training = False
                        self.start_game()
                    elif k == pygame.K_r:
                        self.start_training()
                    elif k == pygame.K_p:
                        self.state = "pause"
                    elif k == pygame.K_k:
                        self.help = not self.help
                    elif k == pygame.K_RETURN:
                        self._train_ack()
                    else:
                        self.key_action(p, k, KState(self.pressed))
                elif k in (pygame.K_ESCAPE, pygame.K_p):
                    self.state = "pause"
                elif k == pygame.K_F5:
                    if self.mode == "solo":
                        self.save_game()
                elif k == pygame.K_e:
                    if self.mode == "solo":
                        self.save_game()
                    self.state = "menu"
                elif k == pygame.K_k:
                    self.help = not self.help
                else:
                    self.key_action(p, k, KState(self.pressed))
            elif self.state == "pause":
                if self.mode == "client":
                    return
                if k in (pygame.K_ESCAPE, pygame.K_p):
                    self.state = "play"
                elif k in (pygame.K_s, pygame.K_F5):
                    if self.mode == "solo":
                        self.save_game()
                elif k == pygame.K_m:
                    if self.mode == "solo":
                        self.save_game()
                    self.state = "menu"
                elif k in (pygame.K_EQUALS, pygame.K_PLUS):
                    self.adjust_volume(0.1)
                elif k == pygame.K_MINUS:
                    self.adjust_volume(-0.1)
            elif self.state == "shop":
                if self.mode == "client":
                    return
                if k in (pygame.K_ESCAPE, pygame.K_f):
                    self.state = "play"
                elif k in (pygame.K_1, pygame.K_2, pygame.K_3, pygame.K_4):
                    self.buy(k - pygame.K_1)
            elif self.state == "choose":
                if self.mode == "client":
                    return
                if k in (pygame.K_1, pygame.K_2, pygame.K_3):
                    self.apply_upgrade(k - pygame.K_1)
            elif self.state == "over":
                if self.mode == "client":
                    if k == pygame.K_ESCAPE:
                        self.leave_client()
                    return
                if k in (pygame.K_RETURN, pygame.K_SPACE):
                    self.start_game()
                elif k == pygame.K_c:
                    if self.mode == "solo":
                        self.load_game()
                elif k == pygame.K_ESCAPE:
                    self.state = "menu"
            elif self.state == "victory":
                if self.mode == "client":
                    if k == pygame.K_ESCAPE:
                        self.leave_client()
                    return
                if k in (pygame.K_RETURN, pygame.K_SPACE):
                    self.start_game()
                elif k == pygame.K_c:
                    self._advance_next_floor()
                elif k in (pygame.K_m, pygame.K_ESCAPE):
                    if self.mode == "solo":
                        self.save_game()
                    self.state = "menu"
            elif self.state == "join":
                if k == pygame.K_ESCAPE:
                    self.state = "menu"
                elif k == pygame.K_TAB:
                    self.jf = (self.jf + 1) % 2
                elif k == pygame.K_BACKSPACE:
                    self._join_set(self._join_cur()[:-1])
                elif k == pygame.K_RETURN:
                    self.join_connect()
                else:
                    u = getattr(ev, "unicode", None)
                    if u and u.isprintable():
                        self._join_set(self._join_cur() + u, 48)
        elif ev.type == pygame.KEYUP:
            self.pressed.discard(ev.key)
        elif ev.type == pygame.ACTIVEEVENT:
            if ev.gain:
                kp = pygame.key.get_pressed()
                self.pressed = set(k for k in NET_KEYS if kp[k])
            else:
                self.pressed.clear()
        elif ev.type == pygame.MOUSEBUTTONDOWN and ev.button == 1:
            if self.state == "play":
                p = self.local_player()
                if p is not None and p.form == 0:
                    dw, dh = window.get_size()
                    mx = ev.pos[0] * SW // max(1, dw)
                    my = ev.pos[1] * SH // max(1, dh)
                    for idx, r in _weapon_slots(p):
                        if r.collidepoint(mx, my):
                            if self.mode == "client":
                                p.weapon = idx
                                p.wswitch = 14
                                self.client.send({"t": "swep", "i": idx})
                            else:
                                p.select_weapon(self, idx)
                            break
        elif ev.type == pygame.USEREVENT + 7:
            j = getattr(ev, "j", None)
            if j == "ok":
                self.state = "client"
                self.world_ready = False
                self.toast_txt = "CONNECTED"
                self.toast_t = 120
            elif j == "hostok":
                self.host_pending = False
                self.host = ev.h
                self.coop = True
                self.mode = "host"
                self.host_room_code = ev.room
                self.start_game()
                self.toast_txt = "ROOM CREATED - SHARE CODE %s" % ev.room.upper()
                self.toast_t = 400
            else:
                self.host_pending = False
                self.state = getattr(ev, "back", "join")
                self.jmsg = getattr(ev, "m", None) or "CONNECTION FAILED"
                if self.state == "menu":
                    self.menu_msg = self.jmsg

    # ---- online multiplayer (PHP hub relay)
    def start_host(self):
        if self.mode == "host":
            self.start_game()
            return
        self.host_room_code = "".join(random.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(6))
        self.host_pending = True
        self.jmsg = ""
        self.state = "joining"
        threading.Thread(target=self._do_host, args=(self.host_room_code,), daemon=True).start()

    def _do_host(self, room):
        h = Host("Shayan")
        try:
            h.start(room, timeout=25.0)
        except Exception as exc:
            pygame.event.post(pygame.event.Event(
                pygame.USEREVENT + 7, j="fail", back="menu",
                m=("ONLINE HOST FAILED: %s" % str(exc))[:150]))
            return
        pygame.event.post(pygame.event.Event(pygame.USEREVENT + 7, j="hostok", h=h, room=room))

    def start_join(self):
        self.mode = "solo"
        self.state = "join"
        self.jf = 0
        self.jaddr = ""
        self.jroom = ""
        self.jname = "P%d" % random.randint(2, 99)
        self.jmsg = ""
        self.host_pending = False
        self.net_last_keys = None

    def _join_cur(self):
        return (self.jaddr, self.jname)[self.jf]

    def _join_set(self, val, maxlen=48):
        val = val[:maxlen]
        if self.jf == 0:
            self.jaddr = val
        else:
            self.jname = val

    def join_connect(self):
        room = self.jaddr.strip().lower()
        name = self.jname.strip() or "Player"
        if not room:
            self.jmsg = "ENTER THE ROOM CODE"
            return
        self.jmsg = ""
        self.state = "joining"
        threading.Thread(target=self._do_join, args=(room, name), daemon=True).start()

    def _do_join(self, room, name):
        c = Client()
        try:
            c.connect(room, name, timeout=30.0)
        except Exception as exc:
            pygame.event.post(pygame.event.Event(
                pygame.USEREVENT + 7, j="fail", back="join",
                m=("JOIN FAILED: %s" % str(exc))[:150]))
            return
        self.client = c
        self.jname = name
        self.mode = "client"
        self.my_pid = c.pid
        self.seq = 0
        pygame.event.post(pygame.event.Event(pygame.USEREVENT + 7, j="ok"))

    def leave_client(self):
        if self.client:
            self.client.close()
        self.client = None
        self.mode = "solo"
        self.world_ready = False
        self.players = [Player()]
        self.player = self.players[0]
        self.player.pet = self._make_pet(self.player.x, self.player.y + 14)
        self.remote_state = {}
        self.remote_prev = {}
        self.state = "menu"
        self.menu_msg = "LEFT THE SESSION"

    def host_event(self, pid, msg):
        t = msg.get("t")
        if t == "joined":
            p = self.add_player(msg.get("name", "P%d" % pid), pid)
            # Late-join: spawn near host, brief invuln, full HP/energy so they can orient
            host_p = self.player
            p.x = host_p.x + random.uniform(-20, 20)
            p.y = host_p.y + random.uniform(-16, 16)
            p.inv = 90
            p.hp = p.max_hp
            p.shield = p.max_shield
            p.energy = p.max_energy
            self.toast_txt = p.name.upper() + " JOINED"
            self.toast_t = 180
            # Full world + live state so late joiner sees current floor, morphs, upgrades, etc.
            self.host.broadcast(self.net_setup(), only=pid)
            self.host.broadcast(self.net_state(), only=pid)
            self.host.broadcast({"t": "toast", "txt": self.toast_txt, "dur": 150})
        elif t == "left":
            name = self.remove_player(pid)
            self.toast_txt = (name or "A PLAYER") + " LEFT"
            self.toast_t = 150
            self.host.broadcast({"t": "toast", "txt": self.toast_txt, "dur": 120})
        elif t == "input":
            ks = KState(msg.get("keys", []))
            prev = self.remote_prev.get(pid)
            base = prev.k if prev is not None else set()
            for k in sorted(ks.k - base):
                if pid < len(self.players) and self.players[pid] is not None:
                    self.remote_keydown(pid, k, ks)
            self.remote_prev[pid] = ks
            self.remote_state[pid] = ks
        elif t == "toast":
            self.toast_txt = msg.get("txt", "")
            self.toast_t = msg.get("dur", 120)
        elif t == "swep":
            if pid < len(self.players) and self.players[pid] is not None:
                self.players[pid].select_weapon(self, int(msg.get("i", 0)))

    def net_tick(self, keys):
        if self.mode == "host" and self.host:
            for pid, msg in self.host.poll():
                self.host_event(pid, msg)
            key = (self.floor, self.room.gx, self.room.gy)
            if key != self.net_key:
                self.host.broadcast(self.net_setup())
                self.net_key = key
            if self.t % 15 == 0:
                self.host.broadcast(self.net_state())
        elif self.mode == "client" and self.client:
            for msg in self.client.poll():
                self.client_msg(msg)
            if not self.client.connected:
                self.leave_client()
                return
            if self.client.connected:
                self.seq += 1
                keys_list = [k for k in NET_KEYS if keys[k]]
                if keys_list != self.net_last_keys or self.seq % 20 == 0:
                    self.net_last_keys = keys_list
                    self.client.send(dict(t="input", keys=keys_list, seq=self.seq))

    def net_enemy(self, e):
        return dict(k=e.kind, x=round(e.x, 1), y=round(e.y, 1), hp=round(e.hp, 1), m=e.max_hp,
                    s=e.state, s2=e.st, f=round(e.face, 2), l=round(e.lock, 2), fl=e.flash,
                    fr=e.frozen, b=e.burn, sp=e.spawn_t, bx=e.block_fx, sh=e.shots,
                    v=e.variant, el=1 if e.elite else 0, mn=1 if e.mini else 0,
                    tt=e.t, nm=e.name, ph=e.phase, sv=e.strafe, dz=1 if e.dead else 0,
                    bs=getattr(e, "bstyle", 0), cd=getattr(e, "cdmg", 0),
                    pn=getattr(e, "pounce", 0), pc=getattr(e, "pcd", 0), bk=getattr(e, "bink", 0))

    def client_enemy(self, d):
        e = Enemy(d["k"], d["x"], d["y"], self.floor, bool(d["el"]), bool(d["mn"]), d["v"])
        e.hp, e.max_hp, e.state, e.st = d["hp"], d["m"], d["s"], d["s2"]
        e.face, e.lock, e.flash, e.frozen, e.burn = d["f"], d["l"], d["fl"], d["fr"], d["b"]
        e.block_fx, e.shots, e.t, e.phase, e.strafe, e.dead = d["bx"], d["sh"], d["tt"], d["ph"], d["sv"], bool(d["dz"])
        e.spawn_t = d["sp"]
        e.name = d["nm"]
        if e.kind == "boss":
            e.bstyle = d.get("bs") or "wander"
            e.cdmg = d.get("cd") or 20
            e.pounce = d.get("pn", 0)
            e.pcd = d.get("pc", 0)
            e.bink = d.get("bk") or random.randint(50, 95)
            if e.name is None:
                e.name = "OVERLORD"
        return e

    def net_player(self, q):
        return dict(pid=q.pid, nm=q.name, x=round(q.x, 1), y=round(q.y, 1), hp=round(q.hp, 1),
                    mhp=q.max_hp, sh=round(q.shield, 1), msh=q.max_shield, en=round(q.energy, 1),
                    men=q.max_energy, form=q.form, wp=q.weapon, wps=list(q.weapons),
                    aim=round(q.aim, 2), mv=1 if q.moving else 0, an=q.anim % 120,
                    roll=q.roll, dash=q.dash, inv=q.inv, fl=q.flash, spc=q.sp_cd,
                    rcd=q.roll_cd, rcm=q.roll_cd_max,
                    # extra stats so clients see correct morph speed / damage / upgrades
                    dmg=round(q.dmg_mult, 3), spd=round(q.speed_mult, 3),
                    grd=round(q.guard, 3), prc=q.pierce, crt=round(q.crit, 3),
                    fmul=round(q.fire_mult, 3), lch=q.leech, mag=getattr(q, "magnet", 0),
                    fg=getattr(q, "forge", 0), bf=q.buff, bft=int(q.buff_t),
                    trail=[(round(a, 1), round(b, 1)) for a, b in q.trail])

    def net_bullet(self, b):
        return dict(x=round(b["x"], 1), y=round(b["y"], 1), vx=round(b["vx"], 2), vy=round(b["vy"], 2),
                    a=round(b["ang"], 2), d=b["dmg"], o=b["owner"], c=b["col"], r=b["r"],
                    lf=b["life"], pc=b["pierce"], k=b["kind"], cr=1 if b.get("crit") else 0,
                    bn=1 if b.get("burn") else 0, fz=b.get("freeze", 0))

    def net_setup(self):
        r = self.room
        return dict(t="setup", floor=self.floor, seed=self.floor_seed, room=[r.gx, r.gy],
                    rs=r.state, wave=r.wave, wt=r.waves_total,
                    vis=[[a, b] for a, b in (kk for kk, rm in self.rooms.items() if rm.visited)],
                    crate=[[a, b, c] for (a, b), c in r.crate_hp.items()],
                    chest=r.chest, fountain=r.fountain, portal=r.portal,
                    npc=dict(r.npc) if r.npc else None,
                    shop=r.shop,
                    spawnq=[list(s) for s in r.spawnq],
                    enemies=[self.net_enemy(e) for e in r.enemies],
                    hi=self.hi)

    def net_state(self):
        r = self.room
        return dict(t="state", st=self.state, rm=[r.gx, r.gy], rt=r.state, wave=r.wave,
                    en=[self.net_enemy(e) for e in r.enemies],
                    sp=[list(s) for s in r.spawnq],
                    pk=[dict(x=round(k["x"], 1), y=round(k["y"], 1), vx=round(k["vx"], 2),
                             vy=round(k["vy"], 2), kn=k["kind"], lf=k["life"], bf=k.get("buff")) for k in r.pickups],
                    pl=[self.net_player(q) for q in self.players if q is not None],
                    bl=[self.net_bullet(b) for b in self.bullets],
                    parts=[[p[0], p[1], p[2], p[3], p[4], p[5], tuple(p[6]), p[7], p[8]] for p in self.parts[-60:]],
                    fx=[dict(f) for f in self.fx[-24:]],
                    texts=[[a[0], a[1], a[2], a[3], tuple(a[4])] for a in self.texts[-30:]],
                    score=int(self.score), coins=self.coins, kills=self.kills,
                    combo=self.combo, ct=self.combo_t, best=self.best_combo,
                    banner=self.banner, bt=self.banner_txt,
                    toast=self.toast_txt, toast_t=self.toast_t,
                    dialog=self.dialog,
                    camx=round(self.camx, 1), camy=round(self.camy, 1),
                    shake=self.shake, fl=self.flash, fd=self.fade,
                    up=self.upgrades, ac=self.after_choose, hi=self.hi, tt=self.t)

    def client_msg(self, msg):
        t = msg.get("t")
        if t == "welcome":
            self.my_pid = msg.get("id", 0)
        elif t == "setup":
            self.client_setup(msg)
        elif t == "state":
            self.client_state(msg)
        elif t == "toast":
            self.toast_txt = msg.get("txt", "")
            self.toast_t = msg.get("dur", 120)
        elif t == "bye":
            self.world_ready = False
            self.toast_txt = "HOST DISCONNECTED"
            self.toast_t = 180

    def client_setup(self, d):
        self.floor, self.floor_seed = d["floor"], d["seed"]
        self.hi = d["hi"]
        self.gen_floor()
        seen = set(tuple(v) for v in d["vis"])
        for kk, rm in self.rooms.items():
            rm.visited = kk in seen
        r = self.rooms[d["room"][0], d["room"][1]]
        self.room = r
        if r.bg is None:
            r.bake(self.theme)
        r.state, r.wave, r.waves_total = d["rs"], d["wave"], d["wt"]
        if d["rs"] in ("intro", "fight"):
            r.set_doors(False)
        elif d["rs"] == "done":
            r.set_doors(True)
        r.crate_hp = {(a, b): c for a, b, c in d["crate"]}
        r.chest, r.fountain, r.portal = d["chest"], d["fountain"], d["portal"]
        r.npc = d["npc"]
        r.shop = d["shop"]
        r.spawnq = [list(s) for s in d["spawnq"]]
        r.enemies = [self.client_enemy(e) for e in d["enemies"]]
        self.world_ready = True
        self.state = "play"

    def _client_player(self, pid, nm):
        while len(self.players) <= pid:
            self.players.append(None)
        q = self.players[pid]
        if q is None or getattr(q, "pid", -1) != pid:
            q = Player(nm)
            q.pid = pid
            self.players[pid] = q
        else:
            q.name = nm
        return q

    def client_state(self, d):
        if not self.world_ready:
            return
        pids = set()
        for a in d["pl"]:
            pids.add(a["pid"])
            q = self._client_player(a["pid"], a["nm"])
            q.x, q.y, q.hp, q.max_hp = a["x"], a["y"], a["hp"], a["mhp"]
            q.shield, q.max_shield, q.energy, q.max_energy = a["sh"], a["msh"], a["en"], a["men"]
            q.form, q.weapon, q.weapons = a["form"], a["wp"], a["wps"]
            q.aim, q.moving, q.anim = a["aim"], bool(a["mv"]), a["an"]
            q.roll, q.dash, q.inv, q.flash = a["roll"], a["dash"], a["inv"], a["fl"]
            q.sp_cd, q.roll_cd, q.roll_cd_max = a["spc"], a["rcd"], a["rcm"]
            # apply upgrade / morph-related stats so UI & visuals stay consistent
            if "dmg" in a:
                q.dmg_mult = a["dmg"]
            if "spd" in a:
                q.speed_mult = a["spd"]
            if "grd" in a:
                q.guard = a["grd"]
            if "prc" in a:
                q.pierce = a["prc"]
            if "crt" in a:
                q.crit = a["crt"]
            if "fmul" in a:
                q.fire_mult = a["fmul"]
            if "lch" in a:
                q.leech = a["lch"]
            if "mag" in a:
                q.magnet = a["mag"]
            if "fg" in a:
                q.forge, q.buff, q.buff_t = a.get("fg", 0), a.get("bf"), a.get("bft", 0)
            q.trail = [tuple(t) for t in a["trail"]]
        for i in range(1, len(self.players)):
            p = self.players[i]
            if p is not None and p.pid not in pids:
                self.players[i] = None
        self.t = d["tt"]
        self.state = d["st"]
        r = self.rooms[d["rm"][0], d["rm"][1]]
        if r is not self.room:
            self.room = r
            if r.bg is None:
                r.bake(self.theme)
        r.state, r.wave, r.waves_total = d["rt"], d["wave"], d.get("wt", r.waves_total)
        r.set_doors(d["rt"] in ("idle", "done"))
        r.spawnq = [list(s) for s in d["sp"]]
        r.enemies = [self.client_enemy(e) for e in d["en"]]
        r.pickups = [dict(x=a["x"], y=a["y"], vx=a["vx"], vy=a["vy"], kind=a["kn"], life=a["lf"], buff=a.get("bf")) for a in d["pk"]]
        self.bullets = [dict(x=a["x"], y=a["y"], vx=a["vx"], vy=a["vy"], ang=a["a"], dmg=a["d"],
                             owner=a["o"], col=tuple(a["c"]), r=a["r"], life=a["lf"], pierce=a["pc"],
                             kind=a["k"], crit=bool(a["cr"]), burn=bool(a["bn"]), freeze=a["fz"], hit=set())
                       for a in d["bl"]]
        self.parts = [p for p in d["parts"]]
        self.fx = [dict(f, col=tuple(f["col"])) if "col" in f else dict(f) for f in d["fx"]]
        self.texts = [[a[0], a[1], a[2], a[3], tuple(a[4])] for a in d["texts"]]
        self.score, self.coins, self.kills = d["score"], d["coins"], d["kills"]
        self.combo, self.combo_t, self.best_combo = d["combo"], d["ct"], d["best"]
        self.banner, self.banner_txt = d["banner"], d["bt"]
        self.toast_txt, self.toast_t = d["toast"], d["toast_t"]
        self.dialog = d["dialog"]
        self.camx, self.camy = d["camx"], d["camy"]
        self.shake, self.flash, self.fade = d["shake"], d["fl"], d["fd"]
        self.upgrades, self.after_choose, self.hi = d["up"], d["ac"], d["hi"]

    # ---- update
    def update(self, keys):
        self.t += 1
        if self.flash > 0:
            self.flash -= 1
        if self.shake > 0:
            self.shake = max(0, self.shake - 1)
        if self.fade > 0:
            self.fade -= 1
        if self.toast_t > 0:
            self.toast_t -= 1
        for p in self.parts:
            p[0] += p[2]
            p[1] += p[3]
            p[3] += p[8]
            p[2] *= 0.97
            p[4] -= 1
        self.parts = [p for p in self.parts if p[4] > 0]
        for a_ in self.ambient:
            a_[0] += a_[2]
            a_[1] += a_[3]
            a_[4] += 0.03
            if a_[0] < 0:
                a_[0] += RPW
            elif a_[0] > RPW:
                a_[0] -= RPW
            if a_[1] < 0:
                a_[1] += RPH
            elif a_[1] > RPH:
                a_[1] -= RPH
        for t_ in self.texts:
            t_[1] -= 0.35
            t_[3] -= 1
        self.texts = [t_ for t_ in self.texts if t_[3] > 0]
        for f_ in self.fx:
            f_["life"] -= 1
        self.fx = [f_ for f_ in self.fx if f_["life"] > 0]
        p = self.player
        r = self.room
        if self.banner > 0:
            self.banner -= 1
        if self.dialog:
            self.dialog["t"] -= 1
            if self.dialog["t"] <= 0:
                self.dialog = None
        if self.combo_t > 0:
            self.combo_t -= 1
            if self.combo_t == 0:
                self.combo = 0
        if self.mode == "client":
            return
        if self.training:
            self._train_tick()
        if self.state != "play":
            return
        if self.help:
            return
        if self.hitstop > 0:
            self.hitstop -= 1
            return
        if p.hp > 0:
            p.update(self, keys)
        for i in range(1, len(self.players)):
            q = self.players[i]
            if q is None or q.hp <= 0:
                continue
            ks = self.remote_state.get(q.pid)
            if ks is None:
                continue
            q.update(self, ks)
        if self.room is not r:
            return
        # spawn queue / waves
        for sp in r.spawnq:
            sp[3] -= 1
        for sp in [s for s in r.spawnq if s[3] <= 0]:
            r.spawnq.remove(sp)
            self.spawn_enemy(sp[2], sp[0], sp[1], sp[4])
        if r.state == "intro":
            r.timer -= 1
            if r.timer <= 0:
                self.start_wave()
        elif r.state == "fight":
            if not [e for e in r.enemies if not e.dead] and not r.spawnq:
                if r.wave < r.waves_total:
                    self.start_wave()
                else:
                    self.clear_room()
        for e in r.enemies:
            if not e.dead:
                e.update(self)
        r.enemies = [e for e in r.enemies if not e.dead]
        self.update_bullets()
        self.update_gas()
        if self.state != "play":
            return
        self.update_pickups()
        self.update_companions()
        self.update_room_allies()
        # chest / fountain / portal
        if r.chest and not r.chest[2]:
            q = self.nearest_player(r.chest[0], r.chest[1])
            if math.hypot(q.x - r.chest[0], q.y - r.chest[1]) < 14:
                r.chest[2] = True
                self.burst(r.chest[0], r.chest[1], (255, 220, 90), 24, 2.4, 34, 2)
                sfx("pickup")
                locked = [w for w in range(len(WEAPONS)) if w not in q.weapons]
                if locked:
                    q.add_weapon(self, random.choice(locked))
                    self.toast_txt = "NEW WEAPON: " + WEAPONS[q.weapon]["name"] + "  (TAB to switch)"
                    self.toast_t = 180
                self.upgrades = random.sample(UPGRADES, 3)
                self.after_choose = "none"
                self.state = "choose"
                return
        if r.fountain and not r.fountain[2]:
            for q in self.alive_players():
                if math.hypot(q.x - r.fountain[0], q.y - r.fountain[1]) < 16:
                    q.hp = min(q.max_hp, q.hp + q.max_hp * 0.6)
                    q.energy = q.max_energy
                    q.shield = q.max_shield
                    self.burst(r.fountain[0], r.fountain[1], (120, 220, 255), 30, 2.4, 40, 2)
                    self.float_text(q.x, q.y - 20, "RESTORED!", (120, 230, 255))
                    sfx("pickup")
                    r.fountain[2] = True
                    break
        if r.portal and any(math.hypot(q.x - r.portal[0], q.y - r.portal[1]) < 12 for q in self.alive_players()):
            r.portal = None
            sfx("morph")
            self.floor_complete()
            return
        lp = self.local_player()
        tx = clamp(lp.x - LW / 2 + math.cos(lp.aim) * 14, 0, RPW - LW)
        ty = clamp(lp.y - LH / 2 + math.sin(lp.aim) * 10, 0, RPH - LH)
        self.camx += (tx - self.camx) * 0.1
        self.camy += (ty - self.camy) * 0.1

    def update_bullets(self):
        room = self.room
        for b in self.bullets:
            b["x"] += b["vx"]
            b["y"] += b["vy"]
            b["life"] -= 1
            if b["kind"] == "acid" and b.get("g"):
                b["vy"] += b["g"]
            elif b["kind"] == "soul":
                alive = self.alive_players()
                if alive:
                    tgt = min(alive, key=lambda p: (p.x - b["x"]) ** 2 + (p.y - b["y"]) ** 2)
                    ta = math.atan2(tgt.y - b["y"], tgt.x - b["x"])
                    b["ang"] += clamp(angdiff(ta, b["ang"]), -0.035, 0.035)
                    sp_ = math.hypot(b["vx"], b["vy"])
                    b["vx"] = math.cos(b["ang"]) * sp_
                    b["vy"] = math.sin(b["ang"]) * sp_
            if b["life"] <= 0:
                if b["kind"] == "rocket" and not b.get("boom"):
                    b["boom"] = True
                    self.player_explode(b["x"], b["y"], 30, b["dmg"])
                if b["kind"] == "meteor" and not b.get("boom"):
                    b["boom"] = True
                    self.explode(b["x"], b["y"], 34, b["dmg"])
                if b["kind"] == "acid" and not b.get("splashed"):
                    b["splashed"] = True
                    self.acid_splash(b["x"], b["y"])
                continue
            kind = b["kind"]
            if self.t % 2 == 0:
                if kind == "flame":
                    self.parts.append([b["x"], b["y"], random.uniform(-0.2, 0.2), -0.3, 10, 10, (255, 150, 40), 2, 0])
                elif kind == "rocket":
                    self.parts.append([b["x"], b["y"], random.uniform(-0.2, 0.2), random.uniform(-0.2, 0.2), 16, 16, (150, 150, 160), 2, 0])
                elif kind == "meteor":
                    self.parts.append([b["x"], b["y"], random.uniform(-0.15, 0.15), random.uniform(-0.15, 0.15), 12, 12, (255, 150, 60), 2, 0])
                elif kind in ("blast", "ice"):
                    self.parts.append([b["x"], b["y"], 0, 0, 10, 10, b["col"], 2, 0])
            tx, ty = int(b["x"] // T), int(b["y"] // T)
            tile = room.tile_at(b["x"], b["y"])
            if tile in BLOCK_B:
                if b["kind"] == "acid" and not b.get("splashed"):
                    b["splashed"] = True
                    self.acid_splash(b["x"], b["y"])
                elif tile == T_CRATE and b["owner"] == "p":
                    room.hit_crate(self, tx, ty, b["dmg"])
                if kind == "rocket" and not b.get("boom"):
                    b["boom"] = True
                    self.player_explode(b["x"], b["y"], 30, b["dmg"])
                if kind == "meteor" and not b.get("boom"):
                    b["boom"] = True
                    self.explode(b["x"], b["y"], 34, b["dmg"])
                self.burst(b["x"], b["y"], b["col"], 3, 1.2, 12, 1, 0)
                b["life"] = 0
                continue
            if b["owner"] == "p":
                for e in room.enemies:
                    if e.dead or e.spawn_t > 0 or id(e) in b["hit"]:
                        continue
                    if math.hypot(e.x - b["x"], e.y - b["y"]) < b["r"] + e.rad:
                        b["hit"].add(id(e))
                        if kind == "rocket":
                            b["boom"] = True
                            self.player_explode(b["x"], b["y"], 30, b["dmg"])
                            b["life"] = 0
                            break
                        e.hurt(self, b["dmg"], b["ang"], 1.6 if kind != "flame" else 0.3, 6 if kind != "flame" else 0,
                               burn=b.get("burn", False), freeze=b.get("freeze", 0), crit=b.get("crit", False))
                        self.burst(b["x"], b["y"], b["col"], 4, 1.4, 14, 1, 0)
                        b["pierce"] -= 1
                        if b["pierce"] < 0:
                            b["life"] = 0
                            break
            else:
                consumed = False
                ahit = None
                for a_ in (room.allys or []):
                    if a_.get("dead") or a_.get("caged"):
                        continue
                    if math.hypot(a_["x"] - b["x"], a_["y"] - b["y"]) < b["r"] + 6:
                        a_["hp"] -= b["dmg"]
                        self.burst(b["x"], b["y"], ALLY_TYPES[a_["type"]]["glow"], 4, 1.3, 14, 1, 0)
                        ahit = a_
                        break
                if ahit is not None:
                    if b.get("pierce", 0) <= 0:
                        b["life"] = 0
                        consumed = True
                if not consumed:
                    for q in self.players:
                        if q is None or q.hp <= 0:
                            continue
                        if q.inv == 0 and q.roll <= 0 and q.dash <= 0 and math.hypot(q.x - b["x"], q.y - b["y"]) < b["r"] + 3.5:
                            q.hurt(self, b["dmg"], b["x"] - b["vx"], b["y"] - b["vy"])
                            b["life"] = 0
                            break
        self.bullets = [b for b in self.bullets if b["life"] > 0]

    def update_pickups(self):
        r = self.room
        alive = self.alive_players()
        for pk in r.pickups:
            pk["life"] -= 1
            pk["x"] += pk["vx"]
            pk["y"] += pk["vy"]
            pk["vx"] *= 0.9
            pk["vy"] *= 0.9
            if r.box_hits(pk["x"], pk["y"], 2, 2, False):
                pk["x"] -= pk["vx"] * 2
                pk["y"] -= pk["vy"] * 2
                pk["vx"] = pk["vy"] = 0
            if alive:
                p = min(alive, key=lambda q: (q.x - pk["x"]) ** 2 + (q.y - pk["y"]) ** 2)
                d = math.hypot(p.x - pk["x"], p.y - pk["y"])
                mag = 46 if pk["kind"] in ("coin", "buff", "ally", "pet", "relic") else 22
                pull = 2.2
                mg = getattr(p, "magnet", 0)
                if mg > 0:
                    mag += 55 + 15 * mg
                    pull = 2.2 + 0.6 * mg
                if d < mag:
                    a = math.atan2(p.y - pk["y"], p.x - pk["x"])
                    pk["x"] += math.cos(a) * pull
                    pk["y"] += math.sin(a) * pull
                if d < 7:
                    pk["life"] = 0
                    if pk["kind"] == "coin":
                        self.coins += 1
                        self.score += int(10 * self.mult())
                        sfx("pickup")
                    elif pk["kind"] == "hp":
                        p.hp = min(p.max_hp, p.hp + 20)
                        self.float_text(p.x, p.y - 14, "+HP", (100, 255, 130))
                        sfx("pickup")
                    elif pk["kind"] == "buff":
                        p.buff = pk["buff"] if pk["buff"] in BUFFS else "FRENZY"
                        p.buff_t = 1800
                        col = BUFFS[p.buff]["col"]
                        self.float_text(p.x, p.y - 14, p.buff + "!", col)
                        self.burst(p.x, p.y, col, 14, 1.6, 24, 2, -0.02)
                        sfx("pickup")
                    elif pk["kind"] == "ally":
                        p.gain_companion(self, "ally")
                    elif pk["kind"] == "pet":
                        p.gain_companion(self, "pet")
                    elif pk["kind"] == "relic":
                        p.gain_relic(self)
                    else:
                        p.energy = min(p.max_energy, p.energy + 35)
                        self.float_text(p.x, p.y - 14, "+ENERGY", (110, 210, 255))
                        sfx("pickup")
        r.pickups = [pk for pk in r.pickups if pk["life"] > 0]

    def mount_cannon(self, p):
        m = p.mounted
        if m is None:
            return
        if m["cd"] > 0:
            m["cd"] -= 1
            return
        tgt, best = None, 240
        for e in self.room.enemies:
            if e.dead or e.spawn_t > 0:
                continue
            dd = math.hypot(e.x - p.x, e.y - p.y)
            if dd < best:
                best, tgt = dd, e
        if tgt is None:
            return
        a = math.atan2(tgt.y - p.y, tgt.x - p.x)
        for da in (-0.16, 0.0, 0.16):
            ang = a + da
            self.fire_bullet(p.x + math.cos(ang) * 12, p.y + math.sin(ang) * 12, ang, 5.2, MOUNT["dmg"] * p.dmg_mult,
                             "p", (255, 180, 70), 4, 54, 3, "blast")
        m["cd"] = MOUNT["cd"]
        self.burst(p.x + math.cos(a) * 14, p.y + math.sin(a) * 14, (255, 190, 90), 3, 1.0, 16, 1, 0)
        self.shake = max(self.shake, 2)
        sfx("boom")

    def toggle_mount(self, p):
        m = self.room.mount
        if m is not None and p.mounted is m:
            m["boarded"] = False
            m["rider"] = None
            m["x"] = clamp(m["x"], 24, RPW - 24)
            m["y"] = clamp(m["y"], 24, RPH - 24)
            p.mounted = None
            p.kx, p.ky = 0, -1.6
            self.float_text(p.x, p.y - 18, "DISMOUNT", (200, 200, 230))
            sfx("block")
            return
        if m is not None and m.get("broken"):
            self.float_text(p.x, p.y - 18, "TANK BROKEN", (255, 120, 80))
            sfx("block")
            return
        if m is not None and not m["boarded"] and math.hypot(p.x - m["x"], p.y - m["y"]) < 30:
            m["boarded"] = True
            m["rider"] = p
            m["cd"] = 0
            m["boarded_once"] = True
            p.mounted = m
            self.float_text(p.x, p.y - 20, MOUNT["name"] + "!", (255, 190, 90))
            self.burst(p.x, p.y, (255, 190, 90), 18, 2.2, 30, 2, 0.01)
            sfx("morph")
            return
        self.float_text(p.x, p.y - 18, "NO MOUNT NEAR", (200, 200, 230))
        sfx("block")

    def break_mount(self, m, p):
        m["broken"] = True
        m["hp"] = 0
        m["boarded"] = False
        m["rider"] = None
        if p is not None and p.mounted is m:
            p.mounted = None
            p.kx, p.ky = 0, -1.4
        self.burst(m["x"], m["y"], (220, 150, 90), 20, 2.6, 30, 2, 0.02)
        self.float_text(m["x"], m["y"] - 20, MOUNT["name"] + " BROKE!", (255, 120, 80))
        sfx("explode")

    def update_companions(self):
        r = self.room
        for p in self.players:
            if p is None or p.hp <= 0:
                continue
            if p.mounted is not None and p.mounted is r.mount:
                r.mount["x"], r.mount["y"] = p.x, p.y
            pt = p.pet
            if pt and not pt.get("dead"):
                pt["anim"] += 1
                tgt, td = None, 1e9
                for e in r.enemies:
                    if e.dead or e.spawn_t > 0:
                        continue
                    dd = math.hypot(e.x - pt["x"], e.y - pt["y"])
                    if dd < td:
                        td, tgt = dd, e
                dx, dy = p.x - pt["x"], p.y - pt["y"]
                d = math.hypot(dx, dy)
                if pt["pounce"] > 0:
                    pt["pounce"] -= 1
                    if tgt:
                        ta = math.atan2(tgt.y - pt["y"], tgt.x - pt["x"])
                        pt["fx"] = 1 if math.cos(ta) >= 0 else -1
                        pt["x"] += math.cos(ta) * 4.6
                        pt["y"] += math.sin(ta) * 4.6
                        if pt["pounce"] == 0 and math.hypot(tgt.x - pt["x"], tgt.y - pt["y"]) < tgt.rad + 12:
                            tgt.hurt(self, 8.5 * p.dmg_mult * pt.get("pow", 1.0), ta, 3.0, 22)
                            self.burst(tgt.x, tgt.y, (150, 210, 255), 10, 1.6, 20, 2, 0)
                            pt["pounce_cd"] = 74
                            pt["pounces"] = pt.get("pounces", 0) + 1
                else:
                    pdx, pdy = pt["x"] - p.x, pt["y"] - p.y
                    pd = math.hypot(pdx, pdy)
                    if pd < 3:
                        otx, oty = p.x, p.y + 22
                    else:
                        otx, oty = p.x + pdx / pd * 22, p.y + pdy / pd * 22
                    adx, ady = otx - pt["x"], oty - pt["y"]
                    ad = math.hypot(adx, ady)
                    if ad > 0.5:
                        spd = 2.4 if ad > 48 else (1.7 if ad > 12 else 0.8)
                        pt["x"] += adx / ad * spd
                        pt["y"] += ady / ad * spd
                    pt["moving"] = 1 if ad > 0.5 else 0
                    if adx > 0.3:
                        pt["fx"] = 1
                    elif adx < -0.3:
                        pt["fx"] = -1
                    if pt.get("pounce_cd", 0) > 0:
                        pt["pounce_cd"] -= 1
                    if tgt and td < 170 and pt.get("pounce_cd", 0) <= 0:
                        pt["pounce"] = 12
                        sfx("punch")

    def update_room_allies(self):
        r = self.room
        for a in (r.allys or []):
            if a is None or a.get("dead") or a.get("caged"):
                continue
            self._update_ally(r, a)

    def _update_ally(self, r, a):
        a["anim"] += 1
        ox, oy = a["x"], a["y"]
        if a.get("swing", 0) > 0:
            a["swing"] -= 1
        spec = ALLY_TYPES[a["type"]]
        tgt, td = None, 1e9
        for e in r.enemies:
            if e.dead or e.spawn_t > 0:
                continue
            dd = math.hypot(e.x - a["x"], e.y - a["y"])
            if dd < td:
                td, tgt = dd, e
        p_ = self.local_player()
        if tgt:
            if a["ranged"]:
                if math.hypot(tgt.x - a["x"], tgt.y - a["y"]) > 150:
                    ma = math.atan2(tgt.y - a["y"], tgt.x - a["x"])
                    a["x"] += math.cos(ma) * a["spd"] * 0.5
                    a["y"] += math.sin(ma) * a["spd"] * 0.5
            else:
                ma = math.atan2(tgt.y - a["y"], tgt.x - a["x"])
                dd2 = math.hypot(tgt.x - a["x"], tgt.y - a["y"])
                boost = 1.6 if dd2 > 90 else (1.25 if dd2 > 45 else 1.0)
                a["x"] += math.cos(ma) * a["spd"] * boost
                a["y"] += math.sin(ma) * a["spd"] * boost
        else:
            fdx, fdy = p_.x - a["x"], p_.y - a["y"]
            fd = math.hypot(fdx, fdy)
            a["aim"] = math.atan2(fdy, fdx)
            gap = 40
            if fd > gap:
                a["x"] += fdx / fd * a["spd"]
                a["y"] += fdy / fd * a["spd"]
            elif fd > 0.1 and fd < gap * 0.5:
                a["x"] -= fdx / fd * a["spd"] * 0.4
                a["y"] -= fdy / fd * a["spd"] * 0.4
            pt_ = p_.pet
            if pt_ and not pt_.get("dead"):
                pdx, pdy = a["x"] - pt_["x"], a["y"] - pt_["y"]
                pd = math.hypot(pdx, pdy)
                if pd < 16:
                    ux, uy = (pdx / pd, pdy / pd) if pd > 0.1 else (0.0, 1.0)
                    a["x"] += ux * 1.2
                    a["y"] += uy * 1.2
        a["moving"] = 1 if math.hypot(a["x"] - ox, a["y"] - oy) > 0.4 else 0
        if a["cd"] > 0:
            a["cd"] -= 1
        if a.get("recoil", 0) > 0:
            a["recoil"] -= 1
        tdiff = math.atan2(math.sin(a["aim"] - a.get("turn", a["aim"])), math.cos(a["aim"] - a.get("turn", a["aim"])))
        tr = 0.36
        if abs(tdiff) < tr:
            a["turn"] = a["aim"]
        else:
            a["turn"] = a.get("turn", a["aim"]) + math.copysign(tr, tdiff)
        if tgt and td < 240:
            a["aim"] = math.atan2(tgt.y - a["y"], tgt.x - a["x"])
            if a["cd"] <= 0:
                if a["ranged"]:
                    st = FIRE_STYLES[a["fire"]]
                    mx_ = a["x"] + math.cos(a["aim"]) * 10
                    my_ = a["y"] + math.sin(a["aim"]) * 10
                    pierce = 1 if a["fire"] == "pierce" else 0
                    self.fire_bullet(mx_, my_, a["aim"], st["sp"], a["dmg"], "p", st["col"], st["w"], 50, pierce, st["kind"])
                    a["cd"] = a["cd0"]
                    a["shots"] = a.get("shots", 0) + 1
                    a["recoil"] = 8
                elif math.hypot(tgt.x - a["x"], tgt.y - a["y"]) < tgt.rad + 14:
                    tgt.hurt(self, a["dmg"], a["aim"], 3.0, 20)
                    self.burst(tgt.x, tgt.y, spec["glow"], 8, 1.6, 18, 2, 0)
                    a["cd"] = a["cd0"]
                    a["shots"] = a.get("shots", 0) + 1
                    a["swing"] = 12
        for e in r.enemies:
            if not e.dead and math.hypot(e.x - a["x"], e.y - a["y"]) < e.rad + 6:
                a["hp"] -= 2.0
        if a["fights"] >= ALLY_MAX_FIGHTS or a["hp"] <= 0:
            self.burst(a["x"], a["y"], spec["glow"], 18, 2.2, 30, 2, 0.02)
            self.float_text(a["x"], a["y"] - 16, a["name"] + " PERISHED", (200, 200, 230))
            a["dead"] = True

    def _mount_obj(self, x, y):
        return dict(x=x, y=y, home_x=x, home_y=y, boarded=False, rider=None, cd=0,
                    boarded_once=False, hp=MOUNT["max_hp"], broken=False)

    def _make_ally(self, x, y, theme=None):
        tname = (theme or self.theme)["name"]
        key = THEME_ALLY.get(tname, "wisp")
        spec = ALLY_TYPES[key]
        return dict(type=key, name=spec["name"], x=x, y=y, home_x=x, home_y=y,
                    hp=160, max_hp=160, aim=0.0, cd=0, anim=0, pounce=0, pounce_cd=0,
                    fights=0, dead=False, fire=spec["fire"], cd0=spec["cd"],
                    dmg=spec["dmg"], spd=spec["spd"], ranged=spec["ranged"], recoil=0, turn=0.0)

    def _free_caged_ally(self, a):
        a["caged"] = False
        a["x"] = a.get("home_x", CX * T + 40)
        a["y"] = a.get("home_y", CY * T + 40)
        sfx("pickup")
        self.burst(a["x"], a["y"], ALLY_TYPES[a["type"]]["glow"], 18, 2.2, 28, 2, 0.02)
        self.float_text(a["x"], a["y"] - 16, a["name"] + " FREED", (140, 255, 140))

    def _make_pet(self, x, y):
        return dict(x=x, y=y, hp=90, max_hp=90, pounce=0, pounce_cd=0, anim=0,
                    fights=0, dead=False, pow=1.0, fx=1)

    def summon_ally(self, x=None, y=None, room=None, quiet=False):
        room = room or self.room
        if not getattr(room, "allys", None):
            room.allys = []
        if any((not a.get("dead") and not a.get("caged")) for a in room.allys):
            if not quiet:
                first = next(a for a in room.allys if not a.get("dead") and not a.get("caged"))
                self.float_text(x or first["x"], (y or first["y"]) - 16, "ALLY ALREADY HERE", (200, 200, 230))
            return
        na = self._make_ally(x or CX * T + 40, y or CY * T + 40, self.theme)
        na["caged"] = False
        room.allys.append(na)
        if not quiet:
            spec = ALLY_TYPES[na["type"]]
            self.burst(na["x"], na["y"], spec["glow"], 16, 2.0, 28, 2, 0.01)
            self.float_text(na["x"], na["y"] - 16, spec["name"] + " ARRIVES", spec["col"])
            sfx("pickup")

    # ---- drawing: world
    def draw_world(self, c):
        r = self.room
        cx, cy = int(self.camx), int(self.camy)
        c.blit(r.bg, (-cx, -cy))
        th = self.theme
        t = self.t
        acol = th["amb"]
        for a_ in self.ambient:
            ax_, ay_ = int(a_[0] - cx), int(a_[1] - cy)
            if 0 <= ax_ < LW and 0 <= ay_ < LH:
                br = 0.5 + 0.5 * math.sin(a_[4])
                s = a_[5] if len(a_) > 5 else 1
                pygame.draw.rect(c, ci((acol[0] * br, acol[1] * br, acol[2] * br)), (ax_, ay_, s, s))
                if s > 1:
                    glow(c, ax_, ay_, 4, acol, int(60 * br))
        for (tx, ty) in r.torches:
            X, Y = tx * T + 8 - cx, ty * T + 3 - cy
            if -20 < X < LW + 20 and -20 < Y < LH + 20:
                fh = 3 + int(2 * math.sin(t * 0.3 + tx))
                pygame.draw.polygon(c, th["torch"], [(X - 2, Y + 2), (X, Y - fh), (X + 2, Y + 2)])
                pygame.draw.polygon(c, (255, 255, 220), [(X - 1, Y + 2), (X, Y - fh // 2), (X + 1, Y + 2)])
                glow(c, X, Y + 12, 34 + (int(3 * math.sin(t * 0.2 + tx)) // 2) * 2, th["torch"], 95)
                if t % 22 == (tx * 7 + ty * 13) % 22:
                    self.parts.append([tx * T + 8 + random.uniform(-2, 2), ty * T + 2, random.uniform(-0.1, 0.1),
                                       -0.35, 20, 20, (255, 170, 70), 1, -0.015])
        # closed doors
        for d, cells in r.doors.items():
            for (x, y) in cells:
                if r.t[y][x] == T_DOORC:
                    X, Y = x * T - cx, y * T - cy
                    pulse = 0.6 + 0.4 * math.sin(t * 0.15 + x + y)
                    col = ci((200 * pulse, 40 * pulse, 70 * pulse))
                    pygame.draw.rect(c, (40, 10, 20), (X, Y, T, T))
                    for i in range(4):
                        if d in ("N", "S"):
                            pygame.draw.rect(c, col, (X + 2 + i * 4, Y, 2, T))
                        else:
                            pygame.draw.rect(c, col, (X, Y + 2 + i * 4, T, 2))
                    glow(c, X + 8, Y + 8, 14, (255, 40, 80), 80)
        # lava
        for ty in range(max(0, cy // T - 1), min(RH, (cy + LH) // T + 2)):
            for tx in range(max(0, cx // T - 1), min(RW, (cx + LW) // T + 2)):
                if r.t[ty][tx] != T_LAVA:
                    continue
                X, Y = tx * T - cx, ty * T - cy
                k_ = 0.75 + 0.25 * math.sin(t * 0.08 + tx * 0.9 + ty * 0.6)
                pygame.draw.rect(c, ci((120 * k_, 36 * k_, 20 * k_)), (X, Y, T, T))
                pygame.draw.rect(c, ci((255 * k_, 120 * k_, 30 * k_)), (X + 1, Y + 1, T - 2, T - 2), 1)
                for i in range(2):
                    bx = X + 3 + int((math.sin(t * 0.05 + tx * 3 + i * 2) + 1) * 4)
                    by = Y + 3 + int((math.cos(t * 0.04 + ty * 5 + i * 3) + 1) * 3) + i * 5
                    pygame.draw.rect(c, (255, 210, 90), (bx, by, 2, 1))
                glow(c, X + 8, Y + 8, 12, (255, 110, 30), 50)
                if (t + tx * 7 + ty * 3) % 90 == 0:
                    self.parts.append([tx * T + 8 + random.uniform(-4, 4), ty * T + 6, random.uniform(-0.1, 0.1),
                                       -0.4, 20, 20, (255, 170, 60), 1, -0.01])
        # gas vents
        for (tx, ty) in r.gas:
            X, Y = tx * T - cx, ty * T - cy
            if -24 < X < LW + 24 and -24 < Y < LH + 24:
                ph, fr = self.gas_state(tx, ty)
                pygame.draw.rect(c, (14, 14, 18), (X + 1, Y + 1, T - 2, T - 2))
                pygame.draw.rect(c, (34, 36, 46), (X + 3, Y + 3, T - 6, T - 6), 1)
                for gy in (5, 9, 13):
                    pygame.draw.rect(c, (44, 46, 58), (X + 4, Y + gy, T - 8, 1))
                if ph == 0:
                    pygame.draw.rect(c, (96, 104, 124), (X + 4, Y + 4, 2, 2))
                    pygame.draw.rect(c, (96, 104, 124), (X + T - 6, Y + T - 6, 2, 2))
                    pygame.draw.rect(c, (150, 165, 185), (X + 7, Y + 7, 2, 2))
                    if (t + tx * 13 + ty * 7) % 80 == 0:
                        self.parts.append([tx * T + 8 + random.uniform(-2, 2), ty * T + 10,
                                           random.uniform(-0.08, 0.08), -0.25, 16, 16, (150, 150, 160), 1, 0])
                elif ph == 1:
                    k2 = 0.4 + 0.6 * fr
                    pygame.draw.rect(c, ci((255 * k2 * fr, 200 * fr, 80 * fr)), (X + 3, Y + 3, T - 6, T - 6))
                    pygame.draw.circle(c, ci((255 * k2, 190 * k2, 70 * k2)), (X + 8, Y + 8), int(4 + 14 * fr), 1)
                    glow(c, X + 8, Y + 8, 10, (255, 190, 80), int(160 * fr))
                    if (t + tx * 5) % 3 == 0:
                        self.parts.append([tx * T + 8 + random.uniform(-3, 3), ty * T + 6,
                                           random.uniform(-0.15, 0.15), -0.6, 12, 12, (255, 210, 110), 1, -0.03])
                else:
                    for i in range(3):
                        jx = X + 4 + i * 4
                        jy = Y + 12 - fr * 12 - i * 2
                        col = ci((230 * (0.4 + 0.6 * (1 - fr)), 240 * (0.3 + 0.7 * (1 - fr)), 210 * (0.3 + 0.7 * (1 - fr))))
                        pygame.draw.rect(c, col, (jx, int(jy), 2, 5))
                    glow(c, X + 8, Y + 8, 16, (255, 220, 110), 200)
                    if (t + tx * 3 + ty) % 2 == 0:
                        self.parts.append([tx * T + 8 + random.uniform(-5, 5), ty * T + 4,
                                           random.uniform(-0.3, 0.3), -1.4, 18, 18, (255, 240, 170), 1, -0.05])
        # spawn portals
        for sp in r.spawnq:
            X, Y = sp[0] - cx, sp[1] - cy
            k = clamp(1 - sp[3] / 40, 0, 1)
            pygame.draw.circle(c, (255, 80, 120), (int(X), int(Y)), int(3 + 9 * k), 1)
            pygame.draw.circle(c, (255, 200, 220), (int(X), int(Y)), int(1 + 4 * k), 1)
            glow(c, X, Y, 12, (255, 60, 110), 120)
        # sorted objects
        dr = []
        x0, x1 = max(0, cx // T - 1), min(RW, (cx + LW) // T + 2)
        y0, y1 = max(0, cy // T - 1), min(RH, (cy + LH) // T + 3)
        for ty in range(y0, y1):
            for tx in range(x0, x1):
                tp = r.t[ty][tx]
                if tp == T_PILLAR:
                    dr.append(((ty + 1) * T, 0, tx, ty))
                elif tp == T_CRATE:
                    dr.append(((ty + 1) * T - 2, 1, tx, ty))
        for pk in r.pickups:
            dr.append((pk["y"], 2, pk, None))
        if r.chest:
            dr.append((r.chest[1] + 6, 3, r.chest, None))
        if r.fountain:
            dr.append((r.fountain[1] + 8, 4, r.fountain, None))
        if r.portal:
            dr.append((r.portal[1], 5, r.portal, None))
        if r.npc:
            dr.append((r.npc["y"] + 8, 8, r.npc, None))
        if r.mount:
            dr.append((r.mount["y"] + 6, 9, r.mount, None))
        for e in r.enemies:
            dr.append((e.y + e.rad, 6, e, None))
        for q in self.players:
            if q is not None and q.hp > 0:
                dr.append((q.y + 6, 7, q, None))
        dr.sort(key=lambda d: d[0])
        for (key, kind, a, b) in dr:
            if kind == 0:
                self.draw_pillar(c, a, b, cx, cy, th)
            elif kind == 1:
                self.draw_crate(c, a, b, cx, cy)
            elif kind == 2:
                self.draw_pickup(c, a, cx, cy)
            elif kind == 3:
                self.draw_chest(c, a, cx, cy)
            elif kind == 4:
                self.draw_fountain(c, a, cx, cy)
            elif kind == 5:
                self.draw_portal(c, a, cx, cy)
            elif kind == 8:
                self.draw_npc(c, a, cx, cy)
            elif kind == 9:
                self.draw_mount(c, a, cx, cy)
            elif kind == 6:
                a.draw(c, a.x - cx, a.y - cy, self)
            else:
                a.draw(c, a.x - cx, a.y - cy)
                alive = [q for q in self.players if q is not None]
                if len(alive) > 1:
                    ptext(c, a.name, a.x - cx, a.y - cy - 14, PARTY_COLORS.get(a.pid, (255, 255, 255)), 11)
        self.draw_room_ally(c, cx, cy)
        self.draw_companions(c, cx, cy)
        # bullets
        for b in self.bullets:
            X, Y = int(b["x"] - cx), int(b["y"] - cy)
            if b["owner"] == "e":
                glow(c, X, Y, 7, b["col"], 190)
                pygame.draw.circle(c, b["col"], (X, Y), b["r"])
                pygame.draw.circle(c, WHITE, (X, Y), 1)
            elif b["kind"] == "flame":
                pygame.draw.circle(c, b["col"], (X, Y), b["r"])
                glow(c, X, Y, 8, (255, 140, 40), 130)
            elif b["kind"] == "rocket":
                a = b["ang"]
                glow(c, X - int(math.cos(a) * 3), Y - int(math.sin(a) * 3), 9, (255, 150, 60), 170)
                line_o(c, (190, 190, 205), (X - math.cos(a) * 3, Y - math.sin(a) * 3), (X + math.cos(a) * 3, Y + math.sin(a) * 3), 3)
                pygame.draw.circle(c, (255, 90, 60), (X + int(math.cos(a) * 4), Y + int(math.sin(a) * 4)), 1)
            elif b["kind"] == "ice":
                a = b["ang"]
                pygame.draw.polygon(c, (235, 250, 255), [(X + int(math.cos(a) * 6), Y + int(math.sin(a) * 6)),
                                                          (X - int(math.sin(a) * 2), Y + int(math.cos(a) * 2)),
                                                          (X - int(math.cos(a) * 4), Y - int(math.sin(a) * 4)),
                                                          (X + int(math.sin(a) * 2), Y - int(math.cos(a) * 2))])
                glow(c, X, Y, 8, (150, 220, 255), 150)
            else:
                glow(c, X, Y, b["r"] * 3 + 3, b["col"], 190)
                pygame.draw.circle(c, b["col"], (X, Y), b["r"])
                pygame.draw.circle(c, WHITE, (X, Y), max(1, b["r"] // 2))
        # fx
        for f_ in self.fx:
            k = f_["life"] / f_["max"]
            if f_["t"] == "ring":
                rr = f_["r"] + (f_["maxr"] - f_["r"]) * (1 - k)
                pygame.draw.circle(c, f_["col"], (int(f_["x"] - cx), int(f_["y"] - cy)), max(1, int(rr)), max(1, int(3 * k)))
            elif f_["t"] == "flash":
                glow(c, f_["x"] - cx, f_["y"] - cy, f_["r"] * 2, f_["col"], int(220 * k))
            elif f_["t"] == "bolt":
                pts = [(int(x - cx), int(y - cy)) for x, y in f_["pts"]]
                glow(c, pts[-1][0], pts[-1][1], 12, f_["col"], 160)
                pygame.draw.lines(c, f_["col"], False, pts, f_["th"] + 1)
                pygame.draw.lines(c, WHITE, False, pts, 1)
            elif f_["t"] == "beam":
                pygame.draw.line(c, f_["col"], (int(f_["x1"] - cx), int(f_["y1"] - cy)), (int(f_["x2"] - cx), int(f_["y2"] - cy)), 1)
            elif f_["t"] == "slash":
                a0 = f_["a"]
                pts = []
                for i in range(7):
                    aa = a0 - f_["half"] + i * f_["half"] * 2 / 6
                    rr = f_["reach"] * (0.55 + 0.45 * (1 - k))
                    pts.append((int(f_["x"] - cx + math.cos(aa) * rr), int(f_["y"] - cy + math.sin(aa) * rr)))
                pygame.draw.lines(c, f_["col"], False, pts, max(1, int(3 * k)))
            elif f_["t"] == "toxin":
                gr = f_["r"] * clamp((f_["max"] - f_["life"]) / 12, 0.3, 1.0)
                al = min(1.0, f_["life"] / 50)
                col = ci((90 * al, 200 * al, 90 * al))
                col2 = ci((150 * al, 255 * al, 120 * al))
                pygame.draw.circle(c, col, (int(f_["x"] - cx), int(f_["y"] - cy)), int(gr))
                pygame.draw.circle(c, col2, (int(f_["x"] - cx), int(f_["y"] - cy)), int(gr), 1)
                if f_["life"] % 22 == 0:
                    an_ = random.uniform(0, 6.28)
                    self.parts.append([f_["x"] + math.cos(an_) * gr * 0.5, f_["y"] + math.sin(an_) * gr * 0.5,
                                       0, -0.25, 18, 18, (140, 255, 130), 1, -0.02])
        for pt in self.parts:
            pygame.draw.rect(c, pt[6], (int(pt[0] - cx), int(pt[1] - cy), pt[7], pt[7]))
        for t_ in self.texts:
            ptext(c, t_[2], t_[0] - cx, t_[1] - cy, t_[4], 14)
        c.blit(self.vig, (0, 0))

    def draw_npc(self, c, n, cx, cy):
        X, Y = int(n["x"] - cx), int(n["y"] - cy)
        t = self.t
        bob = int(math.sin(t * 0.08 + X) * 1)
        guide = n["kind"] == "guide"
        body, trim, hair = ((90, 180, 140), (255, 230, 120), (60, 40, 90)) if guide else ((150, 90, 50), (255, 215, 70), (215, 215, 225))
        shadow(c, X, Y + 7, 1.1)
        glow(c, X, Y - 4, 16, trim, 40)
        rect_o(c, shade(body, 0.6), X - 3, Y + 2, 2, 4)
        rect_o(c, shade(body, 0.6), X + 1, Y + 2, 2, 4)
        if not guide:
            rect_o(c, (110, 70, 40), X - 8 if self.local_player().x > n["x"] else X + 4, Y - 7 + bob, 4, 8)
        rect_o(c, body, X - 4, Y - 6 + bob, 8, 9)
        pygame.draw.rect(c, trim, (X - 4, Y - 1 + bob, 8, 1))
        circ_o(c, (240, 200, 165), X, Y - 10 + bob, 4)
        if guide:
            pygame.draw.rect(c, hair, (X - 4, Y - 15 + bob, 8, 3))
            pygame.draw.rect(c, hair, (X + 3, Y - 13 + bob, 2, 6))
        else:
            pygame.draw.rect(c, hair, (X - 4, Y - 7 + bob, 8, 2))
            rect_o(c, (110, 60, 40), X - 5, Y - 16 + bob, 10, 4)
            pygame.draw.rect(c, trim, (X - 5, Y - 13 + bob, 10, 1))
        ex = 1 if self.local_player().x > n["x"] else -1
        pygame.draw.rect(c, WHITE, (X - 2 + ex, Y - 11 + bob, 2, 2))
        pygame.draw.rect(c, WHITE, (X + 1 + ex, Y - 11 + bob, 2, 2))
        ptext(c, n["name"], X, Y - 24, trim, 11)
        if self.near_npc() is n:
            ptext(c, "F - TALK" if guide else "F - SHOP", X, Y - 33, (255, 255, 160), 12)

    def draw_pillar(self, c, tx, ty, cx, cy, th):
        r = self.room
        X, Y = tx * T - cx, ty * T - cy
        H = 9
        top = shade(th["face"], 1.15)
        side = shade(th["face"], 0.7)
        pygame.draw.rect(c, side, (X, Y + T - H, T, H))
        pygame.draw.rect(c, top, (X, Y - H, T, T))
        pygame.draw.rect(c, OUT, (X, Y + T - 1, T, 1))
        if r.t[ty][tx - 1] != T_PILLAR if tx > 0 else True:
            pygame.draw.rect(c, OUT, (X, Y - H, 1, T + H))
        if r.t[ty][tx + 1] != T_PILLAR if tx < RW - 1 else True:
            pygame.draw.rect(c, OUT, (X + T - 1, Y - H, 1, T + H))
        if r.t[ty - 1][tx] != T_PILLAR:
            pygame.draw.rect(c, OUT, (X, Y - H, T, 1))
            pygame.draw.rect(c, shade(top, 1.2), (X + 1, Y - H + 1, T - 2, 1))
        pygame.draw.rect(c, shade(top, 0.9), (X + 4, Y - H + 5, 3, 2))

    def draw_crate(self, c, tx, ty, cx, cy):
        X, Y = tx * T - cx, ty * T - cy
        hp = self.room.crate_hp.get((tx, ty), 3)
        shadow(c, X + 8, Y + 14, 1.1)
        rect_o(c, (176, 124, 72), X + 2, Y + 3, 12, 11)
        pygame.draw.rect(c, (206, 154, 94), (X + 3, Y + 4, 10, 2))
        pygame.draw.line(c, (120, 80, 44), (X + 3, Y + 7), (X + 12, Y + 13), 1)
        pygame.draw.line(c, (120, 80, 44), (X + 12, Y + 7), (X + 3, Y + 13), 1)
        if hp < 3:
            pygame.draw.line(c, OUT, (X + 6, Y + 3), (X + 9, Y + 9), 1)

    def draw_pickup(self, c, pk, cx, cy):
        X, Y = int(pk["x"] - cx), int(pk["y"] - cy)
        bob = int(math.sin(self.t * 0.15 + pk["x"]) * 1.5)
        if pk["life"] < 120 and (pk["life"] // 5) % 2 == 0:
            return
        shadow(c, X, Y + 4, 0.5)
        if pk["kind"] == "coin":
            w = max(1, int(abs(math.cos(self.t * 0.1 + pk["x"])) * 3) + 1)
            glow(c, X, Y + bob, 7, (255, 210, 70), 130)
            pygame.draw.ellipse(c, OUT, (X - w - 1, Y - 3 + bob, w * 2 + 2, 7))
            pygame.draw.ellipse(c, (255, 215, 70), (X - w, Y - 2 + bob, w * 2, 5))
        elif pk["kind"] == "hp":
            glow(c, X, Y + bob, 10, (80, 255, 120), 170)
            pygame.draw.rect(c, OUT, (X - 4, Y - 1 + bob, 9, 5))
            pygame.draw.rect(c, OUT, (X - 1, Y - 4 + bob, 5, 9))
            pygame.draw.rect(c, (255, 90, 110), (X - 3, Y + bob, 7, 3))
            pygame.draw.rect(c, (255, 90, 110), (X, Y - 3 + bob, 3, 7))
        elif pk["kind"] == "buff":
            col = BUFFS.get(pk.get("buff") or "FRENZY", BUFFS["FRENZY"])["col"]
            pulse = 0.7 + 0.3 * math.sin(self.t * 0.25)
            glow(c, X, Y + bob, 13, col, int(200 * pulse))
            pts = [(X + math.cos(a + self.t * 0.05) * 6, Y + bob + math.sin(a + self.t * 0.05) * 6) for a in (0, 1.26, 2.51, 3.77, 5.03)]
            pts += [pts[0], pts[1]]
            pygame.draw.lines(c, col, False, pts, 1)
            pygame.draw.polygon(c, OUT, pts, 4)
            circ_o(c, col, X, Y + bob, 4)
            pygame.draw.rect(c, (255, 255, 255), (X - 1, Y - 2 + bob, 2, 4))
            pygame.draw.rect(c, (255, 255, 255), (X - 2, Y - 1 + bob, 4, 2))
        elif pk["kind"] == "ally":
            glow(c, X, Y + bob, 11, (130, 220, 255), 190)
            pygame.draw.rect(c, OUT, (X - 4, Y - 5 + bob, 8, 9), border_radius=2)
            pygame.draw.rect(c, (150, 235, 255), (X - 3, Y - 4 + bob, 6, 5), border_radius=1)
            pygame.draw.rect(c, (255, 255, 255), (X - 2, Y - 3 + bob, 4, 1))
        elif pk["kind"] == "pet":
            glow(c, X, Y + bob, 10, (255, 90, 40), 190)
            pygame.draw.ellipse(c, OUT, (X - 4, Y - 3 + bob, 8, 7))
            pygame.draw.ellipse(c, (235, 60, 30), (X - 3, Y - 2 + bob, 6, 5))
            pygame.draw.rect(c, (255, 150, 40), (X, Y - 5 + bob, 2, 3))
            pygame.draw.rect(c, (255, 215, 110), (X - 2, Y - 1 + bob, 1, 2))
            pygame.draw.rect(c, (255, 215, 110), (X + 1, Y - 1 + bob, 1, 2))
        elif pk["kind"] == "relic":
            pulse = 0.7 + 0.3 * math.sin(self.t * 0.22)
            glow(c, X, Y + bob, 12, (210, 150, 255), int(200 * pulse))
            circ_o(c, OUT, X, Y + bob, 5)
            circ_o(c, (220, 170, 255), X, Y + bob, 4)
            pygame.draw.rect(c, (255, 255, 255), (X - 1, Y - 2 + bob, 2, 4))
        else:
            glow(c, X, Y + bob, 10, (80, 200, 255), 190)
            circ_o(c, (170, 235, 255), X, Y + bob, 3)

    def draw_chest(self, c, ch, cx, cy):
        X, Y = int(ch[0] - cx), int(ch[1] - cy)
        shadow(c, X, Y + 6, 1.3)
        rect_o(c, (150, 96, 50), X - 7, Y - 2, 14, 8)
        if ch[2]:
            rect_o(c, (180, 120, 64), X - 7, Y - 9, 14, 5)
            glow(c, X, Y - 3, 16, (255, 220, 90), 120)
        else:
            rect_o(c, (180, 120, 64), X - 7, Y - 6, 14, 5)
            glow(c, X, Y, 18, (255, 210, 80), 80 + int(30 * math.sin(self.t * 0.1)))
        pygame.draw.rect(c, (255, 215, 70), (X - 1, Y - 3, 2, 4))
        pygame.draw.rect(c, (255, 215, 70), (X - 7, Y + 1, 14, 1))

    def draw_fountain(self, c, fo, cx, cy):
        X, Y = int(fo[0] - cx), int(fo[1] - cy)
        shadow(c, X, Y + 8, 2.0)
        pygame.draw.ellipse(c, OUT, (X - 11, Y - 3, 22, 14))
        pygame.draw.ellipse(c, (110, 120, 150), (X - 10, Y - 2, 20, 12))
        pygame.draw.ellipse(c, (60, 150, 210) if not fo[2] else (50, 70, 90), (X - 8, Y, 16, 8))
        if not fo[2]:
            glow(c, X, Y + 3, 24, (80, 190, 255), 120)
            for i in range(4):
                a = self.t * 0.07 + i * 1.6
                pygame.draw.rect(c, (190, 235, 255), (X + int(math.cos(a) * 5), Y - 3 - int((self.t + i * 9) % 12), 1, 2))

    def draw_portal(self, c, po, cx, cy):
        X, Y = int(po[0] - cx), int(po[1] - cy)
        t = self.t
        pulse = 0.5 + 0.5 * math.sin(t * 0.08)
        pygame.draw.ellipse(c, (80, 90, 180), (X - 16, Y + 5, 32, 8))
        pygame.draw.ellipse(c, (130, 145, 245), (X - 14, Y + 6, 28, 6))
        wob = 2 + int(pulse)
        pygame.draw.rect(c, (60, 66, 130), (X - wob, Y - 58, wob * 2 + 2, 46))
        pygame.draw.rect(c, (120, 140, 235), (X - 1, Y - 56, 3, 42))
        glow(c, X, Y, 34 + int(6 * pulse), (110, 140, 255), int(130 + 90 * pulse))
        for i in range(2):
            rr = 22 + i * 7 + int(2 * math.sin(t * 0.06 + i * 1.7))
            rot = t * (0.05 if i == 0 else -0.075)
            for seg in range(4):
                a0 = rot + seg * math.pi / 2
                pygame.draw.arc(c, (170, 195, 255) if i == 0 else (140, 130, 255),
                                (X - rr, Y - rr, rr * 2, rr * 2), a0, a0 + 1.05, 2)
        for i in range(6):
            aa = t * 0.14 + i * math.pi / 3
            rr = 13 + 3 * math.sin(t * 0.11 + i * 2.1)
            px_, py_ = int(X + math.cos(aa) * rr), int(Y + math.sin(aa) * rr)
            pygame.draw.circle(c, WHITE if i % 2 == 0 else (190, 215, 255), (px_, py_), 2 if i % 2 else 3)
            glow(c, px_, py_, 6, (150, 180, 255), int(120 + 80 * pulse))
        for i in range(3):
            sa = -t * 0.2 + i * 2.09
            sr = 26 + int(4 * math.sin(t * 0.09 + i))
            pygame.draw.rect(c, (160, 180, 255), (int(X + math.cos(sa) * sr) - 1, int(Y + math.sin(sa) * sr) - 1, 2, 2))
        circ_o(c, (140, 165, 255), X, Y, 9 + int(3 * pulse))
        circ_o(c, WHITE, X, Y, 4 + int(2 * pulse))
        glow(c, X, Y, 10, (200, 220, 255), int(140 + 100 * pulse))
        ptext(c, "NEXT FLOOR", X, Y - 32, (215, 225, 255), 12)

    def draw_mount(self, c, m, cx, cy):
        X, Y = int(m["x"] - cx), int(m["y"] - cy)
        if m.get("broken"):
            pygame.draw.ellipse(c, (40, 40, 52), (X - 12, Y + 5, 24, 6))
            pygame.draw.rect(c, (30, 30, 40), (X - 12, Y - 5, 24, 12), border_radius=4)
            pygame.draw.rect(c, (70, 70, 84), (X - 11, Y - 4, 22, 10), border_radius=4)
            for s_ in (-1, 1):
                pygame.draw.rect(c, (55, 55, 70), (X + s_ * 10 - 2, Y - 2, 4, 8))
            pygame.draw.line(c, (150, 90, 60), (X - 6, Y - 2), (X + 5, Y + 4), 1)
            ptext(c, "BROKEN", X, Y + 15, (150, 90, 70), 9)
            return
        Y += 0 if m["boarded"] else int(2 * math.sin(self.t * 0.15))
        gl = 150 if m["boarded"] else 80
        shadow(c, X, Y + 8, 1.5)
        glow(c, X, Y + 6, 18, (90, 190, 255), gl + 30)
        pygame.draw.ellipse(c, (48, 78, 118), (X - 13, Y + 4, 26, 5))
        for s_ in (-1, 1):
            pygame.draw.rect(c, OUT, (X + s_ * 12 - 3, Y - 4, 6, 10), border_radius=2)
            pygame.draw.rect(c, (118, 128, 152), (X + s_ * 12 - 2, Y - 3, 4, 8), border_radius=2)
            glow(c, X + s_ * 12, Y + 5, 3, (150, 225, 255), gl + 20)
        pygame.draw.rect(c, OUT, (X - 11, Y - 6, 22, 13), border_radius=5)
        pygame.draw.rect(c, (150, 160, 185), (X - 10, Y - 5, 20, 11), border_radius=4)
        pygame.draw.rect(c, (110, 120, 148), (X - 8, Y - 4, 16, 6), border_radius=3)
        pygame.draw.rect(c, (70, 74, 94), (X - 2, Y + 4, 4, 5), border_radius=1)
        glow(c, X, Y + 8, 2, (255, 180, 90), gl)
        circ_o(c, (140, 210, 255), X, Y - 1, 4)
        pygame.draw.rect(c, (210, 245, 255), (X - 2, Y - 3, 4, 4), border_radius=2)
        for s_ in (-1, 1):
            pygame.draw.rect(c, (255, 220, 120), (X + s_ * 6, Y - 2, 2, 2))
        mh = m.get("hp", MOUNT["max_hp"])
        pw = max(1, int(22 * clamp(mh / MOUNT["max_hp"], 0, 1)))
        pygame.draw.rect(c, (28, 30, 44), (X - 12, Y - 16, 24, 3), border_radius=1)
        pygame.draw.rect(c, (120, 220, 150) if mh > 60 else (255, 150, 60), (X - 11, Y - 15, pw, 1))
        if m["boarded"]:
            ptext(c, "RIDE", X, Y + 15, (255, 220, 150), 9)
        else:
            ptext(c, "G", X - 3, Y - 18, (160, 220, 255), 10)
            ptext(c, "HOVER TANK", X, Y + 15, (200, 200, 220), 8)

    def _draw_pet_sprite(self, c, X, Y, pt):
        t = pt.get("anim", 0)
        pounce = pt.get("pounce", 0) > 0
        moving = pt.get("moving")
        mv = ((t // 5) % 2) if moving else 0
        blink = 1 if (t % 53) < 4 else 0
        sway = int(round(1.6 * math.sin(t * 0.35))) if moving else int(round(1.6 * math.sin(t * 0.11)))
        br = int(round(math.sin(t * 0.12))) if not pounce else 0
        if not pounce:
            Y += int(round(0.7 * math.sin(t * 0.09)))
        BODY, BODY2, OUT, GILL, GILLT, EYE, PUP, CHEEK, MOUTH = (150, 212, 235), (214, 242, 250), (34, 68, 92), (246, 140, 170), (255, 200, 214), (255, 255, 255), (24, 44, 70), (255, 150, 176), (44, 64, 92)
        shadow(c, X, Y + 9, 1.0 if not pounce else 0.55)
        glow(c, X, Y, 15, (120, 220, 235), 64)
        s = pygame.Surface((42, 42), pygame.SRCALPHA)
        s.fill((0, 0, 0, 0))
        cx = 21
        gy = 13 + br
        for sgn in (-1, 1):
            for b, tp in [
                ((cx + sgn * 8, gy - 2), (cx + sgn * (15 + sway), gy - 5)),
                ((cx + sgn * 9, gy + 2), (cx + sgn * (17 + sway), gy + 1)),
                ((cx + sgn * 8, gy + 6), (cx + sgn * (14 - sway), gy + 9)),
            ]:
                pygame.draw.line(s, GILL, b, tp, 3)
                pygame.draw.circle(s, GILLT, tp, 2)
        pygame.draw.ellipse(s, OUT, (cx - 12, gy - 4, 24, 19))
        pygame.draw.ellipse(s, BODY, (cx - 11, gy - 3, 22, 17))
        pygame.draw.ellipse(s, BODY2, (cx - 7, gy + 4, 14, 8))
        if not pounce:
            for f in [(cx - 8, 24 + br - mv, 5, 4), (cx + 3, 24 + br - (1 - mv), 5, 4)]:
                pygame.draw.rect(s, OUT, f, border_radius=2)
        ecy = gy + 1
        for ex in (cx - 5, cx + 5):
            if blink:
                pygame.draw.line(s, PUP, (ex - 2, ecy), (ex + 2, ecy), 1)
            else:
                pygame.draw.ellipse(s, EYE, (ex - 3, ecy - 3, 6, 7))
                pygame.draw.ellipse(s, PUP, (ex - 2, ecy - 2, 4, 5))
                pygame.draw.circle(s, (255, 255, 255), (ex - 1, ecy - 1), 1)
        for sgn in (-1, 1):
            pygame.draw.ellipse(s, CHEEK, (cx + sgn * 8 - 2, ecy + 4, 4, 3))
        pygame.draw.arc(s, MOUTH, (cx - 4, ecy + 2, 8, 6), math.pi * 0.2, math.pi * 0.8, 2)
        if pounce:
            s = pygame.transform.scale(s, (40, 30))
        c.blit(s, (X - s.get_width() // 2, Y - 15))

    def draw_companions(self, c, cx, cy):
        for p in self.players:
            if p is None or p.hp <= 0:
                continue
            pt = p.pet
            if pt:
                self._draw_pet_sprite(c, int(pt["x"] - cx), int(pt["y"] - cy), pt)

    def draw_room_ally(self, c, cx, cy):
        for a in (self.room.allys or []):
            if a is None or a.get("dead"):
                continue
            X, Y = int(a["x"] - cx), int(a["y"] - cy)
            self._draw_ally_body(c, X, Y, a)

    def _draw_ally_body(self, c, X, Y, a):
        if a.get("caged"):
            # cage bars
            pygame.draw.rect(c, (70, 65, 60), (X - 10, Y - 16, 20, 22), border_radius=3)
            for bx in range(-8, 10, 4):
                pygame.draw.line(c, (90, 85, 80), (X + bx, Y - 14), (X + bx, Y + 4), 2)
            pygame.draw.line(c, (90, 85, 80), (X - 10, Y - 2), (X + 10, Y - 2), 2)
            pygame.draw.line(c, (90, 85, 80), (X - 10, Y + 2), (X + 10, Y + 2), 2)
            price = a.get("price", 0)
            if self.room.state == "done":
                ptext(c, "F: FREE", X, Y - 20, (140, 255, 140), 9)
            elif price > 0:
                ptext(c, "LOCKED %dC" % price, X, Y - 20, (255, 210, 100), 9)
            else:
                ptext(c, "LOCKED", X, Y - 20, (150, 150, 170), 9)
            # show ally preview inside
            spec = ALLY_TYPES[a["type"]]
            gl = spec["glow"]
            glow(c, X, Y - 6, 8, gl, 40)
            ptext(c, a["name"], X, Y + 8, (200, 200, 220), 8)
            return
        spec = ALLY_TYPES[a["type"]]
        gl, acc = spec["glow"], spec["accent"]
        t = a["anim"]
        wup = int(2 * math.sin(t * 0.2))
        Y += int(2 * math.sin(t * 0.12))
        shadow(c, X, Y + 9, 1.1)
        glow(c, X, Y + 1, 9, gl, 55)
        typ = a["type"]
        if typ == "angel":
            for s_ in (-1, 1):
                pygame.draw.polygon(c, OUT, [(X + s_ * 3, Y - 2), (X + s_ * 15, Y - 11 - wup), (X + s_ * 9, Y + 5)])
                pygame.draw.polygon(c, (255, 250, 230), [(X + s_ * 4, Y - 1), (X + s_ * 13, Y - 9 - wup), (X + s_ * 8, Y + 4)])
            pygame.draw.polygon(c, OUT, [(X, Y - 6), (X + 6, Y + 1), (X, Y + 9), (X - 6, Y + 1)])
            pygame.draw.polygon(c, (255, 249, 228), [(X, Y - 5), (X + 5, Y + 1), (X, Y + 8), (X - 5, Y + 1)])
            pygame.draw.line(c, acc, (X, Y - 3), (X, Y + 7), 1)
            pygame.draw.rect(c, (80, 62, 38), (X - 2, Y - 2, 1, 2))
            pygame.draw.rect(c, (80, 62, 38), (X + 1, Y - 2, 1, 2))
            pygame.draw.rect(c, (200, 175, 150), (X - 1, Y + 1, 2, 1))
            pygame.draw.ellipse(c, OUT, (X - 5, Y - 15, 10, 4), 1)
            pygame.draw.ellipse(c, (255, 224, 120), (X - 4, Y - 14, 8, 2), 1)
        elif typ == "devil":
            for s_ in (-1, 1):
                pygame.draw.polygon(c, OUT, [(X + s_ * 4, Y - 3), (X + s_ * 14, Y - 10 - wup), (X + s_ * 7, Y + 5)])
                pygame.draw.polygon(c, (150, 40, 34), [(X + s_ * 4, Y - 2), (X + s_ * 12, Y - 8 - wup), (X + s_ * 6, Y + 4)])
            for s_ in (-1, 1):
                line_o(c, (230, 120, 90), (X + s_ * 3, Y - 6), (X + s_ * 7, Y - 12), 2)
            rect_o(c, (55, 26, 24), X - 4, Y + 4, 3, 5)
            rect_o(c, (55, 26, 24), X + 1, Y + 4, 3, 5)
            pygame.draw.rect(c, OUT, (X - 6, Y - 5, 12, 11), border_radius=3)
            pygame.draw.rect(c, (155, 42, 36), (X - 5, Y - 4, 10, 9), border_radius=2)
            pygame.draw.rect(c, acc, (X - 3, Y - 2, 2, 2))
            pygame.draw.rect(c, acc, (X + 1, Y - 2, 2, 2))
            line_o(c, acc, (X + 4, Y + 5), (X + 10, Y + 3), 1)
            pygame.draw.polygon(c, acc, [(X + 10, Y + 1), (X + 13, Y + 3), (X + 10, Y + 5), (X + 9, Y + 3)])
        elif typ == "knight":
            t = a["anim"]
            moving = 1 if a.get("moving") else 0
            recoil = a.get("recoil", 0)
            turn = a.get("turn", a.get("aim", 0))
            wp = (t // 4) % 4
            stride = math.sin(wp * math.pi / 2)
            fl = int(stride * 2) if moving else 0
            bl = -int(stride * 2) if moving else 0
            shadow(c, X, Y + 9, 1.1)
            glow(c, X, Y + 1, 10, gl, 55)
            STEEL, STEEL_D, STEEL_L, BOOT, METAL, VISOR, GLOW_EYE = (150, 164, 196), (108, 126, 164), (198, 212, 236), (72, 80, 104), (96, 106, 134), (26, 32, 50), (150, 214, 255)
            ks = pygame.Surface((44, 44), pygame.SRCALPHA)
            ks.fill((0, 0, 0, 0))
            cs = 22
            br = 0 if moving else int(round(0.6 * math.sin(t * 0.12)))
            for bx, off in ((cs - 6, bl), (cs + 2, fl)):
                pygame.draw.rect(ks, OUT, (bx, cs + 9 + off, 5, 6), border_radius=2)
                pygame.draw.rect(ks, BOOT, (bx + 1, cs + 10 + off, 3, 4), border_radius=1)
            pygame.draw.rect(ks, OUT, (cs - 8, cs - 2 + br, 16, 13 - br), border_radius=4)
            pygame.draw.rect(ks, STEEL, (cs - 7, cs - 1 + br, 14, 11 - br), border_radius=3)
            pygame.draw.ellipse(ks, STEEL_L, (cs - 4, cs + 1 + br, 9, 6))
            pygame.draw.rect(ks, acc, (cs - 6, cs + 4 + br, 12, 2), border_radius=1)
            pygame.draw.circle(ks, OUT, (cs - 9, cs + 1 + br), 3)
            pygame.draw.circle(ks, STEEL_D, (cs - 9, cs + 1 + br), 2)
            pygame.draw.circle(ks, OUT, (cs + 9, cs + 1 + br), 3)
            pygame.draw.circle(ks, STEEL_D, (cs + 9, cs + 1 + br), 2)
            pygame.draw.rect(ks, OUT, (cs - 13, cs - 4, 6, 9), border_radius=2)
            pygame.draw.rect(ks, STEEL, (cs - 12, cs - 3, 4, 7), border_radius=1)
            pygame.draw.circle(ks, acc, (cs - 10, cs + 1), 1)
            pygame.draw.rect(ks, OUT, (cs - 6, cs - 9 + br, 12, 10), border_radius=4)
            pygame.draw.rect(ks, STEEL, (cs - 5, cs - 8 + br, 10, 8), border_radius=3)
            pygame.draw.rect(ks, VISOR, (cs - 4, cs - 6 + br, 8, 4), border_radius=2)
            for ex in (cs - 2, cs + 2):
                pygame.draw.circle(ks, GLOW_EYE, (ex, cs - 4 + br), 1)
            pygame.draw.polygon(ks, acc, [(cs - 1, cs - 9 + br), (cs, cs - 12 + br), (cs + 1, cs - 9 + br)])
            pygame.draw.rect(ks, OUT, (cs - 2, cs - 13, 4, 10), border_radius=1)
            pygame.draw.rect(ks, METAL, (cs - 1, cs - 12, 2, 8))
            pygame.draw.rect(ks, OUT, (cs + 3, cs - 5 + br, 5, 7), border_radius=2)
            pygame.draw.rect(ks, METAL, (cs + 4, cs - 4 + br, 3, 5), border_radius=1)
            rs = pygame.transform.rotozoom(ks, -math.degrees(turn + math.pi / 2), 1.0)
            c.blit(rs, (X - rs.get_width() // 2, Y - rs.get_height() // 2))
            kick = int(recoil * 0.5)
            mz = 15 - kick
            mzx, mzy = X + int(math.cos(turn) * mz), Y + int(math.sin(turn) * mz)
            if recoil > 0:
                fr = min(recoil, 6)
                glow(c, mzx, mzy, 5 + fr, (255, 220, 120), 220)
                pygame.draw.circle(c, (255, 250, 220), (mzx, mzy), 2)
                for da in (-0.7, 0.7):
                    pygame.draw.line(c, (255, 235, 150), (mzx, mzy), (mzx + int(math.cos(turn + da) * (3 + fr)), mzy + int(math.sin(turn + da) * (3 + fr))), 1)
        elif typ == "wisp":
            pygame.draw.polygon(c, OUT, [(X, Y - 8), (X + 7, Y + 1), (X, Y + 9), (X - 7, Y + 1)])
            pygame.draw.polygon(c, (150, 240, 255), [(X, Y - 7), (X + 6, Y + 1), (X, Y + 8), (X - 6, Y + 1)])
            pygame.draw.polygon(c, (225, 255, 255), [(X, Y - 4), (X + 3, Y + 1), (X, Y + 4)])
            pygame.draw.rect(c, (18, 40, 60), (X - 2, Y - 1, 2, 3))
            pygame.draw.rect(c, (18, 40, 60), (X + 1, Y - 1, 2, 3))
            for i in range(4):
                aa = t * 0.2 + i * 1.57
                pygame.draw.rect(c, acc, (int(X + math.cos(aa) * 11) - 1, int(Y + math.sin(aa) * 10) - 1, 3, 3))
        elif typ == "sprout":
            pygame.draw.rect(c, OUT, (X - 5, Y + 1, 10, 7), border_radius=3)
            pygame.draw.rect(c, (95, 200, 110), (X - 4, Y + 2, 8, 5), border_radius=2)
            pygame.draw.rect(c, (25, 55, 30), (X - 3, Y + 3, 2, 2))
            pygame.draw.rect(c, (25, 55, 30), (X + 1, Y + 3, 2, 2))
            line_o(c, (60, 150, 70), (X, Y + 1), (X, Y - 8), 2)
            pygame.draw.polygon(c, OUT, [(X, Y - 7), (X - 7, Y - 12), (X - 1, Y - 4)])
            pygame.draw.polygon(c, (120, 225, 130), [(X, Y - 6), (X - 6, Y - 11), (X - 1, Y - 4)])
            pygame.draw.polygon(c, OUT, [(X, Y - 7), (X + 7, Y - 12), (X + 1, Y - 4)])
            pygame.draw.polygon(c, (120, 225, 130), [(X, Y - 6), (X + 6, Y - 11), (X + 1, Y - 4)])
            pygame.draw.polygon(c, (175, 245, 180), [(X, Y - 9), (X - 2, Y - 12), (X, Y - 11), (X + 2, Y - 12)])
        elif typ == "mech":
            pygame.draw.rect(c, (58, 62, 82), (X - 5, Y + 5, 4, 3), border_radius=1)
            pygame.draw.rect(c, (58, 62, 82), (X + 1, Y + 5, 4, 3), border_radius=1)
            pygame.draw.rect(c, OUT, (X - 6, Y - 3, 12, 8), border_radius=2)
            pygame.draw.rect(c, (130, 140, 168), (X - 5, Y - 2, 10, 6), border_radius=2)
            pygame.draw.rect(c, acc, (X - 2, Y + 1, 4, 2), border_radius=1)
            pygame.draw.rect(c, OUT, (X - 4, Y - 8, 8, 5), border_radius=1)
            pygame.draw.rect(c, acc, (X - 3, Y - 7, 6, 2), border_radius=1)
            pygame.draw.line(c, OUT, (X + 3, Y - 8), (X + 5, Y - 11), 1)
            glow(c, X, Y + 1, 5, (255, 200, 120), 70)
        else:
            for s_ in (-2, 0, 2):
                pygame.draw.polygon(c, OUT, [(X + s_ * 3 - 1, Y - 4), (X + s_ * 3, Y - 11), (X + s_ * 3 + 1, Y - 4)])
                pygame.draw.rect(c, (220, 245, 255), (X + s_ * 3 - 1, Y - 9, 1, 5))
            pygame.draw.polygon(c, OUT, [(X, Y - 6), (X + 6, Y + 1), (X, Y + 9), (X - 6, Y + 1)])
            pygame.draw.polygon(c, (175, 230, 255), [(X, Y - 5), (X + 5, Y + 1), (X, Y + 8), (X - 5, Y + 1)])
            pygame.draw.polygon(c, (235, 250, 255), [(X, Y - 5), (X + 2, Y - 1), (X - 2, Y - 1)])
            pygame.draw.rect(c, (20, 50, 80), (X - 3, Y, 2, 2))
            pygame.draw.rect(c, (20, 50, 80), (X + 1, Y, 2, 2))
        ptext(c, a["name"], X, Y - 18, gl, 9)
        if a["hp"] < a["max_hp"]:
            bw = max(1, int((a["hp"] / a["max_hp"]) * 14))
            pygame.draw.rect(c, (30, 30, 45), (X - 7, Y - 15, 14, 2))
            pygame.draw.rect(c, gl, (X - 6, Y - 15, bw, 1))

    # ---- drawing: UI
    def bar(self, s, x, y, w, h, frac, col, back=(18, 16, 30)):
        pygame.draw.rect(s, back, (x, y, w, h), border_radius=5)
        if frac > 0:
            pygame.draw.rect(s, col, (x + 2, y + 2, max(2, int((w - 4) * clamp(frac, 0, 1))), h - 4), border_radius=4)
        pygame.draw.rect(s, (90, 86, 130), (x, y, w, h), 1, border_radius=5)

    def draw_ui(self, s):
        alive = [q for q in self.players if q is not None]
        pc = len(alive)
        p = self.local_player()
        f = FORMS[p.form]
        self.bar(s, 16, 14, 300, 24, p.hp / p.max_hp, (225, 60, 80))
        text(s, "HP %d / %d" % (p.hp, p.max_hp), 22, 26, 17)
        self.bar(s, 16, 42, 300, 16, p.shield / p.max_shield, (90, 150, 255))
        text(s, "SHIELD", 16, 24, 44, (230, 240, 255))
        ec = (255, 190, 60) if p.form else (90, 220, 255)
        self.bar(s, 16, 62, 300, 16, p.energy / p.max_energy, ec)
        text(s, "MORPH ENERGY", 16, 24, 64, (30, 20, 10) if p.form else (10, 30, 40), shadow=False)
        for i, fm in enumerate(FORMS):
            bx = 16 + i * 52
            sel = i == p.form
            r = pygame.Rect(bx, 86, 48, 48)
            pygame.draw.rect(s, (20, 18, 36), r, border_radius=8)
            pygame.draw.rect(s, fm["accent"] if sel else (70, 66, 100), r, 3 if sel else 1, border_radius=8)
            pygame.draw.circle(s, fm["col"], r.center, 14)
            pygame.draw.circle(s, fm["accent"], r.center, 6)
            text(s, fm["key"], 20, r.x + 5, r.y + 3, fm["accent"])
        text(s, f["name"], 32, 16, 142, f["accent"])
        text(s, f["desc"], 20, 16, 168, (205, 205, 230))
        ready = p.sp_cd == 0 and p.energy >= f["sp_cost"]
        self.bar(s, 16, 192, 160, 12, 1 - p.sp_cd / f["sp_cd"], (120, 255, 140) if ready else (130, 130, 160))
        text(s, "SPECIAL  X   cost %d" % f["sp_cost"], 16, 184, 190)
        self.bar(s, 16, 210, 160, 10, 1 - p.roll_cd / max(1, p.roll_cd_max), (255, 255, 255) if p.roll_cd == 0 else (110, 110, 140))
        text(s, "ROLL  SHIFT", 16, 184, 208)
        if p.buff_t > 0 and p.buff in BUFFS:
            bc = BUFFS[p.buff]["col"]
            self.bar(s, 16, 246, 160, 8, p.buff_t / 1800, bc, (24, 18, 34))
            text(s, p.buff + "  %ds" % int(p.buff_t // 60), 16, 184, 244, bc)
        if p.form == 0:
            wp = WEAPONS[p.weapon]
            text(s, "WEAPON  %s   [TAB / CLICK]" % wp["name"], 20, 16, 232, wp["glow"])
        else:
            text(s, f["passive"], 20, 16, 232, f["accent"])
        if p.form == 0:
            for idx, r in _weapon_slots(p):
                sel = p.weapon == idx
                gl = tuple(WEAPONS[idx]["glow"])
                rr = r
                if sel and p.wswitch > 0:
                    m = int((p.wswitch / 14.0) * 6)
                    rr = pygame.Rect(r.x - m, r.y - m, r.w + 2 * m, r.h + 2 * m)
                    glow(s, rr.centerx, rr.centery, 34, gl, 80)
                pygame.draw.rect(s, (38, 36, 58) if sel else (22, 20, 38), rr, border_radius=10)
                pygame.draw.rect(s, gl if sel else (78, 74, 112), rr, 3 if sel else 1, border_radius=10)
                s.blit(_weapon_icon(idx), (rr.centerx - 19, rr.centery - 16))
                text(s, WEAPONS[idx]["name"], 15, rr.centerx, rr.y + rr.h - 12, gl if sel else (175, 175, 205), center=True)
        if p.morph_cd > 60:
            text(s, "DEVICE COOLING %.1fs" % (p.morph_cd / 60), 20, 16, 256, (255, 150, 90))
        gear = [RELICS[p.relic]["name"] + "  [V]" if p.relic >= 0 else "NO RELIC  [V]"]
        for ra in (self.room.allys or []):
            if ra.get("dead") or ra.get("caged"):
                continue
            gear.append("%s %d/%d" % (ALLY_TYPES[ra["type"]]["name"], ALLY_MAX_FIGHTS - ra.get("fights", 0), ALLY_MAX_FIGHTS))
        if p.pet:
            gear.append("PIP")
        if p.mounted:
            gear.append("ON TANK [G]")
        text(s, "   ".join(gear), 17, 16, 268, (205, 160, 255) if p.relic >= 0 else (150, 150, 190))
        text(s, "SCORE %d" % self.score, 40, SW - 18, 14, (255, 240, 150), right=True)
        text(s, "FLOOR %d    COINS %d" % (self.floor, self.coins), 26, SW - 18, 52, (210, 210, 255), right=True)
        text(s, "BEST %d" % self.hi, 20, SW - 18, 82, (160, 160, 200), right=True)
        if self.mode in ("host", "client"):
            hub = self.host if self.mode == "host" else self.client
            rtt = int(getattr(hub, "rtt_ms", 0))
            pcol = (120, 255, 140) if rtt < 150 else ((255, 220, 90) if rtt < 400 else (255, 120, 90))
            text(s, "HUB PING ~%dms" % rtt, 20, SW - 18, 110, pcol, right=True)
        if pc > 1:
            yy = 280
            for q in alive:
                col = PARTY_COLORS.get(q.pid, (255, 255, 255))
                if q.hp <= 0:
                    text(s, q.name.upper() + "  OUT", 22, 16, yy + 8, (110, 110, 140))
                else:
                    self.bar(s, 16, yy, 160, 12, q.hp / q.max_hp, (225, 60, 80), (24, 18, 34))
                    self.bar(s, 16, yy + 14, 160, 6, q.energy / q.max_energy, (255, 190, 60), (24, 18, 34))
                    text(s, q.name, 22, 184, yy + 2, col)
                yy += 52
            text(s, "CO-OP  %d/%d PLAYERS" % (pc, 1 + MAX_CLIENTS),
                 20, 16, yy + 2, (150, 220, 250))
        if self.mode == "host" and pc < 2:
            text(s, "CO-OP HOST", 30, SW // 2, 190, (150, 255, 180), center=True)
            text(s, "SHARE THIS ROOM CODE:   %s" % self.host_room_code.upper(), 40, SW // 2, 230, (255, 255, 255), center=True)
            text(s, "Your friend presses J and enters this code", 24, SW // 2, 268, (190, 190, 220), center=True)
            text(s, "Both players link up through the game's PHP relay", 24, SW // 2, 300, (190, 190, 220), center=True)
        if self.combo >= 2:
            k = self.combo_t / 170
            text(s, "%d HIT  x%.1f" % (self.combo, self.mult()), 34 + int(5 * k), SW - 18, 106, (255, 150, 60), right=True)
            pygame.draw.rect(s, (255, 150, 60), (SW - 18 - int(160 * k), 140, int(160 * k), 4))
        # minimap
        cells = {}
        for (gx, gy), rm in self.rooms.items():
            adj = any((gx + dx, gy + dy) in self.rooms and self.rooms[(gx + dx, gy + dy)].visited for dx, dy in DIRS.values())
            if rm.visited or adj:
                cells[(gx, gy)] = rm
        if cells:
            gxs = [k[0] for k in cells]
            gys = [k[1] for k in cells]
            mnx, mxx, mny, mxy = min(gxs), max(gxs), min(gys), max(gys)
            pw = max((mxx - mnx + 1) * 30 + 24, 170)
            ph = (mxy - mny + 1) * 20 + 52
            pxx, pty = SW - 14 - pw, 120
            pygame.draw.rect(s, (18, 16, 34), (pxx, pty, pw, ph), border_radius=10)
            pygame.draw.rect(s, (90, 86, 130), (pxx, pty, pw, ph), 1, border_radius=10)
            text(s, "MAP - FLOOR %d" % self.floor, 14, pxx + 10, pty + 8, (190, 190, 230))
            ox = pxx + (pw - (mxx - mnx + 1) * 30) // 2 - mnx * 30
            oy = pty + 26 - mny * 20
            cc = {}
            for (gx, gy) in cells:
                cc[(gx, gy)] = (ox + gx * 30 + 11, oy + gy * 20 + 7)
            for (gx, gy), rm in cells.items():
                for d, (dx, dy) in DIRS.items():
                    n = (gx + dx, gy + dy)
                    if n in cells:
                        if (gx, gy) < n:
                            pygame.draw.line(s, (80, 76, 120), cc[(gx, gy)], cc[n], 2)
                    elif d in rm.doors:
                        pygame.draw.line(s, (80, 76, 120),
                                         (ox + gx * 30 + 11 + dx * 13, oy + gy * 20 + 7 + dy * 9),
                                         (ox + gx * 30 + 11 + dx * 17, oy + gy * 20 + 7 + dy * 13), 2)
            for (gx, gy), rm in cells.items():
                rx, ry = ox + gx * 30, oy + gy * 20
                col = {"start": (110, 160, 255), "combat": (200, 80, 90), "boss": (255, 70, 190),
                       "treasure": (255, 215, 80), "fountain": (90, 210, 255), "elite": (255, 190, 90),
                       "shop": (110, 240, 150), "hub": (255, 225, 130)}[rm.kind]
                if rm.state == "done" and rm.kind == "combat":
                    col = (90, 100, 130)
                if not rm.visited:
                    col = shade(col, 0.35)
                pygame.draw.rect(s, col, (rx, ry, 22, 14), border_radius=3)
                if rm.kind == "boss":
                    pygame.draw.rect(s, WHITE, (rx + 17, ry - 4, 6, 6), border_radius=1)
                elif rm.kind == "elite":
                    pygame.draw.circle(s, (255, 190, 90), (rx + 20, ry - 1), 3)
            ckey = (self.room.gx, self.room.gy)
            if ckey in cells:
                rx, ry = ox + self.room.gx * 30, oy + self.room.gy * 20
                lw = 2 + (self.t // 18) % 2
                pygame.draw.rect(s, WHITE, (rx - lw, ry - lw, 22 + 2 * lw, 14 + 2 * lw), 2, border_radius=4)
            for q in alive:
                if q.hp <= 0:
                    continue
                px2 = int(ox + self.room.gx * 30 + clamp(q.x / RPW, 0.0, 1.0) * 22)
                py2 = int(oy + self.room.gy * 20 + clamp(q.y / RPH, 0.0, 1.0) * 14)
                qcol = PARTY_COLORS.get(q.pid, (255, 255, 255))
                pygame.draw.circle(s, qcol, (px2, py2), 3)
                pygame.draw.circle(s, (10, 8, 20), (px2, py2), 3, 1)
            lx = pxx + 10
            ly = pty + ph - 12
            for lbl, c2 in (("BOSS", (255, 70, 190)), ("ELITE", (255, 190, 90)), ("DONE", (90, 100, 130))):
                pygame.draw.rect(s, c2, (lx, ly - 6, 8, 8), border_radius=2)
                text(s, lbl, 12, lx + 12, ly, (170, 170, 200))
                lx += 52
        for e in self.room.enemies:
            if e.kind == "boss":
                bw = 560
                bx = SW // 2 - bw // 2
                self.bar(s, bx, 18, bw, 24, e.hp / e.max_hp, e.bglow, (24, 10, 30))
                text(s, e.name, 22, SW // 2, 30, WHITE, center=True)
                for i in range(3):
                    pygame.draw.rect(s, e.bglow if e.phase > i else (55, 45, 80),
                                     (SW // 2 + 46 + i * 14, 46, 8, 8), border_radius=2)
        if self.room.state == "fight" and self.room.kind == "combat":
            text(s, "WAVE %d / %d" % (self.room.wave, self.room.waves_total), 22, SW // 2, 64, (255, 200, 110), center=True)
        if self.banner > 0 and self.state == "play":
            a = min(1.0, self.banner / 25)
            text(s, self.banner_txt, int(64 * (0.85 + 0.15 * a)), SW // 2, 170, (255, 255, 255), center=True)
        if self.toast_t > 0:
            text(s, self.toast_txt, 36, SW // 2, 110, (150, 255, 180), center=True)
        if self.dialog and self.state == "play":
            d = self.dialog
            r_ = pygame.Rect(220, SH - 160, 840, 110)
            pygame.draw.rect(s, (20, 18, 40), r_, border_radius=12)
            pygame.draw.rect(s, (120, 230, 170), r_, 3, border_radius=12)
            text(s, d["name"], 30, r_.x + 22, r_.y + 12, (120, 230, 170))
            for k_, ln in enumerate(wrap(d["text"], 62)):
                text(s, ln, 28, r_.x + 22, r_.y + 44 + k_ * 28, (225, 225, 245))
        if self.t < 600 and self.state == "play" and not self.training:
            text(s, "WASD move   Arrows aim + J fire   SHIFT roll   1-5 morph   X special   TAB weapon   F talk   K guide", 24, SW // 2, SH - 22, (200, 200, 230), center=True)
        if self.training:
            self._training_panel(s)

    def _training_panel(self, s):
        n = len(TRAIN_STEPS)
        cur = TRAIN_STEPS[self.train_step]
        if cur[0] == "CHEATSHEET":
            self._cheat_sheet(s)
            return
        pw = 820
        ph = 92
        bx = SW // 2 - pw // 2
        by = SH - 118
        panel = pygame.Rect(bx, by, pw, ph)
        pygame.draw.rect(s, (12, 11, 26), panel, border_radius=14)
        pygame.draw.rect(s, (120, 220, 160), panel, 2, border_radius=14)
        text(s, "TRAINING   -   STEP %d / %d" % (self.train_step + 1, n), 22, panel.x + 20, panel.y + 12, (150, 255, 190))
        text(s, cur[1], 30, panel.x + 20, panel.y + 42, (255, 255, 255))
        text(s, "T = start run      R = restart      ESC = menu      P = pause", 18, panel.x + 20, panel.y + 76, (170, 170, 210))

    def _cheat_sheet(self, s):
        pw, ph = 1000, 430
        x = SW // 2 - pw // 2
        y = SH // 2 - ph // 2 - 10
        r = pygame.Rect(x, y, pw, ph)
        pygame.draw.rect(s, (12, 12, 28), r, border_radius=16)
        pygame.draw.rect(s, (140, 210, 255), r, 3, border_radius=16)
        text(s, "FORMS & WEAPONS REFERENCE", 30, SW // 2, y + 14, (150, 230, 255), center=True)
        fx = x + 26
        text(s, "MORPH FORMS   (1-5)", 22, fx, y + 64, (255, 240, 150))
        yy = y + 100
        for fm in FORMS[1:]:
            text(s, "%s [%s]" % (fm["name"], fm["key"]), 20, fx, yy, fm["accent"])
            text(s, fm["desc"], 17, fx + 140, yy + 2, (215, 215, 235))
            text(s, fm["passive"], 15, fx + 140, yy + 20, (150, 210, 165))
            yy += 46
        wx = x + pw // 2 + 6
        text(s, "WEAPONS   (TAB / CLICK)", 22, wx, y + 64, (255, 240, 150))
        yy = y + 100
        for w in WEAPONS:
            text(s, w["name"], 19, wx, yy, w["glow"])
            text(s, w["desc"], 16, wx + 150, yy + 2, (200, 200, 225))
            yy += 31
        text(s, "PRESS ENTER TO CONTINUE", 20, SW // 2, y + ph - 26, (150, 255, 190), center=True)

    def overlay(self, a):
        o = pygame.Surface((SW, SH))
        o.set_alpha(a)
        screen.blit(o, (0, 0))

    def draw(self):
        pygame.mouse.set_visible(True)
        if self.state == "menu":
            self.draw_menu()
            return
        if self.state in ("join", "joining"):
            if self.host_pending:
                screen.fill(OUT)
                text(screen, "CREATING ONLINE ROOM", 76, SW // 2, 250, (255, 220, 110), center=True)
                text(screen, "CONNECTING TO THE ONLINE NETWORK...", 34, SW // 2, 340, (200, 200, 230), center=True)
                text(screen, "Please wait", 28, SW // 2, 400, (150, 220, 250), center=True)
            else:
                self.draw_join()
            return
        if self.mode == "client" and not self.world_ready:
            self.draw_wait()
            return
        self.draw_world(canvas)
        big = pygame.transform.scale(canvas, (SW, SH))
        ox = oy = 0
        if self.shake:
            ox = random.randint(-self.shake, self.shake)
            oy = random.randint(-self.shake, self.shake)
        screen.fill((0, 0, 0))
        screen.blit(big, (ox, oy))
        if self.flash:
            self.fade_surf.fill(WHITE)
            self.fade_surf.set_alpha(int(150 * self.flash / 9))
            screen.blit(self.fade_surf, (0, 0))
        if self.fade:
            self.fade_surf.fill((0, 0, 0))
            self.fade_surf.set_alpha(int(255 * self.fade / 14))
            screen.blit(self.fade_surf, (0, 0))
        self.draw_ui(screen)
        if self.state == "pause":
            self._pause_panel()
        elif self.state == "shop":
            self.draw_shop(screen)
        elif self.state == "choose":
            self.overlay(175)
            text(screen, "CHOOSE AN UPGRADE", 70, SW // 2, 140, (255, 240, 150), center=True)
            text(screen, "Press 1 / 2 / 3", 30, SW // 2, 185, (200, 200, 230), center=True)
            for i, (n, d, c_) in enumerate(self.upgrades):
                r = pygame.Rect(140 + i * 345, 220, 320, 280)
                pygame.draw.rect(screen, (28, 26, 55), r, border_radius=16)
                pygame.draw.rect(screen, c_, r, 4, border_radius=16)
                text(screen, str(i + 1), 100, r.centerx, r.y + 80, c_, center=True)
                text(screen, n, 42, r.centerx, r.y + 165, WHITE, center=True)
                words, line, y_ = d.split(), "", r.y + 205
                for wd in words:
                    if len(line + wd) > 24:
                        text(screen, line, 26, r.centerx, y_, (210, 210, 235), center=True)
                        y_ += 26
                        line = ""
                    line += wd + " "
                text(screen, line, 26, r.centerx, y_, (210, 210, 235), center=True)
        elif self.state == "over":
            self.overlay(190)
            text(screen, "YOU DIED", 120, SW // 2, 200, (255, 80, 100), center=True)
            text(screen, "Score  %d" % self.score, 56, SW // 2, 300, (255, 240, 150), center=True)
            text(screen, "Floor %d    Kills %d    Bosses %d" % (self.floor, self.kills, self.boss_kills), 34, SW // 2, 360, (210, 210, 240), center=True)
            text(screen, "Coins %d    Best combo %d" % (self.coins, self.best_combo), 34, SW // 2, 396, (210, 210, 240), center=True)
            if self.score >= self.hi and self.score > 0:
                text(screen, "NEW HIGH SCORE!", 44, SW // 2, 436, (120, 255, 150), center=True)
            if self.mode == "client":
                text(screen, "WAITING FOR THE HOST TO RESTART...", 34, SW // 2, 500, WHITE, center=True)
                text(screen, "ESC = leave the session", 30, SW // 2, 540, (190, 190, 220), center=True)
            else:
                text(screen, "ENTER = new game     ESC = menu", 34, SW // 2, 500, WHITE, center=True)
                if self.save_info and self.mode == "solo":
                    text(screen, "C = continue from your last save  (Floor %d)" % self.save_info["floor"], 30, SW // 2, 540,
                         (150, 255, 180), center=True)
        elif self.state == "victory":
            self._victory_panel()
        if self.help:
            self._help_panel()

    def draw_shop(self, s):
        self.overlay(185)
        shop = self.room.shop or []
        text(s, "ROSTAM'S SHOP", 76, SW // 2, 110, (255, 220, 110), center=True)
        text(s, "Your coins: %d" % self.coins, 36, SW // 2, 168, (255, 240, 150), center=True)
        cols = {"hp": (255, 90, 110), "en": (90, 200, 255), "weapon": (255, 190, 90),
                "shield": (200, 200, 230), "upgrade": (150, 255, 160)}
        for i, it in enumerate(shop):
            r = pygame.Rect(90 + i * 275, 215, 255, 270)
            can = self.coins >= it["price"] and not it["sold"]
            col = cols[it["kind"]]
            pygame.draw.rect(s, (28, 26, 55), r, border_radius=16)
            pygame.draw.rect(s, col if not it["sold"] else (70, 70, 90), r, 4, border_radius=16)
            text(s, str(i + 1), 80, r.centerx, r.y + 55, col, center=True)
            text(s, it["name"], 34, r.centerx, r.y + 120, WHITE, center=True)
            for k, ln in enumerate(wrap(it["desc"], 20)):
                text(s, ln, 24, r.centerx, r.y + 155 + k * 24, (210, 210, 235), center=True)
            if it["sold"]:
                text(s, "SOLD", 44, r.centerx, r.bottom - 36, (150, 150, 170), center=True)
            else:
                text(s, "%d coins" % it["price"], 36, r.centerx, r.bottom - 36,
                     (120, 255, 150) if can else (255, 110, 110), center=True)
        text(s, self.shop_msg, 32, SW // 2, 540, (255, 235, 160), center=True)
        text(s, "Press 1-4 to buy     F / Esc to leave", 30, SW // 2, 600, (200, 200, 230), center=True)

    def draw_join(self):
        screen.fill(OUT)
        text(screen, "JOIN ONLINE CO-OP", 84, SW // 2, 90, (255, 220, 110), center=True)
        text(screen, "Enter the room code shared by the host", 30, SW // 2, 150, (200, 200, 230), center=True)
        fields = ((self.jaddr, "ROOM CODE"), (self.jname, "YOUR NAME"))
        yy = 250
        for i, (val, lab) in enumerate(fields):
            text(screen, lab, 24, SW // 2 - 340, yy - 18, (150, 150, 190))
            box = pygame.Rect(SW // 2 - 320, yy, 640, 58)
            pygame.draw.rect(screen, (24, 22, 44), box, border_radius=10)
            pygame.draw.rect(screen, (120, 230, 170) if i == self.jf else (90, 86, 130), box, 3, border_radius=10)
            cur = "|" if i == self.jf and self.state == "join" and (self.t // 30) % 2 == 0 else ""
            shown = val.upper() if i == 0 else val
            if shown:
                text(screen, shown + cur, 36, box.centerx, yy + 29, WHITE, center=True)
            else:
                ph = "ABC234" if i == 0 else "Player"
                text(screen, ph + cur, 28, box.centerx, yy + 29, (110, 110, 140), center=True)
            yy += 110
        text(screen, "ENTER = connect     TAB = next box     ESC = back", 26, SW // 2, yy + 8, (170, 170, 200), center=True)
        if self.jmsg:
            text(screen, self.jmsg, 30, SW // 2, yy + 52, (255, 190, 120), center=True)
        if self.state == "joining":
            text(screen, "CONNECTING...", 60, SW // 2, SH - 90, (255, 240, 150), center=True)

    def draw_wait(self):
        screen.fill(OUT)
        text(screen, "CONNECTED AS  " + self.jname.upper(), 50, SW // 2, SH // 2 - 70, (150, 255, 180), center=True)
        text(screen, "WAITING FOR THE HOST'S WORLD...", 34, SW // 2, SH // 2, (220, 220, 240), center=True)
        text(screen, "ESC = leave the session", 28, SW // 2, SH // 2 + 60, (170, 170, 200), center=True)

    def draw_menu(self):
        t = self.t
        self.t += 1
        if self.menu_room is None:
            self.menu_room = Room(0, 0, "start", 5, ["N", "S", "W", "E"])
            self.menu_room.decorate(1)
            self.menu_room.bake(THEMES[0])
        mr = self.menu_room
        cx = int(RPW / 2 - LW / 2)
        cy = int(RPH / 2 - LH / 2 + 18)
        canvas.fill(OUT)
        canvas.blit(mr.bg, (-cx, -cy))
        th = THEMES[0]
        for (tx, ty) in mr.torches:
            X, Y = tx * T + 8 - cx, ty * T + 3 - cy
            if -20 < X < LW + 20:
                fh = 3 + int(2 * math.sin(t * 0.3 + tx))
                pygame.draw.polygon(canvas, th["torch"], [(X - 2, Y + 2), (X, Y - fh), (X + 2, Y + 2)])
                glow(canvas, X, Y + 12, 34, th["torch"], 95)
        glow(canvas, 160, 74, 24, FORMS[0]["accent"], 66)
        draw_hero(canvas, 160, 72, 0, math.sin(t * 0.02) * 0.4, t, False)
        ptext(canvas, "SHAYAN", 160, 92, FORMS[0]["accent"], 13)
        for i in range(1, 6):
            hx = 44 + (i - 1) * 58
            hy = 116
            glow(canvas, hx, hy, 15, FORMS[i]["accent"], 50)
            draw_hero(canvas, hx, hy, i, math.pi / 2, t, False)
            ptext(canvas, FORMS[i]["name"], hx, hy + 15, FORMS[i]["accent"], 10)
        canvas.blit(self.vig, (0, 0))
        big = pygame.transform.scale(canvas, (SW, SH))
        screen.blit(big, (0, 0))
        text(screen, "AX", 150, SW // 2, 96, WHITE, center=True)
        text(screen, "One wrist device.  Five alien forms.  Endless dungeon.", 32, SW // 2, 176, (170, 230, 255), center=True)
        text(screen, "7 OVERLORDS AWAIT", 20, SW // 2, 210, (200, 150, 190), center=True)
        if (t // 30) % 2 == 0:
            text(screen, "ENTER = SOLO      H = CREATE ONLINE ROOM      J = JOIN WITH ROOM CODE", 34, SW // 2, 568, (255, 240, 120), center=True)
        text(screen, "WASD move   Arrows aim + J fire   SHIFT roll   1-5 morph   X special   TAB weapon   F talk   K guide", 20, SW // 2, 648, (190, 190, 230), center=True)
        text(screen, "Best score: %d" % self.hi, 26, SW - 20, 16, (180, 180, 220), right=True)
        text(screen, "SOUND %d%%   (+ / -)" % int(round(VOL * 100)), 26, 20, 16, (180, 180, 220))
        cont = "      ENTER = CONTINUE  (Floor %d  -  Score %d)" % (self.save_info["floor"], self.save_info["score"]) if self.save_info else ""
        text(screen, "C = TRAINING   (learn the controls)" + cont, 24, SW // 2, 680, (150, 255, 180), center=True)
        if self.menu_msg:
            text(screen, self.menu_msg, 22, SW // 2, 712, (255, 140, 120), center=True)
        if self.cont_ask:
            self._save_modal()

    def _save_modal(self):
        bd = pygame.Surface((SW, SH))
        bd.fill((12, 14, 34))
        bd.set_alpha(215)
        screen.blit(bd, (0, 0))
        si = self.save_info or {}
        pw, ph = 560, 216
        panel = pygame.Rect(SW // 2 - pw // 2, SH // 2 - ph // 2, pw, ph)
        glow(screen, panel.centerx, panel.centery, 240, (110, 205, 165), 55)
        pygame.draw.rect(screen, (24, 22, 46), panel, border_radius=18)
        pygame.draw.rect(screen, (110, 205, 165), panel, 3, border_radius=18)
        text(screen, "CONTINUE YOUR SAVE?", 40, panel.centerx, panel.top + 56, (150, 255, 185), center=True)
        text(screen, "Floor %d      -      Score %d" % (si.get("floor", 1), si.get("score", 0)), 26, panel.centerx,
             panel.top + 110, (220, 220, 245), center=True)
        text(screen, "ENTER = CONTINUE      N = NEW GAME      BACKSPACE = CANCEL", 22, panel.centerx,
             panel.top + 168, (255, 240, 130), center=True)

    def _pause_panel(self):
        bd = pygame.Surface((SW, SH))
        bd.fill((12, 14, 34))
        bd.set_alpha(205)
        screen.blit(bd, (0, 0))
        pw, ph = 640, 384
        panel = pygame.Rect(SW // 2 - pw // 2, 360 - ph // 2, pw, ph)
        glow(screen, panel.centerx, panel.centery, 260, (120, 180, 235), 55)
        pygame.draw.rect(screen, (22, 22, 44), panel, border_radius=18)
        pygame.draw.rect(screen, (120, 170, 230), panel, 3, border_radius=18)
        c = panel.centerx
        pygame.draw.line(screen, (58, 58, 96), (panel.x + 44, panel.top + 138), (panel.right - 44, panel.top + 138), 1)
        pygame.draw.line(screen, (58, 58, 96), (panel.x + 44, panel.top + 264), (panel.right - 44, panel.top + 264), 1)
        text(screen, "PAUSED", 58, c, panel.top + 70, (150, 210, 255), center=True)
        text(screen, "Press P or Esc to resume", 22, c, panel.top + 112, (190, 190, 225), center=True)
        text(screen, "WASD move     Arrows aim + J fire     SHIFT roll", 22, c, panel.top + 170, (205, 205, 235), center=True)
        text(screen, "X special     TAB weapon     F talk / shop     K = guide", 22, c, panel.top + 204, (205, 205, 235), center=True)
        text(screen, "1-5 morph forms     Q = Shayan", 22, c, panel.top + 238, (205, 205, 235), center=True)
        text(screen, "S / F5 save     M save + menu", 24, c, panel.top + 300, (150, 255, 185), center=True)
        text(screen, "SOUND %d%%     + / - volume" % int(round(VOL * 100)), 24, c, panel.top + 340, (150, 255, 185), center=True)

    def _help_panel(self):
        bd = pygame.Surface((SW, SH))
        bd.fill((10, 10, 26))
        bd.set_alpha(210)
        screen.blit(bd, (0, 0))
        pw, ph = 840, 470
        panel = pygame.Rect(SW // 2 - pw // 2, 360 - ph // 2, pw, ph)
        glow(screen, panel.centerx, panel.centery, 300, (120, 180, 235), 55)
        pygame.draw.rect(screen, (22, 22, 44), panel, border_radius=18)
        pygame.draw.rect(screen, (120, 170, 230), panel, 3, border_radius=18)
        text(screen, "CONTROLS", 54, panel.centerx, panel.top + 52, (150, 210, 255), center=True)
        text(screen, "Press K to close", 20, panel.centerx, panel.top + 96, (170, 170, 205), center=True)
        pygame.draw.line(screen, (58, 58, 96), (panel.x + 50, panel.top + 130), (panel.right - 50, panel.top + 130), 1)
        left = [
            ("W A S D", "Move"),
            ("J  /  Z", "Fire"),
            ("Arrows", "Aim + fire"),
            ("SPACE / SH", "Roll / dash"),
            ("1 - 5", "Morph form"),
            ("Q", "Revert to base"),
            ("X", "Special (energy)"),
        ]
        right = [
            ("TAB / B", "Switch weapon"),
            ("F", "Talk / shop"),
            ("G", "Ride hover tank"),
            ("V", "Cycle relic"),
            ("S / F5", "Save (pause)"),
            ("P / ESC", "Pause"),
            ("K", "This guide"),
        ]
        def row(col, key, label, x, y):
            text(screen, key, 24, x, y, (150, 220, 255))
            text(screen, label, 24, x + 220, y, WHITE)
        cx1 = panel.x + 60
        cx2 = panel.x + pw // 2 + 30
        y = panel.top + 160
        for key, label in left:
            row(0, key, label, cx1, y)
            y += 44
        y = panel.top + 160
        for key, label in right:
            row(1, key, label, cx2, y)
            y += 44

    def _victory_panel(self):
        self.overlay(200)
        c = SW // 2
        text(screen, "VICTORY", 104, c, 190, (130, 255, 170), center=True)
        text(screen, "CONGRATULATIONS!", 56, c, 272, (255, 240, 150), center=True)
        text(screen, "You cleared all %d floors, Shayan." % WIN_FLOOR, 34, c, 345, (210, 210, 240), center=True)
        text(screen, "Score  %d" % self.score, 48, c, 430, (255, 240, 150), center=True)
        text(screen, "Floor %d    Kills %d    Bosses %d" % (self.floor, self.kills, self.boss_kills), 30, c, 482,
             (210, 210, 240), center=True)
        if self.score >= self.hi and self.score > 0:
            text(screen, "NEW HIGH SCORE!", 40, c, 524, (120, 255, 150), center=True)
        if self.mode != "client":
            text(screen, "ENTER = new run      C = keep going (endless)      M = menu", 26, c, 578, (150, 255, 185), center=True)



HUB_URL = (os.environ.get("AX_HUB_URL") or os.environ.get("MORPH_HUB_URL")
           or "https://morph-strike.xo.je/index.php").strip()
POLL_EVERY = 0.3
POLL_ACTIVE = 0.15
MAX_CLIENTS = 3
_COOKIE_FILE = os.path.join(os.path.expanduser("~"), ".ax_hub_cookie")
_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"


def _clean_room(room):
    value = "".join(ch for ch in str(room).lower() if ch.isalnum())[:32]
    if len(value) < 4:
        raise ValueError("Room code needs at least 4 letters or numbers.")
    return value


def _gmul(a, b):
    r = 0
    for _ in range(8):
        if b & 1:
            r ^= a
        hi = a & 0x80
        a = ((a << 1) & 0xff) ^ (0x1b if hi else 0)
        b >>= 1
    return r


def _gf_inv(x):
    if x == 0:
        return 0
    r = 1
    base = x
    e = 254
    while e:
        if e & 1:
            r = _gmul(r, base)
        base = _gmul(base, base)
        e >>= 1
    return r


def _sbox_byte(x):
    inv = _gf_inv(x)
    s = inv
    out = inv
    for _ in range(4):
        s = ((s << 1) | (s >> 7)) & 0xff
        out ^= s
    return (out ^ 0x63) & 0xff


_SBOX = [_sbox_byte(i) for i in range(256)]
_INV_SBOX = [0] * 256
for _i, _v in enumerate(_SBOX):
    _INV_SBOX[_v] = _i
_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1b, 0x36]


def _expand_key128(key):
    w = [list(key[4 * i:4 * i + 4]) for i in range(4)]
    for i in range(4, 44):
        t = w[i - 1]
        if i % 4 == 0:
            rot = [t[1], t[2], t[3], t[0]]
            t = [_SBOX[rot[0]] ^ _RCON[i // 4 - 1], _SBOX[rot[1]], _SBOX[rot[2]], _SBOX[rot[3]]]
        w.append([w[i - 4][j] ^ t[j] for j in range(4)])
    return w


def _roundkeys(w):
    rk = []
    for R in range(11):
        row = []
        for c in range(4):
            for r in range(4):
                row.append(w[4 * R + c][r])
        rk.append(row)
    return rk


def _inv_shift_rows(s):
    t = [0] * 16
    for r in range(4):
        for c in range(4):
            t[r + 4 * c] = s[r + 4 * ((c - r) % 4)]
    return t


def _inv_mix_columns(s):
    m = [0] * 16
    for c in range(4):
        col = s[4 * c:4 * c + 4]
        m[4 * c + 0] = _gmul(col[0], 14) ^ _gmul(col[1], 11) ^ _gmul(col[2], 13) ^ _gmul(col[3], 9)
        m[4 * c + 1] = _gmul(col[0], 9) ^ _gmul(col[1], 14) ^ _gmul(col[2], 11) ^ _gmul(col[3], 13)
        m[4 * c + 2] = _gmul(col[0], 13) ^ _gmul(col[1], 9) ^ _gmul(col[2], 14) ^ _gmul(col[3], 11)
        m[4 * c + 3] = _gmul(col[0], 11) ^ _gmul(col[1], 13) ^ _gmul(col[2], 9) ^ _gmul(col[3], 14)
    return m


def _aes128_ecb_decrypt_block(block16, key16):
    w = _expand_key128(list(key16))
    rk = _roundkeys(w)
    s = list(block16)
    s = [a ^ b for a, b in zip(s, rk[10])]
    for rnd in range(9, 0, -1):
        s = [_INV_SBOX[x] for x in s]
        s = _inv_shift_rows(s)
        s = [a ^ b for a, b in zip(s, rk[rnd])]
        s = _inv_mix_columns(s)
    s = [_INV_SBOX[x] for x in s]
    s = _inv_shift_rows(s)
    s = [a ^ b for a, b in zip(s, rk[0])]
    return bytes(s)


def _waf_aes_cbc(data, key16, iv16):
    out = bytearray()
    prev = list(iv16)
    for i in range(0, len(data), 16):
        dec = _aes128_ecb_decrypt_block(list(data[i:i + 16]), key16)
        out += bytes(a ^ b for a, b in zip(dec, prev))
        prev = list(data[i:i + 16])
    return bytes(out)


def _load_cookie():
    try:
        raw = json.load(open(_COOKIE_FILE, "r"))
        if time.time() - float(raw.get("ts", 0)) < 5 * 3600 and raw.get("c"):
            return raw["c"]
    except (OSError, ValueError, TypeError):
        pass
    return None


def _save_cookie(cookie):
    try:
        with open(_COOKIE_FILE, "w") as fh:
            json.dump({"c": cookie, "ts": time.time()}, fh)
    except OSError:
        pass


def _solve_waf():
    for _ in range(5):
        text = _http(None, None, 20.0)
        hexes = re.findall(r'toNumbers\("([0-9a-f]+)"\)', text)
        if len(hexes) >= 3:
            try:
                cookie = _waf_aes_cbc(bytes.fromhex(hexes[2]), bytes.fromhex(hexes[0]), bytes.fromhex(hexes[1])).hex()
                _save_cookie(cookie)
                return cookie
            except (ValueError, IndexError):
                pass
        time.sleep(0.4)
    return None


class _Session:
    def __init__(self):
        u = urllib.parse.urlsplit(HUB_URL)
        self.host = u.netloc
        self.path = u.path or "/"
        self.port = u.port or 443
        self._lock = threading.Lock()
        self._conn = None
        self.rtt_ms = 0

    def raw(self, body, cookie, timeout):
        headers = {"User-Agent": _UA, "Accept": "application/json, text/plain, */*"}
        if body is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if cookie:
            headers["Cookie"] = "__test=" + cookie
        method = "POST" if body is not None else "GET"
        last = None
        for _ in range(2):
            with self._lock:
                try:
                    if self._conn is None:
                        self._conn = http.client.HTTPSConnection(self.host, self.port, timeout=timeout)
                    self._conn.request(method, self.path, body=body, headers=headers)
                    t0 = time.time()
                    data = self._conn.getresponse().read()
                    self.rtt_ms = int((time.time() - t0) * 1000)
                    return data.decode("utf-8", "replace")
                except Exception as exc:
                    last = exc
                    self._conn = None
        raise RuntimeError("relay unreachable: %s" % last)


_SESSION = _Session()


def _http(body, cookie, timeout):
    return _SESSION.raw(body, cookie, timeout)


def _post(params, timeout=8.0):
    body = urllib.parse.urlencode(params).encode("utf-8")
    cookie = _load_cookie() or _solve_waf()
    if not cookie:
        raise RuntimeError("relay unreachable")
    for _ in range(3):
        text = _http(body, cookie, timeout)
        try:
            return json.loads(text)
        except (ValueError, TypeError):
            cookie = _solve_waf()
            if not cookie:
                raise RuntimeError("relay unreachable")
    raise RuntimeError("relay unreachable")


class _Hub:
    def __init__(self, role, name):
        self.role = role
        self.name = name
        self.room = ""
        self.peer = None
        self.host_peer = None
        self.pid = None
        self.peer_map = {}
        self.role_map = {}
        self._next_pid = 1
        self._last_seq = 0
        self._stop = threading.Event()
        self._thread = None
        self.q = queue.Queue()
        self._out = queue.Queue()
        self.rtt_ms = 0

    def _join(self, timeout):
        deadline = time.time() + timeout
        last = "unknown"
        while not self._stop.is_set():
            try:
                r = _post({"action": "join", "room": self.room, "name": self.name, "role": self.role})
            except Exception as exc:
                r = {"error": "network: %s" % exc.__class__.__name__}
            if "peer" in r:
                self.peer = r["peer"]
                return
            last = r.get("error", "unknown")
            if self.role == "host" and last in ("host_taken", "full"):
                raise RuntimeError("Room is already hosted. Press H again for a new code.")
            if self.role == "client" and last == "full":
                raise RuntimeError("Room is full.")
            if time.time() >= deadline:
                if last == "no_host":
                    raise TimeoutError("No host in that room. Double-check the room code.")
                raise TimeoutError("Relay unreachable. Check your connection.")
            time.sleep(1.0)

    def _start_polling(self):
        def loop():
            delay = POLL_EVERY
            while not self._stop.is_set():
                try:
                    while True:
                        p = self._out.get_nowait()
                        try:
                            _post(p, timeout=6.0)
                        except Exception:
                            pass
                except queue.Empty:
                    pass
                try:
                    r = _post({"action": "poll", "room": self.room, "peer": self.peer,
                               "last_seq": self._last_seq}, timeout=6.0)
                    self.rtt_ms = _SESSION.rtt_ms
                    if r.get("error") == "slow_down":
                        delay = 1.0
                    elif r.get("msgs"):
                        delay = POLL_ACTIVE
                    else:
                        delay = POLL_EVERY
                    self._last_seq = max(self._last_seq, int(r.get("seq", 0)))
                    for m in r.get("msgs", []):
                        self._route(m)
                except Exception:
                    delay = min(delay + 0.5, 2.0)
                self._stop.wait(delay)
        self._thread = threading.Thread(target=loop, daemon=True)
        self._thread.start()

    def _route(self, m):
        src = m.get("from")
        try:
            obj = json.loads(m.get("data", ""))
        except (TypeError, ValueError):
            return
        if not isinstance(obj, dict):
            return
        if src == "hub":
            if obj.get("t") == "_joined":
                self._on_joined(obj)
            elif obj.get("t") == "_left":
                self._on_left(obj)
            return
        self._on_peer_msg(src, obj)

    def _on_joined(self, obj):
        pass

    def _on_left(self, obj):
        pass

    def _on_peer_msg(self, src, obj):
        pass

    def _send_to(self, to, obj):
        if self.peer is None:
            return
        payload = json.dumps(obj, separators=(",", ":"))
        self._out.put({"action": "send", "room": self.room, "peer": self.peer, "to": to, "data": payload})

    def _leave(self):
        if self.peer is not None:
            self._out.put({"action": "leave", "room": self.room, "peer": self.peer})

    def _stop_thread(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None


class Host(_Hub):
    def __init__(self, name="Host"):
        super().__init__("host", name[:16])

    def start(self, room, timeout=25.0):
        self.room = _clean_room(room)
        self._join(timeout)
        self._start_polling()
        return self

    def _on_joined(self, obj):
        if obj.get("role") != "client":
            return
        peer = obj.get("peer")
        pid = self._next_pid
        if pid > MAX_CLIENTS:
            self._send_to(peer, {"t": "bye", "why": "full"})
            return
        self._next_pid += 1
        self.peer_map[pid] = peer
        self.role_map[peer] = pid
        self._send_to(peer, {"t": "welcome", "id": pid, "host": self.name})
        self.q.put((pid, {"t": "joined", "name": obj.get("name", "Player%d" % pid)}))

    def _on_left(self, obj):
        peer = obj.get("peer")
        pid = self.role_map.pop(peer, None)
        if pid is not None:
            self.peer_map.pop(pid, None)
            self.q.put((pid, {"t": "left"}))

    def _on_peer_msg(self, src, obj):
        pid = self.role_map.get(src)
        if pid is not None:
            self.q.put((pid, obj))

    def poll(self):
        out = []
        while True:
            try:
                out.append(self.q.get_nowait())
            except queue.Empty:
                return out

    def broadcast(self, obj, only=None):
        if only is not None:
            peer = self.peer_map.get(only)
            if peer:
                self._send_to(peer, obj)
            return
        if self.peer_map:
            for peer in list(self.peer_map.values()):
                self._send_to(peer, obj)
        else:
            self._send_to("all", obj)

    def stop(self):
        self._leave()
        self._stop_thread()


class Client(_Hub):
    def __init__(self):
        super().__init__("client", "Player")
        self.connected = False

    def connect(self, room, name="Player", timeout=30.0):
        self.name = (name or "Player")[:16]
        self.room = _clean_room(room)
        self._join(timeout)
        self.connected = True
        self._start_polling()
        deadline = time.time() + 15.0
        while self.pid is None and time.time() < deadline:
            if not self.connected:
                raise TimeoutError("Host left the room before the handshake finished.")
            time.sleep(0.05)
        if self.pid is None:
            self.close()
            raise TimeoutError("Host is not responding. Try joining again.")
        return self

    def _on_joined(self, obj):
        if obj.get("role") == "host":
            self.host_peer = obj.get("peer")

    def _on_left(self, obj):
        if obj.get("role") == "host" or obj.get("peer") == self.host_peer:
            self.host_peer = None
            self.connected = False
            self.q.put({"t": "bye", "why": "host_left"})

    def _on_peer_msg(self, src, obj):
        if obj.get("t") == "welcome" and self.pid is None:
            try:
                self.pid = int(obj.get("id", 0))
            except (TypeError, ValueError):
                self.pid = 0
        self.q.put(obj)

    def poll(self):
        out = []
        while True:
            try:
                out.append(self.q.get_nowait())
            except queue.Empty:
                return out

    def send(self, obj):
        if not self.connected or self.host_peer is None or self.pid is None:
            return False
        self._send_to(self.host_peer, obj)
        return True

    def close(self):
        self.connected = False
        self._leave()
        self._stop_thread()


def main():
    global window, fullscreen
    load_settings()
    init_sounds()
    apply_volume()
    g = Game()
    int_scale, win_size = False, (SW, SH)
    while True:
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                if g.host:
                    g.host.stop()
                if g.client:
                    g.client.close()
                g.save_on_exit()
                pygame.quit()
                sys.exit()
            if ev.type == pygame.VIDEORESIZE and not fullscreen:
                win_size = (max(640, ev.w), max(360, ev.h))
                window = pygame.display.set_mode(win_size, pygame.RESIZABLE)
            if ev.type == pygame.KEYDOWN and ev.key == pygame.K_F11:
                fullscreen = not fullscreen
                window = pygame.display.set_mode((0, 0), pygame.FULLSCREEN) if fullscreen \
                    else pygame.display.set_mode(win_size, pygame.RESIZABLE)
                continue
            if ev.type == pygame.KEYDOWN and ev.key == pygame.K_F10:
                int_scale = not int_scale
                continue
            g.event(ev)
        kp = pygame.key.get_pressed()
        ks = KState(set(g.pressed) | {k for k in NET_KEYS if kp[k]})
        g.update(ks)
        g.net_tick(ks)
        g.draw()
        ww, wh = window.get_size()
        if int_scale:
            sc = max(1, int(min(ww / SW, wh / SH)))
            size = (SW * sc, SH * sc)
            frame = screen if size == (SW, SH) else pygame.transform.scale(screen, size)
            window.fill((8, 8, 16))
            window.blit(frame, ((ww - size[0]) // 2, (wh - size[1]) // 2))
        else:
            window.fill((8, 8, 16))
            fit = min(ww / SW, wh / SH)
            fw, fh = max(1, int(SW * fit)), max(1, int(SH * fit))
            window.blit(pygame.transform.scale(screen, (fw, fh)), ((ww - fw) // 2, (wh - fh) // 2))
        pygame.display.flip()
        clock.tick(FPS)


if __name__ == "__main__":
    main()
