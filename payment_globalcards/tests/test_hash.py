from odoo.tests import tagged

from odoo.addons.payment_globalcards import utils as globalcards_utils
from odoo.addons.payment_globalcards.tests.common import GlobalCardsCommon

PASSWORD = 'm3rch4ntP4ss'
PAYMENT_ID = '50a1361a-7c2e-11f1-b8d4-0242ac120002'


@tagged('post_install', '-at_install')
class TestHash(GlobalCardsCommon):
    def _hash(self, *values, ascii_only=False):
        return globalcards_utils.calculate_hash(values, PASSWORD, 'md5', ascii_only=ascii_only)

    def test_documented_request_signatures(self):
        self.assertEqual(
            self._hash('order-1234', '10.00', 'USD', 'Important gift'),
            '29478736ac36042734a48df28522e1ddb9255cf3',
        )
        self.assertEqual(self._hash(PAYMENT_ID, '10.00'), '202f45ba7913b4536f0591a9a1eeca8ffbd0c9da')
        self.assertEqual(self._hash(PAYMENT_ID), 'e505b0a63333c82df960b878530a4980c82cfc69')
        self.assertEqual(self._hash('order-1234'), '8d2d3032e471f6782aa070301d6de8aeb807f6fc')

    def test_documented_callback_signature(self):
        self.assertEqual(
            self._hash(
                PAYMENT_ID, 'order-1234', '10.00', 'USD', 'Important gift', ascii_only=True,
            ),
            '9eddb423ef8a8c2e36e8717eb5e638cdeb17d957',
        )

    def test_callback_signature_uppercases_ascii_only(self):
        self.assertNotEqual(self._hash('é', ascii_only=True), self._hash('é'))

    def test_provider_signs_with_its_password_and_algorithm(self):
        self.assertEqual(
            self.provider._globalcards_calculate_hash(['order-1234']),
            '8d2d3032e471f6782aa070301d6de8aeb807f6fc',
        )
        self.provider.globalcards_hash_algorithm = 'sha256'
        self.assertEqual(
            self.provider._globalcards_calculate_hash(['order-1234']),
            globalcards_utils.calculate_hash(['order-1234'], PASSWORD, 'sha256'),
        )
