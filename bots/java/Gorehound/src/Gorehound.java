/**
 * Punto d'ingresso per il launcher standard della Rumble (src/Gorehound.java). Il bot vero è gorehound.Gorehound:
 * il lancio da sorgente di Java 22+ compila da solo le altre classi in src/gorehound/.
 */
public class Gorehound {
    public static void main(String[] args) {
        gorehound.Gorehound.main(args);
    }
}
