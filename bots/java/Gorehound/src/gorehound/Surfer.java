package gorehound;

import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;

/**
 * Wave surfing. Per ogni sparo nemico rilevato si crea un'onda; si impara dove il nemico tende a mirare
 * (dai colpi subiti e dai proiettili intercettati) e si sceglie l'opzione di movimento che porta nella zona
 * meno pericolosa quando le prime due onde arrivano.
 *
 * Opzioni: orbita in un verso o nell'altro, fermo, oppure frenata di qualche turno e poi orbita
 * (il server ferma il bot all'istante con velocità obiettivo 0).
 */
public final class Surfer {

    // Segmentazione: distanza (3) x mia velocità laterale (3) + 1 globale.
    private static final int SEGMENTS = 9;
    private static final int GLOBAL = SEGMENTS;
    private static final double PREFERRED_DISTANCE = 450;
    private static final int BRAKE_TICKS = 4;
    /** Sotto questa distanza un percorso è penalizzato (contatto a 36). */
    private static final double CLOSE_DISTANCE = 110;
    /**
     * Un'opzione di schivata: verso dell'orbita (0 = fermo), turni di frenata iniziale, velocità massima,
     * turno in cui invertire il verso (-1 = mai), correzione dell'angolo di fuga (+ = più larga, si allontana).
     */
    private record Option(int dir, int brake, double maxSpeed, int reverseAt, double attack, String label) {
        /** Opzioni che rallentano o tornano indietro: davanti a chi carica ci farebbero raggiungere. */
        boolean slow() {
            return dir == 0 || brake > 0 || maxSpeed < Physics.MAX_SPEED || reverseAt >= 0;
        }
    }

    private static final List<Option> OPTIONS = buildOptions();

    private static List<Option> buildOptions() {
        List<Option> o = new ArrayList<>();
        o.add(new Option(0, 0, 0, -1, 0, "fermo"));
        for (int d : new int[]{1, -1}) {
            String v = d > 0 ? "+" : "-";
            o.add(new Option(d, 0, 8, -1, 0, v));
            o.add(new Option(d, BRAKE_TICKS, 8, -1, 0, "frena" + v));
            if (Config.MORE_OPTIONS) {
                // 0.5.1: punti intermedi lungo l'orbita, ritorni indietro, orbite più larghe o più strette.
                o.add(new Option(d, 0, 5, -1, 0, "lento5" + v));
                o.add(new Option(d, 0, 2, -1, 0, "lento2" + v));
                o.add(new Option(d, 0, 8, 6, 0, "inverte6" + v));
                o.add(new Option(d, 0, 8, 12, 0, "inverte12" + v));
                o.add(new Option(d, 0, 8, -1, 0.3, "largo" + v));
                o.add(new Option(d, 0, 8, -1, -0.3, "stretto" + v));
            }
        }
        return o;
    }

    /** Statistiche di pericolo: sopravvivono tra i round. Oblio leggero per seguire avversari che cambiano. */
    private final Bins danger = new Bins(SEGMENTS + 1, 0.97);
    private int learned;

    // Modello di pericolo TM (0.3.1): pochi esempi (i colpi del nemico), quindi molti ripassi.
    private final TmGfModel tmDanger = Config.TM_SURF ? new TmGfModel(200, 30, 5, 8, 400, 50, 37) : null;
    /** Accuratezza recente dei due modelli: probabilità media assegnata al GuessFactor vero. */
    private double binsScore = 1.0 / Bins.BINS;
    private double tmScore = 0;
    private boolean useTm;

    // Appiattimento (0.5.0): tm-self impara dove siamo andati davvero a ogni onda nemica, cioè quello che
    // impara il cannone nemico. Il surfing evita anche quei settori, tanto più quanto il nemico ci colpisce.
    private final TmGfModel tmSelf = Config.FLATTENER ? new TmGfModel(200, 60, 8, 8, 2000, 4, 41) : null;
    /** Spari nemici risolti e colpi subiti, media mobile su ~100 spari (prima ipotesi: 10%). */
    private double enemyShots = 10, enemyHits = 1;

    private final List<Wave> waves = new ArrayList<>();
    private Arena arena;
    private double orbitDir = 1;
    private int lastFlip;
    private int hitsTaken;

    // Diagnostica del round.
    int roundWaves;
    int roundHitsMatched;
    int roundHitsUnmatched;
    int roundClashesMatched;

    public void startRound(Arena arena) {
        this.arena = arena;
        waves.clear();
        roundWaves = 0;
        roundHitsMatched = 0;
        roundHitsUnmatched = 0;
        roundClashesMatched = 0;
    }

    /**
     * Onda nemica: il colpo rilevato al turno N è partito dalla posizione nemica del turno N-1,
     * mirando (al più tardi) con i dati del turno N-2. Riferimento: la mia posizione al turno N-2.
     */
    public void onEnemyFire(int time, double power, Snap enemyPrev, Snap meAtAim) {
        onEnemyFire(time, power, enemyPrev, meAtAim, null, -1);
    }

    /** Come sopra, con la mia storia per descrivere la situazione ai modelli TM. */
    public void onEnemyFire(int time, double power, Snap enemyPrev, Snap meAtAim, List<Snap> myHistory, int aimIndex) {
        double ref = Geo.angle(enemyPrev.x(), enemyPrev.y(), meAtAim.x(), meAtAim.y());
        double lat = meAtAim.lateralVelocity(enemyPrev.x(), enemyPrev.y());
        double latDir = Math.abs(lat) > 0.1 ? Math.signum(lat) : orbitDir;
        double dist = Geo.dist(enemyPrev.x(), enemyPrev.y(), meAtAim.x(), meAtAim.y());
        Wave w = new Wave(enemyPrev.x(), enemyPrev.y(), time - 1, power, ref, latDir, segment(dist, lat));
        // Un cannone lineare mira circa a |velocità laterale| / 8 del massimo angolo di fuga.
        w.linearGf = Math.min(Math.abs(lat) / Physics.MAX_SPEED, 1.0);
        if (Config.TM_SURF && myHistory != null && aimIndex >= 0) {
            int inAir = 0;
            double nearest = 99;
            for (Wave o : waves) {
                double remaining = (o.distanceTo(meAtAim.x(), meAtAim.y()) - o.traveled(time)) / o.speed;
                if (remaining > 0) {
                    inAir++;
                    nearest = Math.min(nearest, remaining);
                }
            }
            w.bits = Situation.encode(myHistory, aimIndex, enemyPrev.x(), enemyPrev.y(), w.speed, inAir,
                    Math.round(nearest), arena, enemyPrev);
        }
        waves.add(w);
        roundWaves++;
    }

    /** Un proiettile nemico (colpo subito o intercettato): impara il GuessFactor a cui ha mirato. */
    public void learnFromBullet(int time, double power, double bx, double by, double direction, boolean hitMe) {
        double speed = Physics.bulletSpeed(power);
        Wave best = null;
        double bestErr = Double.MAX_VALUE;
        for (Wave w : waves) {
            if (Math.abs(w.speed - speed) > 0.01) continue;
            double err = Math.abs(w.traveled(time) - w.distanceTo(bx, by));
            if (err < bestErr) {
                bestErr = err;
                best = w;
            }
        }
        if (best == null || bestErr > 2 * speed + 5) {
            if (hitMe) roundHitsUnmatched++;
            return;
        }
        if (hitMe) roundHitsMatched++;
        else roundClashesMatched++;
        countEnemyShot(hitMe);
        double gf = best.gfOfAngle(direction);
        Recorder.wave("hit", best.fireTime, time, gf, best.botHalfWidthGf(best.distanceTo(bx, by)), best.bits);
        if (Config.TM_SURF && best.bits != null) {
            int idx = Bins.index(gf);
            binsScore += 0.1 * (binsProbability(best.segment, idx) - binsScore);
            if (tmDanger.examples() > 0) {
                tmScore += 0.1 * (tmDanger.distribution(best.bits)[idx] - tmScore);
            }
            tmDanger.learn(best.bits, gf);
            useTm = tmDanger.examples() >= 5 && tmScore > binsScore;
        }
        danger.add(best.segment, gf, 1.0);
        danger.add(GLOBAL, gf, 0.5);
        learned++;
        waves.remove(best);
        if (hitMe) hitsTaken++;
    }

    /** Toglie le onde già passate oltre la mia posizione. */
    public void update(int time, Snap me) {
        Iterator<Wave> it = waves.iterator();
        while (it.hasNext()) {
            Wave w = it.next();
            if (!w.visited && w.traveled(time) >= w.distanceTo(me.x(), me.y())) {
                // L'onda ci ha raggiunti senza colpirci (i colpi tolgono l'onda prima): una visita.
                w.visited = true;
                countEnemyShot(false);
                double dv = w.distanceTo(me.x(), me.y());
                Recorder.wave("visit", w.fireTime, time, w.gfOf(me.x(), me.y()), w.botHalfWidthGf(dv), w.bits);
                if (Config.FLATTENER && w.bits != null) tmSelf.learn(w.bits, w.gfOf(me.x(), me.y()));
            }
            if (w.traveled(time) > w.distanceTo(me.x(), me.y()) + 50) it.remove();
        }
    }

    private void countEnemyShot(boolean hit) {
        enemyShots = enemyShots * 0.99 + 1;
        enemyHits = enemyHits * 0.99 + (hit ? 1 : 0);
    }

    /** Quota recente di spari nemici a segno. */
    public double enemyHitRate() {
        return enemyHits / enemyShots;
    }

    /** Peso dell'appiattimento: 0 sotto FLAT_START di colpi nemici, pieno da FLAT_FULL in su. */
    public double flattenWeight() {
        if (!Config.FLATTENER || tmSelf.examples() < 50) return 0;
        return Config.FLAT_GAIN * Geo.clamp((enemyHitRate() - Config.FLAT_START) / (Config.FLAT_FULL - Config.FLAT_START), 0, 1);
    }

    /** Comando di movimento del turno: {targetSpeed, turnRate in radianti}. */
    /** Ultima modalità di movimento usata (per la diagnostica). */
    String lastMode = "-";

    public double[] move(int time, Snap me, Snap enemy) {
        Wave[] surf = nextWaves(time, me);
        if (surf[0] == null) {
            lastMode = "orbita";
            return orbit(time, me, enemy);
        }
        lastMode = "surf";

        double bestDanger = Double.MAX_VALUE;
        double[] bestCmd = null;
        boolean charged = enemy != null && Geo.dist(me.x(), me.y(), enemy.x(), enemy.y()) < 250
                && enemy.advancingVelocity(me.x(), me.y()) < -3;
        for (Option option : OPTIONS) {
            if (charged && option.slow()) continue; // rallentare = farsi raggiungere
            double[] firstCmd = new double[2];
            double d = simulate(surf, time, me, enemy, option, firstCmd);
            if (d < bestDanger) {
                bestDanger = d;
                bestCmd = firstCmd;
                lastMode = "surf-" + option.label();
            }
        }
        return bestCmd;
    }

    /**
     * Simula un'opzione finché le onde (al massimo due) non mi hanno raggiunto.
     * Restituisce il pericolo complessivo e scrive in firstCmd il comando del primo turno.
     */
    private double simulate(Wave[] ws, int time, Snap me, Snap enemy, Option o, double[] firstCmd) {
        MoveSim sim = new MoveSim(me.x(), me.y(), me.heading(), me.speed(), time);
        Wave first = ws[0];
        double ex = enemy != null ? enemy.x() : first.originX;
        double ey = enemy != null ? enemy.y() : first.originY;
        // Il nemico avanza in linea retta alla sua velocità attuale (conta per chi ci carica addosso).
        double evx = enemy != null ? Math.cos(enemy.heading()) * enemy.speed() : 0;
        double evy = enemy != null ? Math.sin(enemy.heading()) * enemy.speed() : 0;
        double minDist = Double.MAX_VALUE;
        double total = 0;
        int next = 0;
        for (int i = 0; i < 200 && next < ws.length && ws[next] != null; i++) {
            int dir = o.reverseAt() >= 0 && i >= o.reverseAt() ? -o.dir() : o.dir();
            double[] cmd = dir == 0 || i < o.brake()
                    ? new double[]{0, 0}
                    : orbitCommand(sim, ex, ey, first.originX, first.originY, dir, o.maxSpeed(), o.attack());
            if (i == 0) {
                firstCmd[0] = cmd[0];
                firstCmd[1] = cmd[1];
            }
            sim.step(arena, cmd[0], cmd[1]);
            ex = arena.clampX(ex + evx);
            ey = arena.clampY(ey + evy);
            minDist = Math.min(minDist, Geo.dist(sim.x, sim.y, ex, ey));
            Wave w = ws[next];
            if (w.traveled(sim.time) > w.distanceTo(sim.x, sim.y) - Physics.BOT_RADIUS) {
                total += (next == 0 ? 1.0 : 0.5) * dangerAt(w, sim.x, sim.y);
                next++;
            }
        }
        // Più lontano dal tiratore = più tempo per reagire e angolo più piccolo per lui.
        double distToEnemy = Geo.dist(sim.x, sim.y, ex, ey);
        return total / Math.max(distToEnemy, 50) * 100 + proximityPenalty(minDist) + (sim.wallHits > 0 ? 50 : 0);
    }

    /** Penalità per i percorsi che passano vicino al nemico: un contatto costa energia e regala punti di ramming. */
    private static double proximityPenalty(double minDist) {
        return minDist >= CLOSE_DISTANCE ? 0 : 20 * (CLOSE_DISTANCE - minDist) / CLOSE_DISTANCE;
    }

    /** Pericolo in un punto: statistiche apprese + ipotesi iniziali (mira dritta e lineare) che svaniscono con i dati. */
    private double dangerAt(Wave w, double x, double y) {
        double dist = w.distanceTo(x, y);
        double gf = w.gfOf(x, y);
        double half = w.botHalfWidthGf(dist);
        double stats;
        if (useTm && w.bits != null) {
            if (w.tmDist == null) w.tmDist = tmDanger.distribution(w.bits);
            // Probabilità media nella finestra, riscalata: distribuzione uniforme = 1.
            stats = windowMean(w.tmDist, gf - half, gf + half) * Bins.BINS;
        } else {
            stats = danger.range(w.segment, gf - half, gf + half) + 0.3 * danger.range(GLOBAL, gf - half, gf + half);
        }
        double prior = 0.4 * gauss(gf, 0, 0.22) + 0.6 * gauss(gf, w.linearGf, 0.22);
        double priorWeight = 1.0 / (1 + learned);
        double flatW = flattenWeight();
        if (flatW > 0 && w.bits != null) {
            // Livello "uniforme" del pericolo appreso, per dare all'appiattimento la stessa scala.
            double level = useTm ? 1.0
                    : (danger.total(w.segment) + 0.3 * danger.total(GLOBAL)) / Bins.BINS;
            level = Math.max(level, 0.5 * priorWeight);
            if (w.selfDist == null) w.selfDist = tmSelf.distribution(w.bits);
            double self = windowMean(w.selfDist, gf - half, gf + half) * Bins.BINS; // uniforme = 1
            stats += flatW * self * level;
        }
        return stats + priorWeight * prior;
    }

    private static double windowMean(double[] p, double lo, double hi) {
        int a = Bins.index(Math.min(lo, hi));
        int z = Bins.index(Math.max(lo, hi));
        double sum = 0;
        for (int i = a; i <= z; i++) sum += p[i];
        return sum / (z - a + 1);
    }

    /** Probabilità del bin secondo gli istogrammi (normalizzati), per confrontarli con la TM. */
    private double binsProbability(int segment, int index) {
        double total = 0;
        for (int i = 0; i < Bins.BINS; i++) total += danger.get(segment, i) + 0.3 * danger.get(GLOBAL, i);
        if (total <= 0) return 1.0 / Bins.BINS;
        return (danger.get(segment, index) + 0.3 * danger.get(GLOBAL, index)) / total;
    }

    /** Riepilogo dell'appiattimento per la console. */
    public String flattenSummary() {
        if (!Config.FLATTENER) return "appiattimento spento";
        return String.format(java.util.Locale.ROOT, "appiattimento %.2f (colpi nemici %.0f%%)", flattenWeight(),
                100 * enemyHitRate());
    }

    /** true se la schivata usa ora il modello TM invece degli istogrammi. */
    public boolean usingTm() {
        return Config.TM_SURF && useTm;
    }

    /** Modello di pericolo in uso, per il log. */
    public String dangerModel() {
        if (!Config.TM_SURF) return "istogrammi";
        return String.format("%s (TM %.3f / istogrammi %.3f)", useTm ? "TM" : "istogrammi", tmScore, binsScore);
    }

    private static double gauss(double x, double mean, double sigma) {
        double z = (x - mean) / sigma;
        return Math.exp(-0.5 * z * z);
    }

    /** Orbita attorno al punto (cx, cy) con controllo della distanza e wall smoothing. */
    private double[] orbitCommand(MoveSim s, double ex, double ey, double cx, double cy, double dir) {
        return orbitCommand(s, ex, ey, cx, cy, dir, Physics.MAX_SPEED, 0);
    }

    private double[] orbitCommand(MoveSim s, double ex, double ey, double cx, double cy, double dir, double maxSpeed,
                                  double attackOffset) {
        double absBearing = Geo.angle(cx, cy, s.x, s.y);
        double distance = Geo.dist(s.x, s.y, ex, ey);
        // absBearing punta dal centro verso di me: la tangente è a 90°. Se sono troppo vicino (attack > 0)
        // riduco l'angolo e mi allontano; se sono troppo lontano lo aumento e mi avvicino.
        double attack = Geo.clamp((PREFERRED_DISTANCE - distance) / PREFERRED_DISTANCE * Config.ESCAPE_GAIN, -0.5,
                Config.ESCAPE_MAX_ANGLE);
        if (attackOffset != 0) attack = Geo.clamp(attack + attackOffset, -0.8, Config.ESCAPE_MAX_ANGLE);
        double stick = stick(s.speed);
        double goal = arena.smooth(s.x, s.y, absBearing + dir * (Math.PI / 2 - attack), dir, stick, WALL_MARGIN);
        if (distance < 300 && towardEnemy(s, goal, ex, ey)) {
            // Il muro ci spingerebbe verso il nemico (tipico quando lui sta in un angolo): verso opposto.
            double other = arena.smooth(s.x, s.y, absBearing - dir * (Math.PI / 2 - attack), -dir, stick, WALL_MARGIN);
            if (!towardEnemy(s, other, ex, ey)) goal = other;
        }
        double[] cmd = MoveSim.driveTo(s.heading, goal, maxSpeed);
        return safeSpeed(s, cmd);
    }

    private static final double WALL_MARGIN = Physics.BOT_RADIUS + 12;

    /** Più si va veloci, più lontano bisogna guardare per avere il tempo di curvare. */
    private static double stick(double speed) {
        return 60 + 14 * Math.abs(speed);
    }

    /**
     * Se mantenendo il comando il bot finirebbe contro il muro entro pochi turni (curva troppo stretta per la
     * velocità), rallenta quanto basta: a velocità più bassa si sterza di più. Fermarsi è l'ultima scelta.
     */
    private double[] safeSpeed(MoveSim s, double[] cmd) {
        for (double v : new double[]{Physics.MAX_SPEED, 6, 4, 2}) {
            double target = Math.signum(cmd[0]) * v;
            MoveSim t = s.copy();
            double heading = t.heading;
            double turnLeft = cmd[1];
            for (int i = 0; i < 12 && t.wallHits == 0; i++) {
                double max = Physics.maxTurnRate(Physics.newSpeed(t.speed, target));
                double turn = Geo.clamp(turnLeft, -max, max);
                t.step(arena, target, turn);
                turnLeft -= turn;
            }
            if (t.wallHits == 0) return new double[]{target, cmd[1]};
        }
        return new double[]{Math.signum(cmd[0]) * 2, cmd[1]};
    }

    /** True se andare nella direzione goal ci avvicina al nemico (entro 50 gradi dalla sua direzione). */
    private static boolean towardEnemy(MoveSim s, double goal, double ex, double ey) {
        return Math.abs(Geo.rel(goal - Geo.angle(s.x, s.y, ex, ey))) < 0.87;
    }

    /** Movimento senza onde in arrivo: orbita con cambi di verso irregolari. */
    private double[] orbit(int time, Snap me, Snap enemy) {
        if (enemy == null) return new double[]{0, 0};
        if (time - lastFlip > 30 + (int) (Math.random() * 40)) {
            orbitDir = -orbitDir;
            lastFlip = time;
        }
        MoveSim s = new MoveSim(me.x(), me.y(), me.heading(), me.speed(), time);
        double[] cmd = orbitCommand(s, enemy.x(), enemy.y(), enemy.x(), enemy.y(), orbitDir);
        double goal = s.heading + cmd[1] + (cmd[0] < 0 ? Math.PI : 0);
        if (Geo.dist(me.x(), me.y(), enemy.x(), enemy.y()) < 300 && towardEnemy(s, goal, enemy.x(), enemy.y())) {
            orbitDir = -orbitDir;
            lastFlip = time;
            cmd = orbitCommand(s, enemy.x(), enemy.y(), enemy.x(), enemy.y(), orbitDir);
        }
        return cmd;
    }

    /** Le due onde che mi raggiungeranno per prime (la seconda può essere null). */
    private Wave[] nextWaves(int time, Snap me) {
        Wave a = null;
        Wave b = null;
        double ta = Double.MAX_VALUE;
        double tb = Double.MAX_VALUE;
        for (Wave w : waves) {
            double remaining = (w.distanceTo(me.x(), me.y()) - w.traveled(time)) / w.speed;
            if (remaining <= 0) continue;
            if (remaining < ta) {
                b = a;
                tb = ta;
                a = w;
                ta = remaining;
            } else if (remaining < tb) {
                b = w;
                tb = remaining;
            }
        }
        return new Wave[]{a, b};
    }

    private int segment(double distance, double lat) {
        int d = distance < 300 ? 0 : distance < 550 ? 1 : 2;
        double a = Math.abs(lat);
        int l = a < 2 ? 0 : a < 6 ? 1 : 2;
        return d * 3 + l;
    }

    public List<Wave> waves() {
        return waves;
    }

    public int hitsTaken() {
        return hitsTaken;
    }
}
