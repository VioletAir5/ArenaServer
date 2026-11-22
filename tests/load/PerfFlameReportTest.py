"""Offline coverage of perf text decoding and inclusive SVG widths."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools/perf"))
from FlameReport import report, summarize


TEXT = """ Arena Lobby  12/12  20.000000001: 10000000 cpu-clock:u:
        1001 service::poll<A>+0x2 (/bin/ArenaLobby)
        1009 main+0x4 (/bin/ArenaLobby)

 Arena Lobby  12/16  81.000000002: 50000 cpu-clock:u: 1001 service::poll<A>+0x3 (/bin/ArenaLobby)
 Arena Lobby  12/18  81.000000003: 12000000 offcpu-time:
        777  jbd2_log_wait_commit ([kernel.kallsyms])
        111  fdatasync (/lib/libc.so.6)

 Arena Lobby  12/17  81.000000004: 2000000 offcpu-time:
        777  futex_wait ([kernel.kallsyms])
        111  pthread_mutex_lock (/lib/libc.so.6)

 Arena Lobby  12/19  81.000000005: 500000 offcpu-time:
        777  futex_wait ([kernel.kallsyms])

 Arena Room 13/13 81.000000006: 15 cycles:u:
        111 [unknown] ([unknown])
"""


class PerfFlameReportTest(unittest.TestCase):
    def test_cpu_count_and_off_cpu_time_have_independent_denominators(self):
        cpu, off, lost, other = summarize(io.StringIO(TEXT), "cpu-clock:u")
        on_cpu = cpu.summary()
        self.assertEqual(on_cpu["total_weight"], 2)
        self.assertEqual(on_cpu["observed_timestamp_span_ns"], 61_000_000_001)
        self.assertEqual(on_cpu["top_sites"][0]["function"], "service::poll<A>")
        off_cpu = off.summary()
        self.assertEqual(off_cpu["total_weight"], 14_500_000)
        self.assertEqual(off_cpu["categories"], {"io_wait": 12_000_000, "lock_wait": 2_000_000,
                                                 "unclassified": 500_000})
        self.assertAlmostEqual(off_cpu["classified_fraction"], 14 / 14.5)
        self.assertEqual(off_cpu["top_sites"][1]["function"], "pthread_mutex_lock")
        self.assertEqual(other, {"cycles:u": 1})
        self.assertEqual(lost, [])

    def test_print_svg_and_preserve_lost_records(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "perf.txt"
            source.write_text(TEXT + "  PERF_RECORD_LOST 5\n")
            dest = root / "report"
            result = report(dest, None, source, "cpu-clock:u")
            self.assertFalse(result["represented_classification_gate"])
            self.assertEqual(result["lost_records"], ["  PERF_RECORD_LOST 5"])
            self.assertIsNone(result["measured_overhead_fraction"])
            self.assertEqual(set(result["plots"]), {"on-cpu.svg", "off-cpu.svg"})
            diagram = ET.parse(dest / "on-cpu.svg")
            titles = [tag.text for tag in diagram.iter("{http://www.w3.org/2000/svg}title")]
            self.assertEqual(titles.count("service::poll<A> (/bin/ArenaLobby) · 1 samples · 50.00%"), 2)
            self.assertEqual(result, json.loads((dest / "report.json").read_text()))

    def test_unresolved_and_bad_frames_are_never_counted_as_explained(self):
        header = " ArenaLobby 12/12 20.123456789: 100 cpu-clock:u:\n"
        cpu, _, _, _ = summarize(io.StringIO(header), "cpu-clock:u")
        self.assertEqual(cpu.summary()["categories"], {"unclassified": 1})
        with self.assertRaisesRegex(ValueError, "unexpected perf frame"):
            summarize(io.StringIO(header + "    broken frame\n"), "cpu-clock:u")


if __name__ == "__main__":
    unittest.main(verbosity=2)
