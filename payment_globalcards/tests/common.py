from odoo.addons.payment.tests.common import PaymentCommon

SEND_API_REQUEST = (
    'odoo.addons.payment_globalcards.models.payment_provider.PaymentProvider'
    '._globalcards_send_api_request'
)
RECORD = (
    'odoo.addons.payment.models.payment_transaction.PaymentTransaction'
    '._handle_notification_data'
)


class GlobalCardsCommon(PaymentCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        cls.globalcards = cls._prepare_provider(
            'globalcards',
            update_values={
                'globalcards_checkout_url': 'https://checkout.example.com',
                'globalcards_merchant_key': 'live-merchant-key',
                'globalcards_test_merchant_key': 'test-merchant-key',
                'globalcards_password': 'm3rch4ntP4ss',
            },
        )
        cls.provider = cls.globalcards
        cls.payment_id = '50a1361a-7c2e-11f1-b8d4-0242ac120002'

    def _status_response(self, status, amount=None, reference=None, **extra):
        return {
            'payment_id': self.payment_id,
            'date': '2026-12-11 10:00:00',
            'status': status,
            'order': {
                'number': reference or self.reference,
                'amount': amount or f'{self.amount:.2f}',
                'currency': self.currency.name,
                'description': f'Payment {reference or self.reference}',
            },
            'customer': {'name': 'Norbert Buyer', 'email': 'norbert.buyer@example.com'},
            **extra,
        }

    def _status_data(self, status, **kwargs):
        response = self._status_response(status, **kwargs)
        return {
            'reference': response['order']['number'],
            'payment_id': response['payment_id'],
            'amount': response['order']['amount'],
            'currency': response['order']['currency'],
            'order_status': status,
            'reason': None,
            'transactions': [],
        }

    def _apply(self, tx, payment_data):
        tx._process_notification_data(payment_data)
