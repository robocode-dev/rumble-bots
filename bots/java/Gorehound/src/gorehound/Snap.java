package gorehound;

/** Stato di un bot in un turno (posizione, direzione in radianti, velocità, energia). */
public record Snap(int time, double x, double y, double heading, double speed, double energy) {

    /** Velocità laterale rispetto a un osservatore in (ox, oy): + = moto antiorario attorno all'osservatore. */
    public double lateralVelocity(double ox, double oy) {
        double bearing = Geo.angle(ox, oy, x, y);
        return speed * Math.sin(heading - bearing);
    }

    /** Velocità di avvicinamento all'osservatore (positiva se si allontana). */
    public double advancingVelocity(double ox, double oy) {
        double bearing = Geo.angle(ox, oy, x, y);
        return speed * Math.cos(heading - bearing);
    }
}
