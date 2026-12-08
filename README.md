# Kroger Watch for Home Assistant

Watches prices, sales and delivery availability for the groceries you care about at your Kroger store. It sends a phone notification when something goes on sale or comes back for delivery, with an **Add to cart** button that puts the item in your Kroger cart.

It signs in with your own Kroger account. It only reads your profile ID and adds items to your cart. It never places orders.

## Kroger dashboard

`dashboards/kroger.yaml` is a ready-made dashboard: a text box to start watching an item, then tiles grouped into **On sale now**, **Watching** and **Frequently bought**. Each tile shows the price, the deal and delivery status.

- **Colors:** red = not available for delivery, yellow = allergen warning (or allergens unknown), green = good. Red wins if both apply.
- **Tap** a tile to add it to your Kroger cart (it asks first).
- **Press and hold** to stop watching (it asks first).
- **Double tap** for details.

It needs the free **auto-entities** card: HACS > search "auto-entities" > Download, then refresh the app. Then Settings > Dashboards > Add dashboard > New dashboard from scratch, name it "Kroger", open it, tap Edit, then the three-dot menu > Raw configuration editor. Paste the file and save.

The Watchlist to-do list still works, so you can add items by voice ("Add milk to Kroger Watchlist").

## Delivery availability

Kroger's API reports a delivery flag per location. If your Kroger Delivery comes from somewhere other than your store, your store's flag can be wrong. To find the right place:

1. Pick one item the Kroger app says **can** be delivered and one it says **can't**.
2. Developer tools > Actions > **Kroger Watch: Find delivery location**. Enter both product IDs (or their sensors) and run it.
3. `candidates` lists locations where the first item is deliverable (flag on, in stock, priced) and the second isn't. Copy a candidate's `location_id` into **Configure > Check delivery at location**.

Delivery then comes from that location: an item counts as deliverable only if that location's delivery flag is on **and** it's in stock there **and** it has a price (Kroger keeps the flag on for items the delivery location has run out of). It's asked one product at a time, because Kroger has answered differently for the same product inside a batch request); price, sales and store stock still come from your store. Each product sensor's `delivery_checked_at` shows which location was used.

If a tile ever disagrees with the Kroger app, **Kroger Watch: Inspect product** shows exactly what Kroger returns for that item at your delivery location, asked alone, in a batch, and by ID.

## Allergen warnings

Under **Configure**, list allergens to warn about (comma-separated, for example `dairy, gluten`). Tiles, the watchlist, the status line and sale/delivery notifications then show **⚠ Contains ...** when Kroger's allergen data marks a watched item as *Contains* one of them. "May contain", "Does not contain" and "Free from" are ignored. `gluten` also covers wheat, barley and rye; `dairy` covers milk, lactose, casein and whey.

Items with no allergen data from Kroger show **Allergens: unknown**, never as safe. This is a heads-up, not a guarantee: Kroger's data can be missing or out of date and recipes change, so always check the label. Weekly ad deals have no allergen data.

## Weekly ad deals (buy X get Y)

Kroger's product API only has one sale price per item, so multi-buy deals like "Buy 3 Get 2 FREE" never show up in the price sensors. Kroger's weekly ad is published through Flipp, so Kroger Watch also searches this week's ad for your ZIP code a few times a day and keeps Kroger items with buy-get wording.

- By default it searches `coca-cola, coke, pepsi, dr pepper, sprite, soda` and only keeps deals that mention `12 pk, 12pk, 12 pack, 12 ct, 12 oz cans`. Change both under **Configure**.
- `sensor.kroger_<store>_weekly_ad_deals` counts matching deals and lists them in its `ad_deals` attribute. The dashboard shows them at the top.
- A new deal fires `kroger_watch_ad_deal` (see `automations/ui/4_weekly_ad_deal.yaml` for the phone notification).
- **Test it:** Developer tools > Actions > **Kroger Watch: Check weekly ad** with a term like `doritos`. It lists every Kroger ad item found and whether each counts as a buy-get deal.

Flipp's data feed is unofficial and undocumented, so it can change without notice. If it stops working, the weekly ad sensor goes unavailable; price watching keeps working.

## What you get

| Entity | What it is |
|---|---|
| `text.kroger_<store>_watch_an_item` | Type a product here to start watching it. The box clears itself, and its `status` attribute says what it matched (or that nothing matched). `unmatched` lists watchlist items with no Kroger match yet. |
| `todo.kroger_<store>_watchlist` | The same watchlist as a to-do list, for voice. Add things like "fairlife 2% milk" or a 13-digit Kroger product ID. Check an item off to pause it. |
| `todo.kroger_<store>_frequently_bought` | Your most-bought items, rebuilt on the 1st of each month. Delete one to stop watching it. |
| `sensor.<product>` | One per watched product. The state is today's price. Attributes include regular price, sale price, savings, `notes` (what tiles show), `deal`, `delivery_status`, `allergen_warning`, `allergens`, `section` (sale, watchlist or frequent), stock level and a link. |
| `sensor.kroger_<store>_items_on_sale` | How many watched items are on sale, with the list in attributes. |
| `sensor.kroger_<store>_items_watched` | Count, plus anything not available for delivery or not found at your store. |

Events: `kroger_watch_sale` (an item just went on sale, or its sale price dropped further), `kroger_watch_available` (an item became available for delivery) and `kroger_watch_ad_deal` (a new buy-get deal in the weekly ad).

Actions: `kroger_watch.add_to_cart`, `kroger_watch.check_weekly_ad`, `kroger_watch.watch`, `kroger_watch.stop_watching`, `kroger_watch.search`, `kroger_watch.log_purchase`, `kroger_watch.rebuild_frequent`.

## Setup

### 1. Create a Kroger developer app (one time, free)

1. Sign in at https://developer.kroger.com with a Kroger account and create an application.
2. Use the **Production** environment.
3. Enable the **Products**, **Locations**, **Cart** and **Identity** APIs.
4. Set the redirect URI to your Home Assistant address plus `/auth/external/callback`, for example `https://abc123.ui.nabu.casa/auth/external/callback`. Use the same https address you'll open Home Assistant from during setup. Kroger only accepts a sign-in that comes back to an address on this list, so add each address you might set up from.
5. Copy the **client ID** and **client secret**.

### 2. Install the integration

Copy the `custom_components/kroger_watch` folder into your Home Assistant `/config/custom_components/` folder (File editor, Studio Code Server or Samba all work), then restart Home Assistant.

If you'd rather install from the store, push this folder to a GitHub repo and add it as a custom repository.

### 3. Add it

1. **Settings > Devices & services > Add integration > Kroger Watch**
2. Paste the client ID and client secret when asked.
3. Sign in to Kroger and approve access.
4. Enter your ZIP code and pick your store. Kroger Jeffersonville Commons (`02400776`) is preselected for 47130.

Kroger sends you straight back to the Home Assistant address you started from (not through my.home-assistant.io, which opens the HA app on phones and loses the setup window). If setup fails with a redirect error, the address in your browser doesn't match the redirect URI saved in your Kroger app.

### 4. Turn on notifications

Open `automations/kroger_watch_notifications.yaml`, replace `notify.mobile_app_YOUR_PHONE` with your phone's notify action, and paste the three automations into `automations.yaml` (or add each one in YAML mode). Reload automations.

### 5. Add items

Open the **Kroger Watchlist** to-do list in the HA app and add items. Each item is matched to the top search result sold at your store, and the item's description shows what it matched. If Kroger finds nothing for the exact wording, Kroger Watch retries without filler words and sizes ("and", "12 pk"), then with fewer words, keeping the first word (usually the brand). Those show as "Closest match." Items that still don't match are retried once a day. If the match is wrong:

- make the name more specific ("kroger large brown eggs 12 ct"), or
- run **Developer tools > Actions > Kroger Watch: Search**, copy the `product_id` you want, and paste it into the item's description.

## Options

**Settings > Devices & services > Kroger Watch > Configure**

- **Check prices every:** default 3 hours. About 8 calls a day for the whole list, well under Kroger's 10,000-a-day limit.
- **Add to cart for:** Delivery or Pickup.
- **Frequently bought:** list size (0 turns it off), how far back to look, and how many purchases count as frequent.

## Good to know

- **Kroger doesn't share purchase history** through its API, even when you're signed in. The frequently bought list learns from items you add to your cart through Home Assistant (the notification button or `kroger_watch.add_to_cart`). You can also count a store trip with `kroger_watch.log_purchase`.
- **Sale prices** are Kroger's promo price at your store. Digital coupons and the weekly ad aren't in the API.
- **"Available for delivery"** is Kroger's per-item delivery flag for your store, or for the delivery location you set (see Delivery availability). It doesn't check delivery time slots. **"Not available at this store"** means Kroger offers the item no way at all right now (no delivery, pickup or in-store).
- **"Out of stock in store"** is Kroger's stock level for the store shelf, which is what pickup and in-store shopping use. Kroger Delivery can come from elsewhere, so an item can be out of stock in store and still show Delivery OK.
- **First run:** you'll get one notification for each watched item that's already on sale. After that, you're only notified about changes.
- **Sign-in expiry:** if Kroger's login expires, Home Assistant shows a "re-authenticate" prompt under Settings. Sign in again with the same account.
