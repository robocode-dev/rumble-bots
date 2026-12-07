package gorehound;

/**
 * Simulazione esatta del movimento di un bot (precise prediction), secondo l'ordine del server:
 * nuova velocità, spostamento lungo la direzione attuale, poi rotazione del corpo.
 */
public final class MoveSim {

    public double x;
    public double y;
    public double heading;
    public double speed;
    public int time;
    /** Urti contro i muri durante la simulazione. */
    public int wallHits;

    public MoveSim(double x, double y, double heading, double speed, int time) {
        this.x = x;
        this.y = y;
        this.heading = heading;
        this.speed = speed;
        this.time = time;
    }

    public MoveSim copy() {
        return new MoveSim(x, y, heading, speed, time);
    }

    /** Avanza di un turno con la velocità obiettivo e la rotazione richiesta (radianti, + = antiorario). */
    public void step(Arena arena, double targetSpeed, double turnRate) {
        speed = Physics.newSpeed(speed, targetSpeed);
        double nx = x + Math.cos(heading) * speed;
        double ny = y + Math.sin(heading) * speed;
        if (!arena.inside(nx, ny, Physics.BOT_RADIUS)) {
            nx = arena.clampX(nx);
            ny = arena.clampY(ny);
            if (speed != 0) wallHits++;
            speed = 0;
        }
        x = nx;
        y = ny;
        double max = Physics.maxTurnRate(speed);
        heading = Geo.abs(heading + Geo.clamp(turnRate, -max, max));
        time++;
    }

    /**
     * Comando per guidare verso un angolo assoluto, usando anche la retromarcia se conviene.
     * Restituisce {targetSpeed, turnRate}.
     */
    public static double[] driveTo(double heading, double goalAngle, double maxSpeed) {
        double diff = Geo.rel(goalAngle - heading);
        double dir = 1;
        if (Math.abs(diff) > Math.PI / 2) {
            diff = Geo.rel(diff + Math.PI);
            dir = -1;
        }
        return new double[]{dir * maxSpeed, diff};
    }
}
