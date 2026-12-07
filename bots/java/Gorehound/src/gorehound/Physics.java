package gorehound;

/**
 * Regole fisiche di Tank Royale, copiate dal server (rules.kt, math.kt, TurnProcessor.kt, versione 1.5.0).
 * Ordine di un turno: sparo, nuova velocità, spostamento lungo la direzione attuale, poi rotazioni.
 */
public final class Physics {

    public static final double MAX_SPEED = 8.0;
    public static final double ACCELERATION = 1.0;
    public static final double DECELERATION = -2.0;
    public static final double MAX_TURN_RATE_DEG = 10.0;
    public static final double MAX_GUN_TURN_RATE_DEG = 20.0;
    public static final double MAX_RADAR_TURN_RATE_DEG = 45.0;
    public static final double BOT_RADIUS = 18.0;
    public static final double MIN_FIREPOWER = 0.1;
    public static final double MAX_FIREPOWER = 3.0;

    private Physics() {
    }

    /**
     * Velocità del turno successivo, identica a calcNewBotSpeed del server.
     * Nota: con target 0 il server ferma il bot all'istante, e l'inversione di marcia frena più di 2 per turno.
     */
    public static double newSpeed(double current, double target) {
        if (current < 0.0) return -newSpeed(-current, -target);
        if (current > 0) {
            if (Math.signum(current) == Math.signum(target)) {
                double diff = target - current;
                if (diff >= 0) {
                    return Math.min(current + Math.min(diff, ACCELERATION), MAX_SPEED);
                }
                return Math.max(current + Math.max(diff, DECELERATION), -MAX_SPEED);
            }
            if (target == 0.0) return 0.0;
            double decelerationTime = current / -DECELERATION;
            return (1 - decelerationTime) * -ACCELERATION;
        }
        double diff = target - current;
        double acc = Math.min(Math.abs(diff), ACCELERATION);
        return diff >= 0 ? Math.min(current + acc, MAX_SPEED) : Math.max(current - acc, -MAX_SPEED);
    }

    /** Rotazione massima del corpo in radianti per turno alla velocità data. */
    public static double maxTurnRate(double speed) {
        return Math.toRadians(MAX_TURN_RATE_DEG - 0.75 * Math.min(Math.abs(speed), MAX_SPEED));
    }

    public static double bulletSpeed(double power) {
        return 20 - 3 * Geo.clamp(power, MIN_FIREPOWER, MAX_FIREPOWER);
    }

    public static double bulletDamage(double power) {
        double p = Geo.clamp(power, MIN_FIREPOWER, MAX_FIREPOWER);
        return 4 * p + (p > 1 ? 2 * (p - 1) : 0);
    }

    public static double gunHeat(double power) {
        return 1 + Geo.clamp(power, MIN_FIREPOWER, MAX_FIREPOWER) / 5;
    }

    public static double wallDamage(double speed) {
        return Math.max(Math.abs(speed) / 2 - 1, 0);
    }
}
