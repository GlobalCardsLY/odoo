from urllib.parse import parse_qsl, urlencode, urlsplit

from odoo import api, models
from odoo.exceptions import ValidationError
from odoo.tools.urls import urljoin

from odoo.addons.payment import utils as payment_utils
from odoo.addons.payment.logging import get_payment_logger
from odoo.addons.payment_globalcards import const
from odoo.addons.payment_globalcards import utils as globalcards_utils
from odoo.addons.payment_globalcards.controllers.main import GlobalCardsController

_logger = get_payment_logger(__name__)


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    @api.model
    def _compute_reference(self, provider_code, prefix=None, separator='-', **kwargs):
        """ Override of `payment` to build references the platform can use as order numbers.

        The platform's status request refuses an order number with characters such as `/`, which
        invoice names contain, so the prefix keeps only [A-Za-z0-9_-]. The platform answers status
        requests with the newest payment of the merchant for an order number, so the prefix is
        singularized with the current datetime to stay unique across databases that share a
        merchant.

        :param str provider_code: The code of the provider handling the transaction.
        :param str prefix: The custom prefix used to compute the full reference.
        :param str separator: The custom separator used to separate the prefix from the suffix.
        :return: The unique reference for the transaction.
        :rtype: str
        """
        if provider_code == const.PROVIDER_CODE:
            separator = '-'
            if not prefix:
                prefix = self.sudo()._compute_reference_prefix(separator, **kwargs)
            prefix = payment_utils.singularize_reference_prefix(
                prefix=globalcards_utils.sanitize_reference_prefix(prefix or 'tx'),
                separator=separator,
                max_length=const.REFERENCE_PREFIX_MAX_LENGTH,
            )
        return super()._compute_reference(
            provider_code, prefix=prefix, separator=separator, **kwargs,
        )

    # === PAYMENT SESSION === #

    def _globalcards_get_return_url(self, outcome):
        """ Return the signed URL the platform sends the customer back to.

        Note: self.ensure_one()

        :param str outcome: 'success' or 'cancel'.
        :return: The return URL with the reference, the outcome and an access token.
        :rtype: str
        """
        self.ensure_one()
        query = urlencode({
            'ref': self.reference,
            'outcome': outcome,
            'access_token': payment_utils.generate_access_token(
                self.reference, self.amount, env=self.env,
            ),
        })
        return_url = urljoin(self.provider_id.get_base_url(), GlobalCardsController._return_url)
        return f'{return_url}?{query}'

    def _globalcards_prepare_session_payload(self):
        """ Return the payload of the session request; it carries no customer data.

        Note: self.ensure_one()

        :return: The request payload.
        :rtype: dict
        """
        self.ensure_one()
        provider = self.provider_id
        amount = globalcards_utils.format_amount(self.amount, self.currency_id)
        currency = self.currency_id.name
        description = f'Payment {self.reference}'
        payload = provider._globalcards_signed_payload(
            [self.reference, amount, currency, description],
            operation='purchase',
            order={
                'number': self.reference,
                'amount': amount,
                'currency': currency,
                'description': description,
            },
            success_url=self._globalcards_get_return_url('success'),
            cancel_url=self._globalcards_get_return_url('cancel'),
            expiry_url=self._globalcards_get_return_url('cancel'),
            callback_url=provider.globalcards_callback_url,
        )
        if provider.capture_manually:
            payload['auth'] = 'Y'
        return payload

    def _get_specific_rendering_values(self, processing_values):
        """ Override of `payment` to create the platform session and redirect to its checkout.

        Note: self.ensure_one() from `_get_processing_values`

        :param dict processing_values: The generic and specific processing values of the
                                       transaction.
        :return: The dict of provider-specific rendering values.
        :rtype: dict
        :raise ValidationError: If the platform refuses the session.
        """
        res = super()._get_specific_rendering_values(processing_values)
        if self.provider_code != const.PROVIDER_CODE:
            return res

        try:
            session_data = self._send_api_request(
                'POST', const.SESSION_ENDPOINT, json=self._globalcards_prepare_session_payload(),
            )
        except ValidationError as error:
            raise self._globalcards_session_error(error.args[0]) from error
        redirect_url = session_data.get('redirect_url')
        if not redirect_url:
            raise self._globalcards_session_error(self.env._("The API returned no redirect URL."))
        return {
            'api_url': redirect_url,
            'url_params': dict(parse_qsl(urlsplit(redirect_url).query)),
        }

    def _globalcards_session_error(self, details):
        """ Return the error shown to the payer when the platform refuses the session.

        The payer sees the name the merchant gave the provider, as on the payment form.
        """
        return ValidationError(self.env._(
            "%(provider)s: The payment could not be started. %(details)s",
            provider=self.provider_id.name,
            details=details,
        ))

    # === STATUS === #

    def _globalcards_fetch_status(self, payment_id=None):
        """ Request the platform's status of the payment and return it as payment data.

        The answer of this signed request is the only payment status the module applies: the
        callback and return hashes do not cover the status.

        Note: self.ensure_one()

        :param str payment_id: The platform payment to look up; the reference is used if omitted.
        :return: The payment data, with the transactions history when the platform sends it.
        :rtype: dict
        :raise ValidationError: If the request fails or the answer has no status or order.
        """
        self.ensure_one()
        lookup = {'payment_id': payment_id} if payment_id else {'order_id': self.reference}
        status_data = self._send_api_request(
            'POST',
            const.STATUS_ENDPOINT,
            json=self.provider_id._globalcards_signed_payload(list(lookup.values()), **lookup),
        )
        order_data = status_data.get('order')
        if not status_data.get('status') or not isinstance(order_data, dict):
            raise ValidationError(self.env._("The API returned an invalid status."))
        return {
            'reference': order_data.get('number'),
            'payment_id': status_data.get('payment_id'),
            'amount': order_data.get('amount'),
            'currency': order_data.get('currency'),
            'order_status': status_data.get('status'),
            'reason': status_data.get('reason'),
            'transactions': status_data.get('transactions') or [],
        }

    # === CAPTURE, VOID AND REFUND === #

    def _send_capture_request(self):
        """ Override of `payment` to capture an authorized payment. """
        if self.provider_code != const.PROVIDER_CODE:
            super()._send_capture_request()
            return

        source_tx = self.source_transaction_id
        amount = globalcards_utils.format_amount(self.amount, self.currency_id)
        response = self._send_api_request(
            'POST',
            const.CAPTURE_ENDPOINT,
            json=self.provider_id._globalcards_signed_payload(
                [source_tx.provider_reference, amount],
                payment_id=source_tx.provider_reference,
                amount=amount,
            ),
        )
        self._process(const.PROVIDER_CODE, {
            'reference': source_tx.reference,
            'payment_id': response.get('payment_id'),
            'order_status': response.get('status'),
            'event_type': 'capture',
            'event_status': (response.get('trans_status') or '').lower(),
            'reason': response.get('reason'),
        })

    def _send_void_request(self):
        """ Override of `payment` to release an authorized payment.

        The platform's void cancels only a settled payment of the same day; an authorization that
        was not captured is released with a refund of its full amount.
        """
        if self.provider_code != const.PROVIDER_CODE:
            super()._send_void_request()
            return
        self._globalcards_request_refund(self.amount)

    def _send_refund_request(self):
        """ Override of `payment` to refund a settled payment. """
        if self.provider_code != const.PROVIDER_CODE:
            super()._send_refund_request()
            return
        self._globalcards_request_refund(-self.amount)

    def _globalcards_request_refund(self, amount):
        """ Send a refund request for the source payment and record that it is in progress.

        The outcome arrives later in a `refund` callback.

        Note: self.ensure_one()

        :param float amount: The positive amount to refund.
        :raise ValidationError: If the request fails.
        """
        self.ensure_one()
        source_tx = self.source_transaction_id
        formatted_amount = globalcards_utils.format_amount(amount, self.currency_id)
        response = self._send_api_request(
            'POST',
            const.REFUND_ENDPOINT,
            json=self.provider_id._globalcards_signed_payload(
                [source_tx.provider_reference, formatted_amount],
                payment_id=source_tx.provider_reference,
                amount=formatted_amount,
            ),
        )
        self._process(const.PROVIDER_CODE, {
            'reference': source_tx.reference,
            'payment_id': response.get('payment_id'),
            'event_type': 'refund',
            'event_status': 'waiting' if response.get('result') == 'accepted' else 'fail',
            'reason': response.get('reason'),
        })

    # === PROCESSING === #

    @api.model
    def _extract_reference(self, provider_code, payment_data):
        """ Override of `payment` to extract the reference from the payment data. """
        if provider_code != const.PROVIDER_CODE:
            return super()._extract_reference(provider_code, payment_data)
        return payment_data.get('reference')

    @api.model
    def _search_by_reference(self, provider_code, payment_data):
        """ Override of `payment` to route capture and refund events to their child transaction.

        Every callback of a payment carries the payment's order number, including the callbacks
        of its captures and refunds.
        """
        tx = super()._search_by_reference(provider_code, payment_data)
        if provider_code != const.PROVIDER_CODE or len(tx) != 1 or tx.source_transaction_id:
            return tx

        event_type = payment_data.get('event_type')
        open_children = tx.child_transaction_ids.filtered(
            lambda child: child.state in const.OPEN_TX_STATES,
        ).sorted('id')
        if event_type == 'refund':
            refunds = open_children.filtered(lambda child: child.operation == 'refund')
            return (refunds or open_children)[-1:] or tx
        if event_type == 'capture':
            return open_children.filtered(lambda child: child.operation != 'refund')[-1:] or tx
        return tx

    def _apply_updates(self, payment_data):
        """ Override of `payment` to update the transaction from the platform's status. """
        if self.provider_code != const.PROVIDER_CODE:
            super()._apply_updates(payment_data)
            return

        source_tx = self.source_transaction_id or self
        if payment_data.get('reference') != source_tx.reference:
            _logger.warning(
                "Ignored a status of order %s for transaction %s.",
                payment_data.get('reference'), source_tx.reference,
            )
            return

        order_status = payment_data.get('order_status')
        event_type = payment_data.get('event_type')
        event_status = payment_data.get('event_status')
        reason = payment_data.get('reason') or ''

        if self.operation == 'refund':
            self._globalcards_apply_refund_updates(payment_data, order_status, event_status, reason)
        elif self.source_transaction_id:
            self._globalcards_apply_child_updates(order_status, event_status, reason)
        elif event_type in const.PAYMENT_EVENT_TYPES:
            self._globalcards_apply_payment_updates(payment_data, order_status, reason)
        else:
            _logger.info(
                "Ignored the %s event of transaction %s (status %s).",
                event_type, self.reference, order_status,
            )

    def _globalcards_apply_payment_updates(self, payment_data, order_status, reason):
        """ Update the payment itself from the platform's order status. """
        is_final = self.state in ('authorized', 'done')
        if payment_data.get('payment_id') and not is_final:
            self.provider_reference = payment_data['payment_id']
        payment_method = self.env['payment.method']._get_from_code(
            (payment_data.get('brand') or '').lower(), mapping=const.PAYMENT_METHODS_MAPPING,
        )
        if payment_method and not is_final:
            self.payment_method_id = payment_method

        mapping = const.ORDER_STATUS_MAPPING
        if order_status in mapping['pending']:
            self._set_pending()
        elif order_status in mapping['authorized']:
            if self.provider_id.capture_manually:
                self._set_authorized()
            else:
                self._set_pending()
        elif order_status in mapping['done']:
            self._set_done()
        elif order_status in mapping['cancel']:
            self._set_canceled(state_message=reason or None)
        elif order_status in mapping['error']:
            self._set_error(
                self.env._("Payment declined: %s", reason) if reason
                else self.env._("Payment declined."),
            )
        else:
            _logger.info("Ignored the status %s of transaction %s.", order_status, self.reference)

    def _globalcards_apply_refund_updates(self, payment_data, order_status, event_status, reason):
        """ Update a refund transaction.

        The order status of a partially refunded payment stays `settled`, so a partial refund is
        confirmed by the `success` status of its callback. A failure is only applied when the
        transactions history of the status shows it: the callback status is not signed, and a
        forged failure could lead the merchant to refund twice.
        """
        if order_status in const.REFUND_CONFIRMED_ORDER_STATUSES or (
            event_status == 'success' and order_status == 'settled'
        ):
            self._set_done()
        elif event_status in const.FAILED_EVENT_STATUSES and self._globalcards_has_failed_refund(
            payment_data.get('transactions') or [],
        ):
            self._set_error(reason or self.env._("The refund was declined."))
        else:
            if event_status in const.FAILED_EVENT_STATUSES:
                _logger.warning(
                    "Refund %s was reported as %s without confirmation in the transactions"
                    " history; check it in the GlobalCards admin panel.",
                    self.reference, event_status,
                )
            self._set_pending()

    def _globalcards_has_failed_refund(self, history):
        """ Return whether the payment history has a failed refund of this transaction's amount. """
        return any(
            item.get('type') == 'refund'
            and item.get('status') in const.FAILED_EVENT_STATUSES
            and self.currency_id.compare_amounts(float(item.get('amount') or 0), -self.amount) == 0
            for item in history
        )

    def _globalcards_apply_child_updates(self, order_status, event_status, reason):
        """ Update a capture or void transaction of an authorized payment. """
        if order_status == 'settled':
            self._set_done()
        elif order_status in ('reversal', 'void'):
            self._set_canceled()
        elif event_status in const.FAILED_EVENT_STATUSES:
            self._set_error(reason or self.env._("The request was declined."))
        else:
            self._set_pending()

    def _extract_amount_data(self, payment_data):
        """ Override of `payment` to extract the amount and currency from the payment data.

        Captures and refunds are skipped: their payment data carry the amount of the payment.
        """
        if self.provider_code != const.PROVIDER_CODE:
            return super()._extract_amount_data(payment_data)
        if self.source_transaction_id or self.operation == 'refund':
            return None
        try:
            amount = float(payment_data.get('amount'))
        except (TypeError, ValueError):
            amount = None
        return {'amount': amount, 'currency_code': payment_data.get('currency')}
