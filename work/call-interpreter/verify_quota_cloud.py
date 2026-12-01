"""Offline checks of the Volcengine query, using documented fields and signature example."""

from decimal import Decimal
from io import BytesIO
import json
from unittest import TestCase, main
from unittest.mock import patch
from urllib.error import HTTPError

import quota_cloud as q


def harvest(crop='tokens', purchased=1000, used=125, unit='Token'):
    return {'ResourceID': q.RESOURCE, 'CropType': crop, 'Unit': unit,
            'PurchasedAmount': purchased, 'CurrentUsage': used}


def pack(number, row=None, **parts):
    return {'InstanceNumber': number, 'PackType': 'prepaid', 'State': 'active',
            'ResourceID': q.RESOURCE, 'Harvest': row or harvest(), **parts}


class CloudUsageTests(TestCase):
    def test_signature_vector(self):
        # Public worked example, Volcengine API signature guide (2025-03-29).
        example = 'WkRZeE1EQmxPVGhsWWpWak5HVmtNbUUxTXpZeU9UVXlOMlE1TmpZeVlqTQ=='
        req = q._signed_request('QueryBalanceAcct', 'example-ak', example, None, '20250329T180937Z')
        self.assertTrue(req.headers['Authorization'].endswith(
            'SignedHeaders=host;x-date, Signature=1eda9e7e6b1728151a8e8791fdaf67cfbd28bd5c80d0fce2eb208746cf483105'))
        self.assertNotIn(example, str(req.headers))
        with self.assertRaises(q.QuotaError):
            q._signed_request('QueryBalanceAcct', 'bad\r\nheader', example, None, '20250329T180937Z')

    def test_active_packages_and_pagination(self):
        pages = [dict(PageNumber=1, TotalCount=6, Packs=[pack('A'), pack('B', State='expired'),
                      pack('C', PackType='quota')], TotalHarvests=[harvest(purchased=999999)]),
                 dict(PageNumber=2, TotalCount=6, Packs=[pack('D', harvest(used=1000)),
                      pack('E', harvest(crop='output_audio_tokens', unit='万Token', purchased='2', used='0.25')),
                      pack('F', ResourceID='other')])]
        requested = []

        def query(action, ak, sk, req):
            self.assertEqual((action, ak, sk), ('ResourcePacksStatus', 'ak', 'sk'))
            self.assertEqual(req['ResourceIDs'], [q.RESOURCE])
            self.assertEqual(req['Types'], ['prepaid'])
            self.assertEqual(req['ProjectName'], 'my-project')
            requested.append(req['PageNumber'])
            return pages[len(requested)-1]

        with patch.object(q, '_query', side_effect=query):
            values = q.query_quota('ak', 'sk', 'my-project')
        self.assertEqual(requested, [1, 2])
        self.assertEqual([(v.unit, v.remaining) for v in values], [('Token', 875), ('万Token', Decimal('1.75'))])
        self.assertEqual(values[0].purchased, 2000)

    def test_summary_only_and_empty(self):
        with patch.object(q, '_query', return_value={'TotalHarvests': [harvest(used=1000)]}):
            self.assertEqual(q.query_quota('ak', 'sk')[0].remaining, 0)
        for payload in ({'TotalHarvests': [], 'Packs': None, 'TotalCount': 0}, {'Packs': []},
                        {'Packs': [pack('ignored', ResourceID='other')]}):
            with patch.object(q, '_query', return_value=payload):
                self.assertEqual(q.query_quota('ak', 'sk'), ())

    def test_bad_data_and_partial_pages(self):
        for payload in ({'TotalHarvests': [harvest(used=None)]}, {'TotalHarvests': [harvest(used='NaN')]},
                        {'Packs': [pack('A'), pack('A')]}, {'Packs': [], 'TotalCount': 1}, {},
                        {'TotalHarvests': [harvest(unit=None)]}):
            with patch.object(q, '_query', return_value=payload), self.assertRaises(q.QuotaError):
                q.query_quota('ak', 'sk')

    def test_balance_only_uses_available_even_if_negative(self):
        with patch.object(q, '_query', return_value={'CashBalance': '10.00', 'AvailableBalance': '-2.31'}) as query:
            self.assertEqual(q.query_balance('ak', 'sk'), Decimal('-2.31'))
            query.assert_called_once_with('QueryBalanceAcct', 'ak', 'sk')
        with patch.object(q, '_query', return_value={'CashBalance': '10.00'}), self.assertRaises(q.QuotaError):
            q.query_balance('ak', 'sk')

    def test_error_messages_do_not_echo_request_or_server_text(self):
        leaked = 'arbitrary-secret-from-server'
        data = json.dumps({'ResponseMetadata': {'Error': {'Code': 'AccessDenied', 'Message': leaked}}}).encode()
        error = HTTPError('https://open.volcengineapi.com/', 403, 'denied', {}, BytesIO(data))
        with patch.object(q, 'build_opener') as opener:
            opener.return_value.open.side_effect = error
            with self.assertRaisesRegex(q.QuotaError, '只读权限') as observed:
                q.query_quota('test-access', leaked)
            self.assertNotIn(leaked, str(observed.exception))
            req = opener.return_value.open.call_args.args[0]
            self.assertEqual(req.host, 'open.volcengineapi.com')
            self.assertNotIn(leaked.encode(), req.data)
            self.assertNotIn(leaked, str(req.headers))
            self.assertIsNone(q._NoRedirect().redirect_request(req, None, 302, '', {}, 'https://elsewhere'))


if __name__ == '__main__':
    main()
