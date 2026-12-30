"""Email channel. Everything is escaped: names come from the customer's cloud."""

import asyncio
from html import escape

from app.notifications.channels.base import DeliveryError
from app.notifications.content import Message
from app.services.email_service import send_email

_FONT = "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif"


def render_text(message: Message) -> str:
    lines = [message.title, "", message.intro, ""]
    if message.facts:
        lines += [*message.facts, ""]
    if message.items_title:
        lines.append(message.items_title)
    for item in message.items:
        lines += [f"- {item.title}", f"  {item.detail}"]
    if message.more:
        lines.append(message.more)
    lines += ["", f"{message.button}: {message.button_url}"]
    if message.footer:
        lines += ["", "--", message.footer]
    if message.unsubscribe_url:
        lines.append(f"{message.unsubscribe}: {message.unsubscribe_url}")
    return "\n".join(lines) + "\n"


def render_html(message: Message) -> str:
    facts = "".join(
        f'<p style="margin:0 0 8px;color:#374151;font-size:15px">{escape(fact)}</p>'
        for fact in message.facts
    )
    heading = (
        f'<p style="margin:20px 0 8px;color:#1f2937;font-weight:600">'
        f"{escape(message.items_title)}</p>"
        if message.items_title
        else ""
    )
    items = "".join(
        '<li style="margin:0 0 12px;color:#1f2937;font-size:15px">'
        f"<strong>{escape(item.title)}</strong><br>"
        f'<span style="color:#4b5563;font-size:14px;word-break:break-word">'
        f"{escape(item.detail)}</span></li>"
        for item in message.items
    )
    item_list = f'<ul style="margin:0;padding-left:20px">{items}</ul>' if items else ""
    more = (
        f'<p style="color:#374151;font-size:15px">{escape(message.more)}</p>'
        if message.more
        else ""
    )
    footer = escape(message.footer or "")
    if message.unsubscribe_url and message.unsubscribe:
        footer += (
            f'<br><a href="{escape(message.unsubscribe_url)}" style="color:#4b5563">'
            f"{escape(message.unsubscribe)}</a>"
        )
    return f"""<!DOCTYPE html>
<html lang="{escape(message.locale)}">
<head><meta charset="UTF-8"><title>{escape(message.subject)}</title></head>
<body style="margin:0;padding:24px;background:#f3f4f6;{_FONT}">
<div style="max-width:600px;margin:0 auto;padding:32px;background:#ffffff;border-radius:8px">
<p style="margin:0 0 20px;color:#1f2937;font-size:20px;font-weight:700">CutCosts</p>
<h1 style="margin:0 0 12px;color:#1f2937;font-size:22px">{escape(message.title)}</h1>
<p style="margin:0 0 20px;color:#374151;font-size:15px;line-height:1.5">{escape(message.intro)}</p>
{facts}{heading}{item_list}{more}
<p style="margin:28px 0"><a href="{escape(message.button_url)}" style="display:inline-block;\
padding:12px 24px;background:#2563eb;color:#ffffff;text-decoration:none;border-radius:6px;\
font-weight:600">{escape(message.button)}</a></p>
<p style="margin:0;color:#6b7280;font-size:12px;line-height:1.6">{footer}</p>
</div>
</body>
</html>
"""


class EmailChannel:
    async def send(self, address: str, message: Message) -> None:
        headers = {}
        if message.one_click_url:
            headers = {
                "List-Unsubscribe": f"<{message.one_click_url}>",
                "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
            }
        # smtplib blocks: keep it out of the event loop.
        sent = await asyncio.to_thread(
            send_email,
            to_email=address,
            subject=message.subject,
            html_content=render_html(message),
            text_content=render_text(message),
            headers=headers,
        )
        if not sent:
            raise DeliveryError("email not sent")
