package gorehound;

/**
 * Versione pubblicata di Recorder: nessuna scrittura su file. Nel laboratorio il bot usa il Recorder completo,
 * che registra log diagnostici e onde solo se la variabile d'ambiente GOREHOUND_LOG è impostata.
 */
final class Recorder {
    private Recorder() {
    }

    static boolean on() {
        return false;
    }

    static void startRound(int r) {
    }

    static void wave(String type, int fireTime, int closeTime, double gf, double half, long[] bits) {
    }

    static void append(String path, String header, String text) {
    }

    static void flush() {
    }
}
