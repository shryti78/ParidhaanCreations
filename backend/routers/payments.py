# Payments Router - Razorpay Integration
from fastapi import APIRouter, HTTPException, Header, Cookie, Request
from typing import Optional
from pydantic import BaseModel
from datetime import datetime, timezone
import os
import hmac
import hashlib
import json
import razorpay
import logging

router = APIRouter(prefix="/payments", tags=["Payments"])

db = None
get_current_user = None

# Razorpay client
razorpay_client = None

def init_router(database, user_getter):
    global db, get_current_user, razorpay_client
    db = database
    get_current_user = user_getter
    
    # Initialize Razorpay
    key_id = os.environ.get("RAZORPAY_KEY_ID")
    key_secret = os.environ.get("RAZORPAY_KEY_SECRET")
    if key_id and key_secret:
        razorpay_client = razorpay.Client(auth=(key_id, key_secret))

class RazorpayOrderCreate(BaseModel):
    order_id: str

class RazorpayVerify(BaseModel):
    razorpay_order_id: str
    razorpay_payment_id: str
    razorpay_signature: str
    order_id: str

@router.post("/razorpay/create")
async def create_razorpay_order(
    data: RazorpayOrderCreate,
    authorization: Optional[str] = Header(None),
    session_token: Optional[str] = Cookie(None)
):
    """Create Razorpay order for payment"""
    user = await get_current_user(authorization, session_token)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    
    if not razorpay_client:
        raise HTTPException(status_code=500, detail="Payment gateway not configured")
    
    # Get order
    order = await db.orders.find_one({"order_id": data.order_id})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    
    # Verify ownership
    if order.get("user_id") != user.user_id:
        raise HTTPException(status_code=403, detail="Access denied")
    
    try:
        # Create Razorpay order
        razorpay_order = razorpay_client.order.create({
            "amount": int(order["total_amount"] * 100),  # Amount in paise
            "currency": "INR",
            "receipt": data.order_id,
            "notes": {
                "order_id": data.order_id,
                "user_id": user.user_id
            }
        })
        
        # Update order with Razorpay order ID
        await db.orders.update_one(
            {"order_id": data.order_id},
            {"$set": {"razorpay_order_id": razorpay_order["id"]}}
        )
        
        return {
            "razorpay_order_id": razorpay_order["id"],
            "amount": razorpay_order["amount"],
            "currency": razorpay_order["currency"],
            "key_id": os.environ.get("RAZORPAY_KEY_ID")
        }
        
    except Exception as e:
        logging.error(f"Razorpay order creation failed: {str(e)}")
        raise HTTPException(status_code=500, detail="Failed to create payment order")

@router.post("/razorpay/verify")
async def verify_razorpay_payment(
    data: RazorpayVerify,
    authorization: Optional[str] = Header(None),
    session_token: Optional[str] = Cookie(None)
):
    """Verify Razorpay payment signature"""
    user = await get_current_user(authorization, session_token)
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    
    order = await db.orders.find_one({"order_id": data.order_id})
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")

    # Ownership. /create checks this; /verify did not, so a signed-in user
    # could act on somebody else's order id.
    if order.get("user_id") != user.user_id:
        raise HTTPException(status_code=403, detail="Access denied")

    # Bind the Razorpay order to THIS order. A signature only proves the
    # payment belongs to that razorpay_order_id — not that the razorpay order
    # belongs to our order. Without this check a customer could pay a cheap
    # order, then replay that valid (order, payment, signature) triple against
    # an expensive unpaid order and have it marked paid.
    expected_rzp_order = order.get("razorpay_order_id")
    if not expected_rzp_order or not hmac.compare_digest(
        str(expected_rzp_order), str(data.razorpay_order_id)
    ):
        logging.warning(
            "Razorpay order mismatch on %s: order has %s, request sent %s",
            data.order_id, expected_rzp_order, data.razorpay_order_id,
        )
        raise HTTPException(status_code=400, detail="Payment verification failed")

    # Verify signature (constant-time — a plain != leaks timing information).
    key_secret = os.environ.get("RAZORPAY_KEY_SECRET", "")
    message = f"{data.razorpay_order_id}|{data.razorpay_payment_id}"

    expected_signature = hmac.new(
        key_secret.encode(),
        message.encode(),
        hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(expected_signature, data.razorpay_signature or ""):
        await db.orders.update_one(
            {"order_id": data.order_id},
            {"$set": {
                "payment_status": "failed",
                "updated_at": datetime.now(timezone.utc).isoformat()
            }}
        )
        raise HTTPException(status_code=400, detail="Payment verification failed")

    # Confirm Razorpay actually captured the full amount. The signature says
    # the payment is genuine, not that it was for the right sum.
    if razorpay_client:
        try:
            payment = razorpay_client.payment.fetch(data.razorpay_payment_id)
            paid_paise = int(payment.get("amount") or 0)
            due_paise = int(round(float(order.get("total_amount") or 0) * 100))
            if payment.get("status") not in ("captured", "authorized"):
                raise HTTPException(status_code=400,
                                    detail="Payment not captured")
            if paid_paise < due_paise:
                logging.warning("Underpayment on %s: paid %s, due %s",
                                data.order_id, paid_paise, due_paise)
                raise HTTPException(status_code=400,
                                    detail="Paid amount does not match the order")
        except HTTPException:
            raise
        except Exception as e:
            # A fetch failure should not strand a genuine payment; the signature
            # and order binding above already passed.
            logging.error("Razorpay payment fetch failed for %s: %s",
                          data.razorpay_payment_id, e)

    # Mark paid. Conditional on not already being paid, so a repeated call
    # cannot run the stock decrement twice (the webhook can fire for the same
    # payment, and the browser can retry this request).
    result = await db.orders.update_one(
        {"order_id": data.order_id, "payment_status": {"$ne": "paid"}},
        {"$set": {
            "payment_status": "paid",
            "razorpay_payment_id": data.razorpay_payment_id,
            "status": "confirmed",
            "updated_at": datetime.now(timezone.utc).isoformat()
        }}
    )

    if result.modified_count == 1:
        await _decrement_stock(order)

    return {"message": "Payment verified successfully", "status": "success"}

async def _decrement_stock(order: dict) -> None:
    """Reduce stock for each line item. Call only on the paid transition."""
    for item in (order or {}).get("items", []):
        await db.products.update_one(
            {"product_id": item["product_id"]},
            {"$inc": {"stock": -item.get("quantity", 1)}}
        )


async def _mark_paid_once(order_id: str, fields: dict) -> bool:
    """
    Flip an order to paid exactly once.

    Returns True only for the call that actually performed the transition, so
    the caller knows whether to run side effects (stock, notifications). The
    website verify callback and the webhook both fire for the same payment, and
    Razorpay retries webhooks, so this has to be atomic rather than a
    read-then-write.
    """
    result = await db.orders.update_one(
        {"order_id": order_id, "payment_status": {"$ne": "paid"}},
        {"$set": {**fields,
                  "payment_status": "paid",
                  "status": "confirmed",
                  "updated_at": datetime.now(timezone.utc).isoformat()}}
    )
    return result.modified_count == 1


def _verify_webhook_signature(raw_body: bytes, signature: Optional[str]) -> bool:
    """
    Verify Razorpay's X-Razorpay-Signature over the RAW request body.

    Without this the endpoint takes any JSON from the internet and marks the
    named order paid — a complete payment bypass. Fails closed: with no secret
    configured nothing is accepted, because accepting unsigned webhooks is the
    bug being fixed.
    """
    secret = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "")
    if not secret:
        logging.error(
            "RAZORPAY_WEBHOOK_SECRET is not set — rejecting webhook. Set it to "
            "the secret configured on the Razorpay dashboard webhook."
        )
        return False
    if not signature:
        return False
    expected = hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


@router.post("/razorpay/webhook")
async def razorpay_webhook(request: Request):
    """
    Handle Razorpay webhooks.

    Events handled:
      - payment.captured    → website orders (existing behaviour)
      - payment_link.paid   → Telegram-bot orders (payment link flow);
                              also notifies the user in Telegram chat
    """
    # Read the raw body first — the signature is computed over the exact bytes
    # Razorpay sent, so re-serialising the parsed JSON would not match.
    raw = await request.body()
    if not _verify_webhook_signature(raw, request.headers.get("x-razorpay-signature")):
        logging.warning("Rejected Razorpay webhook with an invalid signature")
        raise HTTPException(status_code=400, detail="Invalid signature")

    try:
        payload = json.loads(raw)
        event = payload.get("event")

        if event == "payment.captured":
            payment = payload.get("payload", {}).get("payment", {}).get("entity", {})
            order_id = payment.get("notes", {}).get("order_id")

            if order_id:
                first_time = await _mark_paid_once(
                    order_id, {"razorpay_payment_id": payment.get("id")})
                if first_time:
                    order = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
                    await _decrement_stock(order)

        elif event == "payment_link.paid":
            # Telegram bot flow — Razorpay Payment Link was fully paid.
            pl = payload.get("payload", {}).get("payment_link", {}).get("entity", {})
            payment = payload.get("payload", {}).get("payment", {}).get("entity", {})
            order_id = pl.get("reference_id") or pl.get("notes", {}).get("order_id")

            if order_id:
                first_time = await _mark_paid_once(order_id, {
                    "razorpay_payment_id": payment.get("id") if payment else None,
                    "razorpay_payment_link_id": pl.get("id"),
                })

                # Side effects only on the real transition — Razorpay retries
                # webhooks, and a retry must not re-notify or re-decrement.
                if first_time:
                    order = await db.orders.find_one({"order_id": order_id}, {"_id": 0})
                    if order and order.get("source") == "telegram" and order.get("telegram_chat_id"):
                        await _notify_telegram_order_confirmed(order)
                    await _decrement_stock(order)

        return {"status": "ok"}
    except Exception as e:
        logging.error(f"Webhook error: {str(e)}")
        return {"status": "error"}


async def _notify_telegram_order_confirmed(order: dict) -> None:
    """
    Send an order-confirmation message into the user's Telegram chat
    via the Bot API. Fails silently — a failure here must not break
    the webhook response.
    """
    try:
        # Lazy import so the backend still boots if the file is missing
        # during a partial deploy.
        from telegram_notify import send_telegram_message, inline_url_button

        chat_id = order.get("telegram_chat_id")
        if not chat_id:
            return

        items = order.get("items") or []
        item_lines = []
        for it in items:
            qty = it.get("quantity", 1)
            name = (it.get("name") or "Item")[:80]
            vl = it.get("variant_label")
            suffix = f" ({vl})" if vl else ""
            item_lines.append(f"• {qty} × {name}{suffix}")

        text = (
            "✅ <b>Payment received — order confirmed!</b>\n\n"
            f"<b>Order ID:</b> <code>{order.get('order_id')}</code>\n"
            f"<b>Total paid:</b> ₹{float(order.get('total_amount') or 0):,.0f}\n\n"
            + "\n".join(item_lines) + "\n\n"
            "We’ll pack it carefully and share tracking details here as soon "
            "as it ships. Thank you for shopping with Paridhaan Creations 🙏"
        )

        website_order_url = f"https://www.paridhaancreations.xyz/order-success?order_id={order.get('order_id')}"
        reply_markup = inline_url_button("🌐 View on Website", website_order_url)

        await send_telegram_message(
            chat_id=chat_id, text=text, reply_markup=reply_markup
        )
    except Exception as e:
        logging.warning("Telegram order confirmation send failed: %s", e)
