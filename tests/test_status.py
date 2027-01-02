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

    def test_livestart_candidates(self):
        now=self.now
        payload=[
            dict(mid=1,roomid=10,liveStatus=0,liveStartTime=(now-120)*1000),
            dict(mid=2,roomid=20,liveStatus=1,liveStartTime=0),
            dict(mid=3,roomid=30,liveStatus=1,liveStartTime=(now-60)*1000),
            dict(mid=4,roomid=0,liveStartTime=(now-30)*1000)]
        result=core.parse_discovery(payload,now)
        self.assertEqual(set(result),{'1','3'})
        self.assertTrue(all(r['live'] is None for r in result.values()))
        self.assertEqual(result['1']['candidate_start'],now-120)
        self.assertEqual(core.parse_discovery([payload[1]],now),{})
        for invalid in ({},[],[dict(mid=1,roomid=10)],[dict(mid=1,roomid=10,liveStartTime='oops')]):
            with self.assertRaises(ValueError):core.parse_discovery(invalid,now)

    def test_merge_snapshot(self):
        now=self.now
        payload=[dict(mid=1,roomid=11,liveStartTime=(now-120)*1000),dict(mid=2,roomid=22,liveStartTime=(now-100)*1000)]
        rows=core.parse_discovery(payload,now)
        core.apply_batch(rows,['11'],{'11':{'live':True,'viewers':'123'}},now)
        merged=core.merge_discovery(rows,core.parse_discovery(payload[:1],now))
        self.assertEqual(set(merged),{'1'})
        self.assertIs(merged['1']['live'],True)
        self.assertEqual(merged['1']['viewers'],'123')
        payload[0]['liveStartTime']=(now-2)*1000
        self.assertIsNone(core.merge_discovery(merged,core.parse_discovery(payload[:1],now))['1']['live'])

    def test_discovery_jitter(self):
        from unittest.mock import patch
        with patch('random.uniform',return_value=0) as r:
            self.assertEqual(core.discovery_delay(),60)
            r.assert_called_once_with(0,30)
        with patch('random.uniform',return_value=30):
            self.assertEqual(core.discovery_delay(),90)

    def test_single_request_no_retry(self):
        from unittest.mock import patch,MagicMock
        response=MagicMock()
        response.__enter__.return_value.read.return_value=b'[{"mid":1,"roomid":10,"liveStartTime":0}]'
        with patch('urllib.request.urlopen',return_value=response) as req:
            self.assertEqual(core.fetch_discovery(),{})
            req.assert_called_once()
        with patch('urllib.request.urlopen',side_effect=TimeoutError) as req:
            with self.assertRaises(TimeoutError):core.fetch_discovery()
            req.assert_called_once()

    def test_cdn_selection_and_failover(self):
        pool=core.DiscoveryCDNs()
        a,b,c=core.DISCOVERY_CDNS
        values={a:0.2,b:0.1,c:None}
        calls=[]
        def measure(base):
            calls.append(base)
            return values[base]
        self.assertEqual(pool.initialize(measure),b)
        self.assertEqual(set(calls),set(core.DISCOVERY_CDNS))
        self.assertEqual(pool.initialize(measure),b)
        self.assertEqual(len(calls),3)
        for _ in range(4):self.assertFalse(pool.failed())
        pool.success()
        for _ in range(4):self.assertFalse(pool.failed())
        self.assertTrue(pool.failed())
        self.assertEqual(pool.current,a)
        self.assertEqual(pool.failures,0)
        for _ in range(5):pool.failed()
        self.assertEqual(pool.current,c)

    def test_limit_does_not_failover(self):
        from urllib.error import HTTPError
        e=HTTPError(core.DISCOVERY_URL,429,'rate limit',{'Retry-After':'600'},None)
        label,eligible,delay=core.discovery_error(e)
        self.assertFalse(eligible)
        self.assertEqual(delay,600)
        self.assertIn('429',label)
        self.assertTrue(core.discovery_error(TimeoutError())[1])

    def test_priority_budget(self):
        self.entries['1']['checked']=self.now-10
        batch=core.select_batch(self.entries,['400','1'],self.now)
        self.assertEqual(batch[0],'400')
        self.assertNotIn('1',batch)
        self.assertLessEqual(len(batch),100)
        self.assertEqual(len(set(batch)),len(batch))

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

    def test_legacy_state_ignores_retired_feed_fields(self):
        import json,tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'radar_state.json'
            p.write_text(json.dumps({'version':1,'rooms':{'1':{'live':True,'last_known':True,'checked':self.now-5}},'gate':self.now+45,'priority':['400'],'feed_due':self.now+900,'candidates':['99']}),'utf8')
            prev=core.restore_state(self.entries,p,self.now)
            self.assertEqual(prev['priority'],['400'])
            self.assertEqual(prev['gate'],self.now+45)
            self.assertNotIn('feed_due',prev)
            self.assertNotIn('candidates',prev)
            self.assertTrue(self.entries['1']['live'])
