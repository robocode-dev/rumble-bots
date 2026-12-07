package gorehound;

import gorehound.tm.CoalescedTM;
import gorehound.tm.ReplayTrainer;

/**
 * Modello di GuessFactor basato su una Coalesced TM: dalla situazione in bit alla distribuzione sui bin.
 */
public final class TmGfModel {

    private final CoalescedTM tm;
    private final ReplayTrainer trainer;
    private final int[] sums = new int[Bins.BINS];
    private final double temperature;
    private int examples;

    public TmGfModel(int clauses, int threshold, double s, int literalBudget, int capacity, int replays, long seed) {
        this.tm = new CoalescedTM(Situation.ENCODER.bits(), Bins.BINS, clauses, threshold, s, literalBudget, seed);
        this.trainer = new ReplayTrainer(tm, capacity, replays, 1, seed * 31 + 7);
        this.temperature = threshold / 4.0;
    }

    public void learn(long[] bits, double gf) {
        trainer.learn(bits, Bins.index(gf));
        examples++;
    }

    public int examples() {
        return examples;
    }

    /** Distribuzione di probabilità sui bin (softmax delle somme di voto). */
    public double[] distribution(long[] bits) {
        tm.classSums(bits, sums);
        int max = Integer.MIN_VALUE;
        for (int v : sums) max = Math.max(max, v);
        double[] p = new double[Bins.BINS];
        double total = 0;
        for (int i = 0; i < p.length; i++) {
            p[i] = Math.exp((sums[i] - max) / temperature);
            total += p[i];
        }
        for (int i = 0; i < p.length; i++) p[i] /= total;
        return p;
    }

    /** GuessFactor più probabile, con lisciatura sui bin vicini. */
    public double bestGf(long[] bits) {
        double[] p = distribution(bits);
        int best = Bins.MID;
        double bv = -1;
        for (int i = 0; i < p.length; i++) {
            double v = p[i] + 0.5 * ((i > 0 ? p[i - 1] : 0) + (i < p.length - 1 ? p[i + 1] : 0));
            if (v > bv) {
                bv = v;
                best = i;
            }
        }
        return Bins.gf(best);
    }

    /** Parte dallo stato di un modello pre-addestrato, con i pesi moltiplicati per trust (memoria di ripasso vuota). */
    public void startFrom(TmGfModel pretrained, double trust) {
        tm.copyFrom(pretrained.tm);
        tm.scaleWeights(trust);
    }

    public CoalescedTM machine() {
        return tm;
    }
}
