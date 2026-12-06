# WeChat appointment booking

Run the local end-to-end workflow with:

```bash
bash tools/demo_appointment_booking.sh
```

The script starts an isolated local app, publishes a demo service and weekly availability, and sends signed XML messages through `/wechat/callback`. It checks the customer's booking request and status, confirms the appointment through the owner API, then verifies cancellation releases the slot.

For an interactive owner-console session, start G4W with a local state directory and owner token:

```bash
export G4W_STATE_DIR="$PWD/appointment-state"
export G4W_WECHAT_CALLBACK_TOKEN="local-test-token"
export G4W_WEB_TOKEN="local-owner-token"
python3 -m G4W web --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`, unlock the console with `local-owner-token`, and use **Appointments** to add services, set weekly hours, and review, confirm, or cancel bookings. Customers send `预约`, choose a service and slot, then provide a name and phone number. They can review bookings with `我的预约` and cancel by sending `取消` followed by the booking code.

Focused checks:

```bash
python3 -m pytest -q tests/test_appointment_booking_callback.py tests/test_appointment_booking_store.py
```
