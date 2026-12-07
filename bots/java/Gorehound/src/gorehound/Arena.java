package gorehound;

/** Dimensioni dell'arena e area sicura per il centro del bot. */
public final class Arena {

    public final double width;
    public final double height;

    public Arena(double width, double height) {
        this.width = width;
        this.height = height;
    }

    /** True se il punto è dentro l'arena tenendo un margine dal muro. */
    public boolean inside(double x, double y, double margin) {
        return x >= margin && y >= margin && x <= width - margin && y <= height - margin;
    }

    public double clampX(double x) {
        return Geo.clamp(x, Physics.BOT_RADIUS, width - Physics.BOT_RADIUS);
    }

    public double clampY(double y) {
        return Geo.clamp(y, Physics.BOT_RADIUS, height - Physics.BOT_RADIUS);
    }

    /** Distanza dal muro più vicino. */
    public double wallDistance(double x, double y) {
        return Math.min(Math.min(x, width - x), Math.min(y, height - y));
    }

    /**
     * Wall smoothing: ruota la direzione desiderata (nel verso di orbita) finché un punto a "stick" di distanza
     * cade dentro l'arena con il margine indicato.
     */
    public double smooth(double x, double y, double heading, double orbitDir, double stick, double margin) {
        double h = heading;
        for (int i = 0; i < 72; i++) {
            if (inside(Geo.projectX(x, h, stick), Geo.projectY(y, h, stick), margin)) return h;
            h += orbitDir * 0.05;
        }
        return h;
    }
}
