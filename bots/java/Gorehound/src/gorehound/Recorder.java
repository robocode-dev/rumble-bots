package gorehound;

import java.io.BufferedWriter;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;

/**
 * Registrazione delle onde per il tuning offline delle TM (tools/TmTune.java). Attiva solo se la variabile
 * d'ambiente GOREHOUND_LOG indica un file: scrive in GOREHOUND_LOG.onde-PID, un file per battaglia (le battaglie
 * in parallelo non si mescolano), mai in Rumble. Il duello di riscaldamento (round 0) non viene registrato.
 *
 * Una riga per onda chiusa: battaglia, round, tipo (gun, gun-real, visit, hit), turno di sparo, turno di
 * chiusura, GuessFactor reale, mezza larghezza del bot in GuessFactor, i 74 bit in esadecimale.
 */
final class Recorder {
    private static final String LOG = System.getenv("GOREHOUND_LOG");
    private static final String BATTLE = Long.toString(ProcessHandle.current().pid());
    private static BufferedWriter out;
    private static int round;

    private Recorder() {
    }

    static boolean on() {
        return LOG != null && !LOG.isBlank();
    }

    static void startRound(int r) {
        round = r;
    }

    static void wave(String type, int fireTime, int closeTime, double gf, double half, long[] bits) {
        if (!on() || bits == null || round <= 0) return;
        try {
            if (out == null) {
                Path p = Path.of(LOG + ".onde-" + BATTLE);
                boolean fresh = !Files.exists(p);
                out = Files.newBufferedWriter(p, StandardCharsets.UTF_8, StandardOpenOption.CREATE, StandardOpenOption.APPEND);
                if (fresh) out.write("battaglia\tround\ttipo\tsparo\tchiusura\tgf\tmezzaLarghezza\tbit\n");
            }
            StringBuilder sb = new StringBuilder(BATTLE).append('\t').append(round).append('\t').append(type)
                    .append('\t').append(fireTime).append('\t').append(closeTime).append('\t')
                    .append(String.format(java.util.Locale.ROOT, "%.4f\t%.4f\t", gf, half));
            for (int i = 0; i < bits.length; i++) {
                if (i > 0) sb.append(',');
                sb.append(Long.toHexString(bits[i]));
            }
            out.write(sb.append('\n').toString());
        } catch (IOException e) {
            System.err.println("Registrazione onde fallita: " + e.getMessage());
        }
    }

    static void flush() {
        if (out == null) return;
        try {
            out.flush();
        } catch (IOException e) {
            System.err.println("Registrazione onde fallita: " + e.getMessage());
        }
    }
}
