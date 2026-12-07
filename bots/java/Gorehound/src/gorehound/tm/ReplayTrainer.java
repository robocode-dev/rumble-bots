package gorehound.tm;

/**
 * Addestramento online con "ripasso" (experience replay): ogni nuovo esempio viene appreso una volta,
 * poi si ripassano k esempi a caso tra gli ultimi memorizzati.
 *
 * Nei test sintetici è la differenza tra una TM lenta a partire e una che supera gli istogrammi già dopo
 * qualche centinaio di esempi. Costo: circa 30 µs per passo con 200 clausole e ~50 bit di ingresso,
 * quindi 20 ripassi stanno comodamente nei 30 ms di un turno.
 */
public final class ReplayTrainer {

    private final CoalescedTM tm;
    private final long[][] xs;
    private final int[] ys;
    private final int replays;
    private final int neighborhood;
    private final CoalescedTM.Rng rng;
    private int size;
    private int next;

    /**
     * @param capacity     quanti esempi recenti tenere per il ripasso
     * @param replays      ripassi per ogni nuovo esempio
     * @param neighborhood classi vicine escluse dai negativi (1 = i bin adiacenti non sono "sbagliati")
     */
    public ReplayTrainer(CoalescedTM tm, int capacity, int replays, int neighborhood, long seed) {
        this.tm = tm;
        this.xs = new long[capacity][];
        this.ys = new int[capacity];
        this.replays = replays;
        this.neighborhood = neighborhood;
        this.rng = new CoalescedTM.Rng(seed);
    }

    public void learn(long[] x, int y) {
        tm.learn(x, y, neighborhood, 1.0);
        xs[next] = x.clone();
        ys[next] = y;
        next = (next + 1) % xs.length;
        if (size < xs.length) size++;
        for (int k = 0; k < replays && size > 1; k++) {
            int q = rng.nextInt(size);
            tm.learn(xs[q], ys[q], neighborhood, 1.0);
        }
    }

    public int size() {
        return size;
    }

    public CoalescedTM machine() {
        return tm;
    }
}
