from unittest.mock import patch

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.payment.tests.http_common import PaymentHttpCommon
from odoo.addons.payment_globalcards import utils as globalcards_utils
from odoo.addons.payment_globalcards.controllers.main import GlobalCardsController
from odoo.addons.payment_globalcards.tests.common import (
    RECORD,
    SEND_API_REQUEST,
    GlobalCardsCommon,
)


@tagged('post_install', '-at_install')
class TestProcessingFlows(GlobalCardsCommon, PaymentHttpCommon):
    def _callback(self, **overrides):
        data = {
            'id': self.payment_id,
            'order_number': self.reference,
            'order_amount': f'{self.amount:.2f}',
            'order_currency': self.currency.name,
            'order_description': f'Payment {self.reference}',
            'order_status': 'settled',
            'type': 'sale',
            'status': 'success',
            'brand': 'visa',
        }
        data['hash'] = self.provider._globalcards_calculate_hash([
            data['id'],
            data['order_number'],
            data['order_amount'],
            data['order_currency'],
            data['order_description'],
        ], ascii_only=True)
        data.update(overrides)
        return data

    def _return_params(self, tx, outcome='success', access_token=None):
        return {
            'ref': tx.reference,
            'outcome': outcome,
            'access_token': access_token
            or globalcards_utils.generate_access_token(self.env, tx.reference, tx.amount),
        }

    @mute_logger('odoo.addons.payment_globalcards.controllers.main')
    def test_webhook_records_the_status_from_the_api_not_the_callback(self):
        self._create_transaction(flow='redirect')
        url = self._build_url(GlobalCardsController._webhook_url)
        with (
            patch(SEND_API_REQUEST, return_value=self._status_response('decline')) as api,
            patch(RECORD) as record,
        ):
            response = self._make_http_post_request(url, data=self._callback())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(api.call_args.kwargs['json']['payment_id'], self.payment_id)
        self.assertEqual(record.call_args.args[1]['order_status'], 'decline')

    @mute_logger('odoo.addons.payment_globalcards.controllers.main')
    def test_webhook_refuses_invalid_hash(self):
        self._create_transaction(flow='redirect')
        url = self._build_url(GlobalCardsController._webhook_url)
        with patch(SEND_API_REQUEST) as api, patch(RECORD) as record:
            response = self._make_http_post_request(url, data=self._callback(hash='é' * 40))
        self.assertEqual(response.status_code, 403)
        api.assert_not_called()
        record.assert_not_called()

    @mute_logger('odoo.addons.payment_globalcards.controllers.main')
    def test_webhook_hash_covers_the_amount(self):
        self._create_transaction(flow='redirect')
        url = self._build_url(GlobalCardsController._webhook_url)
        with patch(SEND_API_REQUEST), patch(RECORD) as record:
            response = self._make_http_post_request(url, data=self._callback(order_amount='0.01'))
        self.assertEqual(response.status_code, 403)
        record.assert_not_called()

    @mute_logger('odoo.addons.payment_globalcards.controllers.main')
    def test_webhook_acknowledges_unknown_orders(self):
        url = self._build_url(GlobalCardsController._webhook_url)
        with patch(SEND_API_REQUEST) as api:
            response = self._make_http_post_request(url, data=self._callback(order_number='x'))
        self.assertEqual(response.status_code, 200)
        api.assert_not_called()

    @mute_logger('odoo.addons.payment_globalcards.controllers.main')
    def test_webhook_asks_for_retry_when_status_is_unavailable(self):
        self._create_transaction(flow='redirect')
        url = self._build_url(GlobalCardsController._webhook_url)
        with patch(SEND_API_REQUEST, side_effect=ValidationError('down')), patch(RECORD) as record:
            response = self._make_http_post_request(url, data=self._callback())
        self.assertEqual(response.status_code, 503)
        record.assert_not_called()

    @mute_logger('odoo.addons.payment_globalcards.controllers.main')
    def test_return_without_valid_token_triggers_nothing(self):
        tx = self._create_transaction(flow='redirect')
        url = self._build_url(GlobalCardsController._return_url)
        with patch(SEND_API_REQUEST) as api:
            self._make_http_get_request(url, params=self._return_params(tx, access_token='forged'))
        api.assert_not_called()
        self.assertEqual(tx.state, 'draft')

    @mute_logger('odoo.addons.payment_globalcards.controllers.main')
    def test_return_looks_up_the_order_and_marks_success_pending(self):
        tx = self._create_transaction(flow='redirect')
        url = self._build_url(GlobalCardsController._return_url)
        with (
            patch(SEND_API_REQUEST, return_value=self._status_response('prepare')) as api,
            patch(RECORD) as record,
        ):
            self._make_http_get_request(url, params=self._return_params(tx))
        self.assertEqual(api.call_args.kwargs['json'], {
            'merchant_key': 'test-merchant-key',
            'order_id': self.reference,
            'hash': self.provider._globalcards_calculate_hash([self.reference]),
        })
        self.assertEqual(record.call_args.args[1]['order_status'], 'prepare')
        tx.invalidate_recordset()
        self.assertEqual(tx.state, 'pending')

    @mute_logger('odoo.addons.payment_globalcards.controllers.main')
    def test_cancelled_return_goes_back_to_landing_route(self):
        tx = self._create_transaction(flow='redirect', landing_route='/my/invoices/42')
        url = self._build_url(GlobalCardsController._return_url)
        with (
            patch(SEND_API_REQUEST, return_value=self._status_response('prepare')),
            patch(RECORD),
        ):
            response = self.opener.get(
                url, params=self._return_params(tx, 'cancel'), allow_redirects=False, timeout=10,
            )
        self.assertTrue(response.headers['Location'].endswith('/my/invoices/42'))
        self.assertEqual(tx.state, 'draft')

    @mute_logger('odoo.addons.payment_globalcards.controllers.main')
    def test_return_after_callback_does_not_ask_the_status_again(self):
        tx = self._create_transaction(flow='redirect', state='done')
        url = self._build_url(GlobalCardsController._return_url)
        with patch(SEND_API_REQUEST) as api:
            self._make_http_get_request(url, params=self._return_params(tx))
        api.assert_not_called()
