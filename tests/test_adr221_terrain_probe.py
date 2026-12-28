"""ADR-221: the C# terrain probe formats, filters and caches without the game."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(shutil.which("powershell.exe"), "requires Windows CLR")
class TerrainProbeTests(unittest.TestCase):
    def test_csharp_probe(self):
        code = ("$ErrorActionPreference='Stop'; Add-Type -Path tests/TerrainProbeTests.cs,"
                "game/EtgGym/TerrainProbe.cs; [EtgGym.TerrainProbeTests]::Run()")
        try:
            out = subprocess.check_output(["powershell.exe", "-NoProfile", "-Command",
                                          "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + code], cwd=ROOT, timeout=30,
                                          stderr=subprocess.STDOUT)
        except subprocess.CalledProcessError as error:
            raise AssertionError(error.output.decode("utf-8", "replace")[:1500]) from None
        rows = [json.loads(line) for line in out.decode("utf-8", "replace").splitlines() if line.strip().startswith("{")]
        names = [r["case"] for r in rows]
        self.assertEqual(len(names), 12, names)
        self.assertTrue(all(r["ok"] for r in rows))
        self.assertEqual(names[:2], ["format", "cache same room"])


if __name__ == "__main__":
    unittest.main()
