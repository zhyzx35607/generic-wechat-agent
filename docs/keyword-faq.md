# WeChat keyword FAQ

## Configure replies

Start the local console with `python -m G4W web`. Open `http://localhost:8765` and use the Keyword FAQ editor to add groups for opening hours, pricing, directions, and contact details. Each group has one or more Chinese keywords and one answer. The preview checks how a sample message is matched. Import or export a JSON FAQ file from the editor.

The FAQ is saved as `keyword-faq.json` inside the configured G4W state directory. The file has this shape:

```json
{
  "groups": [
    {
      "name": "营业时间",
      "keywords": ["营业时间", "几点开门"],
      "answer": "每天 9:00-18:00"
    }
  ]
}
```

Changes take effect on the next callback request. FAQ matches and the built-in help request are answered before the AI. Unmatched text continues through the existing AI reply path. The help request lists configured topics and their keywords.

## Accept appointments

In the console's Appointments section, publish services with a duration, set weekly opening hours, add blackout dates, and choose the number of bookings allowed per slot. The confirmation template supports `{service}`, `{date}`, `{time}`, `{name}`, and `{phone}`. A follower can send `预约` to the Official Account, choose a service and an available time by number, then reply with a name and phone number. Confirmed bookings and their cancellation status appear in the owner console.

To run the complete local callback walkthrough, use:

```bash
bash tools/demo_appointment_booking.sh
```

It starts the actual application with isolated state, publishes one synthetic service, sends signed WeChat XML requests, and verifies the confirmed appointment through the owner appointment list API.

## Connect the official account

G4W's existing `python -m G4W login` command connects the QR-based WeChat client. That login flow is separate from an Official Account webhook. For an Official Account, configure the account's callback URL as `https://<your-host>/wechat/callback` in the WeChat Official Account platform. Run the G4W web server behind your existing HTTPS endpoint and set `G4W_WECHAT_CALLBACK_TOKEN` to the same token entered in the platform's callback configuration. Keep `G4W_WEB_TOKEN` set when the console is reachable beyond loopback so the owner editor remains authenticated.

WeChat validates the endpoint with a signed GET request, then posts text messages as XML. The callback accepts the standard plaintext XML message format. The local demonstration below uses no callback token and binds only to loopback. It requires no public deployment.

## Run the local callback demonstration

Install the project and its development dependencies, then run:

```bash
pip install -e '.[dev]'
bash tools/demo_wechat_callback.sh
```

The script boots the actual G4W FastAPI server on an available local port, sends [wechat-text-message.xml](examples/wechat-text-message.xml) with `curl`, parses the XML response, edits the FAQ file while the server is running, and confirms that a second request receives the edited answer. It uses an isolated state directory under the checkout and removes it when finished.

Focused callback checks run with:

```bash
pytest -q tests/test_wechat_keyword_faq_callback.py
```
