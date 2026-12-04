# WeChat FAQ and human handoff

Run the local callback fixture with `tools/demo_faq_handoff.sh`. It posts fixture messages through the app's `/wechat/callback` endpoint, then assigns and responds to the resulting ticket through the operator API.

In the console, use **FAQ catalog** to create or import drafts, edit entries, publish answers, and archive old entries. Published answers include their source URL and confidence label. Questions with no reliable match and requests for a person appear in **FAQ handoff inbox**. Operators can assign a ticket, add an internal note, generate a response, and copy it for sending.

CSV imports require `category,question,keywords,answer,source_url,effective_date` columns. Separate keywords with commas, semicolons, or vertical bars. JSON imports accept an array of FAQ objects or an object with an `entries` array. Imported entries remain drafts until published.

FAQ entries and tickets persist under the configured G4W state directory in `faq-handoff.json` and `faq-handoff-tickets.json`.
