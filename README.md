# GlobalCards payment provider for Odoo 18

Accept card payments in Odoo through the GlobalCards hosted checkout (Visa, MasterCard, Mada).
Customers enter their card details on the GlobalCards page, never in Odoo.

| Module | Version | License |
|---|---|---|
| [payment_globalcards](payment_globalcards) | 18.0.1.0.0 | LGPL-3 |

## Features

- Pay invoices online from the customer portal.
- eCommerce checkout.
- Charge now, or authorise first and capture or void later.
- Full and partial refunds from Odoo.
- English and Arabic.

## Requirements

- Odoo 18.0 Community or Enterprise, on your own server or Odoo.sh. Odoo Online cannot run custom modules.
- A GlobalCards merchant account (merchant key and password).

## Install

1. Copy `payment_globalcards` into a folder on your Odoo addons path.
2. Restart Odoo, then go to **Apps ▸ Update Apps List**.
3. Install **Payment Provider: GlobalCards**.

## Configure

1. Go to **Invoicing ▸ Configuration ▸ Payment Providers ▸ GlobalCards**.
2. Enter the merchant key and password from GlobalCards. Use the test key while the state is **Test mode**.
3. Optional: turn on **Capture Amount Manually** to authorise first and capture later.
4. Set the state to **Enabled** and publish the provider.

## Support

GlobalCards, https://globalcards.com.ly
