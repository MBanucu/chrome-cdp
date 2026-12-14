"""The command line, without a phone.

Every command here talks to adb only after `parse_args` has run, so the parser
and the two pure helpers are testable on a machine with no device and no Chrome.
That is what CI can check: that the package imports, that each subcommand builds
its parser, and that `-s` lands whether it comes before or after the verb.
"""

import io
import subprocess
import sys
import unittest
from contextlib import redirect_stderr

from chrome_cdp import cdp, cli

PNG = (b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR"
       + (1440).to_bytes(4, "big") + (3056).to_bytes(4, "big") + b"\x08\x06\x00\x00\x00")


def parse(argv):
    return cli.build_parser().parse_args(argv)


class Subcommands(unittest.TestCase):
    def test_every_command_parses(self):
        cases = [
            (["forward"], cli.cmd_forward),
            (["tabs"], cli.cmd_tabs),
            (["eval", "1 + 1"], cli.cmd_eval),
            (["go", "https://example.com"], cli.cmd_go),
            (["shot", "page.png"], cli.cmd_shot),
            (["type", "hello"], cli.cmd_type),
            (["key", "Enter"], cli.cmd_key),
            (["tap", "10", "20"], cli.cmd_tap),
            (["screencap", "screen.png"], cli.cmd_screencap),
        ]
        for argv, function in cases:
            with self.subTest(argv=argv):
                self.assertIs(parse(argv).func, function)

    def test_a_verb_is_required(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            parse([])
        self.assertEqual(raised.exception.code, 2)

    def test_a_path_is_required_for_a_capture(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parse(["shot"])

    def test_tap_takes_numbers(self):
        args = parse(["tap", "720", "900"])
        self.assertEqual((args.x, args.y), (720, 900))

    def test_go_wait_and_shot_beyond(self):
        self.assertEqual(parse(["go", "https://a.b", "--wait", "3"]).wait, 3.0)
        self.assertTrue(parse(["shot", "p.png", "--beyond"]).beyond)

    def test_type_selector(self):
        args = parse(["type", "speedtest", "--selector", "input[name=q]"])
        self.assertEqual(args.text, "speedtest")
        self.assertEqual(args.selector, "input[name=q]")


class SerialFlag(unittest.TestCase):
    """`-s` is documented before the verb and after it; both must work."""

    def test_before_the_verb(self):
        self.assertEqual(parse(["-s", "127.0.0.1:5555", "tabs"]).serial,
                         "127.0.0.1:5555")

    def test_after_the_verb(self):
        self.assertEqual(parse(["tabs", "-s", "127.0.0.1:5555"]).serial,
                         "127.0.0.1:5555")

    def test_long_form(self):
        self.assertEqual(parse(["--serial", "emulator-5554", "tabs"]).serial,
                         "emulator-5554")

    def test_absent_means_guess_from_adb(self):
        self.assertIsNone(parse(["tabs"]).serial)

    def test_verbose_survives_the_subparser(self):
        self.assertTrue(parse(["-v", "tabs"]).verbose)
        self.assertTrue(parse(["tabs", "-v"]).verbose)
        self.assertFalse(parse(["tabs"]).verbose)


class TabFlag(unittest.TestCase):
    def test_takes_a_index_id_substring_or_new(self):
        for value in ("1", "1003", "speedtest", "new"):
            with self.subTest(value=value):
                self.assertEqual(parse(["eval", "1", "--tab", value]).tab, value)

    def test_commands_without_a_tab_reject_one(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            parse(["tabs", "--tab", "1"])


class Helps(unittest.TestCase):
    """Each command answers --help without importing a device."""

    def run_cli(self, *argv):
        return subprocess.run([sys.executable, "-m", "chrome_cdp.cli", *argv],
                              capture_output=True, text=True, timeout=60)

    def test_version(self):
        result = self.run_cli("--version")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), cli.VERSION)

    def test_top_level_help(self):
        self.assertEqual(self.run_cli("--help").returncode, 0)

    def test_each_subcommand_help(self):
        for verb in ("forward", "tabs", "eval", "go", "shot", "type", "key",
                     "tap", "screencap"):
            with self.subTest(verb=verb):
                result = self.run_cli(verb, "--help")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("usage:", result.stdout)

    def test_an_unknown_verb_fails(self):
        self.assertEqual(self.run_cli("browse").returncode, 2)


class PickTarget(unittest.TestCase):
    TARGETS = [
        {"id": "1003", "url": "https://www.speedtest.net/result/1", "title": "Speedtest"},
        {"id": "281A7617", "url": "https://www.google.com/", "title": "Google"},
        {"id": "42", "url": "chrome-native://newtab", "title": "New tab"},
    ]

    def test_default_is_the_first(self):
        self.assertIs(cdp.pick_target(self.TARGETS), self.TARGETS[0])

    def test_index_is_one_based(self):
        self.assertEqual(cdp.pick_target(self.TARGETS, "2")["id"], "281A7617")

    def test_id_prefix(self):
        self.assertEqual(cdp.pick_target(self.TARGETS, "281A")["id"], "281A7617")

    def test_url_and_title_substring(self):
        self.assertEqual(cdp.pick_target(self.TARGETS, "google.com")["id"], "281A7617")
        self.assertEqual(cdp.pick_target(self.TARGETS, "speedtest")["id"], "1003")

    def test_new_finds_a_spare_tab(self):
        self.assertEqual(cdp.pick_target(self.TARGETS, "new")["id"], "42")

    def test_new_says_so_when_there_is_none(self):
        with self.assertRaises(cdp.CdpError):
            cdp.pick_target(self.TARGETS[:2], "new")

    def test_out_of_range_index(self):
        with self.assertRaises(cdp.CdpError):
            cdp.pick_target(self.TARGETS, "9")

    def test_no_match(self):
        with self.assertRaises(cdp.CdpError):
            cdp.pick_target(self.TARGETS, "nothing-like-this")

    def test_no_targets_at_all(self):
        with self.assertRaises(cdp.CdpError):
            cdp.pick_target([], None)


class ScreenshotSize(unittest.TestCase):
    def test_reads_png_ihdr(self):
        self.assertEqual(cdp.screenshot_size(PNG), (1440, 3056))

    def test_refuses_what_is_not_a_png(self):
        self.assertIsNone(cdp.screenshot_size(b"not a png" * 4))


if __name__ == "__main__":
    unittest.main()
