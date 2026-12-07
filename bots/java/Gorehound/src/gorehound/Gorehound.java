package gorehound;

import dev.robocode.tankroyale.botapi.Bot;
import dev.robocode.tankroyale.botapi.events.BulletHitBotEvent;
import dev.robocode.tankroyale.botapi.events.BulletFiredEvent;
import dev.robocode.tankroyale.botapi.events.BulletHitBulletEvent;
import dev.robocode.tankroyale.botapi.events.BulletHitWallEvent;
import dev.robocode.tankroyale.botapi.events.DeathEvent;
import dev.robocode.tankroyale.botapi.events.HitWallEvent;
import dev.robocode.tankroyale.botapi.events.SkippedTurnEvent;
import dev.robocode.tankroyale.botapi.events.WonRoundEvent;
import dev.robocode.tankroyale.botapi.events.HitBotEvent;
import dev.robocode.tankroyale.botapi.events.HitByBulletEvent;
import dev.robocode.tankroyale.botapi.events.RoundEndedEvent;
import dev.robocode.tankroyale.botapi.events.ScannedBotEvent;
import dev.robocode.tankroyale.botapi.graphics.Color;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardOpenOption;
import java.util.ArrayList;
import java.util.List;

/**
 * Gorehound: il segugio del Keeper. Bot 1v1 che fiuta la preda e ne impara le abitudini durante il duello
 * con Coalesced Tsetlin Machine (mira e pericolo), accanto a cannoni virtuali e wave surfing classici.
 * Radar agganciato, rilevamento degli spari nemici, onde, mira GuessFactor con cannoni virtuali, wave surfing.
 * È la baseline su cui verranno innestate le TM (al posto delle statistiche a istogramma in Gun e Surfer).
 */
public final class Gorehound extends Bot {

    static final String NAME = "Gorehound";

    /** Colore del proiettile: brace accesa se lo spara un cannone TM, rosso spento se uno classico. */
    private static final Color BULLET_TM = Color.fromRgb(0xff, 0x7a, 0x1a);
    private static final Color BULLET_CLASSIC = Color.fromRgb(0x8c, 0x2a, 0x24);

    // Conoscenza che resta tra i round della stessa battaglia (stesso processo).
    private static final Gun GUN = new Gun();
    private static final Surfer SURFER = new Surfer();
    private static final FirePower FIRE = new FirePower();

    // Stato del round.
    private Arena arena;
    private EnemyTracker enemy;
    private final List<Snap> myHistory = new ArrayList<>();

    // Eventi raccolti dai gestori e consumati nel ciclo del turno.
    private ScannedBotEvent scan;
    /** Scostamento della mira per il prossimo proiettile, in frazioni del mezzo angolo del bersaglio. */
    private static final java.util.Random RNG = new java.util.Random();
    private double aimOffset = nextAimOffset();
    private final List<BulletHitBotEvent> myHits = new ArrayList<>();
    private final List<HitByBulletEvent> hitsTaken = new ArrayList<>();
    private final List<BulletHitBulletEvent> bulletClashes = new ArrayList<>();
    private boolean collided;

    // Diagnostica: attiva solo se la variabile d'ambiente GOREHOUND_LOG indica un file (mai in Rumble).
    private static final String LOG = System.getenv("GOREHOUND_LOG");
    private static final String BATTLE = Long.toString(ProcessHandle.current().pid());
    private int wallHits;
    private int collisions;
    private int skipped;
    private int firstSkippedTurn = -1;
    private double maxTurnMs;
    private int slowTurns;
    private String lastDamage = "-";
    private String outcome = "?";

    // Console per la GUI: poche righe, solo quando cambia qualcosa e a fine round.
    private static int wins, losses;
    private static int lastFiredGun = -1;
    private static boolean lastUsingTm;
    private static boolean lastOffset;
    private int lastGunPrint = -1000;
    private int hiddenSwitches;
    private int roundShots, roundHits, roundHitsTaken;
    private final int[] roundShotsByGun = new int[Gun.GUNS];
    private final int[] roundHitsByGun = new int[Gun.GUNS];
    /** Cannone che ha sparato ogni nostro proiettile in volo, per attribuire i colpi. */
    private final java.util.Map<Integer, Integer> bulletGun = new java.util.HashMap<>();
    private int pendingGun = -1;

    public static void main(String[] args) {
        if ("1".equals(System.getenv("RUMBLE_SMOKE"))) {
            System.out.println("RUMBLE_SMOKE_READY " + NAME);
            return;
        }
        if (Config.WARMUP) {
            long t0 = System.nanoTime();
            Warmup.run(Config.WARMUP_TURNS);
            System.out.printf("Riscaldamento: %.0f ms%n", (System.nanoTime() - t0) / 1e6);
        }
        new Gorehound().start();
    }

    @Override
    public void run() {
        setAdjustGunForBodyTurn(true);
        setAdjustRadarForGunTurn(true);
        setAdjustRadarForBodyTurn(true);
        setFireAssist(false);
        // Ombra con un cuore di brace: due rossi, un nero, un tocco di brace.
        setBodyColor(Color.fromRgb(0x1e, 0x1e, 0x21));   // grigio carbone quasi nero
        setTracksColor(Color.fromRgb(0x14, 0x14, 0x16)); // cingoli, ancora più scuri
        setTurretColor(Color.fromRgb(0x7a, 0x16, 0x10)); // rosso sangue scuro, ossido
        setGunColor(Color.fromRgb(0x3a, 0x3d, 0x42));    // ferro brunito, grigio canna di fucile
        setRadarColor(Color.fromRgb(0xff, 0x6a, 0x1a));  // occhio color brace
        setScanColor(Color.fromRgba(0x8b, 0x10, 0x10, 0x20)); // sguardo rosso scuro, appena percettibile
        setBulletColor(BULLET_CLASSIC);

        arena = new Arena(getArenaWidth(), getArenaHeight());
        enemy = new EnemyTracker(arena, getGunCoolingRate());
        myHistory.clear();
        GUN.startRound(arena);
        SURFER.startRound(arena);
        FIRE.startRound();
        clearCollected();
        wallHits = 0;
        collisions = 0;
        skipped = 0;
        firstSkippedTurn = -1;
        maxTurnMs = 0;
        slowTurns = 0;
        lastDamage = "-";
        outcome = "?";
        lastGunPrint = -1000;
        hiddenSwitches = 0;
        roundShots = roundHits = roundHitsTaken = 0;
        java.util.Arrays.fill(roundShotsByGun, 0);
        java.util.Arrays.fill(roundHitsByGun, 0);
        bulletGun.clear();
        pendingGun = -1;
        GUN.resetRoundStats();
        Recorder.startRound(getRoundNumber());

        while (isRunning()) {
            long t0 = System.nanoTime();
            turn();
            double ms = (System.nanoTime() - t0) / 1e6;
            if (ms > maxTurnMs) maxTurnMs = ms;
            if (ms > 10) slowTurns++;
            go();
        }
    }

    private void turn() {
        int time = getTurnNumber();
        Snap me = new Snap(time, getX(), getY(), Geo.toRad(getDirection()), getSpeed(), getEnergy());
        myHistory.add(me);
        enemy.tick();

        // 1. Eventi del turno: colpi dati, subiti, intercettati, collisioni.
        for (BulletHitBotEvent e : myHits) {
            enemy.onMyBulletHitEnemy(e.getDamage());
            GUN.onRealHit();
        }
        if (!hitsTaken.isEmpty()) lastDamage = "proiettile@" + time;
        roundHits += myHits.size();
        roundHitsTaken += hitsTaken.size();
        for (HitByBulletEvent e : hitsTaken) {
            enemy.onEnemyBulletHitMe(e.getBullet().getPower());
            SURFER.learnFromBullet(e.getTurnNumber(), e.getBullet().getPower(), e.getBullet().getX(),
                    e.getBullet().getY(), Geo.toRad(e.getBullet().getDirection()), true);
        }
        for (BulletHitBulletEvent e : bulletClashes) {
            var b = e.getHitBullet();
            SURFER.learnFromBullet(e.getTurnNumber(), b.getPower(), b.getX(), b.getY(), Geo.toRad(b.getDirection()), false);
        }
        if (collided) enemy.onCollision();

        // 2. Scansione: storia del nemico, spari rilevati, onde del cannone.
        if (scan != null) {
            Snap e = new Snap(time, scan.getX(), scan.getY(), Geo.toRad(scan.getDirection()), scan.getSpeed(),
                    scan.getEnergy());
            Snap enemyPrev = enemy.last();
            double fired = enemy.onScan(e);
            if (fired > 0 && enemyPrev != null && enemyPrev.time() == time - 1) {
                int aimIndex = indexOf(time - 2);
                Snap meAtAim = aimIndex >= 0 ? myHistory.get(aimIndex) : me;
                SURFER.onEnemyFire(time, fired, enemyPrev, meAtAim, myHistory,
                        aimIndex >= 0 ? aimIndex : myHistory.size() - 1);
            }
            GUN.update(time, e);
        }
        clearCollected();

        Snap e = enemy.last();

        // 3. Movimento.
        SURFER.update(time, me);
        if (SURFER.usingTm() != lastUsingTm) {
            lastUsingTm = SURFER.usingTm();
            System.out.println("T" + time + " schivata: ora " + (lastUsingTm ? "TM" : "istogrammi"));
        }
        double[] move = SURFER.move(time, me, e);
        setTargetSpeed(move[0]);
        setTurnRate(Geo.toDeg(move[1]));

        // 4. Radar e cannone.
        if (e == null) {
            setRadarTurnRate(Physics.MAX_RADAR_TURN_RATE_DEG);
            return;
        }
        double bearing = Geo.angle(me.x(), me.y(), e.x(), e.y());
        double radarDir = Geo.toRad(getRadarDirection());
        double radarTurn = Geo.rel(bearing - radarDir);
        // Oltrepasso: il radar spazza oltre il nemico, così lo rivede anche se si sposta.
        radarTurn += Geo.sign(radarTurn) * Math.atan(36 / Math.max(Geo.dist(me.x(), me.y(), e.x(), e.y()), 1));
        setRadarTurnRate(Geo.clamp(Geo.toDeg(radarTurn), -Physics.MAX_RADAR_TURN_RATE_DEG,
                Physics.MAX_RADAR_TURN_RATE_DEG));
        if (time - e.time() > 1) {
            return; // dati vecchi: niente onde né spari finché il radar non lo ritrova
        }

        double distance = Geo.dist(me.x(), me.y(), e.x(), e.y());
        double power = firepower(Config.ECONOMY ? FIRE.choose(distance, me.energy(), e.energy())
                : distance < 150 ? 3.0 : distance < 350 ? 2.4 : 1.95, me.energy(), e.energy());
        Gun.Aim aim = GUN.aim(time, me, enemy, power);
        double gunDir = Geo.toRad(getGunDirection());
        double halfWidth = Math.atan(Physics.BOT_RADIUS / distance);
        double tolerance = halfWidth * 0.8;
        // Chi fa lo scudo sta fermo: solo così può sapere su che linea viaggia il nostro proiettile. Un nemico che
        // si muove e spara tanto scontra i nostri proiettili per caso, e lì la mira fuori centro costa solo colpi.
        boolean offset = Config.AIM_OFFSET && FIRE.shielded() && Math.abs(e.speed()) < Config.AIM_OFFSET_MAX_ENEMY_SPEED;
        if (offset != lastOffset) {
            lastOffset = offset;
            System.out.println("T" + time + (offset ? " il nemico intercetta i proiettili: mira fuori centro"
                    : " mira di nuovo al centro"));
        }
        double target = aim.angle() + (offset ? aimOffset * halfWidth : 0);
        setBulletColor(aim.gun() == Gun.TM_REAL ? BULLET_TM : BULLET_CLASSIC);
        // Con lo scostamento la tolleranza si stringe, perché il proiettile resti comunque sul bersaglio.
        double fireTolerance = offset ? halfWidth * (1 - Math.abs(aimOffset)) * 0.8 : tolerance;
        if (getGunHeat() == 0 && power > 0 && Math.abs(Geo.rel(target - gunDir)) <= fireTolerance) {
            if (setFire(power)) {
                aimOffset = nextAimOffset();
                roundShots++;
                roundShotsByGun[aim.gun()]++;
                pendingGun = aim.gun();
                reportGun(time, aim.gun());
                FIRE.onFire(distance, power);
                GUN.markLastReal();
                GUN.onRealShot(aim.gun());
            }
        }
        setGunTurnRate(Geo.clamp(Geo.toDeg(Geo.rel(target - gunDir)), -Physics.MAX_GUN_TURN_RATE_DEG,
                Physics.MAX_GUN_TURN_RATE_DEG));
    }

    /** Una riga quando cambia il cannone che spara davvero; cambi ravvicinati vengono solo contati. */
    private void reportGun(int time, int gun) {
        if (gun == lastFiredGun) return;
        int old = lastFiredGun;
        lastFiredGun = gun;
        if (time - lastGunPrint < 40) {
            hiddenSwitches++;
            return;
        }
        System.out.println("T" + time + " cannone: " + (old < 0 ? "-" : Gun.name(old)) + " -> " + Gun.name(gun)
                + (hiddenSwitches > 0 ? " (+" + hiddenSwitches + " cambi rapidi)" : ""));
        lastGunPrint = time;
        hiddenSwitches = 0;
    }

    private static String pct(int a, int b) {
        return b == 0 ? "-" : Math.round(100.0 * a / b) + "% (" + a + "/" + b + ")";
    }

    private static double nextAimOffset() {
        double m = Config.AIM_OFFSET_MIN + RNG.nextDouble() * (Config.AIM_OFFSET_MAX - Config.AIM_OFFSET_MIN);
        return RNG.nextBoolean() ? m : -m;
    }

    /** Limiti di sicurezza sulla potenza scelta: risparmio con poca energia, niente spreco sul colpo finale. */
    static double firepower(double chosen, double myEnergy, double enemyEnergy) {
        double p = chosen;
        if (myEnergy < 25) p = Math.min(p, myEnergy / 12);
        if (enemyEnergy <= 0) return Physics.MIN_FIREPOWER;
        // Basta la potenza che uccide: danno 4p (p <= 1) oppure 6p - 2 (p > 1).
        double kill = enemyEnergy <= 4 ? enemyEnergy / 4 : (enemyEnergy + 2) / 6;
        p = Geo.clamp(Math.min(p, kill + 0.05), Physics.MIN_FIREPOWER, Physics.MAX_FIREPOWER);
        if (myEnergy - p < 0.2) return 0; // non disabilitarsi da soli
        return p;
    }

    private int indexOf(int time) {
        for (int i = myHistory.size() - 1; i >= 0; i--) {
            Snap s = myHistory.get(i);
            if (s.time() == time) return i;
            if (s.time() < time) break;
        }
        return -1;
    }

    private void clearCollected() {
        scan = null;
        myHits.clear();
        hitsTaken.clear();
        bulletClashes.clear();
        collided = false;
    }

    // ------------------------------------------------------------------ gestori di eventi

    @Override
    public void onScannedBot(ScannedBotEvent e) {
        scan = e;
    }

    @Override
    public void onBulletFired(BulletFiredEvent e) {
        FIRE.onBulletFired(e.getBullet().getBulletId());
        if (pendingGun >= 0) bulletGun.put(e.getBullet().getBulletId(), pendingGun);
        pendingGun = -1;
    }

    @Override
    public void onBulletHit(BulletHitBotEvent e) {
        myHits.add(e);
        FIRE.onHit(e.getBullet().getBulletId());
        Integer g = bulletGun.remove(e.getBullet().getBulletId());
        if (g != null) roundHitsByGun[g]++;
    }

    @Override
    public void onBulletHitWall(BulletHitWallEvent e) {
        FIRE.onMiss(e.getBullet().getBulletId());
    }

    @Override
    public void onHitByBullet(HitByBulletEvent e) {
        hitsTaken.add(e);
    }

    @Override
    public void onBulletHitBullet(BulletHitBulletEvent e) {
        bulletClashes.add(e);
        FIRE.onCancelled(e.getBullet().getBulletId());
    }

    @Override
    public void onHitBot(HitBotEvent e) {
        collided = true;
        collisions++;
        lastDamage = (e.isRammed() ? "speronato-da-me@" : "collisione@") + e.getTurnNumber();
        if (LOG == null || LOG.isBlank()) return;
        // Una riga per collisione: chi spinge, verso dove andavo, che modalità di movimento usavo.
        double bearing = Geo.angle(getX(), getY(), e.getX(), e.getY());
        double moveDir = Geo.toRad(getDirection()) + (getSpeed() < 0 ? Math.PI : 0);
        double off = Math.abs(Geo.toDeg(Geo.rel(moveDir - bearing)));
        Snap en = enemy != null ? enemy.last() : null;
        String line = String.join("\t", BATTLE, Integer.toString(getRoundNumber()), Integer.toString(e.getTurnNumber()),
                e.isRammed() ? "io" : "lui", String.format(java.util.Locale.ROOT, "%.1f", getSpeed()),
                String.format(java.util.Locale.ROOT, "%.0f", off), SURFER.lastMode,
                String.format(java.util.Locale.ROOT, "%.1f", en != null ? en.speed() : Double.NaN),
                String.format(java.util.Locale.ROOT, "%.0f", Math.min(Math.min(getX(), getArenaWidth() - getX()),
                        Math.min(getY(), getArenaHeight() - getY()))),
                String.format(java.util.Locale.ROOT, "%.1f", getEnergy()));
        try {
            Path p = Path.of(LOG + ".collisioni");
            if (!Files.exists(p)) {
                Files.writeString(p, "battaglia\tround\tturno\tspinge\tmiaVelocita\tgradiTraMotoENemico\tmodalita"
                        + "\tvelNemico\tdistMuro\tenergia" + System.lineSeparator(), StandardCharsets.UTF_8,
                        StandardOpenOption.CREATE, StandardOpenOption.APPEND);
            }
            Files.writeString(p, line + System.lineSeparator(), StandardCharsets.UTF_8, StandardOpenOption.CREATE,
                    StandardOpenOption.APPEND);
        } catch (IOException ex) {
            System.err.println("Log non scritto: " + ex.getMessage());
        }
    }

    @Override
    public void onHitWall(HitWallEvent e) {
        wallHits++;
        lastDamage = "muro@" + e.getTurnNumber();
    }

    @Override
    public void onSkippedTurn(SkippedTurnEvent e) {
        skipped++;
        if (firstSkippedTurn < 0) firstSkippedTurn = e.getTurnNumber();
    }

    @Override
    public void onDeath(DeathEvent e) {
        outcome = "MORTO@" + e.getTurnNumber();
    }

    @Override
    public void onWonRound(WonRoundEvent e) {
        outcome = "vinto";
    }

    @Override
    public void onRoundEnded(RoundEndedEvent e) {
        // Se l'evento di vittoria o di morte non è ancora arrivato, decide l'energia rimasta.
        String result = outcome.equals("vinto") ? "VINTO" : outcome.startsWith("MORTO") ? "PERSO"
                : getEnergy() > 0 ? "VINTO" : "PERSO";
        if (result.equals("VINTO")) wins++;
        else if (result.equals("PERSO")) losses++;
        StringBuilder guns = new StringBuilder();
        for (int g = 0; g < Gun.GUNS; g++) {
            if (roundShotsByGun[g] == 0) continue;
            if (guns.length() > 0) guns.append(", ");
            guns.append(Gun.name(g)).append(' ').append(Math.round(100.0 * roundShotsByGun[g] / roundShots)).append('%');
        }
        System.out.println("=== Round " + e.getRoundNumber() + ": " + result + "   (battaglia: vinti " + wins + ", persi "
                + losses + ") ===");
        System.out.println("  energia " + String.format(java.util.Locale.ROOT, "%.1f", getEnergy())
                + " | mira " + pct(roundHits, roundShots) + " | colpi subiti " + pct(roundHitsTaken, SURFER.roundWaves)
                + " | schivata " + (SURFER.usingTm() ? "TM" : "istogrammi") + " | " + SURFER.flattenSummary());
        System.out.println("  spari: " + (guns.length() == 0 ? "nessuno" : guns) + " | " + FIRE.summary());
        if (LOG == null || LOG.isBlank()) return;
        String line = String.join("\t",
                BATTLE, Integer.toString(e.getRoundNumber()), outcome, String.format(java.util.Locale.ROOT, "%.1f", getEnergy()),
                Integer.toString(SURFER.roundWaves), Integer.toString(SURFER.roundHitsMatched),
                Integer.toString(SURFER.roundHitsUnmatched), Integer.toString(SURFER.roundClashesMatched),
                Integer.toString(wallHits), Integer.toString(collisions), Integer.toString(skipped),
                Integer.toString(firstSkippedTurn), String.format(java.util.Locale.ROOT, "%.2f", maxTurnMs),
                Integer.toString(slowTurns), lastDamage, SURFER.dangerModel(), GUN.summary());
        try {
            Path p = Path.of(LOG);
            if (!Files.exists(p)) {
                Files.writeString(p, "battaglia\tround\tesito\tenergia\tspariRilevati\tcolpiCollegati\tcolpiNonCollegati"
                        + "\tintercettati\tmuri\tcollisioni\tturniSaltati\tprimoSaltato\tmaxMsTurno\tturniLenti"
                        + "\tultimoDanno\tpericolo\tcannoni" + System.lineSeparator(), StandardCharsets.UTF_8,
                        StandardOpenOption.CREATE, StandardOpenOption.APPEND);
            }
            Files.writeString(p, line + System.lineSeparator(), StandardCharsets.UTF_8,
                    StandardOpenOption.CREATE, StandardOpenOption.APPEND);
        } catch (IOException ex) {
            System.err.println("Log non scritto: " + ex.getMessage());
        }
        writeGunLog(e.getRoundNumber());
        Recorder.flush();
    }

    /** Report dei cannoni (scripts/guns.py): una riga per cannone per round. */
    private void writeGunLog(int round) {
        StringBuilder sb = new StringBuilder();
        long now = System.currentTimeMillis();
        for (int g = 0; g < Gun.GUNS; g++) {
            if (GUN.roundAllWaves[g] == 0 && roundShotsByGun[g] == 0) continue;
            sb.append(String.join("\t", BATTLE, Integer.toString(round), Long.toString(now), Gun.name(g),
                    Integer.toString(roundShotsByGun[g]), Integer.toString(roundHitsByGun[g]),
                    Integer.toString(GUN.roundRealWaves[g]), Integer.toString(GUN.roundRealVirtualHits[g]),
                    Integer.toString(GUN.roundAllWaves[g]), Integer.toString(GUN.roundAllVirtualHits[g]),
                    String.format(java.util.Locale.ROOT, "%.2f", GUN.score(g)))).append(System.lineSeparator());
        }
        try {
            Path p = Path.of(LOG + ".cannoni");
            if (!Files.exists(p)) {
                Files.writeString(p, "battaglia\tround\tms\tcannone\tspari\tcolpi\tondeReali\tcolpiVirtualiReali"
                        + "\tondeTutte\tcolpiVirtualiTutte\tpunteggio" + System.lineSeparator(), StandardCharsets.UTF_8,
                        StandardOpenOption.CREATE, StandardOpenOption.APPEND);
            }
            Files.writeString(p, sb.toString(), StandardCharsets.UTF_8, StandardOpenOption.CREATE, StandardOpenOption.APPEND);
        } catch (IOException ex) {
            System.err.println("Log dei cannoni non scritto: " + ex.getMessage());
        }
    }
}
