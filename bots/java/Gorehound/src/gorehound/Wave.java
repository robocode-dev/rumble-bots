package gorehound;

/**
 * Un'onda: il cerchio che si espande dal punto di sparo alla velocità del proiettile.
 * Distanza percorsa al turno t: (t - fireTime) * speed.
 * Il GuessFactor misura dove si trova il bersaglio rispetto al suo angolo massimo di fuga:
 * -1 = tutto "indietro", +1 = tutto "avanti" nel verso in cui si stava muovendo lateralmente.
 */
public final class Wave {

    public final double originX;
    public final double originY;
    public final int fireTime;
    public final double power;
    public final double speed;
    /** Angolo diretto dal punto di sparo al bersaglio al momento dello sparo. */
    public final double refAngle;
    /** Verso laterale del bersaglio (+1 antiorario, -1 orario) visto dal tiratore. */
    public final double latDir;
    public final double maxEscape;
    /** Segmento statistico della situazione al momento dello sparo. */
    public final int segment;
    /** True se è un proiettile vero (non solo virtuale). */
    public boolean real;
    /** Angoli scelti dai cannoni virtuali per questa onda. */
    public double[] gunAngles;
    /** Situazione del bersaglio in bit al momento dello sparo (per i modelli TM). */
    public long[] bits;
    /** Distribuzione del modello TM per questa onda (calcolata una volta). */
    public double[] tmDist;
    /** Distribuzione di tm-self (dove tendiamo ad andare), calcolata una volta per onda (0.5.0). */
    public double[] selfDist;
    /** L'onda nemica ci ha già superati ed è stata registrata come visita (0.5.0). */
    public boolean visited;
    /** Segmento della seconda statistica (anti-surfer per la mira). */
    public int altSegment;
    /** Per le onde nemiche: GuessFactor a cui mirerebbe un cannone lineare (velocità laterale / 8). */
    public double linearGf;
    /** Per le onde nemiche: già usata per l'apprendimento. */
    public boolean resolved;

    public Wave(double originX, double originY, int fireTime, double power, double refAngle, double latDir, int segment) {
        this.originX = originX;
        this.originY = originY;
        this.fireTime = fireTime;
        this.power = power;
        this.speed = Physics.bulletSpeed(power);
        this.refAngle = refAngle;
        this.latDir = latDir;
        this.maxEscape = Geo.maxEscapeAngle(speed);
        this.segment = segment;
    }

    public double traveled(int time) {
        return (time - fireTime) * speed;
    }

    public double distanceTo(double x, double y) {
        return Geo.dist(originX, originY, x, y);
    }

    /** GuessFactor di un angolo assoluto. */
    public double gfOfAngle(double absAngle) {
        return Geo.clamp(Geo.rel(absAngle - refAngle) / maxEscape * latDir, -1, 1);
    }

    public double gfOf(double x, double y) {
        return gfOfAngle(Geo.angle(originX, originY, x, y));
    }

    /** Angolo assoluto di un GuessFactor. */
    public double angleOfGf(double gf) {
        return refAngle + gf * maxEscape * latDir;
    }

    /** Metà dell'ampiezza angolare del bot visto dall'origine a quella distanza, in GuessFactor. */
    public double botHalfWidthGf(double distance) {
        return Math.atan(Physics.BOT_RADIUS / Math.max(distance, 1)) / maxEscape;
    }
}
