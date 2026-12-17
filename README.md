# OBRA Office Furniture — Auto-Reply Bot

Facebook Messenger auto-reply webhook for OBRA Office Furniture page.

## Setup

### Environment Variables (set in Render/Railway)
- `PAGE_TOKEN` = your Facebook Page Access Token
- `VERIFY_TOKEN` = a random string you choose (same value goes in the Meta webhook settings)
- `META_APP_SECRET` = Meta app secret (webhook signature check; webhook returns 503 without it)
- `INBOX_ADMIN_KEY` = key for the protected /api endpoints
- `OBRA_TIMER_KEY`, `OBRA_PUBLIC_KEY` = Supabase keys; the reply worker only starts when both are set

Never commit these values. Set them in the Render dashboard only.

### Deploy on Render.com
1. Connect this GitHub repo to Render
2. New Web Service → select this repo
3. Build: `pip install -r requirements.txt`
4. Start: `gunicorn app:app`
5. Add env vars above

### Connect to Facebook
1. Go to developers.facebook.com → your app
2. Messenger → Webhooks → Edit
3. Callback URL: https://your-render-url.onrender.com/webhook
4. Verify Token: the same value as `VERIFY_TOKEN`
5. Subscribe to: messages, messaging_postbacks

## Keywords Handled
- PRICE / PRESYO / MAGKANO
- ORDER / PAANO MAG-ORDER
- DELIVERY / PADALA / LIBRE
- DISCOUNT / PROMO / TAWAD
- PRODUCTS / ANO ANG MERON
- CHAIRS / UPUAN / SILYA
- TABLES / MESA / DESK
- CABINETS / FILING / LOCKER
- LOCATION / SAAN / SHOWROOM
- PAYMENT / BAYAD / GCASH
