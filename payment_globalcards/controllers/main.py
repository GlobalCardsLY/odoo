import hmac
import logging
import pprint

from werkzeug.exceptions import Forbidden, ServiceUnavailable

from odoo import http
from odoo.exceptions import ValidationError
from odoo.http import request

from odoo.addons.payment import utils as payment_utils
from odoo.addons.payment_globalcards import const
from odoo.addons.payment_globalcards import utils as globalcards_utils

_logger = logging.getLogger(__name__)


class GlobalCardsController(http.Controller):
    _return_url = '/payment/globalcards/return'
    _webhook_url = '/payment/globalcards/webhook'

    @http.route(_webhook_url, type='http', auth='public', methods=['POST'], csrf=False)
    def globalcards_webhook(self, **data):
        """ Process a platform callback: check its hash, then record the platform's status.

        The callback hash does not cover the status fields, and the same hash reaches the customer's
        browser on the return URL, so the callback only says which payment changed: the status
        comes from a signed status request. The callback's `type` and `status` only route it to a
        capture or refund and confirm a partial refund.

        :param dict data: The callback data (form-urlencoded).
        :return: An empty string to acknowledge the callback.
        :rtype: str
        :raise Forbidden: If the hash is missing or invalid.
        :raise ServiceUnavailable: If the status could not be obtained, so the platform retries.
        """
        _logger.info(
            "Notification received from the platform with data:\n%s",
            pprint.pformat(globalcards_utils.callback_log_fields(data)),
        )
        tx_sudo = request.env['payment.transaction'].sudo()._get_tx_from_notification_data(
            const.PROVIDER_CODE,
            {'reference': data.get('order_number'), 'event_type': data.get('type')},
        )
        if len(tx_sudo) != 1:
            return ''

        source_tx_sudo = tx_sudo.source_transaction_id or tx_sudo
        self._verify_notification_hash(data, source_tx_sudo)
        try:
            status_data = source_tx_sudo._globalcards_fetch_status(payment_id=data.get('id'))
        except ValidationError as error:
            _logger.warning(
                "Unable to obtain the status of transaction %s: %s",
                source_tx_sudo.reference, error,
            )
            raise ServiceUnavailable() from None

        tx_sudo._handle_notification_data(const.PROVIDER_CODE, {
            **status_data,
            'event_type': data.get('type'),
            'event_status': data.get('status'),
            'reason': status_data.get('reason') or data.get('reason'),
            'brand': data.get('brand'),
        })
        return ''

    @http.route(
        _return_url,
        type='http',
        auth='public',
        methods=['GET', 'POST'],
        csrf=False,
        save_session=False,
    )
    def globalcards_return(self, ref=None, outcome=None, access_token=None, **data):
        """ Process the customer's return from the hosted checkout.

        The route accepts a POST return and is flagged with `save_session=False`, so that a return
        posted from the checkout does not give the customer a new session when the browser drops
        the session cookie on the cross-site request.

        Only a return signed with the transaction's access token triggers a status request, and
        only while the transaction is still open: a callback usually settles it first. A
        customer who left the checkout without paying goes back to the transaction's landing route
        (for an invoice, its portal page, where Pay Now is still offered); any other return goes to
        Odoo's payment status page.

        :param str ref: The transaction reference.
        :param str outcome: 'success' or 'cancel', set by the URL the platform used.
        :param str access_token: The token that signs the reference and the amount.
        :return: A redirect to the landing route (cancelled checkout) or to the status page.
        """
        _logger.info(
            "Customer returned from the platform for %s (%s) with data:\n%s",
            ref, outcome, pprint.pformat(globalcards_utils.callback_log_fields(data)),
        )
        tx_sudo = request.env['payment.transaction'].sudo()
        if ref:
            tx_sudo = tx_sudo.search([
                ('provider_code', '=', const.PROVIDER_CODE),
                ('reference', '=', ref),
                ('source_transaction_id', '=', False),
            ], limit=1)
        if tx_sudo and self._is_valid_access_token(access_token, tx_sudo):
            if tx_sudo.state in const.OPEN_TX_STATES:
                try:
                    tx_sudo._handle_notification_data(
                        const.PROVIDER_CODE, tx_sudo._globalcards_fetch_status(),
                    )
                except ValidationError as error:
                    _logger.warning(
                        "Unable to obtain the status of transaction %s: %s",
                        tx_sudo.reference, error,
                    )
            if tx_sudo.state == 'draft':
                if outcome == 'success':
                    tx_sudo._set_pending()
                elif outcome == 'cancel' and tx_sudo.landing_route:
                    return request.redirect(tx_sudo.landing_route)
        return request.redirect('/payment/status')

    @staticmethod
    def _is_valid_access_token(access_token, tx_sudo):
        """ Return whether the access token signs the transaction's reference and amount.

        A non-ASCII token is refused before `consteq`, which would raise on it.
        """
        return bool(
            access_token
            and access_token.isascii()
            and payment_utils.check_access_token(access_token, tx_sudo.reference, tx_sudo.amount),
        )

    @staticmethod
    def _verify_notification_hash(notification_data, tx_sudo):
        """ Check that the callback hash matches the one computed from its data.

        The hashes are compared as bytes, so that a non-ASCII hash is refused instead of raising.

        :param dict notification_data: The callback data.
        :param recordset tx_sudo: The sudoed payment transaction referenced by the callback.
        :return: None
        :raise Forbidden: If the hash is missing or does not match.
        """
        received_hash = notification_data.get('hash')
        if not received_hash:
            _logger.warning("Received notification with missing hash.")
            raise Forbidden()

        expected_hash = tx_sudo.provider_id._globalcards_calculate_hash([
            notification_data.get('id', ''),
            notification_data.get('order_number', ''),
            notification_data.get('order_amount', ''),
            notification_data.get('order_currency', ''),
            notification_data.get('order_description', ''),
        ], ascii_only=True)
        if not hmac.compare_digest(received_hash.encode(), expected_hash.encode()):
            _logger.warning("Received notification with invalid hash.")
            raise Forbidden()
