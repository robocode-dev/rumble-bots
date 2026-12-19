"""XiaoQi - a 1v1 Tank Royale bot.

Strategy:
  * Tick-driven control loop (setters only, no blocking moves).
  * Radar locked onto the enemy's predicted position; continuous sweep when lost.
  * Iterative linear-lead gun aiming with wall-bounce reflection in the prediction.
  * Circular strafing orbit around the enemy with wall avoidance and random direction flips.
  * Dodges by reversing orbit direction when the enemy fires (energy drop) or when hit.
  * Adaptive firepower (finisher / long-range fast shots / energy saving).
"""

import math
import os
import random

from robocode_tank_royale.bot_api.bot import Bot
from robocode_tank_royale.bot_api.color import Color
from robocode_tank_royale.bot_api.events import (
    BulletHitBotEvent,
    HitByBulletEvent,
    HitWallEvent,
    RoundStartedEvent,
    ScannedBotEvent,
    TickEvent,
)

BOT_HALF = 18.0  # bounding circle radius of a tank


def _wrap360(a: float) -> float:
    return a % 360.0


def _rel(a: float) -> float:
    """Normalize an angle to (-180, 180]."""
    a = a % 360.0
    if a > 180.0:
        a -= 360.0
    return a


def _fold(v: float, lo: float, hi: float) -> float:
    """Reflect a coordinate into [lo, hi] (used to predict wall bounces)."""
    span = hi - lo
    if span <= 0.0:
        return lo
    m = (v - lo) % (2.0 * span)
    if m > span:
        m = 2.0 * span - m
    return lo + m


class XiaoQi(Bot):
    def __init__(self) -> None:
        super().__init__()
        self._reset_round()

    # ------------------------------------------------------------------ state
    def _reset_round(self) -> None:
        self._rng = random.Random(20261218)
        self.enemy = None            # dict: x, y, direction, speed, energy
        self.enemy_seen_turn = -999
        self.orbit_dir = 1
        self.orbit_switch_turn = 0
        self.last_hit_enemy_turn = -999
        self.last_tick = 0
        self._sweep_phase = 0

    def run(self) -> None:
        self._reset_round()
        cyan = Color.from_rgb(0x3F, 0xF0, 0xFF)
        self.body_color = cyan
        self.turret_color = Color.from_rgb(0xBF, 0xF8, 0xFF)
        self.radar_color = Color.from_rgb(0xFF, 0xB3, 0x47)
        self.scan_color = Color.from_rgb(0xFF, 0xB3, 0x47)
        self.bullet_color = Color.from_rgb(0xFF, 0xF2, 0xCC)
        while self.running:
            self.go()

    # ---------------------------------------------------------------- events
    def on_round_started(self, e: RoundStartedEvent) -> None:
        del e
        self._reset_round()

    def on_scanned_bot(self, e: ScannedBotEvent) -> None:
        prev = self.enemy
        if prev is not None:
            drop = prev["energy"] - e.energy
            # Energy drop that is not caused by our own bullet means the enemy fired.
            if drop > 0.09 and (e.turn_number - self.last_hit_enemy_turn) > 3:
                self._flip_orbit(e.turn_number, 70, 150)
        self.enemy = {
            "x": float(e.x),
            "y": float(e.y),
            "direction": float(e.direction),
            "speed": float(e.speed),
            "energy": float(e.energy),
        }
        self.enemy_seen_turn = e.turn_number

    def on_hit_by_bullet(self, e: HitByBulletEvent) -> None:
        self._flip_orbit(e.turn_number, 50, 120)

    def on_bullet_hit_bot(self, e: BulletHitBotEvent) -> None:
        self.last_hit_enemy_turn = e.turn_number

    def on_hit_wall(self, e: HitWallEvent) -> None:
        self._flip_orbit(e.turn_number, 60, 140)

    def _flip_orbit(self, turn: int, lo: int, hi: int) -> None:
        self.orbit_dir = -self.orbit_dir
        self.orbit_switch_turn = turn + self._rng.randint(lo, hi)

    # ------------------------------------------------------------- helpers
    def _turn_body_to(self, rel: float) -> None:
        if rel >= 0.0:
            self.set_turn_left(rel)
        else:
            self.set_turn_right(-rel)

    def _turn_gun_to(self, rel: float) -> None:
        if rel >= 0.0:
            self.set_turn_gun_left(rel)
        else:
            self.set_turn_gun_right(-rel)

    def _turn_radar_to(self, rel: float) -> None:
        if rel >= 0.0:
            self.set_turn_radar_left(rel)
        else:
            self.set_turn_radar_right(-rel)

    def _enemy_pos_at(self, turns_ahead: float):
        """Predict enemy position `turns_ahead` turns from its last scan, with wall bounces."""
        e = self.enemy
        if e is None:
            return None
        rad = math.radians(e["direction"])
        vx = e["speed"] * math.sin(rad)
        vy = e["speed"] * math.cos(rad)
        w = float(self.arena_width)
        h = float(self.arena_height)
        px = _fold(e["x"] + vx * turns_ahead, BOT_HALF, w - BOT_HALF)
        py = _fold(e["y"] + vy * turns_ahead, BOT_HALF, h - BOT_HALF)
        return px, py

    def _choose_power(self, dist: float) -> float:
        my_e = self.energy
        enemy_e = self.enemy["energy"] if self.enemy is not None else 100.0
        if my_e < 12.0:
            power = 1.0
        elif enemy_e < 10.0:
            power = 3.0
        elif dist > 420.0:
            power = 1.5
        elif dist > 260.0:
            power = 2.0
        else:
            power = 2.5 if my_e > 35.0 else 2.0
        return max(0.1, min(3.0, power, my_e - 0.6))

    # --------------------------------------------------------------- control
    def on_tick(self, e: TickEvent) -> None:
        t = e.turn_number
        self.last_tick = t

        if self.enemy is None:
            self.set_turn_radar_left(360.0)  # continuous radar sweep
            self._move(t)
            return

        age = max(0, t - self.enemy_seen_turn)
        if age > 12:
            # Lost the target for a while: sweep and drift.
            self.enemy = None
            self.set_turn_radar_left(360.0)
            self._move(t)
            return

        pos = self._enemy_pos_at(age)
        ex, ey = pos

        # Radar: keep locked on the enemy's current (predicted) position.
        rb = self.radar_bearing_to(ex, ey)
        self._turn_radar_to(rb)

        # Gun: iterative linear lead using bullet speed of the chosen firepower.
        dist = math.hypot(ex - self.x, ey - self.y)
        power = self._choose_power(dist)
        bullet_speed = self.calc_bullet_speed(power)
        flight = dist / bullet_speed
        px, py = self._enemy_pos_at(age + flight)
        for _ in range(3):
            flight = math.hypot(px - self.x, py - self.y) / bullet_speed
            px, py = self._enemy_pos_at(age + flight)

        gb = self.gun_bearing_to(px, py)
        self._turn_gun_to(gb)

        if self.gun_heat <= 0.0 and self.energy > power + 0.6:
            tolerance = max(1.0, math.degrees(math.atan2(BOT_HALF, max(40.0, dist))) * 0.9)
            if abs(gb) <= tolerance:
                self.set_fire(power)

        self._move(t)

    def _move(self, t: int) -> None:
        w = float(self.arena_width)
        h = float(self.arena_height)
        cx, cy = w * 0.5, h * 0.5

        if self.enemy is None:
            want = self.direction_to(cx, cy)
            self._turn_body_to(_rel(want - self.direction))
            self.target_speed = 4.0
            return

        if t >= self.orbit_switch_turn:
            self._flip_orbit(t, 80, 180)

        age = max(0, t - self.enemy_seen_turn)
        ex, ey = self._enemy_pos_at(age)
        dist = math.hypot(ex - self.x, ey - self.y)

        # Orbit offset: approach when far, back off when too close, strafe at mid range.
        off = 90.0
        if dist > 380.0:
            off = 68.0
        elif dist < 170.0:
            off = 112.0

        enemy_abs = self.direction_to(ex, ey)
        want = _wrap360(enemy_abs + self.orbit_dir * off)

        # Wall avoidance: if the look-ahead point leaves the safe box, steer to the center.
        margin = 58.0
        look = 75.0
        rad = math.radians(want)
        lx = self.x + math.sin(rad) * look
        ly = self.y + math.cos(rad) * look
        if lx < margin or lx > w - margin or ly < margin or ly > h - margin:
            want = self.direction_to(cx, cy)
            self.orbit_dir = -self.orbit_dir

        self._turn_body_to(_rel(want - self.direction))
        self.target_speed = 8.0


def main() -> None:
    if os.environ.get("RUMBLE_SMOKE") == "1":
        print("RUMBLE_SMOKE_READY XiaoQi")
        return
    XiaoQi().start()


if __name__ == "__main__":
    main()
