# WeChat order status lookup

The Official Account callback can answer `查单` requests from the merchant's current CSV dataset. A customer must provide both the order number and the phone-number suffix, for example `查单 A1001 4821`. The callback returns the matched row's status, merchant-provided shipment details, next step, and support instructions. An unmatched pair receives a neutral prompt to check both values or contact the merchant.

## Prepare and publish the CSV

The sample file is [orders.csv](../examples/order_lookup/orders.csv). Required fields are order number, phone suffix, and status. Shipment information, carrier, tracking number, tracking URL, next step, and support instructions are optional. Common English and Chinese column names are detected automatically; the console lets the owner change every mapping.

Import from the command line to replace the active dataset:

```bash
python -m generic_wechat_agent.order_lookup import examples/order_lookup/orders.csv
```

The authenticated owner console also accepts a CSV, shows detected or selected column mappings and a row preview, then publishes the validated data. Publishing replaces the previous dataset atomically. The console validates CSVs up to 2 MiB and 20,000 rows.

## Authorized live-account walkthrough

1. Set `G4W_WECHAT_CALLBACK_TOKEN` to the token configured for the Official Account callback. Keep `G4W_WEB_TOKEN` enabled for any console reachable outside loopback.
2. Start the G4W web app behind the account's HTTPS callback URL, configured as `https://<your-host>/wechat/callback` in the Official Account platform. The callback must use plaintext XML mode, which is the mode this endpoint supports.
3. Sign in to the owner console, upload `examples/order_lookup/orders.csv`, review the field mapping and preview, and publish it.
4. From an authorized test follower of that Official Account, send `查单 A1001 4821`. The example row should reply with status `运输中`, carrier `顺丰速运`, tracking number `SF123456789`, its supplied tracking URL, next step, and support instructions.
5. Send `查单 A1001 9999`. The callback should say it found no matching order and ask the customer to check both the order number and phone suffix. It must not reveal the row for `A1001`.
6. Send `查单` to confirm the callback explains the required format: `查单 订单号 手机尾号`.

Use a merchant-owned test row and a follower authorized by that merchant when performing the live walkthrough. The included sample data is synthetic. This feature reads only the published CSV; it does not query a carrier, process payments, or change appointment and lead-capture commands.

Focused offline checks:

```bash
pytest -q tests/test_order_lookup_import.py tests/test_wechat_keyword_faq_callback.py
```
