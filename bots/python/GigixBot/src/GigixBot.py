"""GigixBot v12 — 集成移植 MizumoriBot 的 Defense 防御系统（Apache-2.0，署名复用）。

Defense.py 来自 MizumoriBot 0.6.0-rc1 by saka2279（Apache-2.0），经授权许可复用并适配。
防御：能量台账推断敌方开火 → 波传播 → 仿真选路（orbit±1 × brake）选危险度最低方向。
机动：绕敌轨道行驶 + 墙面平滑。火控：圆形/线性迭代预测 + Mizumori 式火力。
"""
import math
import os

from robocode_tank_royale.bot_api.bot import Bot
from robocode_tank_royale.bot_api.bot_info import BotInfo
from robocode_tank_royale.bot_api.events import (
    ScannedBotEvent,
    HitByBulletEvent,
    HitWallEvent,
    HitBotEvent,
    BulletHitBotEvent,
    BulletHitWallEvent,
    DeathEvent,
    RoundStartedEvent,
    SkippedTurnEvent,
)

from Defense import Defense


def relative(angle: float) -> float:
    return (angle + 180) % 360 - 180


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def intercept(enemy: dict, origin: tuple, arena: tuple, bullet_speed: float,
              delay: int) -> tuple:
    """离散圆形预测（移植自 MizumoriBot intercept）。"""
    x, y = enemy["x"], enemy["y"]
    heading = math.radians(enemy["direction"])
    rate = math.radians(clamp(enemy.get("rate", 0.0), -10, 10))
    for tick in range(1, 121):
        x = clamp(x + math.cos(heading) * enemy["speed"], 18, arena[0] - 18)
        y = clamp(y + math.sin(heading) * enemy["speed"], 18, arena[1] - 18)
        heading += rate
        if tick > delay and (tick - delay) * bullet_speed >= math.hypot(x - origin[0], y - origin[1]):
            break
    return x, y


class GigixBot(Bot):
    def __init__(self) -> None:
        super().__init__(BotInfo.from_file(
            str(os.path.join(os.path.dirname(__file__), "..", "GigixBot.json"))))
        self._defense = Defense("safe")
        self.enemy = None
        self.orbit = 1
        self.last_reverse = -100
        self.escape_until = 0
        self._startup_guard = False
        self._startup_watch = False

    # ================= 生命周期 =================
    def on_round_started(self, e) -> None:
        del e
        self._defense.new_round()
        self.enemy = None
        self._round_count = getattr(self, "_round_count", 0) + 1
        self.orbit = 1 if self._round_count % 2 else -1
        self.last_reverse = -100
        self.escape_until = 0
        self._startup_guard = False
        self._startup_watch = False

    def run(self) -> None:
        self._defense.new_round()
        self.enemy = None
        self.orbit = 1 if self._round_count % 2 else -1
        self.last_reverse = -100
        self.escape_until = 0
        self._startup_guard = False
        self._startup_watch = False
        self.set_fire_assist(False)
        while self.running:
            self._step()
            self.go()

    def _step(self) -> None:
        self._defense.update(self)
        defensive_speed = self._defense.control(self)
        enemy = self.enemy
        fresh = enemy is not None and self.turn_number - enemy["turn"] <= 12
        if fresh:
            distance = math.hypot(enemy["x"] - self.x, enemy["y"] - self.y)
            bearing = self.direction_to(enemy["x"], enemy["y"])
            radar_error = relative(bearing - self.radar_direction)
            self.radar_turn_rate = clamp(2 * radar_error + (4 if radar_error >= 0 else -4), -45, 45)
            desired = bearing + self.orbit * (90 + clamp((270 - distance) * .16, -35, 35))
            self._aim(enemy, distance)
        else:
            self.radar_turn_rate = 45
            self.gun_turn_rate = 15
            desired = self.direction_to(self.arena_width / 2, self.arena_height / 2) + 50

        if self.turn_number < self.escape_until:
            desired = self.direction_to(self.arena_width / 2, self.arena_height / 2)

        for _ in range(72):
            a = math.radians(desired)
            px, py = self.x + 145 * math.cos(a), self.y + 145 * math.sin(a)
            if 45 < px < self.arena_width - 45 and 45 < py < self.arena_height - 45:
                break
            desired += self.orbit * 5
        error = relative(desired - self.direction)
        drive = 1
        if abs(error) > 90:
            error = relative(error + 180)
            drive = -1
        requested_speed = drive * (5 if abs(error) > 45 else 8)
        self.turn_rate = error
        self.target_speed = requested_speed if defensive_speed is None else defensive_speed

    # ================= 火控 =================
    def _aim(self, enemy: dict, distance: float) -> None:
        power = 2.5 if distance < 330 else 1.7
        if distance < 140:
            power = 3.0
        if self.energy < 18:
            power = min(power, 1.0)
        power = min(power, max(.1, (enemy["energy"] + 2) / 6))
        power = min(power, max(0, self.energy - .5))
        speed = self.calc_bullet_speed(power)
        px, py = intercept(enemy, (self.x, self.y),
                           (self.arena_width, self.arena_height), speed,
                           max(0, self.turn_number - enemy["turn"]) + 1)
        self.gun_turn_rate = relative(self.direction_to(px, py) - self.gun_direction)
        tolerance = 1.6 * math.degrees(math.atan2(12, max(distance, 1)))
        if self.gun_heat == 0 and abs(self.gun_turn_rate) < tolerance and power >= .1:
            self.set_fire(power)

    # ================= 扫描与事件 =================
    def on_scanned_bot(self, e: ScannedBotEvent) -> None:
        old = self.enemy
        rate = 0.0
        if old and old["id"] == e.scanned_bot_id and e.turn_number > old["turn"]:
            rate = relative(e.direction - old["direction"]) / (e.turn_number - old["turn"])
        stationary = 0
        if old and old["id"] == e.scanned_bot_id and 0 < e.turn_number - old["turn"] <= 2 \
                and abs(e.speed) < 1 and abs(old["speed"]) < 1:
            stationary = old.get("stationary", 0) + e.turn_number - old["turn"]
        self.enemy = dict(stationary=stationary, id=e.scanned_bot_id,
                          x=e.x, y=e.y, direction=e.direction, speed=e.speed,
                          energy=e.energy, turn=e.turn_number, rate=rate)
        self._defense.observe(self.enemy)

    def on_hit_by_bullet(self, e: HitByBulletEvent) -> None:
        self._defense.gain(e.turn_number, e.bullet.power)
        self._defense.hit(self, e)
        self._reverse()

    def on_hit_wall(self, e: HitWallEvent) -> None:
        del e
        self._reverse()
        self.escape_until = self.turn_number + 25

    def on_hit_bot(self, e: HitBotEvent) -> None:
        self._defense.collision(e.turn_number)
        self._reverse()
        self.escape_until = self.turn_number + 15

    def on_bullet_hit(self, e: BulletHitBotEvent) -> None:
        self._defense.damage(e.turn_number, e.damage)
        if self.enemy and e.bullet.owner_id != self.enemy.get("id"):
            pass

    def on_bot_death(self, e) -> None:
        if self.enemy and e.victim_id == self.enemy["id"]:
            self.enemy = None

    def on_bot_death(self, e) -> None:
        if self.enemy and e.victim_id == self.enemy["id"]:
            self.enemy = None

    def on_death(self, e: DeathEvent) -> None:
        del e
        print(f"DEATH turn={self.turn_number} energy={self.energy:.1f}")

    def on_skipped_turn(self, e: SkippedTurnEvent) -> None:
        del e
        print(f"SKIP turn {self.turn_number}")

    def _reverse(self) -> None:
        if self.turn_number - self.last_reverse >= 20:
            self.orbit *= -1
            self.last_reverse = self.turn_number


def main() -> None:
    GigixBot().start()


if __name__ == "__main__":
    main()
