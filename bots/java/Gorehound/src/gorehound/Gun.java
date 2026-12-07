package gorehound;

import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;

/**
 * Mira con cannoni virtuali. Ogni turno parte un'onda (virtuale o reale) che registra dove sarebbe andato
 * il colpo di ciascun cannone; quando l'onda raggiunge il nemico si aggiornano:
 * - le statistiche di GuessFactor (dove si trovava il nemico),
 * - il punteggio di ciascun cannone virtuale (avrebbe colpito?).
 * Si spara con il cannone che ha il punteggio migliore contro questo avversario.
 */
public final class Gun {

    public static final int HEAD_ON = 0;
    public static final int LINEAR = 1;
    public static final int CIRCULAR = 2;
    public static final int GUESS_FACTOR = 3;
    /** GuessFactor solo dalle onde dei colpi veri, con oblio rapido: contro chi fa wave surfing. */
    public static final int ANTI_SURFER = 4;
    /**
     * Tsetlin Machine addestrata solo sulle onde dei colpi veri (anti-surfer con regole congiunte).
     * La TM su tutte le onde (tm-all) è stata tolta nel 0.5.5: sui proiettili veri tm-real la batteva
     * contro tutti gli avversari misurati, anche nei primi round.
     */
    public static final int TM_REAL = 5;
    public static final int GUNS = 6;
    private static final String[] NAMES = {"head-on", "linear", "circular", "guessfactor", "anti-surfer", "tm-real"};
    private static final int ACTIVE_GUNS = Config.TM_GUN ? GUNS : 5;

    // Modello TM: sopravvive tra i round; molti ripassi perché i colpi veri sono rari.
    private final TmGfModel tmReal = Config.TM_GUN ? new TmGfModel(200, 120, 8, 8, 600, 20, 23) : null;

    // Segmentazione: distanza (3) x velocità laterale (4) x accelerazione (3) x muro davanti (2) + 1 globale.
    private static final int SEGMENTS = 3 * 4 * 3 * 2;
    private static final int GLOBAL = SEGMENTS;

    /** Statistiche e punteggi sopravvivono tra i round (oggetto statico nel bot). */
    private final Bins stats = new Bins(SEGMENTS + 1, 1.0);
    // Anti-surfer: distanza (3) x velocità laterale (3) + 1 globale; oblio rapido per seguire le sue reazioni.
    private static final int AS_SEGMENTS = 9;
    private static final int AS_GLOBAL = AS_SEGMENTS;
    private final Bins antiSurfer = new Bins(AS_SEGMENTS + 1, 0.9);
    private final double[] score = new double[GUNS];
    // Statistiche del round per il report dei cannoni (GOREHOUND_LOG): quante volte ogni cannone avrebbe colpito.
    final int[] roundRealWaves = new int[GUNS], roundRealVirtualHits = new int[GUNS];
    final int[] roundAllWaves = new int[GUNS], roundAllVirtualHits = new int[GUNS];

    public void resetRoundStats() {
        java.util.Arrays.fill(roundRealWaves, 0);
        java.util.Arrays.fill(roundRealVirtualHits, 0);
        java.util.Arrays.fill(roundAllWaves, 0);
        java.util.Arrays.fill(roundAllVirtualHits, 0);
    }

    public double score(int gun) {
        return Config.REAL_SELECTION && realWaves >= Config.REAL_SELECTION_MIN ? realScore[gun] : score[gun];
    }

    /**
     * Punteggio sui soli proiettili veri (0.5.2). Le onde virtuali sono molte di più e contro chi fa surfing
     * ingannano: il nemico si muove diversamente quando non c'è un proiettile da schivare.
     */
    private final double[] realScore = new double[GUNS];
    private int realWaves;

    private final int[] realShots = new int[GUNS];
    private final int[] realHits = new int[GUNS];

    private final List<Wave> waves = new ArrayList<>();
    private Arena arena;
    private double lastLatDir = 1;
    private int lastGun = GUESS_FACTOR;

    public void startRound(Arena arena) {
        this.arena = arena;
        waves.clear();
    }

    /** Risultato della mira del turno. */
    public record Aim(double angle, double power, int gun) {
    }

    /**
     * Prepara l'onda del turno e restituisce angolo e potenza consigliati.
     * L'onda parte dalla mia posizione attuale: un colpo impostato ora parte all'inizio del turno successivo
     * lungo la direzione attuale del cannone.
     */
    public Aim aim(int time, Snap me, EnemyTracker enemy, double power) {
        Snap e = enemy.last();
        double distance = Geo.dist(me.x(), me.y(), e.x(), e.y());
        double direct = Geo.angle(me.x(), me.y(), e.x(), e.y());
        double latVel = e.lateralVelocity(me.x(), me.y());
        if (Math.abs(latVel) > 0.1) lastLatDir = Math.signum(latVel);
        int segment = segment(me, enemy, distance, latVel);

        Wave w = new Wave(me.x(), me.y(), time, power, direct, lastLatDir, segment);
        w.altSegment = antiSurferSegment(distance, latVel);
        w.gunAngles = new double[GUNS];
        w.gunAngles[HEAD_ON] = direct;
        w.gunAngles[LINEAR] = predictAngle(me, e, 0, w.speed);
        w.gunAngles[CIRCULAR] = predictAngle(me, e, enemy.headingChange(), w.speed);
        w.gunAngles[GUESS_FACTOR] = w.angleOfGf(bestGf(segment));
        w.gunAngles[ANTI_SURFER] = w.angleOfGf(bestAntiSurferGf(w.altSegment));
        if (Config.TM_GUN) {
            int[] inAir = shotsInAir(time, e);
            List<Snap> h = enemy.history();
            w.bits = Situation.encode(h, h.size() - 1, me.x(), me.y(), w.speed, inAir[0], inAir[1], arena, me);
            w.gunAngles[TM_REAL] = w.angleOfGf(tmReal.bestGf(w.bits));
        }
        waves.add(w);

        int gun = bestGun();
        lastGun = gun;
        return new Aim(w.gunAngles[gun], power, gun);
    }

    /** Segna l'ultima onda come proiettile reale (il colpo è stato sparato). */
    public void markLastReal() {
        if (!waves.isEmpty()) waves.get(waves.size() - 1).real = true;
    }

    /** Aggiorna le onde con la posizione attuale del nemico. */
    public void update(int time, Snap enemy) {
        Iterator<Wave> it = waves.iterator();
        while (it.hasNext()) {
            Wave w = it.next();
            double d = w.distanceTo(enemy.x(), enemy.y());
            if (w.traveled(time) < d - Physics.BOT_RADIUS) continue;
            double actual = Geo.angle(w.originX, w.originY, enemy.x(), enemy.y());
            double gf = w.gfOfAngle(actual);
            Recorder.wave(w.real ? "gun-real" : "gun", w.fireTime, time, gf, w.botHalfWidthGf(d), w.bits);
            double weight = w.real ? 1.0 : 0.25;
            stats.add(w.segment, gf, weight);
            stats.add(GLOBAL, gf, weight * 0.5);
            if (w.real) {
                antiSurfer.add(w.altSegment, gf, 1.0);
                antiSurfer.add(AS_GLOBAL, gf, 0.5);
            }
            if (Config.TM_GUN && w.bits != null) {
                if (w.real) tmReal.learn(w.bits, gf);
            }
            // Chi fa surfing reagisce solo ai colpi veri: i punteggi dei cannoni pesano soprattutto quelli.
            double scoreWeight = w.real ? 1.0 : 0.25;
            double halfWidth = Math.atan(Physics.BOT_RADIUS / d);
            for (int g = 0; g < ACTIVE_GUNS; g++) {
                boolean hit = Math.abs(Geo.rel(w.gunAngles[g] - actual)) <= halfWidth;
                score[g] = score[g] * (w.real ? 0.99 : 0.999) + (hit ? scoreWeight : 0);
                roundAllWaves[g]++;
                if (hit) roundAllVirtualHits[g]++;
                if (w.real) {
                    realScore[g] = realScore[g] * 0.99 + (hit ? 1 : 0);
                    roundRealWaves[g]++;
                    if (hit) roundRealVirtualHits[g]++;
                }
            }
            if (w.real) realWaves++;
            it.remove();
        }
    }

    public void onRealShot(int gun) {
        realShots[gun]++;
    }

    public void onRealHit() {
        realHits[lastGun]++;
    }

    private int bestGun() {
        int best = GUESS_FACTOR;
        double[] sc = Config.REAL_SELECTION && realWaves >= Config.REAL_SELECTION_MIN ? realScore : score;
        for (int g = 0; g < ACTIVE_GUNS; g++) if (sc[g] > sc[best] + 1e-9) best = g;
        return best;
    }

    private double bestGf(int segment) {
        int seg = stats.total(segment) > 3 ? segment : GLOBAL;
        int best = Bins.MID;
        double bestV = -1;
        for (int i = 0; i < Bins.BINS; i++) {
            double v = stats.get(seg, i) + 0.1 * stats.get(GLOBAL, i);
            if (v > bestV) {
                bestV = v;
                best = i;
            }
        }
        return Bins.gf(best);
    }

    /** Proiettili veri in volo verso il nemico e turni all'impatto del più vicino (99 se nessuno). */
    private int[] shotsInAir(int time, Snap e) {
        int count = 0;
        double nearest = 99;
        for (Wave w : waves) {
            if (!w.real) continue;
            double remaining = (w.distanceTo(e.x(), e.y()) - w.traveled(time)) / w.speed;
            if (remaining <= 0) continue;
            count++;
            nearest = Math.min(nearest, remaining);
        }
        return new int[]{count, (int) Math.round(nearest)};
    }

    private double bestAntiSurferGf(int segment) {
        int seg = antiSurfer.total(segment) > 1 ? segment : AS_GLOBAL;
        int best = Bins.MID;
        double bestV = -1;
        for (int i = 0; i < Bins.BINS; i++) {
            double v = antiSurfer.get(seg, i) + 0.2 * antiSurfer.get(AS_GLOBAL, i);
            if (v > bestV) {
                bestV = v;
                best = i;
            }
        }
        return Bins.gf(best);
    }

    private static int antiSurferSegment(double distance, double latVel) {
        int d = distance < 300 ? 0 : distance < 550 ? 1 : 2;
        double a = Math.abs(latVel);
        int l = a < 2 ? 0 : a < 6 ? 1 : 2;
        return d * 3 + l;
    }

    private int segment(Snap me, EnemyTracker enemy, double distance, double latVel) {
        int dist = distance < 300 ? 0 : distance < 550 ? 1 : 2;
        double a = Math.abs(latVel);
        int lat = a < 1 ? 0 : a < 3 ? 1 : a < 6 ? 2 : 3;
        Snap prev = enemy.back(1);
        int acc = 1;
        if (prev != null) {
            double dv = Math.abs(enemy.last().speed()) - Math.abs(prev.speed());
            acc = dv < -0.5 ? 0 : dv > 0.5 ? 2 : 1;
        }
        Snap e = enemy.last();
        double moveAngle = e.heading() + (e.speed() < 0 ? Math.PI : 0);
        int wall = arena.inside(Geo.projectX(e.x(), moveAngle, 120), Geo.projectY(e.y(), moveAngle, 120),
                Physics.BOT_RADIUS) ? 0 : 1;
        return ((dist * 4 + lat) * 3 + acc) * 2 + wall;
    }

    /** Mira lineare (turn = 0) o circolare: simula il nemico finché il proiettile non lo raggiunge. */
    private double predictAngle(Snap me, Snap e, double turn, double bulletSpeed) {
        double x = e.x();
        double y = e.y();
        double h = e.heading();
        double v = e.speed();
        for (int t = 1; t < 120; t++) {
            x += Math.cos(h) * v;
            y += Math.sin(h) * v;
            h += turn;
            if (!arena.inside(x, y, Physics.BOT_RADIUS)) {
                x = arena.clampX(x);
                y = arena.clampY(y);
                break;
            }
            if (t * bulletSpeed >= Geo.dist(me.x(), me.y(), x, y)) break;
        }
        return Geo.angle(me.x(), me.y(), x, y);
    }

    public static String name(int gun) {
        return NAMES[gun];
    }

    /** Riepilogo per il log di fine round. */
    public String summary() {
        StringBuilder sb = new StringBuilder("Cannoni virtuali:");
        for (int g = 0; g < ACTIVE_GUNS; g++) {
            sb.append(String.format(" %s=%.1f", NAMES[g], score[g]));
        }
        return sb.toString();
    }
}
