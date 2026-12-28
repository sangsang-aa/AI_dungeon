import unittest
from dataclasses import replace

from etg_gym.damage_receipt import Event, Ledger, Source


BODY = Source("enemy_body_contact", actor=-8)
SHOT = Source("enemy_bullet", actor=-8, shot=-17, generation=1)
TRAP = Source("trap_bullet", shot=-19, generation=2)


def event(kind, source=None, call=1):
    return Event("a", 2, call, kind, source)


def damage(category="Normal", before=3., after=2.5, call=1):
    return Event("a", 2, call, "damaged", category=category, before=before, after=after)


def bullet(source):
    return [event("projectile", source), damage(), event("hit", source)]


class DamageTests(unittest.TestCase):
    def setUp(self):
        self.ledger = Ledger("a", 1, 3.)

    def test_enemy_and_trap(self):
        for source in (SHOT, TRAP):
            loss, = Ledger("a", 1, 3.).step(2, 2.5, bullet(source))
            self.assertEqual((loss.source, loss.amount), (source, .5))

    def test_black_category_can_be_either_kind(self):
        for source, events in [(BODY, [event("contact", BODY), damage("BlackBullet", after=2.)]),
                               (SHOT, [event("projectile", SHOT), damage("BlackBullet", after=2.),
                                       event("hit", SHOT)])]:
            loss, = Ledger("a", 1, 3.).step(2, 2., events)
            self.assertEqual(loss.source, source)

    def test_protected_contact_and_unsuccessful_hit(self):
        events = [event("contact", BODY, None), event("projectile", SHOT),
                  event("hit", SHOT), event("contact", BODY, 2)]
        self.assertEqual(self.ledger.step(2, 3., events), [])

    def test_armor_and_duplicate_callbacks(self):
        events = [damage(after=3.), *[replace(e, call=2) for e in bullet(SHOT)]]
        result = self.ledger.step(2, 2.5, events + events)
        self.assertEqual([(x.call, x.amount) for x in result], [(2, .5)])

    def test_two_losses_in_one_window(self):
        events = bullet(TRAP) + [event("contact", BODY, 2), damage("Collision", 2.5, 2., 2)]
        result = self.ledger.step(2, 2., events)
        self.assertEqual([x.source for x in result], [TRAP, BODY])

    def test_simultaneous_candidates_do_not_override_link(self):
        events = [event("contact", BODY, 2), event("hit", TRAP, None), *bullet(SHOT)]
        loss, = self.ledger.step(2, 2.5, events)
        self.assertEqual(loss.source, SHOT)

    def test_ambiguous_missing_or_out_of_order(self):
        for events in ([damage("Collision")], [event("contact", BODY, None), damage("Collision")],
                       [event("contact", BODY), damage()], [event("contact", BODY), *bullet(SHOT)],
                       [damage(), event("hit", SHOT)], bullet(SHOT)[:2], bullet(SHOT)[::-1],
                       [event("projectile", SHOT), damage(), event("hit", TRAP)],
                       bullet(replace(SHOT, actor=None)), bullet(replace(TRAP, actor=1)),
                       bullet(replace(SHOT, generation=None))):
            with self.subTest(events=events):
                loss, = Ledger("a", 1, 3.).step(2, 2.5, events)
                self.assertIsNone(loss.source)

    def test_recycled_instance(self):
        recycled = replace(SHOT, generation=2)
        events = [event("projectile", SHOT), damage(), event("hit", recycled)]
        loss, = self.ledger.step(2, 2.5, events)
        self.assertIsNone(loss.source)
        next_events = [replace(e, seq=3, call=2) for e in
                       [event("projectile", recycled), damage(before=2.5, after=2.), event("hit", recycled)]]
        loss, = self.ledger.step(3, 2., next_events)
        self.assertEqual(loss.source, recycled)

    def test_legacy_and_incomplete_stream(self):
        with self.assertRaises(ValueError):
            self.ledger.step(2, 2.5, [])
        loss, = self.ledger.step(2, 2.5, None)
        self.assertEqual((loss.source, loss.reason), (None, "legacy_net_delta"))
        self.assertEqual(self.ledger.step(3, 2.5, None), [])

    def test_delayed_and_cross_window(self):
        self.ledger.step(2, 3., [event("contact", BODY, None), event("projectile", SHOT)])
        with self.assertRaises(ValueError):
            self.ledger.step(3, 2.5, [replace(damage(), seq=3)])
        loss, = self.ledger.step(3, 2.5, [replace(damage("Collision", call=2), seq=3)])
        self.assertIsNone(loss.source)

    def test_dropped_stream_cannot_fall_back_to_legacy(self):
        self.ledger.step(2, 3., [])
        with self.assertRaises(ValueError):
            self.ledger.step(3, 2.5, None)

    def test_two_separate_calls_even_with_same_actor(self):
        contact = event("contact", BODY)
        losses = self.ledger.step(2, 2.5, [contact, replace(contact, call=2), damage("Collision", call=2)])
        self.assertEqual([(x.call, x.source) for x in losses], [(2, BODY)])

    def test_reset_and_boundaries(self):
        self.ledger.step(2, 2.5, bullet(SHOT))
        other = Ledger("b", 1, 3.)
        with self.assertRaises(ValueError):
            other.step(2, 2.5, bullet(SHOT))
        with self.assertRaises(ValueError):
            other.step(2, 2.5, [replace(damage(), seq=3, episode="b")])
        loss, = other.step(2, 2.5, [replace(damage(), episode="b")])
        self.assertIsNone(loss.source)

    def test_no_partial_commit_on_invalid_receipt(self):
        for seq, hp, events in [(3, 2.5, []), (2, 3.5, None), (2, float("nan"), None),
                                (2, 2., [damage()]), (2, 2., [damage(), damage(before=2.5, after=2.)]),
                                (2, 2., [damage(before=2.5, after=2.)]),
                                (2, 2.5, [damage(call=None)]), (2, 2.5, [damage(after=float("nan"))])]:
            with self.assertRaises(ValueError):
                self.ledger.step(seq, hp, events)
        self.assertEqual(self.ledger.step(2, 2.5, bullet(TRAP))[0].source, TRAP)
