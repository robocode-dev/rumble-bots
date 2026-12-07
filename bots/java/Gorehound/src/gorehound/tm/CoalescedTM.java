package gorehound.tm;

import java.util.Arrays;

/**
 * Coalesced Tsetlin Machine (Glimsdal &amp; Granmo, 2021): un unico insieme di clausole condiviso da tutte le
 * classi, con un peso intero per ogni coppia (classe, clausola).
 *
 * <ul>
 *   <li>Ogni clausola è un AND di letterali (bit di ingresso o loro negazioni) scelti dai suoi automi di Tsetlin.</li>
 *   <li>Somma della classe c: v_c = Σ_j W[c][j] · C_j(x).</li>
 *   <li>Apprendimento online, un esempio alla volta: la classe giusta viene rinforzata con probabilità
 *       (T − v)/2T, una classe sbagliata viene penalizzata con probabilità (T + v)/2T.</li>
 *   <li>Il segno del peso decide il tipo di feedback: per la classe giusta Tipo I sulle clausole a peso ≥ 0 e
 *       Tipo II su quelle a peso &lt; 0; per la classe sbagliata il contrario.</li>
 * </ul>
 *
 * Estensioni: limite di letterali per clausola (clausole corte, generalizzano meglio con pochi dati) e
 * classi "vicine" escluse dai negativi, per le uscite ordinate come i bin di GuessFactor.
 *
 * Gli stati degli automi sono byte in [-128, 127]: il letterale è incluso se lo stato è ≥ 0.
 * Le maschere di inclusione sono tenute anche in forma di bit per valutare le clausole con poche operazioni.
 */
public final class CoalescedTM {

    private final int features;      // bit di ingresso
    private final int literals;      // 2 × features (x e ¬x)
    private final int words;         // long necessari per i letterali
    private final int clauses;
    private final int classes;
    private final int threshold;     // T
    private final double s;          // specificità
    private final int literalBudget; // massimo di letterali inclusi per clausola (Integer.MAX_VALUE = nessun limite)

    private final byte[][] ta;       // [clausola][letterale]
    private final long[][] include;  // [clausola][parola]
    private final int[] included;    // numero di letterali inclusi per clausola
    private final int[][] weight;    // [classe][clausola]
    private final Rng rng;

    // Spazio di lavoro riusato (la macchina non è thread-safe).
    private final long[] lits;
    private final boolean[] outTrain;
    private final boolean[] outPredict;

    public CoalescedTM(int features, int classes, int clauses, int threshold, double s, int literalBudget, long seed) {
        this.features = features;
        this.literals = 2 * features;
        this.words = (literals + 63) / 64;
        this.clauses = clauses;
        this.classes = classes;
        this.threshold = threshold;
        this.s = s;
        this.literalBudget = literalBudget <= 0 ? Integer.MAX_VALUE : literalBudget;
        this.ta = new byte[clauses][literals];
        this.include = new long[clauses][words];
        this.included = new int[clauses];
        this.weight = new int[classes][clauses];
        this.rng = new Rng(seed);
        this.lits = new long[words];
        this.outTrain = new boolean[clauses];
        this.outPredict = new boolean[clauses];
        for (byte[] row : ta) Arrays.fill(row, (byte) -1); // tutti esclusi, appena sotto la soglia
        for (int c = 0; c < classes; c++) {
            for (int j = 0; j < clauses; j++) weight[c][j] = rng.nextBoolean() ? 1 : -1;
        }
    }

    public int classes() {
        return classes;
    }

    public int features() {
        return features;
    }

    // ------------------------------------------------------------------ inferenza

    /** Somme di voto per classe. x: bit di ingresso impacchettati (bit i = feature i). */
    public int[] classSums(long[] x) {
        int[] sums = new int[classes];
        classSums(x, sums);
        return sums;
    }

    public void classSums(long[] x, int[] sums) {
        setLiterals(x);
        evaluate(false, outPredict);
        Arrays.fill(sums, 0);
        for (int j = 0; j < clauses; j++) {
            if (!outPredict[j]) continue;
            for (int c = 0; c < classes; c++) sums[c] += weight[c][j];
        }
    }

    public int predict(long[] x) {
        int[] sums = classSums(x);
        int best = 0;
        for (int c = 1; c < classes; c++) if (sums[c] > sums[best]) best = c;
        return best;
    }

    // ------------------------------------------------------------------ apprendimento

    /** Un passo di apprendimento online sull'esempio (x, y). */
    public void learn(long[] x, int y) {
        learn(x, y, 0, 1.0);
    }

    /**
     * Apprendimento con uscite ordinate.
     *
     * @param neighborhood le classi entro questa distanza da y non vengono scelte come negativi
     * @param targetScale  scala la probabilità di feedback sulla classe giusta (1 = normale); serve per insegnare
     *                     i bin vicini con meno forza
     */
    public void learn(long[] x, int y, int neighborhood, double targetScale) {
        setLiterals(x);
        evaluate(true, outTrain);

        // Classe giusta.
        int vy = clip(sum(y, outTrain));
        double py = targetScale * (threshold - vy) / (2.0 * threshold);
        for (int j = 0; j < clauses; j++) {
            if (rng.nextDouble() >= py) continue;
            boolean positive = weight[y][j] >= 0;
            if (outTrain[j]) weight[y][j]++; // la clausola ha votato: il voto per la classe giusta sale
            if (positive) typeI(j, outTrain[j]);
            else typeII(j, outTrain[j]);
        }

        // Una classe sbagliata, fuori dal vicinato.
        int candidates = classes - Math.min(classes, 2 * neighborhood + 1);
        if (candidates <= 0 || neighborhood < 0) return;
        int n;
        do {
            n = rng.nextInt(classes);
        } while (Math.abs(n - y) <= neighborhood);
        int vn = clip(sum(n, outTrain));
        double pn = (threshold + vn) / (2.0 * threshold);
        for (int j = 0; j < clauses; j++) {
            if (rng.nextDouble() >= pn) continue;
            boolean positive = weight[n][j] >= 0;
            if (outTrain[j]) weight[n][j]--; // il voto per la classe sbagliata scende
            if (positive) typeII(j, outTrain[j]);
            else typeI(j, outTrain[j]);
        }
    }

    /** Feedback di Tipo I: riconoscere il pattern (contro i falsi negativi). */
    private void typeI(int j, boolean clauseOut) {
        byte[] t = ta[j];
        double pInclude = (s - 1) / s;
        double pExclude = 1 / s;
        if (clauseOut) {
            boolean full = included[j] >= literalBudget;
            for (int k = 0; k < literals; k++) {
                if (literalOn(k)) {
                    if (!full && rng.nextDouble() < pInclude) increment(j, t, k);
                } else if (rng.nextDouble() < pExclude) {
                    decrement(j, t, k);
                }
            }
        } else {
            for (int k = 0; k < literals; k++) {
                if (rng.nextDouble() < pExclude) decrement(j, t, k);
            }
        }
    }

    /** Feedback di Tipo II: far smettere la clausola di attivarsi su questo esempio (contro i falsi positivi). */
    private void typeII(int j, boolean clauseOut) {
        if (!clauseOut) return;
        byte[] t = ta[j];
        if (included[j] >= literalBudget) return;
        for (int k = 0; k < literals; k++) {
            if (!literalOn(k) && t[k] < 0) increment(j, t, k);
        }
    }

    private void increment(int j, byte[] t, int k) {
        if (t[k] == Byte.MAX_VALUE) return;
        t[k]++;
        if (t[k] == 0) { // passa a "incluso"
            include[j][k >>> 6] |= 1L << (k & 63);
            included[j]++;
        }
    }

    private void decrement(int j, byte[] t, int k) {
        if (t[k] == Byte.MIN_VALUE) return;
        t[k]--;
        if (t[k] == -1) { // passa a "escluso"
            include[j][k >>> 6] &= ~(1L << (k & 63));
            included[j]--;
        }
    }

    // ------------------------------------------------------------------ utilità

    /** Letterali: i primi `features` bit sono x, i successivi ¬x. */
    private void setLiterals(long[] x) {
        Arrays.fill(lits, 0);
        for (int i = 0; i < features; i++) {
            boolean on = (x[i >>> 6] >>> (i & 63) & 1L) != 0;
            int k = on ? i : features + i;
            lits[k >>> 6] |= 1L << (k & 63);
        }
    }

    private boolean literalOn(int k) {
        return (lits[k >>> 6] >>> (k & 63) & 1L) != 0;
    }

    /** Valuta tutte le clausole. In addestramento una clausola vuota vale 1, in inferenza 0. */
    private void evaluate(boolean training, boolean[] out) {
        for (int j = 0; j < clauses; j++) {
            if (included[j] == 0) {
                out[j] = training;
                continue;
            }
            long[] inc = include[j];
            boolean ok = true;
            for (int w = 0; w < words; w++) {
                if ((inc[w] & ~lits[w]) != 0) {
                    ok = false;
                    break;
                }
            }
            out[j] = ok;
        }
    }

    private int sum(int c, boolean[] out) {
        int[] wc = weight[c];
        int v = 0;
        for (int j = 0; j < clauses; j++) if (out[j]) v += wc[j];
        return v;
    }

    private int clip(int v) {
        return Math.max(-threshold, Math.min(threshold, v));
    }

    /** Clausola j in forma leggibile, con i nomi delle feature (per ispezionare cosa ha imparato). */
    public String describeClause(int j, String[] names) {
        StringBuilder sb = new StringBuilder();
        for (int k = 0; k < literals; k++) {
            if (ta[j][k] < 0) continue;
            if (sb.length() > 0) sb.append(" AND ");
            int f = k < features ? k : k - features;
            String name = names != null && f < names.length ? names[f] : "x" + f;
            sb.append(k < features ? name : "NOT " + name);
        }
        return sb.length() == 0 ? "(vuota)" : sb.toString();
    }

    /** Copia lo stato appreso (automi, clausole, pesi) da una TM con la stessa forma: per il pre-addestramento. */
    public void copyFrom(CoalescedTM o) {
        if (o.clauses != clauses || o.classes != classes || o.literals != literals)
            throw new IllegalArgumentException("forme diverse");
        for (int j = 0; j < clauses; j++) {
            System.arraycopy(o.ta[j], 0, ta[j], 0, literals);
            System.arraycopy(o.include[j], 0, include[j], 0, words);
            included[j] = o.included[j];
        }
        for (int c = 0; c < classes; c++) System.arraycopy(o.weight[c], 0, weight[c], 0, clauses);
    }

    /** Ridimensiona i pesi (fiducia nel pre-addestramento): con f < 1 i dati nuovi li correggono prima. */
    public void scaleWeights(double f) {
        for (int c = 0; c < classes; c++)
            for (int j = 0; j < clauses; j++) weight[c][j] = (int) Math.round(weight[c][j] * f);
    }

    public int weight(int c, int j) {
        return weight[c][j];
    }

    public int clauses() {
        return clauses;
    }

    /** Generatore xorshift64*: veloce e deterministico (riproducibilità dei test). */
    static final class Rng {
        private long state;

        Rng(long seed) {
            state = seed == 0 ? 0x9E3779B97F4A7C15L : seed;
        }

        long nextLong() {
            state ^= state >>> 12;
            state ^= state << 25;
            state ^= state >>> 27;
            return state * 0x2545F4914F6CDD1DL;
        }

        double nextDouble() {
            return (nextLong() >>> 11) * 0x1.0p-53;
        }

        boolean nextBoolean() {
            return nextLong() < 0;
        }

        int nextInt(int bound) {
            return (int) ((nextLong() >>> 33) % bound);
        }
    }
}
