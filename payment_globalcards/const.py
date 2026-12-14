PROVIDER_CODE = 'globalcards'
PROVIDER_LABEL = "GlobalCards"

HASH_ALGORITHMS = [('md5', "MD5"), ('sha256', "SHA256")]
DEFAULT_HASH_ALGORITHM = 'md5'

DEFAULT_PAYMENT_METHOD_CODES = {
    'globalcards',
    'globalcards_visa',
    'globalcards_mastercard',
    'globalcards_mada',
}

PAYMENT_METHODS_MAPPING = {
    'globalcards_visa': 'visa',
    'globalcards_mastercard': 'mastercard',
    'globalcards_mada': 'mada',
    'globalcards': 'card',
}

SESSION_ENDPOINT = 'session'
STATUS_ENDPOINT = 'payment/status'
CAPTURE_ENDPOINT = 'payment/capture'
REFUND_ENDPOINT = 'payment/refund'

API_TIMEOUT = 10

ORDER_STATUS_MAPPING = {
    'pending': ('prepare', '3ds', 'redirect'),
    'authorized': ('pending',),
    'done': ('settled',),
    'cancel': ('void', 'reversal'),
    'error': ('decline',),
}

PAYMENT_EVENT_TYPES = {'sale', 'capture', '3ds', 'redirect', 'init', None}

REFUND_CONFIRMED_ORDER_STATUSES = {'refund', 'reversal'}

FAILED_EVENT_STATUSES = {'fail', 'cancelled'}

OPEN_TX_STATES = ('draft', 'pending')

REFERENCE_PREFIX_MAX_LENGTH = 200
