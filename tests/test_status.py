import unittest
from src import catalog_core as core


class StatusTests(unittest.TestCase):
    def setUp(self):
        self.now = 1_800_000_000
        self.entries = {
            str(i): dict(uid=str(i), room=str(i), live=i <= 12,
                         checked=self.now - 100, last_known=i <= 12)
            for i in range(1, 401)
        }
        self.live = {str(i) for i in range(1, 13)}

    def test_feed_changes_require_confirmation(self):
        current = (self.live - {'5'}) | {'90'}
        valid, _ = core.evaluate_feed(self.entries, current, self.now)
        pending = core.feed_changes(self.entries, valid, self.live, set(), self.now)
        self.assertEqual(pending, {'5', '90'})
        self.assertTrue(self.entries['5']['live'])
        self.assertFalse(self.entries['90']['live'])
        self.assertEqual(core.feed_changes(self.entries, valid, valid, pending, self.now), pending)
        self.assertEqual(core.feed_changes(self.entries, valid, valid, set(), self.now), set())
        self.assertEqual(core.feed_changes(self.entries, valid, None, set(), self.now), pending)
        self.assertEqual(core.evaluate_feed(self.entries, {'1'}, self.now)[0], set())
        self.assertEqual(core.evaluate_feed(self.entries, set(map(str, range(20, 40))), self.now)[0], set())

    def test_priority_and_candidate_budget(self):
        pending = set(map(str, range(1, 350)))
        self.entries['1']['checked'] = self.now - 10
        batch = core.select_batch(self.entries, ['400'], self.now, candidates=pending)
        self.assertEqual(batch[0], '400')
        self.assertNotIn('1', batch)
        self.assertEqual(len(set(batch)), 100)

    def test_connected_rooms_not_repolled_on_each_tick(self):
        batch = core.select_batch(self.entries, now=self.now, tracked=self.live)
        self.assertEqual(batch, [])
        batch = core.select_batch(self.entries, now=self.now + 30, tracked={'3'})
        self.assertEqual(batch, ['3'])

    def test_status_unknown_not_offline(self):
        data = core.normalize_status({'1': {'live': False, 'live_known': False},
                                      '2': {'live': '1'}})
        self.assertIsNone(data['1']['live'])
        self.assertIsNone(data['2']['live'])

    def test_change_in_both_directions_with_partial_batch(self):
        now = self.now
        entries = self.entries
        for row in entries.values():
            row.update(live=None, checked=0)
        current = set(map(str, range(1, 211)))
        pending = core.feed_changes(entries, current, None, set(), now)
        for step in range(3):
            batch = core.select_batch(entries, now=now, candidates=pending)
            self.assertLessEqual(len(batch), 100)
            core.apply_batch(entries, batch, {k: {'live': k in current} for k in batch}, now)
            pending.difference_update(batch)
            now += core.INTERVAL_MS / 1000
        self.assertFalse(pending)
        changed = (current - {'75'}) | {'333'}
        self.assertEqual(core.feed_changes(entries, changed, current, pending, now), {'75', '333'})
