-- clear the payment_globalcards credentials
UPDATE payment_provider
   SET globalcards_merchant_key = NULL,
       globalcards_test_merchant_key = NULL,
       globalcards_password = NULL;
