#!/usr/bin/python3
"""owl_on_duty.py: tell an AI agent session, or you, when a Mac is in trouble while nobody is at the keyboard.

It reads the Mac's own gauges once a minute: memory pressure, heat, free disk. When a limit holds it writes the
reason, runs your command if you gave one, and ends with exit code 3. Whatever started it can act on that: an
agent session that is woken when a background command ends, or a shell wrapper.

It stops none of your programs and changes no settings. It only reads, writes its log, and ends.

  owl_on_duty.py watch <log file> --until HH:MM [--every SECONDS] [--need N] [--min-disk-gb N]
                                 [--on-limit "SHELL COMMAND"]
  owl_on_duty.py top                  the eight heaviest programs by memory, to see what is heavy

Limits: memory pressure at "warning" or worse for --need readings in a row (default 3), or "critical" twice
in a row; a heat warning for --need readings; free disk under --min-disk-gb (default 20) for --need readings.
Free-memory percent and swap are logged but never trigger: they swing too much.

It ends with:  0  the --until time came        3  a limit held (the reason is the last line)
               4  a gauge could not be read for --need readings in a row, or the log could not be written
                  (a limit that holds still ends it with 3, and is printed, when only its log line fails)
               2  it was started wrongly

--on-limit runs once, just before it ends with 3 or 4, with the reason in the variable HW_REASON. It also runs
when the log cannot be written, as on a full disk. After 120 seconds the watcher stops
waiting and ends the command's shell, so let it start longer work in the background.

It is a warning, not a guarantee: a Mac can freeze between two readings.

macOS only. Standard library only. `--until` is required: there is no watcher without an end.
"""
import datetime, os, re, subprocess, sys, time

HOOK_SECONDS = 120
PRESSURE = {1: "normal", 2: "WARNING", 4: "CRITICAL"}


def run(cmd):
    """The text a system tool prints, or "" when it cannot be run. Bytes that are not text are replaced."""
    try:
        return subprocess.run(cmd, capture_output=True, timeout=20).stdout.decode("utf-8", "replace")
    except Exception:
        return ""


def heat(text):
    """True, False, or None when `pmset -g therm` says nothing about heat in words this tool knows."""
    calm = re.search(r"no thermal warning level has been recorded", text, re.I)
    level = re.search(r"thermal warning level\s*[=:]?\s*(\d+)\s*$", text, re.I | re.M)
    speed = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)\s*$", text, re.M)
    if (level and int(level.group(1)) > 0) or (speed and int(speed.group(1)) < 100):
        return True
    named = re.search(r"thermal warning level", text, re.I)
    if (named and not calm and not level) or not (calm or level or speed):
        return None
    return False


def reading():
    """One look at the gauges. A value is None when its gauge could not be read."""
    lvl = run(["/usr/sbin/sysctl", "-n", "kern.memorystatus_vm_pressure_level"]).strip()
    level = int(lvl) if lvl in ("1", "2", "4") else None
    hot = heat(run(["/usr/bin/pmset", "-g", "therm"]))
    disk = None
    for volume in ("/System/Volumes/Data", "/"):
        cols = run(["/bin/df", "-g", volume]).strip().split("\n")[-1].split()
        if len(cols) > 3 and cols[3].isdigit():
            disk = int(cols[3])
            break
    m = re.search(r"free percentage:\s*(\d+)%", run(["/usr/bin/memory_pressure", "-Q"]))
    s = re.search(r"used = ([\d.]+)M", run(["/usr/sbin/sysctl", "-n", "vm.swapusage"]))
    return {"level": level, "hot": hot, "disk": disk,
            "free": int(m.group(1)) if m else None, "swap": float(s.group(1)) / 1024 if s else None}


def describe(r):
    level = "unreadable" if r["level"] is None else PRESSURE[r["level"]]
    heat = "unreadable" if r["hot"] is None else ("WARNING" if r["hot"] else "none")
    disk = "unreadable" if r["disk"] is None else f"{r['disk']}GB"
    free = "?" if r["free"] is None else f"{r['free']}%"
    swap = "?" if r["swap"] is None else f"{r['swap']:.1f}GB"
    return f"memory={level} free={free} swap={swap} heat={heat} disk={disk}"


def step(count, r, need, min_disk):
    """Count one reading. Returns (code, reason): 3 and why a limit holds, 4 and which gauge cannot be read,
    or (0, "") to go on. `count` is a dict the caller keeps between readings."""
    for key, bad in (("mem", r["level"] is not None and r["level"] >= 2),
                     ("crit", r["level"] == 4),
                     ("hot", r["hot"] is True),
                     ("disk", r["disk"] is not None and r["disk"] < min_disk),
                     ("no_mem", r["level"] is None), ("no_heat", r["hot"] is None), ("no_disk", r["disk"] is None)):
        count[key] = count.get(key, 0) + 1 if bad else 0
    if count["crit"] >= 2:
        return 3, "memory pressure critical for 2 readings in a row"
    if count["mem"] >= need:
        return 3, f"memory pressure at warning for {count['mem']} readings in a row"
    if count["hot"] >= need:
        return 3, f"heat warning for {count['hot']} readings in a row"
    if count["disk"] >= need:
        return 3, f"free disk {r['disk']} GB, under {min_disk:g} GB, for {count['disk']} readings in a row"
    blind = [name for key, name in (("no_mem", "memory pressure"), ("no_heat", "heat"), ("no_disk", "free disk"))
             if count[key] >= need]
    if blind:
        return 4, f"cannot read {' and '.join(blind)} for {need} readings in a row"
    return 0, ""


def open_log(path):
    """The log, for appending, readable by its owner only (also when the file was already there)."""
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.fchmod(fd, 0o600)
    except OSError:
        pass
    return os.fdopen(fd, "a")


def watch_loop(log, end, every=60.0, need=3, min_disk=20.0, on_limit="",
               read=reading, sleep=time.sleep, now=datetime.datetime.now):
    """Watch until `end`. Returns the exit code. `read`, `sleep` and `now` can be replaced in tests."""
    def write(text):
        """Write one line. Returns the line and, when the log could not be written, why."""
        line = f"{now():%Y-%m-%d %H:%M:%S} {text}"
        try:
            with open_log(log) as f:
                f.write(line + "\n")
        except OSError as e:
            return line, f"cannot write the log file: {e.strerror}"
        return line, ""

    def say(text):
        """Write one line; a log that cannot be written ends the watch, and is told like a limit."""
        line, failed = write(text)
        if failed:
            print(failed)
            hook(failed)
            raise SystemExit(4)
        return line

    def hook(reason):
        """Run the user's command. When it fails that is logged, with the reason, so the last line still says why."""
        if not on_limit:
            return
        try:
            done = subprocess.run(["/bin/sh", "-c", on_limit], env=dict(os.environ, HW_REASON=reason),
                                  timeout=HOOK_SECONDS, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if done.returncode != 0:
                write(f"the --on-limit command ended with code {done.returncode} | {reason}")
        except subprocess.TimeoutExpired:
            write(f"the --on-limit command did not finish in {HOOK_SECONDS} seconds | {reason}")
        except Exception:
            write(f"the --on-limit command could not be started | {reason}")

    say(f"watch starts: until {end:%Y-%m-%d %H:%M}, one reading every {every:g} s, "
        f"{need} readings in a row make a limit, disk limit {min_disk:g} GB")
    count = {}
    while now() < end:
        r = read()
        code, reason = step(count, r, need, min_disk)
        if code:
            line, failed = write(f"{describe(r)} | {'LIMIT' if code == 3 else 'ERROR'}: {reason}")
            hook(reason)
            if failed:
                print(failed)
            print(line)
            return code
        say(describe(r))
        sleep(max(1.0, min(every, (end - now()).total_seconds())))   # never sleeps past the end time
    print(say(f"end of watch ({end:%H:%M})"))
    return 0


def footprints():
    """pid -> memory in KB as macOS counts it against the machine (compressed memory included)."""
    out, unit = {}, {"B": 1 / 1024, "K": 1, "M": 1024, "G": 1024 * 1024, "T": 1024 ** 3}
    for ln in run(["/usr/bin/top", "-l", "1", "-stats", "pid,mem"]).split("\n"):
        m = re.match(r"^\s*(\d+)\*?\s+(\d+(?:\.\d+)?)([BKMGT])[+-]?\s*$", ln)
        if m:
            out[int(m.group(1))] = float(m.group(2)) * unit[m.group(3)]
    return out


def top():
    """The eight heaviest programs. Memory is the footprint macOS counts, not the smaller figure `ps` shows."""
    foot, agg = footprints(), {}
    for ln in run(["/bin/ps", "-Axo", "pid=,rss=,pcpu=,comm="]).strip().split("\n"):
        p = ln.split(None, 3)
        if len(p) == 4 and p[0].isdigit():
            a = agg.setdefault(p[3].split("/")[-1], [0.0, 0.0, 0])
            a[0] += max(float(p[1]), foot.get(int(p[0]), 0.0)); a[1] += float(p[2]); a[2] += 1
    if not agg:
        print("cannot read the list of programs")
        return 4
    for name, (kb, cpu, n) in sorted(agg.items(), key=lambda kv: -kv[1][0])[:8]:
        print(f"{kb / 1024:8.0f} MB  {cpu:6.1f}% cpu  x{n:<3d} {name}")
    return 0


def usage(text):
    print(text, file=sys.stderr)
    return 2


def main(argv):
    if argv == ["top"]:
        return top()
    if argv[:1] != ["watch"]:
        return usage(__doc__)
    opts = {"--until": None, "--every": 60.0, "--need": 3.0, "--min-disk-gb": 20.0, "--on-limit": ""}
    rest, i = [], 1
    while i < len(argv):
        a = argv[i]
        if a in opts and i + 1 < len(argv):
            v = argv[i + 1]
            i += 1
            if a in ("--until", "--on-limit"):
                opts[a] = v
            else:
                try:
                    opts[a] = float(v)
                except ValueError:
                    return usage(f"{a} needs a number")
                if not 0 <= opts[a] < float("inf"):
                    return usage(f"{a} needs a number, 0 or more")
        elif a.startswith("--"):
            return usage(f"unknown or incomplete option: {a}")
        else:
            rest.append(a)
        i += 1
    if len(rest) != 1:
        return usage("give one log file")
    m = re.match(r"^(\d{1,2}):(\d{2})$", opts["--until"] or "")
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return usage("--until HH:MM is required: there is no watcher without an end")
    start = datetime.datetime.now()
    end = start.replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
    if end <= start:
        end += datetime.timedelta(days=1)                         # a time already past means tomorrow
    return watch_loop(rest[0], end, every=opts["--every"], need=max(1, int(opts["--need"])),
                      min_disk=opts["--min-disk-gb"], on_limit=opts["--on-limit"])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
