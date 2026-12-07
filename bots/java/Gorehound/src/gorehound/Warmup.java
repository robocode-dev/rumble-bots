package gorehound;

import java.util.ArrayList;
import java.util.List;

/**
 * Riscaldamento: prima di collegarsi al server fa girare mira e movimento su un duello finto, così Java ha già
 * caricato e compilato il codice quando la battaglia inizia (altrimenti il primo round perde decine di turni).
 * Usa istanze proprie: non tocca nulla di ciò che il bot impara in battaglia.
 */
final class Warmup {

    private Warmup() {
    }

    static void run(int turns) {
        Arena arena = new Arena(800, 600);
        Gun gun = new Gun();
        Surfer surfer = new Surfer();
        gun.startRound(arena);
        surfer.startRound(arena);
        EnemyTracker enemy = new EnemyTracker(arena, 0.1);
        List<Snap> mine = new ArrayList<>();
        MoveSim me = new MoveSim(200, 300, 0, 0, 0);
        MoveSim en = new MoveSim(600, 300, Math.PI / 2, 0, 0);
        double heat = 3;
        for (int t = 1; t <= turns; t++) {
            Snap meS = new Snap(t, me.x, me.y, me.heading, me.speed, 100);
            mine.add(meS);
            enemy.tick();
            Snap prev = enemy.last();
            Snap enS = new Snap(t, en.x, en.y, en.heading, en.speed, 100 - (heat == 0 ? 2 : 0));
            enemy.onScan(enS);
            heat = Math.max(0, heat - 0.1);
            if (heat == 0 && prev != null) {
                surfer.onEnemyFire(t, 2, prev, meS, mine, mine.size() - 1);
                heat = 1.4;
            }
            if (t % 37 == 0) surfer.learnFromBullet(t, 2, me.x, me.y, Geo.angle(en.x, en.y, me.x, me.y), true);
            gun.update(t, enS);
            surfer.update(t, meS);
            double[] cmd = surfer.move(t, meS, enS);
            Gun.Aim aim = gun.aim(t, meS, enemy, 1.95);
            if (t % 15 == 0) gun.markLastReal();
            me.step(arena, cmd[0], cmd[1] + aim.angle() * 0);
            en.step(arena, (t / 40) % 2 == 0 ? 8 : -8, Math.toRadians(4));
            if (mine.size() > 400) mine.subList(0, 200).clear();
        }
    }
}
