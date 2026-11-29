package dev.nyrqis.probe;

/** A small real class, compiled by javac and converted by d8 -- not by hand. */
public final class Beacon {
    public static int counter;
    public static String label = "beacon";

    private int ticks;
    private final long stamp;

    public Beacon(long stamp) {
        this.stamp = stamp;
    }

    public int advance(int steps) {
        int total = 0;
        for (int i = 0; i < steps; i++) {
            total += i * 2;
        }
        this.ticks += total;
        return this.ticks;
    }

    public long stamp() {
        return this.stamp;
    }
}

/*
 * The source `userprog/classes_d8.dex` was compiled from -- the one DEX fixture
 * in this repository that a third-party compiler laid out.
 *
 * Every other fixture is written by `tools/make_dex_fixture.py`, which lays out
 * the bytes itself and therefore encodes its author's reading of the format.
 * `javac` plus Android's own `d8` (8.3.37) is a compiler that never saw this
 * kernel, and `tools/make_d8_fixture.sh` records the exact commands, pins the
 * output digest, and refuses a rebuild that does not reproduce it.
 *
 * THE CODE ABOVE IS PINNED, and not for style reasons. `javac -g` embeds a line
 * number in every debug position, `d8` copies those into the DEX's
 * `debug_info_item`, and this demo asserts them (line 16, positions (0,16) and
 * (15,21), two locals). Adding or removing a line ANYWHERE above `stamp()` --
 * even a comment -- shifts them and changes the file's digest. That is how this
 * note came to be here instead of at the top: a longer header was written first,
 * the fixture no longer reproduced, and the difference was traced to exactly
 * this. Explanatory text belongs below the class.
 *
 * The class is deliberately shaped so the demo can assert facts the SOURCE
 * states rather than facts the fixture was built to match: it extends `Object`
 * (so `method_ids` names a method the file does not define), two static fields
 * with `label` assigned in a static initializer, two instance fields (one
 * `final`), a constructor, a loop (so d8 emits a local variable's scope, and
 * with it `DBG_END_LOCAL`), and a `long` accessor.
 *
 * That last point is what found a real bug: `advance()`'s debug info contains
 * `DBG_END_LOCAL` (0x05), which `dex.rs` had been refusing as part of an
 * "undefined" 0x05..=0x08 range. The format defines all four -- END_LOCAL and
 * RESTART_LOCAL take one register, SET_PROLOGUE_END and SET_EPILOGUE_BEGIN take
 * none, and every byte above 0x09 is a special opcode. A hand-built fixture
 * could not have found it: its author chose which opcodes to emit.
 */
