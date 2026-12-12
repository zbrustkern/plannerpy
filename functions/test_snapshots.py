"""Offline adapter checks. Never use a real client or query live accounts."""
import inspect
import unittest
from unittest.mock import Mock, patch

import main


class PlanSnapshots(unittest.TestCase):
    def test_admin_requires_claim_or_verified_whitelisted_address(self):
        email = main.ADMIN_EMAILS[0]
        self.assertTrue(main._is_admin({'role': 'admin'}))
        self.assertTrue(main._is_admin({'email': email, 'email_verified': True}))
        for token in ({}, {'email': email}, {'email': email, 'email_verified': False},
                      {'email': 'other@example.com', 'email_verified': True}):
            self.assertFalse(main._is_admin(token))


    def test_inline_and_legacy(self):
        ref = Mock()
        self.assertEqual(main._plan_details({'details': {'a': 1}, 'formData': {'a': 2}}, ref), {'a': 1})
        self.assertEqual(main._plan_details({'details': {}, 'formData': {'a': 2}}, ref), {'a': 2})
        ref.collection.assert_not_called()
        legacy = ref.collection.return_value.document.return_value.get.return_value
        legacy.exists = True
        legacy.to_dict.return_value = {'a': 3}
        self.assertEqual(main._plan_details({}, ref), {'a': 3})
        legacy.exists = False
        self.assertEqual(main._plan_details({}, ref), {})

    @patch.object(main.firestore, 'client')
    def test_update_preserves_legacy_fields_and_checks_revision(self, client):
        db = client.return_value
        ref = db.collection.return_value.document.return_value
        snapshot = ref.get.return_value
        snapshot.to_dict.return_value = {'formData': {'return': 0, 'tax': {'rate': 0.1, 'type': 'local'}}}
        request = Mock(data={'planId': 'a', 'planName': 'A', 'details': {'tax': {'rate': 0.2}}})
        request.auth.uid = 'u'
        self.assertTrue(inspect.unwrap(main.update_plan)(request)['success'])
        db.write_option.assert_called_once_with(last_update_time=snapshot.update_time)
        self.assertEqual(ref.update.call_args.args[0]['details'],
                         {'return': 0, 'tax': {'rate': 0.2, 'type': 'local'}})
        self.assertEqual(ref.update.call_args.kwargs['option'], db.write_option.return_value)

    @patch.object(main.firestore, 'client')
    def test_manual_snapshot_reports_failure_for_empty_details(self, client):
        request = Mock(data={'planId': 'a'})
        request.auth.uid = 'u'
        ref = client.return_value.collection.return_value.document.return_value
        ref.get.return_value.to_dict.return_value = {'planType': 'income'}
        ref.collection.return_value.document.return_value.get.return_value.exists = False
        self.assertFalse(inspect.unwrap(main.take_snapshot)(request)['success'])
        ref.get.return_value.to_dict.return_value = {'planType': 'income', 'details': {'income': 20}}
        self.assertTrue(inspect.unwrap(main.take_snapshot)(request)['success'])
        self.assertEqual(ref.set.call_args.args[0]['details'], {'income': 20})

    @patch.object(main, 'fetch_yahoo_price')
    def test_multi_asset_quotes_preserve_original_and_label_missing_data(self, quote):
        db = Mock()
        details = {'assets': [
            {'type': kind, 'symbol': symbol, 'price': 10}
            for kind, symbol in [('crypto', 'btc'), ('bond', 'BND'), ('cash', 'USD'), ('equity', 'VTI')]
        ]}
        for last, source in [(float('nan'), 'unspecified'), (100, 'observed')]:
            quote.reset_mock()
            quote.side_effect = [200, 70, last]
            self.assertTrue(main._take_snapshot_for_plan('u', 'p', {'planType': 'rebalance'}, details, db))
            self.assertEqual([entry.args[0] for entry in quote.call_args_list], ['BTC-USD', 'BND', 'VTI'])
            saved = db.collection.return_value.document.return_value.set.call_args.args[0]
            self.assertEqual(saved['historySource'], source)
            self.assertEqual([a['price'] for a in saved['details']['assets']],
                             [200, 70, 10, 100 if last == 100 else 10])
            self.assertEqual([a['price'] for a in details['assets']], [10] * 4)

    def test_no_empty_history(self):
        db = Mock()
        self.assertFalse(main._take_snapshot_for_plan('u', 'id', {}, {}, db))
        db.collection.assert_not_called()

    @patch.object(main.firestore, 'client')
    def test_scheduled_inline_without_parent(self, client):
        db = client.return_value
        def plan(path, **fields):
            item = Mock(id=path.split('/')[-1])
            item.reference.path = path
            item.to_dict.return_value = dict(planType='income', **fields)
            return item
        db.collection_group.return_value.stream.return_value = [
            plan('plans/root', details={'income': 1}),
            plan('users/u/plans/whatif', membership='variant', details={'income': 2}),
            plan('users/u/plans/current', details={'income': 3}),
        ]
        inspect.unwrap(main.monthly_snapshot)(None)
        db.collection.assert_called_once_with('users/u/plans/current/history')
        saved = db.collection.return_value.document.return_value.set.call_args.args[0]
        self.assertEqual(saved['details'], {'income': 3})


if __name__ == '__main__':
    unittest.main()
