package gorehound;

import gorehound.tm.Thermometer;

import java.util.List;

/**
 * Descrizione in bit della situazione di un bersaglio vista da un tiratore, per i modelli TM.
 * La stessa codifica serve alla mira (il nemico visto da me) e al movimento (io visto dal nemico).
 */
public final class Situation {

    public static final Thermometer ENCODER = new Thermometer();
    static final int VARS;

    static {
        ENCODER.add("dist", 150, 250, 350, 450, 550, 650);
        ENCODER.add("lat", 1, 2, 3, 4, 5, 6, 7);
        ENCODER.add("adv", -6, -3, -1, 1, 3, 6);
        ENCODER.add("acc", -1.5, -0.5, 0.5);
        ENCODER.add("sinceRev", 2, 5, 10, 20, 35, 60);
        ENCODER.add("sinceDecel", 2, 5, 10, 20, 40);
        ENCODER.add("wallFwd", 40, 80, 130, 200, 300);
        ENCODER.add("wallBack", 40, 80, 130, 200, 300);
        ENCODER.add("flight", 10, 20, 30, 40, 50);
        ENCODER.add("shotsInAir", 0.5, 1.5, 2.5);
        ENCODER.add("impactIn", 3, 6, 10, 15, 20, 30);
        ENCODER.add("energy", 10, 30, 60);
        ENCODER.add("turn", 1, 3, 6);
        if (Config.SHOOTER_INPUT) {
            // Stato del tiratore (0.4.1): il bersaglio reagisce anche a come ci muoviamo noi.
            ENCODER.add("shooterLat", -5, -2, 2, 5);
            ENCODER.add("shooterAdv", -4, -1, 1, 4);
            ENCODER.add("shooterEnergy", 10, 30, 60);
            VARS = 16;
        } else {
            VARS = 13;
        }
    }

    private Situation() {
    }

    /**
     * @param history      storia del bersaglio (la più recente in fondo)
     * @param index        indice dell'istante da descrivere
     * @param sx           tiratore x
     * @param sy           tiratore y
     * @param bulletSpeed  velocità del proiettile
     * @param shotsInAir   proiettili veri del tiratore ancora in volo verso il bersaglio
     * @param impactIn     turni all'impatto del più vicino (99 se nessuno)
     * @param shooter      stato del tiratore nello stesso istante (per gli input del tiratore)
     */
    public static long[] encode(List<Snap> history, int index, double sx, double sy, double bulletSpeed,
                                int shotsInAir, double impactIn, Arena arena, Snap shooter) {
        Snap s = history.get(index);
        Snap prev = index > 0 ? history.get(index - 1) : null;
        boolean consecutive = prev != null && s.time() - prev.time() == 1;
        double d = Geo.dist(sx, sy, s.x(), s.y());
        double lat = s.lateralVelocity(sx, sy);
        double adv = s.advancingVelocity(sx, sy);
        double acc = consecutive ? Math.abs(s.speed()) - Math.abs(prev.speed()) : 0;
        double turn = consecutive ? Math.abs(Geo.toDeg(Geo.rel(s.heading() - prev.heading()))) : 0;
        double latDir = lat >= 0 ? 1 : -1;

        double[] v = new double[VARS];
        v[0] = d;
        v[1] = Math.abs(lat);
        v[2] = adv;
        v[3] = acc;
        v[4] = sinceReverse(history, index, sx, sy);
        v[5] = sinceDecel(history, index);
        v[6] = wallAlongOrbit(sx, sy, s, d, latDir, arena);
        v[7] = wallAlongOrbit(sx, sy, s, d, -latDir, arena);
        v[8] = d / bulletSpeed;
        v[9] = shotsInAir;
        v[10] = impactIn;
        v[11] = s.energy();
        v[12] = turn;
        if (Config.SHOOTER_INPUT) {
            // Moto laterale del tiratore attorno al bersaglio, positivo se fa ruotare la linea di tiro
            // nello stesso verso del bersaglio (le due velocità si sommano), negativo se la frena.
            v[13] = shooter.lateralVelocity(s.x(), s.y()) * latDir;
            v[14] = shooter.advancingVelocity(s.x(), s.y()); // positivo: il tiratore si allontana
            v[15] = shooter.energy();
        }
        return ENCODER.encode(v);
    }

    private static int sinceReverse(List<Snap> h, int index, double sx, double sy) {
        double dir = Math.signum(h.get(index).lateralVelocity(sx, sy));
        for (int n = 1; n <= 80 && index - n >= 0; n++) {
            double d = Math.signum(h.get(index - n).lateralVelocity(sx, sy));
            if (d != 0 && dir != 0 && d != dir) return n;
        }
        return 80;
    }

    private static int sinceDecel(List<Snap> h, int index) {
        for (int n = 0; n < 80 && index - n - 1 >= 0; n++) {
            Snap a = h.get(index - n - 1);
            Snap b = h.get(index - n);
            if (Math.abs(b.speed()) < Math.abs(a.speed()) - 0.5) return n;
        }
        return 80;
    }

    /** Spazio libero (lunghezza d'arco) muovendosi in orbita attorno al tiratore nel verso dato. */
    private static double wallAlongOrbit(double sx, double sy, Snap s, double d, double dir, Arena arena) {
        double bearing = Geo.angle(sx, sy, s.x(), s.y());
        double step = 10 / Math.max(d, 50);
        for (int k = 1; k <= 40; k++) {
            double a = bearing + dir * step * k;
            if (!arena.inside(sx + Math.cos(a) * d, sy + Math.sin(a) * d, Physics.BOT_RADIUS)) return k * 10;
        }
        return 400;
    }
}
