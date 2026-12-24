#!/usr/bin/python3
"""Tests for owl_on_duty.py. No network, nothing outside a temporary folder, no other program is touched.

The readings are made up and handed to the watcher's loop directly, so a limit can be tested without making
the Mac hot or full. Two tests run the real command line; one of them forces a disk limit by asking for more
free disk than any Mac has.

Run:  /usr/bin/python3 tests/test_owl_on_duty.py
"""
import datetime, importlib.util, os, shutil, subprocess, sys, tempfile, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(os.path.dirname(HERE), "owl_on_duty.py")
PY = sys.executable
spec = importlib.util.spec_from_file_location("owl_on_duty", TOOL)
hw = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hw)

OK = {"level": 1, "hot": False, "disk": 100, "free": 80, "swap": 1.0}
END = datetime.datetime(2099, 1, 1)


def r(**change):
    return dict(OK, **change)


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="owl-on-duty-test-")
        self.log = os.path.join(self.tmp, "watch.log")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def loop(self, readings, **kw):
        """Run the loop over made-up readings (the last one repeats). Returns (exit code, log text, readings used)."""
        used = []

        def read():
            used.append(1)
            return readings[min(len(used), len(readings)) - 1]

        code = hw.watch_loop(self.log, kw.pop("end", END), read=read, sleep=lambda s: None, **kw)
        with open(self.log) as f:
            return code, f.read(), len(used)

    # ---- limits

    def test_01_memory_warning_three_times_in_a_row(self):
        code, log, used = self.loop([r(level=2)])
        self.assertEqual((code, used), (3, 3))
        self.assertIn("LIMIT: memory pressure at warning for 3 readings in a row", log)

    def test_02_one_critical_reading_is_only_logged_two_in_a_row_end_it(self):
        code, log, used = self.loop([r(level=4), OK, OK, r(level=4), r(level=4)])
        self.assertEqual((code, used), (3, 5))
        self.assertIn("critical for 2 readings in a row", log)
        self.assertEqual(log.count("LIMIT"), 1)

    def test_03_a_normal_reading_starts_the_count_again(self):
        code, log, used = self.loop([r(level=2), r(level=2), OK, r(level=2), r(level=2), r(level=2)])
        self.assertEqual((code, used), (3, 6))

    def test_04_heat_three_times_in_a_row(self):
        code, log, used = self.loop([r(hot=True)])
        self.assertEqual((code, used), (3, 3))
        self.assertIn("LIMIT: heat warning", log)

    def test_05_low_disk_three_times_in_a_row(self):
        code, log, used = self.loop([r(disk=5)])
        self.assertEqual((code, used), (3, 3))
        self.assertIn("free disk 5 GB, under 20 GB", log)

    def test_06_need_and_disk_limit_can_be_changed(self):
        code, log, used = self.loop([r(disk=30)], need=2, min_disk=40.0)
        self.assertEqual((code, used), (3, 2))

    def test_07_free_percent_and_swap_never_trigger(self):
        end = [0]

        def now():
            end[0] += 1
            return datetime.datetime(2026, 1, 1, 0, 0, 0) + datetime.timedelta(seconds=end[0])

        code, log, used = self.loop([r(free=1, swap=99.0)], end=datetime.datetime(2026, 1, 1, 0, 0, 30), now=now)
        self.assertEqual(code, 0)
        self.assertIn("end of watch", log)
        self.assertNotIn("LIMIT", log)

    # ---- a gauge that cannot be read

    def test_08_an_unreadable_gauge_ends_it_with_an_error_and_is_never_logged_as_a_number(self):
        for change, name in (({"level": None}, "memory pressure"), ({"hot": None}, "heat"), ({"disk": None}, "free disk")):
            if os.path.exists(self.log):
                os.remove(self.log)
            code, log, used = self.loop([r(**change)])
            self.assertEqual((code, used), (4, 3), name)
            self.assertIn(f"ERROR: cannot read {name} for 3 readings in a row", log)
            self.assertIn("unreadable", log)
            for wrong in ("=-1", "=0GB", "=None", "None"):
                self.assertNotIn(wrong, log)

    def test_09_one_unreadable_reading_is_logged_and_it_goes_on(self):
        code, log, used = self.loop([r(level=None), OK, OK, r(level=2), r(level=2), r(level=2)])
        self.assertEqual((code, used), (3, 6))
        self.assertIn("memory=unreadable", log)

    def test_10_the_informational_gauges_may_be_unreadable(self):
        code, log, used = self.loop([r(free=None, swap=None), r(level=2), r(level=2), r(level=2)])
        self.assertEqual(code, 3)
        self.assertIn("free=? swap=?", log)

    # ---- the command it runs

    def test_11_on_limit_gets_the_reason(self):
        flag = os.path.join(self.tmp, "woken")
        code, log, used = self.loop([r(disk=5)], on_limit=f'echo "$HW_REASON" > "{flag}"')
        with open(flag) as f:
            self.assertIn("free disk 5 GB", f.read())

    def test_12_on_limit_also_runs_when_a_gauge_cannot_be_read(self):
        flag = os.path.join(self.tmp, "woken")
        code, log, used = self.loop([r(hot=None)], on_limit=f'echo "$HW_REASON" > "{flag}"')
        self.assertEqual(code, 4)
        with open(flag) as f:
            self.assertIn("cannot read heat", f.read())

    def test_13_the_command_is_never_written_to_the_log(self):
        old = hw.HOOK_SECONDS
        hw.HOOK_SECONDS = 1
        try:
            for cmd, word in (("echo TOKEN123 >/dev/null; exit 7", "ended with code 7"),
                              ("echo TOKEN123 >/dev/null; sleep 5", "did not finish in 1 seconds")):
                if os.path.exists(self.log):
                    os.remove(self.log)
                code, log, used = self.loop([r(disk=5)], on_limit=cmd)
                self.assertEqual(code, 3)
                self.assertIn(word, log)
                self.assertNotIn("TOKEN123", log)
                self.assertNotIn("sleep", log)
        finally:
            hw.HOOK_SECONDS = old

    # ---- the log file

    def test_14_a_new_log_is_readable_by_its_owner_only(self):
        self.loop([r(level=2)])
        self.assertEqual(oct(os.stat(self.log).st_mode & 0o777), "0o600")

    def test_15_a_log_that_was_already_there_is_made_private_and_kept(self):
        with open(self.log, "w") as f:
            f.write("an older line\n")
        os.chmod(self.log, 0o644)
        code, log, used = self.loop([r(level=2)])
        self.assertEqual(oct(os.stat(self.log).st_mode & 0o777), "0o600")
        self.assertTrue(log.startswith("an older line\n"))

    def test_16_a_log_that_cannot_be_written_ends_it_with_4(self):
        with self.assertRaises(SystemExit) as stop:
            hw.watch_loop(os.path.join(self.tmp, "no-such-folder", "watch.log"), END, read=lambda: OK, sleep=lambda s: None)
        self.assertEqual(stop.exception.code, 4)

    def test_23_the_command_still_runs_when_the_log_cannot_be_written(self):
        folder, flag, seen = os.path.join(self.tmp, "logs"), os.path.join(self.tmp, "woken"), []
        os.mkdir(folder)

        def read():
            seen.append(1)
            if len(seen) == 2:
                shutil.rmtree(folder)
            return OK

        with self.assertRaises(SystemExit) as stop:
            hw.watch_loop(os.path.join(folder, "watch.log"), END, read=read, sleep=lambda s: None,
                          on_limit=f'echo "$HW_REASON" > "{flag}"')
        self.assertEqual(stop.exception.code, 4)
        with open(flag) as f:
            self.assertIn("cannot write the log file", f.read())

    def test_24_a_limit_is_told_even_when_its_line_cannot_be_logged(self):
        folder, flag, seen = os.path.join(self.tmp, "logs"), os.path.join(self.tmp, "woken"), []
        os.mkdir(folder)

        def read():
            seen.append(1)
            if len(seen) == 3:
                shutil.rmtree(folder)
            return r(disk=0)

        code = hw.watch_loop(os.path.join(folder, "watch.log"), END, read=read, sleep=lambda s: None,
                             on_limit=f'echo "$HW_REASON" > "{flag}"')
        self.assertEqual(code, 3)
        with open(flag) as f:
            self.assertIn("free disk 0 GB", f.read())

    def test_25_the_last_line_of_the_log_says_why_also_when_the_command_fails(self):
        code, log, used = self.loop([r(disk=5)], on_limit="exit 7")
        self.assertIn("free disk 5 GB", log.strip().split("\n")[-1])

    def test_26_it_never_sleeps_past_its_end_time(self):
        clock = [datetime.datetime(2026, 1, 1)]

        def sleep(s):
            clock[0] += datetime.timedelta(seconds=s)

        code = hw.watch_loop(self.log, clock[0] + datetime.timedelta(minutes=10), every=3600.0, read=lambda: OK,
                             sleep=sleep, now=lambda: clock[0])
        self.assertEqual(code, 0)
        self.assertLessEqual(clock[0], datetime.datetime(2026, 1, 1, 0, 10, 1))

    def test_27_numbers_that_are_no_numbers_are_refused(self):
        for value in ("nan", "inf", "-1"):
            done = subprocess.run([PY, TOOL, "watch", self.log, "--until", "07:00", "--need", value],
                                  capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 2, value)

    def test_28_heat_text_it_does_not_know_is_unreadable_never_fine(self):
        calm = "Note: No thermal warning level has been recorded\nNote: No performance warning level has been recorded\n"
        perf = "Note: No performance warning level has been recorded\n"
        for text, want in ((calm, False), ("CPU_Speed_Limit \t= 100\n", False), ("CPU_Speed_Limit \t= 60\n", True),
                           (calm + "CPU_Speed_Limit = 50\n", True), ("Thermal Warning Level = 2\n" + perf, True),
                           ("Thermal Warning Level = 0\n" + perf, False), ("Thermal Warning Level = Heavy\n" + perf, None),
                           ("Heat state = serious\n" + perf, None), (perf, None), ("", None)):
            self.assertIs(hw.heat(text), want, repr(text))

    # ---- it only reads

    def test_17_the_tool_has_no_way_to_stop_a_program(self):
        with open(TOOL) as f:
            source = f.read()
        for word in ("os.kill", "killpg", "signal", "SIGTERM", "SIGKILL", "pkill", "killall", "/bin/kill"):
            self.assertNotIn(word, source, f"{word} must not appear in a tool that only reads")

    def test_18_output_that_is_not_text_does_not_blind_it(self):
        out = hw.run(["/usr/bin/printf", "\\377\\376abc"])
        self.assertIn("abc", out)

    def test_19_the_real_gauges_can_be_read_on_this_mac(self):
        got = hw.reading()
        for key in ("level", "hot", "disk"):
            self.assertIsNotNone(got[key], f"{key} could not be read on this Mac")

    # ---- the command line

    def test_20_the_real_command_ends_with_3_on_a_forced_disk_limit(self):
        done = subprocess.run([PY, TOOL, "watch", self.log, "--until", "23:59", "--every", "1", "--need", "2",
                               "--min-disk-gb", "99999"], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 3, done.stdout + done.stderr)
        self.assertIn("LIMIT: free disk", done.stdout)

    def test_21_wrong_starts_are_refused_with_2(self):
        for argv in (["watch", self.log], ["watch", self.log, "--until", "25:00"], ["watch", "--until", "07:00"],
                     ["watch", self.log, "--until", "07:00", "--mode", "act"],
                     ["watch", self.log, "--until", "07:00", "--config", "x.json"],
                     ["watch", self.log, "--until", "07:00", "--dry-run"],
                     ["watch", self.log, "--until", "07:00", "--every", "soon"], ["jobs"], []):
            done = subprocess.run([PY, TOOL, *argv], capture_output=True, text=True, timeout=30)
            self.assertEqual(done.returncode, 2, argv)
        self.assertFalse(os.path.exists(self.log), "a refused start must not write a log")

    def test_22_top_lists_programs(self):
        done = subprocess.run([PY, TOOL, "top"], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0)
        self.assertIn(" MB ", done.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
