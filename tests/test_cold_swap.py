from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlencode

from show.runtime import Exhibition, request_json
from tests.cold_transport import ReplyRelay, make_spare_root
from tests.workflow import HeldClaimReply, WorkflowCase


class ColdSwapCase(WorkflowCase):
    def setUp(self):
        super().setUp()
        self.app.open([11, 12, 14, 17])
        self.assert_scene(self.app.pulse(11)['delivery'], 'A')
        self.app.stage_pair('B')
        self.receipt_b = self.app.select()
        self.assertEqual(self.receipt_b['status'], 'confirmed')
        aired = self.app.pulse(12)['delivery']
        self.assertEqual(self.app.receive(aired['right']['report'])['status'], 'accepted')
        self.assertEqual(self.app.receive(aired['left']['report'])['status'], 'accepted')
        self.anchor_review = self.app.lookup('/reviews', 12)
        self.assertEqual((self.anchor_review['status'], self.anchor_review['proof']),
                         ('reconciled', 'p-B'))

    def confirm_c17(self):
        self.app.stage_pair('C', 17)
        self.receipt_c = self.app.select('C', 17, 'r17')
        self.assertEqual(self.receipt_c['status'], 'confirmed')

    def swap_body(self, **overrides):
        body = {'request': 'swap-L', 'session': 'S', 'side': 'left',
                'anchor': 12, 'screen': 'left-spare'}
        body.update(overrides)
        return body

    def start_spare(self, screen_id='left-spare'):
        self.app.stack.stop('left')
        root = make_spare_root(self.app.root, Path(self.app.root) / f'spare-{screen_id}')
        exhibition = Exhibition(root)
        self.addCleanup(exhibition.close)
        port = exhibition.start('left', screen_id=screen_id)
        self.app.stack.spare_ports[screen_id] = port
        return port

    def spare_call(self, port, method, path, body=None, *, status=200, query=None):
        if query is not None:
            path += '?' + urlencode(query)
        result_status, result = request_json(port, method, path, body)
        if result_status != status:
            raise AssertionError(f'spare {method} {path}: expected HTTP {status}, '
                                 f'got {result_status}: {result}')
        return result

    def stage_spare(self, port, scene, beat):
        body = {'session': self.app.session, 'beat': beat, 'side': 'left',
                'origin': self.app.origin(scene, 'left')}
        return self.spare_call(port, 'POST', '/stage', body)


class ColdSwapTests(ColdSwapCase):
    def test_spare_continues_and_honors_original_decision(self):
        self.confirm_c17()
        port = self.start_spare()
        record = self.app.desk('POST', '/replacements', self.swap_body())
        self.assertEqual(record, {'request': 'swap-L', 'session': 'S', 'side': 'left',
                                  'anchor': 12, 'screen': 'left-spare',
                                  'status': 'active', 'first_beat': 14})
        self.assertEqual(self.app.desk('GET', '/replacements', query={'request': 'swap-L'}), record)

        continued = self.app.pulse(14)
        self.assertIsNone(continued['pulse']['decision'])
        self.assert_scene(continued['delivery'], 'B')
        left_report = continued['delivery']['left']['report']
        self.assertEqual(left_report['screen'], 'left-spare')
        self.assertNotIn('screen', continued['delivery']['right']['report'])
        self.assertEqual(self.spare_call(port, 'GET', '/local-actual',
                                         query={'session': 'S', 'beat': 14})['report'], left_report)

        old_report = {'session': 'S', 'beat': 14, 'side': 'left', 'origin': self.app.origin('B', 'left')}
        self.assertEqual(self.app.receive(old_report, status=409)['error']['code'], 'wrong_instance')
        spare_at_anchor = {**old_report, 'beat': 12, 'screen': 'left-spare'}
        self.assertEqual(self.app.receive(spare_at_anchor, status=409)['error']['code'],
                         'wrong_instance')
        self.assertEqual(self.app.lookup('/reviews', 14)['actuals'], {})
        self.assertEqual(self.app.receive(left_report)['status'], 'accepted')
        self.app.receive(continued['delivery']['right']['report'])
        review14 = self.app.lookup('/reviews', 14)
        self.assertEqual((review14['status'], review14['proof']), ('reconciled', 'p-B'))
        self.assertEqual(review14['actuals']['left']['screen'], 'left-spare')

        honored = self.app.pulse(17)
        self.assertEqual(honored['pulse']['decision'], self.receipt_c['decision'])
        self.assert_scene(honored['delivery'], 'C')
        self.assertEqual(honored['delivery']['left']['actual']['pixels'],
                         continued['delivery']['left']['actual']['pixels'])
        self.assertNotEqual(honored['delivery']['left']['actual']['origin'],
                            continued['delivery']['left']['actual']['origin'])
        self.app.receive(honored['delivery']['left']['report'])
        self.app.receive(honored['delivery']['right']['report'])
        review17 = self.app.lookup('/reviews', 17)
        self.assertEqual((review17['status'], review17['proof']), ('reconciled', 'p-C'))
        self.assertEqual(review17['actuals']['left']['screen'], 'left-spare')

        self.assertEqual(self.app.lookup('/reviews', 12), self.anchor_review)
        self.assertNotIn('screen', self.app.lookup('/reviews', 12)['actuals']['left'])
        self.assertEqual(self.app.receipt('r17'), self.receipt_c)
        old_style = {'session': 'S', 'beat': 12, 'side': 'left', 'origin': self.app.origin('B', 'left')}
        self.assertEqual(self.app.receive(old_style)['status'], 'duplicate')

    def test_unreachable_spare_stays_pending_install(self):
        self.app.stack.spare_ports['left-spare'] = 1
        record = self.app.desk('POST', '/replacements', self.swap_body())
        self.assertEqual(record['status'], 'pending_install')
        self.assertEqual(record['first_beat'], 14)
        self.assertEqual(self.app.desk('GET', '/replacements', query={'request': 'swap-L'}), record)
        blocked = self.app.pulse(14, status=409)
        self.assertEqual(blocked['error']['code'], 'install_pending')
        self.start_spare()
        record = self.app.desk('POST', '/replacements', self.swap_body())
        self.assertEqual(record['status'], 'active')
        continued = self.app.pulse(14)
        self.assert_scene(continued['delivery'], 'B')
        self.assertEqual(continued['delivery']['left']['report']['screen'], 'left-spare')

    def test_pending_install_pauses_issuance_and_confirmation(self):
        self.app.stage_pair('C', 17)
        self.app.stack.stop('left')
        root = make_spare_root(self.app.root, Path(self.app.root) / 'spare-left-spare')
        spare = Exhibition(root)
        self.addCleanup(spare.close)
        port = spare.start('left', screen_id='left-spare')
        with ReplyRelay(port, lambda path, _: path == '/takeover-install',
                        drop_reply=True) as relay:
            self.app.stack.spare_ports['left-spare'] = relay.port
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(self.app.desk, 'POST', '/replacements', self.swap_body())
                try:
                    self.assertTrue(relay.arrived.wait(5))
                    pending = self.app.desk('GET', '/replacements', query={'request': 'swap-L'})
                    self.assertEqual(pending['status'], 'pending_install')
                    self.assertEqual(pending['first_beat'], 14)
                    blocked = self.app.pulse(14, status=409)
                    self.assertEqual(blocked['error']['code'], 'install_pending')
                    self.assertEqual(self.app.pulse(12)['pulse']['beat'], 12)
                    self.assertEqual(self.app.lookup('/reviews', 12), self.anchor_review)
                    self.assertEqual(self.app.lookup('/pulses', 12)['pulse']['beat'], 12)
                    paused = self.app.select('C', 17, 'r17')
                    self.assertEqual(paused['status'], 'pending')
                finally:
                    relay.resume.set()
                record = future.result(timeout=10)
            self.assertEqual(record['status'], 'pending_install')
        self.app.stack.spare_ports['left-spare'] = port
        record = self.app.desk('POST', '/replacements', self.swap_body())
        self.assertEqual(record['status'], 'active')
        self.assertEqual(self.app.desk('GET', '/replacements', query={'request': 'swap-L'}), record)

        self.assertEqual(self.app.select('C', 17, 'r17')['status'], 'pending')
        staged = self.stage_spare(port, 'C', 17)
        self.assertEqual(staged['preparation']['generation'], 3)
        self.app.publish(staged)
        receipt = self.app.select('C', 17, 'r17')
        self.assertEqual(receipt['status'], 'confirmed')
        self.assertEqual(receipt['decision']['claims']['left']['preparation'],
                         staged['preparation'])

        continued = self.app.pulse(14)
        self.assert_scene(continued['delivery'], 'B')
        self.assertEqual(continued['delivery']['left']['report']['screen'], 'left-spare')
        honored = self.app.pulse(17)
        self.assertEqual(honored['pulse']['decision'], receipt['decision'])
        self.assert_scene(honored['delivery'], 'C')

    def test_late_claim_from_old_screen_cannot_confirm(self):
        self.app.stage_pair('C', 17)
        with HeldClaimReply(self.app, 'left') as relay, ThreadPoolExecutor(max_workers=1) as pool:
            selection = pool.submit(self.app.select, 'C', 17, 'r17')
            try:
                self.assertTrue(relay.arrived.wait(5))
                self.assertIsNotNone(relay.reply['claim'])
                self.assertEqual(self.app.receipt('r17')['status'], 'pending')
                self.start_spare()
                record = self.app.desk('POST', '/replacements', self.swap_body())
                self.assertEqual(record['status'], 'active')
            finally:
                relay.release.set()
            self.assertEqual(selection.result(timeout=5)['status'], 'pending')
        self.assertEqual(self.app.receipt('r17')['status'], 'pending')

    def test_repeated_registration_and_install_keep_progress(self):
        self.confirm_c17()
        port = self.start_spare()
        record = self.app.desk('POST', '/replacements', self.swap_body())
        self.assertEqual(record['status'], 'active')
        conflict = self.app.desk('POST', '/replacements', self.swap_body(anchor=11), status=409)
        self.assertEqual(conflict['error']['code'], 'request_conflict')
        second = self.app.desk('POST', '/replacements', self.swap_body(request='swap-2'), status=409)
        self.assertEqual(second['error']['code'], 'session_already_swapped')

        continued = self.app.pulse(14)
        self.assert_scene(continued['delivery'], 'B')
        self.assertEqual(self.app.desk('POST', '/replacements', self.swap_body()), record)

        claim = self.receipt_c['decision']['claims']['left']
        takeover = {'session': 'S', 'page': self.app.proofs['B']['pages']['left'],
                    'last_beat': 12, 'generation': 2,
                    'candidate': {'preparation': claim['preparation'],
                                  'page': self.app.proofs['C']['pages']['left']},
                    'claim': claim}
        self.spare_call(port, 'POST', '/takeover-install', takeover)
        self.assertEqual(self.spare_call(port, 'GET', '/local-actual',
                                         query={'session': 'S', 'beat': 14})['actual']['origin'],
                         self.app.origin('B', 'left'))

        self.app.restart('desk')
        self.assertEqual(self.app.desk('GET', '/replacements', query={'request': 'swap-L'}), record)
        honored = self.app.pulse(17)
        self.assert_scene(honored['delivery'], 'C')
        self.assertEqual(honored['delivery']['left']['report']['screen'], 'left-spare')

    def test_anchor_must_be_latest_published(self):
        for anchor in (11, 14):
            with self.subTest(anchor=anchor):
                error = self.app.desk('POST', '/replacements', self.swap_body(anchor=anchor),
                                      status=409)
                self.assertEqual(error['error']['code'], 'anchor_not_latest')
        self.app.desk('GET', '/replacements', query={'request': 'swap-L'}, status=404)
        self.assertEqual(self.app.desk('GET', '/sessions', query={'session': 'S'})['beats'],
                         [11, 12, 14, 17])

    def test_anchor_requires_reconciled_review(self):
        self.app.session = 'T'
        self.app.open([11, 12, 14])
        self.app.pulse(11)
        self.app.stage_pair('B')
        self.app.select('B', 12, 'r12-T')
        aired = self.app.pulse(12)['delivery']
        self.app.receive(aired['right']['report'])
        body = self.swap_body(session='T')
        error = self.app.desk('POST', '/replacements', body, status=409)
        self.assertEqual(error['error']['code'], 'anchor_not_reconciled')
        mismatched = {**aired['left']['report'], 'origin': self.app.origin('C', 'left')}
        self.app.receive(mismatched)
        self.assertEqual(self.app.lookup('/reviews', 12)['reason'], 'incompatible')
        error = self.app.desk('POST', '/replacements', body, status=409)
        self.assertEqual(error['error']['code'], 'anchor_not_reconciled')
        self.app.desk('GET', '/replacements', query={'request': 'swap-L'}, status=404)

    def test_anchor_requires_a_continuation_beat(self):
        self.app.session = 'U'
        self.app.open([11, 12])
        self.app.pulse(11)
        self.app.stage_pair('B')
        self.app.select('B', 12, 'r12-U')
        aired = self.app.pulse(12)['delivery']
        for side in ('left', 'right'):
            self.app.receive(aired[side]['report'])
        body = self.swap_body(session='U')
        error = self.app.desk('POST', '/replacements', body, status=409)
        self.assertEqual(error['error']['code'], 'no_continuation_beat')
        self.app.desk('POST', '/arrangements', {'session': 'U', 'beats': [14], 'scenes': []})
        error = self.app.desk('POST', '/replacements', body, status=409)
        self.assertEqual(error['error']['code'], 'spare_not_configured')
        self.app.desk('GET', '/replacements', query={'request': 'swap-L'}, status=404)

    def test_spare_must_be_configured(self):
        error = self.app.desk('POST', '/replacements', self.swap_body(screen='ghost'), status=409)
        self.assertEqual(error['error']['code'], 'spare_not_configured')
        self.app.desk('GET', '/replacements', query={'request': 'swap-L'}, status=404)
