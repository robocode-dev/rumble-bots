package gorehound;

/**
 * Interruttori per le varianti da confrontare nel laboratorio.
 * Regola: ogni cambio di interruttore va con un nuovo numero di versione in Gorehound.json.
 */
public final class Config {

    /** Cannoni virtuali basati su TM (0.3.0). */
    public static final boolean TM_GUN = true;
    /** Modello di pericolo basato su TM nel wave surfing (0.3.1). */
    public static final boolean TM_SURF = true;

    /**
     * Quanto ci si allontana quando il nemico è più vicino della distanza preferita (450):
     * angolo massimo in radianti tra il moto laterale e la fuga (0 = solo di lato, 1.57 = via dritti),
     * e quanto in fretta lo si raggiunge (moltiplicatore della distanza mancante).
     */
    public static final double ESCAPE_MAX_ANGLE = 1.3;
    public static final double ESCAPE_GAIN = 2.5;

    /** Potenza di fuoco scelta dall'economia dell'energia (abilità del cannone, energie) invece che dalla distanza (0.3.6). */
    public static final boolean ECONOMY = true;

    /** Input delle TM con lo stato del tiratore: suo moto laterale e di avvicinamento, sua energia (0.4.1). */
    public static final boolean SHOOTER_INPUT = true;

    /**
     * Mira leggermente fuori centro, con verso e ampiezza casuali per ogni proiettile, contro chi intercetta
     * i nostri proiettili supponendo che miriamo al centro (bullet shielding, es. DrussGT) (0.4.1).
     * Dal 0.4.2 solo quando oltre il 15% dei nostri proiettili recenti viene annullato da proiettili nemici:
     * sempre attiva, nella 0.4.1 costava ~30 APS contro MizumoriBot (mira 19,5% -> 13%).
     * Frazione del mezzo angolo occupato dal bersaglio: tra MIN e MAX, il proiettile resta dentro il bot.
     */
    public static final boolean AIM_OFFSET = true;
    public static final double AIM_OFFSET_MIN = 0.35;
    public static final double AIM_OFFSET_MAX = 0.7;
    /** Dal 0.5.3: solo se il nemico è (quasi) fermo, come chi fa lo scudo. */
    public static final double AIM_OFFSET_MAX_ENEMY_SPEED = 1.0;

    /**
     * Appiattimento con tm-self (0.5.0): una TM impara dove siamo andati a ogni onda nemica (quello che impara
     * il cannone nemico) e il surfing evita anche quei settori. Peso 0 se il nemico colpisce meno di FLAT_START,
     * FLAT_GAIN da FLAT_FULL in su (colpi nemici a segno, media sugli ultimi ~100 spari).
     */
    public static final boolean FLATTENER = true;
    public static final double FLAT_START = 0.08;
    public static final double FLAT_FULL = 0.14;
    public static final double FLAT_GAIN = 3.0;

    /**
     * Più opzioni di schivata (0.5.1): oltre a orbita, fermo e frenata, orbita a velocità 5 e 2, inversione dopo
     * 6 o 12 turni, orbita più larga o più stretta di 0,3 rad. Da 5 a 17 opzioni.
     */
    public static final boolean MORE_OPTIONS = true;

    /**
     * Scelta del cannone sui soli proiettili veri (0.5.2), dopo REAL_SELECTION_MIN onde reali nella battaglia;
     * prima si usa il punteggio misto (onde reali + virtuali con peso 0,25).
     */
    public static final boolean REAL_SELECTION = true;
    public static final int REAL_SELECTION_MIN = 15;

    /** Riscaldamento del codice prima di collegarsi al server (0.3.7). */
    public static final boolean WARMUP = true;
    /** Turni del duello finto di riscaldamento. */
    public static final int WARMUP_TURNS = 3000;

    private Config() {
    }
}
