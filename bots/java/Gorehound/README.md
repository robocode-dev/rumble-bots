# Gorehound

*The Keeper's hound: it sniffs out its prey and learns its habits during the duel.*

Gorehound is a 1v1 bot for [Robocode Tank Royale](https://robocode-dev.github.io/tank-royale/), written in Java by SirStone.
The code was written with the help of AI (Claude, by Anthropic), with design choices and lab testing by the author.
As far as I know it is the first Robocode bot, classic or Tank Royale, that learns with **Tsetlin Machines**.

## The idea

A Tsetlin Machine (TM) learns propositional rules, ANDs of input bits, with teams of simple learning automata.
It works on bits only, learns online one example at a time, and its rules can be read by a person.

Gorehound keeps the classic techniques (waves, GuessFactor targeting, virtual guns, wave surfing) as its base.
The TMs are meant to make the difference between two bots that use the same techniques: at equal pipelines, the one that models its opponent better and faster wins.

## Where the Tsetlin Machines are

All three are **Coalesced Tsetlin Machines**: one pool of 200 clauses shared by 31 GuessFactor classes, each with its own integer weight per clause.
They learn online during the battle, with a small experience-replay buffer, and keep what they learned between rounds.

| TM | Learns from | Used for |
| --- | --- | --- |
| tm-real | only waves that carried a real bullet | virtual gun against bots that dodge the bullets they see |
| tm-danger | enemy bullets that hit us or that we intercept | wave surfing: where the enemy aims at us |
| tm-self | every enemy wave that passes us | flattening: where we tend to go, i.e. what the enemy's gun is learning about us |

Input: 74 bits from 16 variables, thermometer-encoded (distance, lateral and advancing velocity, acceleration, time since reversal and since deceleration, free space along the orbit, bullet flight time, bullets in the air, time to impact, energy, turn rate, and the shooter's own lateral velocity, advancing velocity and energy).
Output: a distribution over 31 GuessFactor bins (softmax of the class sums).

## Other parts

- Energy-drop fire detection with corrections for hits, collisions and wall damage.
- Six virtual guns: head-on, linear, circular, GuessFactor, anti-surfer, tm-real, chosen by their hits on real bullets only.
- Two-wave surfing with stop and brake options, wall smoothing and distance control.
- Firepower chosen from the energy economy: estimated hit chance against a random gun, both energies, and the damage still needed to kill.
- Off-center aiming, switched on only when the enemy intercepts many of our bullets (bullet shielding).
- A short warm-up duel before connecting, so the first round is not lost to the JIT.

## Results in my local lab

Tank Royale 1.5.0 engine, 35 rounds per battle, APS = our share of the total score (95% confidence interval).

| Version | Change | vs MizumoriBot | vs classic champions | Sample-bot suite |
| --- | --- | --- | --- | --- |
| 0.2.1 | classic base (GuessFactor + surfing) | 44.0 | | |
| 0.3.0 | + TM virtual guns | 66.0 ± 1.8 | | 94.8 |
| 0.3.5 | + strong distance control | 72.0 ± 1.2 | | 96.8 |
| 0.4.2 | + energy economy, shooter inputs, shielding counter | 72.2 ± 2.6 | 34.2 | 97.2 |
| 0.5.0 | + tm-self flattening | 78.5 ± 1.8 | 33.8 | 97.5 |
| 0.5.1 | + 17 surfing options | | 36.1 | |
| **0.5.5** | **+ gun choice on real bullets, TM tuning, tm-all removed** | **81.3 ± 1.8** | **41.7 ± 1.5** | **97.9** |

The classic champions are old RoboRumble bots run through the Robocode API bridge (indicative only: different physics).
Gorehound 0.5.5 scores 29 against Diamond 1.8.28, 36 against DrussGT, 43 against Phoenix 1.02, 46 against RougeDC, 48 against Shadow 3.84i and 49 against GresSuffurd.
Tuning of the TM hyperparameters was done offline, by replaying recorded battles.

## Running it

Java 22 or newer must be the `java` on the PATH (multi-file source launch).
The scripts download only the official Tank Royale Bot API jar into a cache outside the bot directory.

```sh
./Gorehound.sh        # Linux, macOS
Gorehound.cmd         # Windows
```

## License

MIT.
