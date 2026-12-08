# How long email links work

Links inside a sent email are signed, not time-limited. The signature proves the link was made by this site and was not changed. It does not carry a date, so no link expires on its own.

| Link | Expires | Why |
|---|---|---|
| View in browser (`/view_email`) | No | People open old emails years later. A date in the link would break every email already sent. |
| Unsubscribe and preference center (`/manage_subscriptions`, one-click unsubscribe) | No | The law expects an unsubscribe link to keep working. A forwarded email lets whoever holds it manage the subscriptions of the original recipient. |
| Subscription confirmation (`/confirm_subscription`) | Yes, 2 days | It is a one-time token stored as a hash. The daily job marks unconfirmed rows as Expired. |

If a person's link stops working, the signature does not match. This happens when the site secret changed or when the link was cut or edited. The page then says "This link is invalid."

To retire links, change the site secret. This breaks every signed link in every email already sent, so do it only after a leak.
