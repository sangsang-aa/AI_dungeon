"""Exercise production Harmony patches on CLR stand-ins and feed their wire JSON to Python."""
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest.mock import Mock

import torch

from etg_gym.attack_obs import AttackPPO
from etg_gym.course_survival import project, Survival
from etg_gym.damage_probe import DamageAudit, DamageClient
from etg_gym.red_layout import RedClient
from tests.test_adr193_attack import frame

ROOT = Path(__file__).resolve().parents[1]
HARMONY = Path(r"D:\steam\steamapps\common\Enter the Gungeon\BepInEx\core\0Harmony.dll")


def fixture():
    command = """
    $ErrorActionPreference='Stop'
    $dll='%s'
    [void][Reflection.Assembly]::LoadFrom($dll)
    Add-Type -ReferencedAssemblies $dll,System.Core -Path tests/DamageProbeTests.cs,game/EtgGym/DamageProbe.cs
    [EtgGym.DamageProbeTests]::Run()
    """ % HARMONY
    result = subprocess.run(["powershell.exe", "-NoProfile", "-Command", command], cwd=ROOT,
                            stdout=subprocess.PIPE, timeout=30, check=True)
    return [json.loads(line) for line in result.stdout.splitlines() if line.strip()]


class ResetTests(unittest.TestCase):
    def test_explicit_probe_only(self):
        sites = (1, 2, 3)
        for mode in (False, "123412"):
            client = DamageClient(sites, mode)
            legacy = RedClient(sites, mode, attack=True)
            args = dict(reset=1, shot_velocity=1, red_shotgun=3)
            client.sock, legacy.sock = Mock(), Mock()
            sent = client.send_action(**args)
            self.assertEqual(json.loads(client.sock.sendall.call_args.args[0]), sent)
            self.assertEqual(sent.pop("damage_probe"), 1)
            old = legacy.send_action(**args)
            for request in (sent, old):
                request.pop("client_time")
            self.assertEqual(sent, old)
            self.assertNotIn("damage_probe", client.send_action(move=1))
            with self.assertRaises(ValueError):
                client.send_action(**args, move=2)
        for args in [((1, 2),), (sites, True), (sites, "111111"), ((1, 1, 2),)]:
            with self.assertRaises(ValueError):
                DamageClient(*args)


@unittest.skipUnless(HARMONY.is_file() and shutil.which("powershell.exe"), "requires local Harmony and Windows CLR")
class DamageInteropTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = {r["seq"]: r for r in fixture()}

    def test_disabled_and_reset(self):
        self.assertNotIn("damage_probe", self.raw[1])
        self.assertNotIn("damage_probe", self.raw[19])
        for seq in (2, 7, 12, 14, 16):
            audit = DamageAudit(self.raw[seq])
            self.assertFalse(audit.ledger.closed)
        audit = DamageAudit(self.raw[16])
        loss, = audit.step(self.raw[17])
        self.assertEqual((loss.call, loss.source.actor), (1, -8))

    def test_contact_centers_opt_in(self):
        self.assertNotIn("player_center",self.raw[3]["damage_probe"]["events"][0])
        contact = self.raw[17]["damage_probe"]["events"][0]
        self.assertEqual(contact["player_center"],[2,3])
        self.assertEqual(contact["enemy_center"],[4,5])

    def test_immune_and_duplicate_and_armor(self):
        audit = DamageAudit(self.raw[2])
        self.assertEqual(audit.step(self.raw[3]), [])
        self.assertTrue(all(e["rolling"] and not e["vulnerable"] for e in self.raw[3]["damage_probe"]["events"]))
        self.assertEqual([x["kind"] for x in self.raw[3]["damage_probe"]["events"]],
                         ["contact", "projectile", "hit"])
        rows = self.raw[4]["damage_probe"]["events"]
        self.assertEqual(rows[1], rows[2])
        self.assertEqual(rows[0]["source_box"]["layer"], 4)
        self.assertEqual(rows[4]["source_box"]["layer"], 7)
        losses = audit.step(self.raw[4])
        self.assertEqual([(x.amount, x.source.kind) for x in losses],
                         [(.5, "enemy_bullet"), (.5, "enemy_body_contact")])
        audit.step(self.raw[5])
        self.assertEqual(audit.step(self.raw[6]), [])
        armor = self.raw[6]["damage_probe"]["events"][-1]
        self.assertEqual((armor["armor_before"], armor["armor_after"]), (1, 0))

    def test_pool_and_trap(self):
        audit = DamageAudit(self.raw[2])
        self.assertEqual(self.raw[3]["damage_probe"]["shots"], [[-17, 1]])
        self.assertEqual(self.raw[4]["damage_probe"]["shots"], [[-17, 2]])
        audit.step(self.raw[3])
        first = audit.step(self.raw[4])[0].source
        second, trap = (x.source for x in audit.step(self.raw[5]))
        self.assertEqual([(s.shot, s.generation, s.actor) for s in (first, second, trap)],
                         [(-17, 1, -8), (-17, 2, -9), (-17, 3, None)])
        self.assertEqual(trap.kind, "trap_bullet")

    def test_missing_generation_and_nested_damage(self):
        audit = DamageAudit(self.raw[7])
        for seq in (8, 9):
            loss, = audit.step(self.raw[seq])
            self.assertIsNone(loss.source)
            self.assertEqual(loss.amount, .5)

    def test_faults_rejected(self):
        for seq, reason in [(10, "scope"), (11, "scope"), (13, "death"), (15, "overflow"),
                            (18, "untracked_hp")]:
            with self.assertRaisesRegex(ValueError, reason):
                DamageAudit(self.raw[seq])

    def test_corrupt_receipt(self):
        for key, value in [("seq", 1), ("version", 0), ("player", -3), ("reset", 2),
                           ("episode", 2), ("shots", [[-17, 1], [-17, 1]]), ("events", None)]:
            r = deepcopy(self.raw[3])
            r["damage_probe"][key] = value
            with self.assertRaises(ValueError):
                DamageAudit(self.raw[2]).step(r)
        for key, value in [("time", 0), ("frame", 90), ("call", True), ("source_box", {}),
                           ("source", {"kind": "enemy_body_contact", "actor": True})]:
            r = deepcopy(self.raw[3])
            r["damage_probe"]["events"][0][key] = value
            with self.assertRaises(ValueError):
                DamageAudit(self.raw[2]).step(r)
        for invalid in [self.raw[1], self.raw[4], dict(self.raw[3], projectiles={"items": []})]:
            with self.assertRaises(ValueError):
                DamageAudit(self.raw[2]).step(invalid)

    def test_policy_is_blind_to_diagnostics(self):
        raw = frame(4)
        net = AttackPPO(Survival()).eval()
        with torch.no_grad():
            def pack(r):
                return net.pack(r, *project(r, red_count=3))
            x = pack(raw)
            y = pack(dict(raw, damage_probe=self.raw[4]["damage_probe"]))
            self.assertTrue(torch.equal(x, y))
            for a, b in zip(net(x), net(y)):
                self.assertTrue(torch.equal(a, b))
