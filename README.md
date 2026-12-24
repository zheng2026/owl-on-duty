![Owl on Duty: someone is awake, it isn't you. An owl night watchman with a lantern and a bell beside a sleeping laptop.](assets/banner.png)

# Owl on Duty

Tells you, or an AI agent session, when a Mac is in trouble while nobody is at the keyboard. Memory, heat, disk.

![A run in a terminal: three readings, then the line LIMIT: free disk 35 GB, under 500 GB](assets/demo.gif)

*The demo takes one reading a second and has a disk limit set far too high, to make it warn.*

Agents that run for hours start renders, builds and test browsers. Sometimes those use more memory than the Mac has, and the machine stalls with nobody there to notice. `owl_on_duty.py` reads the Mac's own gauges once a minute. When a limit holds, it writes the reason, runs a command of yours if you gave one, and ends. Whatever started it takes it from there.

It stops none of your programs and changes no settings. It reads, writes its log, and ends.

One file. Python standard library only. macOS only. No network, no account, no model inside.

## Install and remove

Copy `owl_on_duty.py` anywhere and run it with `/usr/bin/python3`. On a Mac without Apple's Command Line Tools, macOS first offers to install them. To remove it, delete the file and its log. It installs nothing, and the watcher does not run past its end time.

## Use it

```sh
/usr/bin/python3 owl_on_duty.py watch watch.log --until 07:00
```

Start it in the background from an agent session that is woken when a background command ends. The session then reads the last line of the log and decides what to do.

No such session? Give it a command to run when a limit holds:

```sh
/usr/bin/python3 owl_on_duty.py watch watch.log --until 07:00 \
  --on-limit 'osascript -e "display notification \"$HW_REASON\" with title \"Owl on Duty\""'
```

The command gets the reason in `HW_REASON`. It runs once, just before the watcher ends with 3 or 4, also when the log cannot be written, as on a full disk. It is your command and runs as you, so it can do whatever you write into it. After 120 seconds the watcher stops waiting and ends the command's shell; programs it started may keep running. For longer work, let the command start that work in the background.

To see what is heavy right now:

```sh
/usr/bin/python3 owl_on_duty.py top
```

This prints program names to the screen, not to the log. A few programs put more than their name there.

## When it ends

| It ends with | Meaning |
|---|---|
| 0 | the `--until` time came |
| 3 | a limit held; the reason is in the last line of the log and of its output |
| 4 | a gauge could not be read for three readings in a row, or the log could not be written (the reason is then in its output) |
| 2 | it was started wrongly |

## The limits

| Gauge | Limit |
|---|---|
| Memory pressure (macOS's own level) | "warning" or worse for 3 readings in a row, or "critical" twice in a row |
| Heat | a heat warning for 3 readings in a row |
| Disk (the startup disk only) | under 20 GB free for 3 readings in a row |

One reading a minute. Change the numbers with `--need`, `--every` and `--min-disk-gb`.

A single critical reading is only logged (unless you set `--need 1`): during a render the level can jump to critical for a second and be normal five seconds later. Free-memory percent and swap are logged too, but never end the watch, because they swing too much.

A gauge that cannot be read is logged as "unreadable", never as a number. Three in a row end the watch with code 4, so that a blind watcher is not mistaken for a quiet night.

## The log

One line per reading, with the time. The log holds gauge readings and reasons only: no program names, no command lines, and never the `--on-limit` command. It is readable by its owner only; a log file that was already there is made so.

## What it does not do

- It cannot promise to catch everything. It looks once a minute, and a Mac can freeze between two readings.
- It does not stop, pause or restart anything. Deciding what to do is left to whoever it wakes.
- It does not run on Linux or Windows.
- It always needs an end time (`--until`). A time that has already passed today means that time tomorrow; the first log line says the date.
- It cannot tell you that it was itself ended. If you close its Terminal window or restart the Mac, it is gone without a word: no log line, no command.
- It does not watch the processor load, the battery or the network.

## Tested, and not

`/usr/bin/python3 tests/test_owl_on_duty.py` runs 28 tests in a few seconds: every limit, the count that starts again after a normal reading, unreadable gauges, the command it runs, what the log holds and who can read it, the refusals, and a word search of the file for calls that stop other programs.

Not tested: a real heat warning and real memory pressure (the tests hand the watcher made-up readings; only the disk limit is forced on the real command), an agent other than Claude Code being woken by it, and any Mac other than one Apple-silicon laptop. The readings come from `sysctl`, `pmset`, `df`, `memory_pressure` and `top`, which Apple does not promise to keep stable. When the text about memory pressure, heat or disk is not what the watcher knows, it counts as unreadable and the watch ends with code 4. It cannot recognise every possible change.

## Good to know

This is a small personal tool, offered as it is, with no warranty. It is not made or endorsed by Apple, Anthropic or OpenAI. To report a security problem in private, see [SECURITY.md](SECURITY.md).

## Licence

[MIT](LICENSE).
