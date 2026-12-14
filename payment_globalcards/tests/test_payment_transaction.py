from unittest.mock import patch

from odoo.exceptions import ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.payment_globalcards.tests.common import (
    RECORD,
    SEND_API_REQUEST,
    GlobalCardsCommon,
)


@tagged('post_install', '-at_install')
class TestPaymentTransaction(GlobalCardsCommon):
    def test_reference_keeps_only_characters_the_status_lookup_accepts(self):
        reference = self.env['payment.transaction']._compute_reference(
            'globalcards', prefix='INV/2026/00012',
        )
        self.assertRegex(reference, r'^INV-2026-00012-\d{14}$')

    def test_session_payload_is_signed_and_carries_no_customer_data(self):
        tx = self._create_transaction(flow='redirect')
        payload = tx._globalcards_prepare_session_payload()

        self.assertEqual(payload['merchant_key'], 'test-merchant-key')
        self.assertEqual(payload['order']['amount'], '1111.11')
        self.assertEqual(payload['order']['description'], f'Payment {self.reference}')
        self.assertEqual(
            payload['hash'],
            self.provider._globalcards_calculate_hash(
                [self.reference, '1111.11', 'EUR', f'Payment {self.reference}'],
            ),
        )
        self.assertIn('outcome=success', payload['success_url'])
        self.assertIn('access_token=', payload['success_url'])
        self.assertIn('outcome=cancel', payload['cancel_url'])
        self.assertEqual(payload['expiry_url'], payload['cancel_url'])
        self.assertTrue(payload['callback_url'].endswith('/payment/globalcards/webhook'))
        self.assertNotIn('customer', payload)
        self.assertNotIn('billing_address', payload)
        self.assertNotIn('auth', payload)

    def test_live_provider_uses_live_merchant_key(self):
        self.provider.state = 'enabled'
        tx = self._create_transaction(flow='redirect')
        self.assertEqual(
            tx._globalcards_prepare_session_payload()['merchant_key'], 'live-merchant-key',
        )

    def test_live_provider_requires_live_merchant_key(self):
        with self.assertRaises(ValidationError):
            self.provider.write({'state': 'enabled', 'globalcards_merchant_key': '  '})

    def test_checkout_url_must_be_https(self):
        with self.assertRaises(ValidationError):
            self.provider.globalcards_checkout_url = 'http://checkout.example.com'

    def test_manual_capture_requests_authorization_only(self):
        self.provider.capture_manually = True
        tx = self._create_transaction(flow='redirect')
        self.assertEqual(tx._globalcards_prepare_session_payload()['auth'], 'Y')

    def test_three_decimal_currency_amount(self):
        lyd = self._prepare_currency('LYD')
        tx = self._create_transaction(flow='redirect', amount=12.5, currency_id=lyd.id)
        self.assertEqual(tx._globalcards_prepare_session_payload()['order']['amount'], '12.500')

    def test_rendering_values_redirect_to_checkout(self):
        tx = self._create_transaction(flow='redirect')
        with patch(
            SEND_API_REQUEST, return_value={'redirect_url': 'https://checkout.example.com/p/abc?x=1'},
        ):
            values = tx._get_specific_rendering_values(None)
        self.assertEqual(values['url_params'], {'x': '1'})

    @mute_logger('odoo.addons.payment_globalcards.models.payment_provider')
    def test_refused_session_names_the_provider(self):
        tx = self._create_transaction(flow='redirect')
        with (
            patch(SEND_API_REQUEST, side_effect=ValidationError('Not found acceptable methods')),
            self.assertRaisesRegex(ValidationError, 'GlobalCards: The payment could not be'),
        ):
            tx._get_specific_rendering_values(None)

    def test_settled_status_confirms_payment(self):
        tx = self._create_transaction(flow='redirect')
        self._apply(tx, {**self._status_data('settled'), 'brand': 'visa'})
        self.assertEqual(tx.state, 'done')
        self.assertEqual(tx.provider_reference, self.payment_id)
        self.assertEqual(tx.payment_method_id.code, 'globalcards_visa')

    def test_pending_status_is_authorized_with_manual_capture(self):
        self.provider.capture_manually = True
        tx = self._create_transaction(flow='redirect')
        self._apply(tx, self._status_data('pending'))
        self.assertEqual(tx.state, 'authorized')

    def test_declined_status_sets_error(self):
        tx = self._create_transaction(flow='redirect')
        self._apply(tx, {**self._status_data('decline'), 'reason': 'Insufficient funds'})
        self.assertEqual(tx.state, 'error')
        self.assertEqual(tx.state_message, 'Payment declined: Insufficient funds')

    @mute_logger('odoo.addons.payment.models.payment_transaction')
    def test_amount_mismatch_sets_error(self):
        tx = self._create_transaction(flow='redirect')
        self._apply(tx, self._status_data('settled', amount='1.00'))
        self.assertEqual(tx.state, 'error')

    @mute_logger('odoo.addons.payment_globalcards.models.payment_transaction')
    def test_status_of_another_order_is_ignored(self):
        tx = self._create_transaction(flow='redirect')
        self._apply(tx, self._status_data('settled', reference='another-order'))
        self.assertEqual(tx.state, 'draft')

    def test_intermediary_status_does_not_undo_settled_payment(self):
        tx = self._create_transaction(flow='redirect')
        self._apply(tx, self._status_data('settled'))
        self._apply(tx, {**self._status_data('3ds'), 'event_type': '3ds'})
        self.assertEqual(tx.state, 'done')

    def test_refund_request_is_signed_and_pending(self):
        tx = self._create_transaction(
            flow='redirect', state='done', provider_reference=self.payment_id,
        )
        with (
            patch(SEND_API_REQUEST, return_value={'payment_id': self.payment_id, 'result': 'accepted'}) as api,
            patch(RECORD) as record,
        ):
            refund_tx = tx._send_refund_request(amount_to_refund=100)
        self.assertEqual(api.call_args.args[1], 'payment/refund')
        body = api.call_args.kwargs['json']
        self.assertEqual(body['amount'], '100.00')
        self.assertEqual(
            body['hash'], self.provider._globalcards_calculate_hash([self.payment_id, '100.00']),
        )
        self._apply(refund_tx, record.call_args.args[1])
        self.assertEqual(refund_tx.state, 'pending')

    def test_refund_callback_is_routed_to_open_refund(self):
        tx = self._create_transaction(
            flow='redirect', state='done', provider_reference=self.payment_id,
        )
        refund_tx = tx._create_child_transaction(100, is_refund=True)
        found = self.env['payment.transaction']._get_tx_from_notification_data(
            'globalcards', {'reference': self.reference, 'event_type': 'refund'},
        )
        self.assertEqual(found, refund_tx)
        self._apply(
            refund_tx,
            {**self._status_data('settled'), 'event_type': 'refund', 'event_status': 'success'},
        )
        self.assertEqual(refund_tx.state, 'done')

    @mute_logger('odoo.addons.payment_globalcards.models.payment_transaction')
    def test_unconfirmed_refund_failure_stays_pending(self):
        tx = self._create_transaction(
            flow='redirect', state='done', provider_reference=self.payment_id,
        )
        refund_tx = tx._create_child_transaction(100, is_refund=True)
        self._apply(
            refund_tx,
            {**self._status_data('settled'), 'event_type': 'refund', 'event_status': 'fail'},
        )
        self.assertEqual(refund_tx.state, 'pending')

    def test_refund_failure_confirmed_by_history_sets_error(self):
        tx = self._create_transaction(
            flow='redirect', state='done', provider_reference=self.payment_id,
        )
        refund_tx = tx._create_child_transaction(100, is_refund=True)
        self._apply(refund_tx, {
            **self._status_data('settled'),
            'transactions': [{'type': 'refund', 'status': 'fail', 'amount': '100.00'}],
            'event_type': 'refund',
            'event_status': 'fail',
        })
        self.assertEqual(refund_tx.state, 'error')

    def test_capture_settles_authorized_payment(self):
        self.provider.capture_manually = True
        tx = self._create_transaction(
            flow='redirect', state='authorized', provider_reference=self.payment_id,
        )
        with (
            patch(
                SEND_API_REQUEST,
                return_value={'payment_id': self.payment_id, 'status': 'settled', 'trans_status': 'SUCCESS'},
            ) as api,
            patch(RECORD) as record,
        ):
            child_capture_tx = tx._send_capture_request()
        self.assertFalse(child_capture_tx)
        self.assertEqual(api.call_args.args[1], 'payment/capture')
        self.assertEqual(api.call_args.kwargs['json']['amount'], '1111.11')
        self._apply(tx, record.call_args.args[1])
        self.assertEqual(tx.state, 'done')

    def test_void_releases_authorization_with_full_refund(self):
        self.provider.capture_manually = True
        tx = self._create_transaction(
            flow='redirect', state='authorized', provider_reference=self.payment_id,
        )
        with (
            patch(SEND_API_REQUEST, return_value={'payment_id': self.payment_id, 'result': 'accepted'}) as api,
            patch(RECORD) as record,
        ):
            child_void_tx = tx._send_void_request(amount_to_void=tx.amount)
        self.assertFalse(child_void_tx)
        self.assertEqual(api.call_args.args[1], 'payment/refund')
        self.assertEqual(api.call_args.kwargs['json']['amount'], '1111.11')
        self._apply(tx, record.call_args.args[1])
        self.assertEqual(tx.state, 'authorized')
        self._apply(
            tx,
            {**self._status_data('reversal'), 'event_type': 'refund', 'event_status': 'success'},
        )
        self.assertEqual(tx.state, 'cancel')

    @mute_logger('odoo.addons.payment_globalcards.models.payment_transaction')
    def test_failed_release_keeps_authorization(self):
        self.provider.capture_manually = True
        tx = self._create_transaction(
            flow='redirect', state='authorized', provider_reference=self.payment_id,
        )
        self._apply(
            tx,
            {**self._status_data('pending'), 'event_type': 'refund', 'event_status': 'fail'},
        )
        self.assertEqual(tx.state, 'authorized')
