from urllib.parse import urlsplit

from odoo import api, fields, models
from odoo.exceptions import ValidationError
from odoo.tools.urls import urljoin

from odoo.addons.payment import utils as payment_utils
from odoo.addons.payment.const import REPORT_REASONS_MAPPING
from odoo.addons.payment.logging import get_payment_logger
from odoo.addons.payment_globalcards import const
from odoo.addons.payment_globalcards import utils as globalcards_utils
from odoo.addons.payment_globalcards.controllers.main import GlobalCardsController

_logger = get_payment_logger(__name__)


class PaymentProvider(models.Model):
    _inherit = 'payment.provider'

    code = fields.Selection(
        selection_add=[(const.PROVIDER_CODE, const.PROVIDER_LABEL)],
        ondelete={const.PROVIDER_CODE: 'set default'},
    )
    globalcards_checkout_url = fields.Char(
        string="GlobalCards Checkout URL",
        help="The checkout URL GlobalCards gave you, starting with https://.",
        required_if_provider=const.PROVIDER_CODE,
    )
    globalcards_merchant_key = fields.Char(
        string="GlobalCards Merchant Key",
        help="The merchant key used when the provider is live.",
    )
    globalcards_test_merchant_key = fields.Char(
        string="GlobalCards Test Merchant Key",
        help="The merchant key used while the provider is not live.",
    )
    globalcards_password = fields.Char(
        string="GlobalCards Password",
        required_if_provider=const.PROVIDER_CODE,
        groups='base.group_system',
    )
    globalcards_hash_algorithm = fields.Selection(
        string="GlobalCards Hash Algorithm",
        help="The algorithm set for your merchant account on GlobalCards.",
        selection=const.HASH_ALGORITHMS,
        default=const.DEFAULT_HASH_ALGORITHM,
        required_if_provider=const.PROVIDER_CODE,
    )
    globalcards_callback_url = fields.Char(
        string="GlobalCards Callback URL",
        help="The address GlobalCards sends payment results to.",
        compute='_compute_globalcards_callback_url',
    )

    # === COMPUTE METHODS === #

    @api.depends('code')
    def _compute_globalcards_callback_url(self):
        for provider in self:
            provider.globalcards_callback_url = (
                urljoin(provider.get_base_url(), GlobalCardsController._webhook_url)
                if provider.code == const.PROVIDER_CODE else False
            )

    def _compute_feature_support_fields(self):
        """ Override of `payment` to enable refunds and manual capture. """
        super()._compute_feature_support_fields()
        self.filtered(lambda p: p.code == const.PROVIDER_CODE).update({
            'support_manual_capture': 'full_only',
            'support_refund': 'partial',
        })

    # === CONSTRAINT METHODS === #

    @api.constrains('globalcards_checkout_url')
    def _check_globalcards_checkout_url_is_https(self):
        """ Require an https:// checkout URL with a host: the status result is protected only by
        TLS.
        """
        for provider in self.filtered(lambda p: p.code == const.PROVIDER_CODE):
            url = (provider.globalcards_checkout_url or '').strip()
            try:
                host = urlsplit(url).hostname
            except ValueError:
                host = None
            if url and (not url.lower().startswith('https://') or not host):
                raise ValidationError(self.env._(
                    "%s: The Checkout URL must start with https://.", provider.name,
                ))

    def _check_required_if_provider(self):
        """ Override of `payment` to require the live merchant key of live providers, credentials
        that are more than spaces, and to name the fields as the provider form shows them.

        The test merchant key is not required: a new provider is in test mode before it has any
        credentials.
        """
        for provider in self.filtered(lambda p: p.code == const.PROVIDER_CODE and p.state == 'enabled'):
            required = {
                'globalcards_checkout_url',
                'globalcards_password',
                'globalcards_hash_algorithm',
                'globalcards_merchant_key',
            }
            missing = [
                name for name in self._fields
                if name in required and not (provider[name] or '').strip()
            ]
            if missing:
                labels = [self._globalcards_form_label(name) for name in missing]
                raise ValidationError(self.env._(
                    "%(provider)s: The following fields must be filled: %(fields)s",
                    provider=provider.name, fields=", ".join(labels),
                ))
        super()._check_required_if_provider()

    def _globalcards_form_label(self, field_name):
        """ Return the label the provider form shows: the model label without the code label.

        :param str field_name: The name of a field of this module.
        :return: The label, e.g. "Checkout URL" for "GlobalCards Checkout URL".
        :rtype: str
        """
        description = self.env['ir.model.fields']._get(self._name, field_name).field_description
        return description.removeprefix(f"{const.PROVIDER_LABEL} ")

    # === CRUD METHODS === #

    def write(self, vals):
        """ Override of `payment` to name the accounting payment method after a renamed provider.

        Payment receipts print the accounting payment method, which Odoo names after the code
        label; the provider's journal payment method lines get the name as core names them.
        """
        result = super().write(vals)
        if 'name' in vals:
            self.filtered(lambda p: p.code == const.PROVIDER_CODE)._globalcards_name_payment_method()
        return result

    def _update_field_translations(self, field_name, translations, digest=None, source_lang=''):
        """ Override of `base` to follow a name saved with the language button, which bypasses
        `write`. """
        result = super()._update_field_translations(
            field_name, translations, digest=digest, source_lang=source_lang,
        )
        if field_name == 'name':
            self.filtered(lambda p: p.code == const.PROVIDER_CODE)._globalcards_name_payment_method()
        return result

    def _globalcards_name_payment_method(self):
        """ Give the accounting payment method of the code the provider's name in every installed
        language, and the providers' journal payment method lines their names.

        The accounting payment method is one per code for the whole database: with several
        providers the last one wins. The journal lines know their provider only with
        `account_payment`.

        :return: None
        """
        method_lines = self.env.get('account.payment.method.line')
        if not self or method_lines is None or 'payment_provider_id' not in method_lines._fields:
            return
        method = self.env['account.payment.method'].sudo().search(
            [('code', '=', const.PROVIDER_CODE)], limit=1,
        )
        last = self[-1]
        method.update_field_translations('name', {
            lang: last.with_context(lang=lang).name
            for lang, _label in self.env['res.lang'].get_installed()
        })
        for provider in self:
            method_lines.sudo().search([
                ('payment_provider_id', '=', provider.id),
            ]).name = provider.name

    def _get_default_payment_method_codes(self):
        """ Override of `payment` to return the default payment method codes. """
        self.ensure_one()
        if self.code != const.PROVIDER_CODE:
            return super()._get_default_payment_method_codes()
        return const.DEFAULT_PAYMENT_METHOD_CODES

    # === BUSINESS METHODS === #

    @api.model
    def _get_compatible_providers(self, *args, is_validation=False, report=None, **kwargs):
        """ Override of `payment` to hide the provider for validation operations: the platform
        refuses a plain purchase of a zero amount.
        """
        providers = super()._get_compatible_providers(
            *args, is_validation=is_validation, report=report, **kwargs,
        )
        if is_validation:
            unfiltered_providers = providers
            providers = providers.filtered(lambda p: p.code != const.PROVIDER_CODE)
            payment_utils.add_to_report(
                report,
                unfiltered_providers - providers,
                available=False,
                reason=REPORT_REASONS_MAPPING['validation_not_supported'],
            )
        return providers

    def _globalcards_get_merchant_key(self):
        """ Return the merchant key of the provider's mode: the test key while not live.

        Note: self.ensure_one()

        :return: The live merchant key when live, the test merchant key otherwise.
        :rtype: str
        """
        self.ensure_one()
        return self.globalcards_merchant_key if self.state == 'enabled' else self.globalcards_test_merchant_key

    def _globalcards_calculate_hash(self, values, ascii_only=False):
        """ Return the platform hash of the values with the provider's password and algorithm.

        A provider whose algorithm was cleared still needs a hash for a late callback, so it falls
        back to the default algorithm.

        Note: self.ensure_one()

        :param list values: The string values to sign, in the platform's order.
        :param bool ascii_only: Whether only the ASCII letters are upper-cased (callbacks).
        :return: The hexadecimal hash.
        :rtype: str
        """
        self.ensure_one()
        algorithm = self.globalcards_hash_algorithm
        if not algorithm:
            _logger.warning(
                "No hash algorithm is set on the provider %s; %s is used.",
                self.id, const.DEFAULT_HASH_ALGORITHM,
            )
            algorithm = const.DEFAULT_HASH_ALGORITHM
        return globalcards_utils.calculate_hash(
            values, self.globalcards_password, algorithm, ascii_only=ascii_only,
        )

    def _globalcards_signed_payload(self, signed_values, **values):
        """ Return a request body with the merchant key and the hash of the signed values.

        :param list signed_values: The values the hash covers, in the platform's order.
        :param dict values: The other parameters of the request.
        :return: The request body.
        :rtype: dict
        """
        self.ensure_one()
        return {
            'merchant_key': self._globalcards_get_merchant_key(),
            **values,
            'hash': self._globalcards_calculate_hash(signed_values),
        }

    # === REQUEST HELPERS === #

    def _build_request_url(self, endpoint, **kwargs):
        """ Override of `payment` to build the request URL from the Checkout URL. """
        if self.code != const.PROVIDER_CODE:
            return super()._build_request_url(endpoint, **kwargs)
        checkout_url = (self.globalcards_checkout_url or '').strip()
        if not checkout_url:
            _logger.warning("No Checkout URL is set on the provider %s.", self.id)
            raise ValidationError(self.env._("Could not establish the connection to the API."))
        return urljoin(checkout_url, f'api/v1/{endpoint}')

    def _build_request_headers(self, *args, **kwargs):
        """ Override of `payment` to build the request headers. """
        if self.code != const.PROVIDER_CODE:
            return super()._build_request_headers(*args, **kwargs)
        return {'Accept': 'application/json'}

    def _log_request(self, method, url, payload, *, reference=None):
        """ Override of `payment` to leave the merchant key and the hash out of the logs. """
        if self.code != const.PROVIDER_CODE:
            return super()._log_request(method, url, payload, reference=reference)
        return super()._log_request(method, url, None, reference=reference)

    def _log_response(self, response, *, reference=None):
        """ Override of `payment` to log the outcome without the payer data of status results. """
        if self.code != const.PROVIDER_CODE:
            return super()._log_response(response, reference=reference)
        try:
            content = response.json()
        except ValueError:
            content = None
        safe_content = {
            key: content[key]
            for key in ('payment_id', 'status', 'trans_status', 'result', 'reason', 'error_message')
            if isinstance(content, dict) and key in content
        }
        log = _logger.info if response.ok else _logger.warning
        log(
            "Received HTTP %s from %s for %s: %s",
            response.status_code, response.url, reference or f"provider {self.id}", safe_content,
        )
        return None

    def _parse_response_error(self, response):
        """ Override of `payment` to join the platform's error messages. """
        if self.code != const.PROVIDER_CODE:
            return super()._parse_response_error(response)
        return globalcards_utils.format_api_error(response.json()) or self.env._(
            "The API answered with the HTTP status %s.", response.status_code,
        )

    def _parse_response_content(self, response, **kwargs):
        """ Override of `payment` to refuse anything but a JSON object. """
        if self.code != const.PROVIDER_CODE:
            return super()._parse_response_content(response, **kwargs)
        try:
            content = response.json()
        except ValueError:
            content = None
        if not isinstance(content, dict):
            raise ValidationError(self.env._("The API returned an invalid response."))
        return content
