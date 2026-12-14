import hashlib
import re
import string
from urllib.parse import urlsplit, urlunsplit

from odoo.tools.misc import hmac as hmac_tool

from odoo.addons.payment.const import CURRENCY_MINOR_UNITS

_ASCII_UPPER = str.maketrans(string.ascii_lowercase, string.ascii_uppercase)
_UNSAFE_REFERENCE_CHARACTERS = re.compile(r'[^A-Za-z0-9_-]')


def calculate_hash(values, password, algorithm, ascii_only=False):
    """ Return the platform hash of the given values.

    The platform signs with sha1(hex(md5|sha256(UPPER(values + password)))): requests are
    upper-cased with Unicode rules (mb_strtoupper), callbacks with ASCII rules only (strtoupper).

    :param list values: The string values to sign, in the platform's order.
    :param str password: The merchant password.
    :param str algorithm: 'md5' or 'sha256'.
    :param bool ascii_only: Whether only the ASCII letters are upper-cased.
    :return: The hexadecimal hash.
    :rtype: str
    """
    raw = ''.join(values) + (password or '')
    raw = raw.translate(_ASCII_UPPER) if ascii_only else raw.upper()
    digest = hashlib.new(algorithm, raw.encode('utf-8')).hexdigest()
    return hashlib.sha1(digest.encode('utf-8')).hexdigest()


def format_amount(amount, currency):
    """ Return the amount as the platform expects it for the currency.

    The platform wants the ISO 4217 number of decimals (three for LYD, KWD, BHD) and still two
    decimals for currencies without minor units.

    :param float amount: The amount to format.
    :param recordset currency: The currency of the amount, as a `res.currency` record.
    :return: The formatted amount, e.g. '10.00', '10.000' or '1000.00'.
    :rtype: str
    """
    decimals = CURRENCY_MINOR_UNITS.get(currency.name, currency.decimal_places) or 2
    return f'{amount:.{decimals}f}'


def sanitize_reference_prefix(prefix):
    """ Replace every character the platform's status lookup refuses by '-'.

    :param str prefix: The reference prefix computed by Odoo.
    :return: The prefix made of [A-Za-z0-9_-] only.
    :rtype: str
    """
    return _UNSAFE_REFERENCE_CHARACTERS.sub('-', prefix)


def format_api_error(response_data):
    """ Join the platform's error messages: the top-level one, then those of `errors`.

    :param response_data: The decoded error body, if any.
    :return: The messages separated by spaces, or an empty string.
    :rtype: str
    """
    if not isinstance(response_data, dict):
        return ''
    messages = [response_data.get('error_message')]
    errors = response_data.get('errors')
    if isinstance(errors, list):
        messages += [error.get('error_message') for error in errors if isinstance(error, dict)]
    return ' '.join(message for message in messages if isinstance(message, str) and message)


def callback_log_fields(data):
    """ Return the only fields of a callback that may be logged: no payer data or tokens.

    :param dict data: The callback data.
    :return: The order number, id, order status, status, type and reason that are present.
    :rtype: dict
    """
    keys = ('order_number', 'id', 'order_status', 'status', 'type', 'reason')
    return {key: data[key] for key in keys if key in data}


def join_url(base, path):
    """ Append a relative path to a trusted base URL, keeping the base's scheme and host.

    :param str base: The base URL, e.g. 'https://checkout.example.com/'.
    :param str path: The relative path, e.g. 'api/v1/session'.
    :return: The joined URL, e.g. 'https://checkout.example.com/api/v1/session'.
    :rtype: str
    """
    scheme, netloc, base_path, query, _fragment = urlsplit(base)
    joined_path = f"{base_path.rstrip('/')}/{path.lstrip('/')}"
    return urlunsplit((scheme, netloc, joined_path, query, ''))


def generate_access_token(env, *values):
    """ Return the access token of the values, as `payment.utils.generate_access_token` computes it
    in a request, so that `payment.utils.check_access_token` accepts it.

    Odoo 18's helper takes the environment from the HTTP request only; this one also works outside
    a request.

    :param api.Environment env: The environment to read the database secret with.
    :param list values: The values the token signs.
    :return: The access token.
    :rtype: str
    """
    token_str = '|'.join(str(value) for value in values)
    return hmac_tool(env(su=True), 'generate_access_token', token_str)
