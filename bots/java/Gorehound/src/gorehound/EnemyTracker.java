package gorehound;

import java.util.ArrayList;
import java.util.List;

/**
 * Storia dell'avversario nel round e rilevamento dei suoi spari dal calo di energia.
 */
public final class EnemyTracker {

    private final Arena arena;
    private final List<Snap> history = new ArrayList<>();
    private double gunHeat;
    private double gunCoolingRate;

    /** Correzioni di energia note del turno corrente, da sommare prima di confrontare. */
    private double damageDealtThisTurn;
    private double energyGainedThisTurn;
    private boolean collidedThisTurn;

    public EnemyTracker(Arena arena, double gunCoolingRate) {
        this.arena = arena;
        this.gunCoolingRate = gunCoolingRate;
        this.gunHeat = 3.0;
    }

    public void onMyBulletHitEnemy(double damage) {
        damageDealtThisTurn += damage;
    }

    public void onEnemyBulletHitMe(double power) {
        energyGainedThisTurn += 3 * power;
    }

    public void onCollision() {
        collidedThisTurn = true;
    }

    /** Calo di calore del cannone nemico a ogni turno, anche senza scansione. */
    public void tick() {
        gunHeat = Math.max(0, gunHeat - gunCoolingRate);
    }

    /**
     * Registra una scansione. Restituisce la potenza dello sparo rilevato in questo turno, oppure 0.
     */
    public double onScan(Snap s) {
        double fired = 0;
        Snap prev = last();
        if (prev != null && prev.time() == s.time() - 1) {
            double expected = prev.energy() - damageDealtThisTurn + energyGainedThisTurn;
            if (collidedThisTurn) expected -= 0.6;
            if (hitWall(prev, s)) expected -= Physics.wallDamage(prev.speed());
            double drop = expected - s.energy();
            if (drop >= Physics.MIN_FIREPOWER - 0.001 && drop <= Physics.MAX_FIREPOWER + 0.001
                    && gunHeat <= gunCoolingRate + 0.001) {
                fired = Geo.clamp(drop, Physics.MIN_FIREPOWER, Physics.MAX_FIREPOWER);
                gunHeat = Physics.gunHeat(fired);
            }
        }
        history.add(s);
        damageDealtThisTurn = 0;
        energyGainedThisTurn = 0;
        collidedThisTurn = false;
        return fired;
    }

    private boolean hitWall(Snap prev, Snap now) {
        return Math.abs(prev.speed()) > 2 && now.speed() == 0
                && arena.wallDistance(now.x(), now.y()) < Physics.BOT_RADIUS + 1;
    }

    public Snap last() {
        return history.isEmpty() ? null : history.get(history.size() - 1);
    }

    /** Scansione di n turni fa rispetto all'ultima (0 = ultima), o null. */
    public Snap back(int n) {
        int i = history.size() - 1 - n;
        return i >= 0 ? history.get(i) : null;
    }

    /** Velocità angolare del corpo (radianti/turno) stimata dalle ultime due scansioni consecutive. */
    public double headingChange() {
        Snap a = back(1);
        Snap b = back(0);
        if (a == null || b == null || b.time() - a.time() != 1) return 0;
        return Geo.rel(b.heading() - a.heading());
    }

    /** Turni dall'ultima inversione della velocità laterale (rispetto all'osservatore). */
    public int timeSinceReverse(double ox, double oy) {
        Snap now = last();
        if (now == null) return 0;
        double dir = Math.signum(now.lateralVelocity(ox, oy));
        for (int n = 1; n < history.size(); n++) {
            Snap s = back(n);
            double d = Math.signum(s.lateralVelocity(ox, oy));
            if (d != 0 && dir != 0 && d != dir) return n;
        }
        return history.size();
    }

    /** Storia delle scansioni del round (la più recente in fondo). */
    public List<Snap> history() {
        return history;
    }

    public double gunHeat() {
        return gunHeat;
    }
}
