{
    'name': "Payment Provider: GlobalCards",
    'version': '20.0.1.0.0',
    'category': 'Accounting/Payment Providers',
    'sequence': 350,
    'summary': "Accept online payments through the GlobalCards hosted checkout.",
    'description': """
Requires a GlobalCards merchant account. Customers pay on the GlobalCards hosted checkout
and enter their card details there, never in Odoo. For each payment Odoo sends GlobalCards
the merchant key, the payment reference, amount, currency and description, the return and
callback addresses of the database and a hash signed with the password; no customer name,
email, address or phone. Refunds and captures are sent to GlobalCards with the payment
identifier, the amount and a hash. Customers cannot start a payment while the provider is
disabled, and Odoo contacts GlobalCards only about payments made through it.
""",
    'author': "GlobalCards",
    'maintainer': "GlobalCards",
    'website': "https://globalcards.com.ly",
    'images': [
        'static/description/banner.png',
    ],
    'depends': ['payment'],
    'data': [
        'views/payment_globalcards_templates.xml',
        'views/payment_form_templates.xml',
        'views/payment_provider_views.xml',
        'data/payment_provider_data.xml',
        'data/payment_method_data.xml',
    ],
    'post_init_hook': 'post_init_hook',
    'uninstall_hook': 'uninstall_hook',
    'license': 'LGPL-3',
}
