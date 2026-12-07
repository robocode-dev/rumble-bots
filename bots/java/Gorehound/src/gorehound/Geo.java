package gorehound;

/**
 * Geometria in radianti, convenzione matematica di Tank Royale: 0 = est, angoli positivi in senso antiorario.
 */
public final class Geo {

    public static final double TWO_PI = Math.PI * 2;

    private Geo() {
    }

    /** Angolo assoluto da (x1,y1) a (x2,y2). */
    public static double angle(double x1, double y1, double x2, double y2) {
        return Math.atan2(y2 - y1, x2 - x1);
    }

    public static double dist(double x1, double y1, double x2, double y2) {
        return Math.hypot(x2 - x1, y2 - y1);
    }

    /** Normalizza in [-pi, pi). */
    public static double rel(double a) {
        a = a % TWO_PI;
        if (a >= Math.PI) a -= TWO_PI;
        if (a < -Math.PI) a += TWO_PI;
        return a;
    }

    /** Normalizza in [0, 2pi). */
    public static double abs(double a) {
        a = a % TWO_PI;
        return a < 0 ? a + TWO_PI : a;
    }

    public static double clamp(double v, double lo, double hi) {
        return v < lo ? lo : (v > hi ? hi : v);
    }

    public static int clamp(int v, int lo, int hi) {
        return v < lo ? lo : (v > hi ? hi : v);
    }

    public static double projectX(double x, double angle, double length) {
        return x + Math.cos(angle) * length;
    }

    public static double projectY(double y, double angle, double length) {
        return y + Math.sin(angle) * length;
    }

    /** Massimo angolo di fuga per un bersaglio a velocità massima contro un proiettile di questa velocità. */
    public static double maxEscapeAngle(double bulletSpeed) {
        return Math.asin(Physics.MAX_SPEED / bulletSpeed);
    }

    public static double sign(double v) {
        return v < 0 ? -1 : 1;
    }

    public static double toRad(double degrees) {
        return Math.toRadians(degrees);
    }

    public static double toDeg(double radians) {
        return Math.toDegrees(radians);
    }
}
