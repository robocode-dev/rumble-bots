package gorehound.tm;

import java.util.ArrayList;
import java.util.List;

/**
 * Booleanizzazione a termometro: ogni variabile continua diventa un gruppo di bit "valore > soglia_k".
 * Esempio: soglie distanza {150, 300, 450, 600} e distanza 350 → bit 1,1,0,0.
 * Le regole della TM possono così esprimere intervalli ("> 150 AND NOT > 450").
 */
public final class Thermometer {

    private final List<String> names = new ArrayList<>();
    private final List<double[]> thresholds = new ArrayList<>();
    private int bits;

    /** Aggiunge una variabile con le sue soglie (crescenti). Restituisce l'indice della variabile. */
    public int add(String name, double... levels) {
        names.add(name);
        thresholds.add(levels.clone());
        bits += levels.length;
        return names.size() - 1;
    }

    /** Aggiunge una variabile booleana (un solo bit). */
    public int addFlag(String name) {
        return add(name, 0.5);
    }

    public int bits() {
        return bits;
    }

    public int words() {
        return (bits + 63) / 64;
    }

    /** Codifica i valori (uno per variabile, nell'ordine di aggiunta) in out. */
    public void encode(double[] values, long[] out) {
        java.util.Arrays.fill(out, 0);
        int bit = 0;
        for (int v = 0; v < thresholds.size(); v++) {
            for (double t : thresholds.get(v)) {
                if (values[v] > t) out[bit >>> 6] |= 1L << (bit & 63);
                bit++;
            }
        }
    }

    public long[] encode(double[] values) {
        long[] out = new long[words()];
        encode(values, out);
        return out;
    }

    /** Nomi dei singoli bit, per leggere le clausole (es. "dist>300"). */
    public String[] bitNames() {
        String[] out = new String[bits];
        int bit = 0;
        for (int v = 0; v < thresholds.size(); v++) {
            for (double t : thresholds.get(v)) {
                out[bit++] = names.get(v) + ">" + (t == Math.rint(t) ? String.valueOf((long) t) : String.valueOf(t));
            }
        }
        return out;
    }
}
