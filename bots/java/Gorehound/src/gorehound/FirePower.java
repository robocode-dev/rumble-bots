package gorehound;

import java.util.HashMap;
import java.util.Map;

/**
 * Potenza di fuoco come scelta economica (0.3.6).
 *
 * Abilità del cannone: quante volte colpiamo rispetto a un cannone che tira a caso nell'angolo di fuga.
 * Un cannone a caso colpisce con probabilità (larghezza angolare del bot) / (angolo di fuga), che dipende
 * da distanza e velocità del proiettile; l'abilità s = colpi / colpi attesi a caso è quasi indipendente da
 * entrambe, quindi si può stimare da tutti i proiettili e riusare per qualsiasi potenza.
 *
 * Due stime: lenta (tutta la battaglia) e rapida (ultimi ~20 proiettili, tirata verso la lenta).
 * Si usa la rapida: se l'avversario cambia strategia e smettiamo di colpire, la potenza scende subito
 * e torna su da sola quando il cannone ha reimparato.
 *
 * Scelta: per ogni potenza P si stima il guadagno per turno
 *   [ h(P)·danno(P) − λ·(P − 3P·h(P)) ] / calore(P)
 * dove il danno è limitato all'energia rimasta al nemico (oltre non serve) e λ è quanto vale la nostra
 * energia rispetto alla sua: sotto di energia ogni punto speso pesa di più, sopra si può rischiare.
 */
final class FirePower {

    private static final double FAST_DECAY = 0.95;
    private static final double SLOW_DECAY = 0.995;
    /** Abilità iniziale (0.3.5 contro MizumoriBot: ~18% a 450 con potenza ~2 → s ≈ 2.7) e suo peso. */
    private static final double PRIOR_SKILL = 2.5;
    private static final double PRIOR_WEIGHT = 0.3;
    private static final double FAST_WEIGHT = 1.0;

    private double fastHits, fastExpected, slowHits, slowExpected;
    private final Map<Integer, Double> inFlight = new HashMap<>();
    private double pendingExpected = Double.NaN;

    // Proiettili annullati da proiettili nemici (bullet shielding), media mobile su ~10 proiettili.
    private double shieldCancelled, shieldResolved;

    // Diagnostica del round.
    private double powerSum;
    private int powerCount;

    /** Probabilità di colpire di un cannone a caso. */
    static double randomHit(double distance, double power) {
        double width = 2 * Math.atan(Physics.BOT_RADIUS / Math.max(distance, Physics.BOT_RADIUS));
        double escape = 2 * Math.asin(Physics.MAX_SPEED / Physics.bulletSpeed(power));
        return Math.min(1, width / escape);
    }

    double slowSkill() {
        return (slowHits + PRIOR_SKILL * PRIOR_WEIGHT) / (slowExpected + PRIOR_WEIGHT);
    }

    double skill() {
        return (fastHits + slowSkill() * FAST_WEIGHT) / (fastExpected + FAST_WEIGHT);
    }

    double hitChance(double distance, double power) {
        return Math.min(0.95, skill() * randomHit(distance, power));
    }

    /** Potenza che massimizza il guadagno di energia relativo, prima dei limiti di sicurezza. */
    double choose(double distance, double myEnergy, double enemyEnergy) {
        double lambda = Geo.clamp((enemyEnergy + 20) / (myEnergy + 20), 0.6, 1.5);
        double best = Physics.MIN_FIREPOWER, bestGain = Double.NEGATIVE_INFINITY;
        for (double p = Physics.MIN_FIREPOWER; p <= Physics.MAX_FIREPOWER + 1e-9; p += 0.05) {
            double h = hitChance(distance, p);
            double damage = Math.min(Physics.bulletDamage(p), Math.max(enemyEnergy, 0));
            double gain = (h * damage - lambda * (p - 3 * p * h)) / Physics.gunHeat(p);
            if (gain > bestGain) {
                bestGain = gain;
                best = p;
            }
        }
        return best;
    }

    /** Chiamato quando spariamo davvero: il proiettile verrà associato al prossimo BulletFiredEvent. */
    void onFire(double distance, double power) {
        pendingExpected = randomHit(distance, power);
        powerSum += power;
        powerCount++;
    }

    void onBulletFired(int id) {
        if (!Double.isNaN(pendingExpected)) inFlight.put(id, pendingExpected);
        pendingExpected = Double.NaN;
    }

    void onHit(int id) {
        resolve(id, true);
    }

    void onMiss(int id) {
        resolve(id, false);
    }

    /** Proiettile distrutto da un proiettile nemico: né colpo né errore. */
    void onCancelled(int id) {
        if (inFlight.remove(id) == null) return;
        shieldCancelled = shieldCancelled * 0.9 + 1;
        shieldResolved = shieldResolved * 0.9 + 1;
    }

    /** Quota recente dei nostri proiettili annullati da proiettili nemici. */
    double shieldRate() {
        return shieldResolved < 1e-9 ? 0 : shieldCancelled / shieldResolved;
    }

    /** Il nemico sembra intercettare i nostri proiettili apposta: almeno ~5 proiettili e oltre il 15% annullati. */
    boolean shielded() {
        // Isteresi: si accende sopra il 15%, si spegne sotto l'8%, così non lampeggia attorno alla soglia.
        if (shieldResolved < 4) return false;
        if (shieldOn ? shieldRate() < 0.08 : shieldRate() > 0.15) shieldOn = !shieldOn;
        return shieldOn;
    }

    private boolean shieldOn;

    private void resolve(int id, boolean hit) {
        Double expected = inFlight.remove(id);
        if (expected == null) return;
        double h = hit ? 1 : 0;
        shieldCancelled *= 0.9;
        shieldResolved = shieldResolved * 0.9 + 1;
        fastHits = fastHits * FAST_DECAY + h;
        fastExpected = fastExpected * FAST_DECAY + expected;
        slowHits = slowHits * SLOW_DECAY + h;
        slowExpected = slowExpected * SLOW_DECAY + expected;
    }

    void startRound() {
        inFlight.clear();
        pendingExpected = Double.NaN;
        powerSum = 0;
        powerCount = 0;
    }

    String summary() {
        return String.format(java.util.Locale.ROOT, "abilita %.2f (battaglia %.2f), potenza media %.2f, annullati %.0f%%",
                skill(), slowSkill(), powerCount == 0 ? 0 : powerSum / powerCount, 100 * shieldRate());
    }
}
