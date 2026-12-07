package gorehound;

/**
 * Istogrammi di GuessFactor per segmento. Ogni segmento ha BINS caselle da -1 a +1.
 * È la parte che in futuro sarà sostituita (o affiancata) da una Tsetlin Machine.
 */
public final class Bins {

    public static final int BINS = 31;
    public static final int MID = BINS / 2;

    private final double[][] data;
    private final double decay;

    /**
     * @param segments numero di segmenti
     * @param decay    fattore di "oblio" applicato al segmento a ogni nuovo dato (1 = nessun oblio)
     */
    public Bins(int segments, double decay) {
        this.data = new double[segments][BINS];
        this.decay = decay;
    }

    public static int index(double gf) {
        return Geo.clamp((int) Math.round((gf + 1) / 2 * (BINS - 1)), 0, BINS - 1);
    }

    public static double gf(int index) {
        return (double) index / (BINS - 1) * 2 - 1;
    }

    /** Aggiunge un'osservazione con lisciatura sulle caselle vicine. */
    public void add(int segment, double gf, double weight) {
        double[] b = data[segment];
        int idx = index(gf);
        for (int i = 0; i < BINS; i++) {
            double d = i - idx;
            b[i] = b[i] * decay + weight / (1 + d * d);
        }
    }

    public double get(int segment, int index) {
        return data[segment][index];
    }

    /** Valore medio sulle caselle da gfLow a gfHigh (estremi inclusi). */
    public double range(int segment, double gfLow, double gfHigh) {
        int a = index(Math.min(gfLow, gfHigh));
        int z = index(Math.max(gfLow, gfHigh));
        double sum = 0;
        for (int i = a; i <= z; i++) sum += data[segment][i];
        return sum / (z - a + 1);
    }

    public double total(int segment) {
        double s = 0;
        for (double v : data[segment]) s += v;
        return s;
    }

    public int segments() {
        return data.length;
    }
}
