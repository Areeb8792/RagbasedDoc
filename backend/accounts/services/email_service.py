import logging
import requests
from typing import Optional, Tuple
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from ..models import User, EmailVerificationChallenge

logger = logging.getLogger(__name__)

class EmailDeliveryError(Exception):
    """Raised when outgoing email transmission fails through configured providers."""
    pass


def render_otp_email_bodies(user_name: str, otp: str, expiry_minutes: int = 5) -> Tuple[str, str]:
    """
    Renders the responsive, branded HTML email and matching plaintext fallback
    incorporating Morpheus's aesthetic (ivory/slate background, coral-orange highlights,
    dark contrasting typography, and prominent security advisories).
    """
    display_name = user_name.strip() if user_name and user_name.strip() else "Scholar"

    # Plaintext fallback
    plaintext_body = f"""Morpheus — Intelligent Campus Assistant
Email Verification

Hello {display_name},

Thank you for registering with Morpheus, your evidence-first campus knowledge assistant.

Your single-use 6-digit verification code is:
=========================
        {otp}
=========================

This code will expire in {expiry_minutes} minutes.

Security Notice:
• Never share this code with anyone. Morpheus administrators will never ask for your code.
• If you did not create an account on Morpheus, you can safely disregard this email.

—
The Morpheus Engineering Team
https://morpheus.campus.edu
"""

    # Responsive HTML template with Morpheus branding
    html_body = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Morpheus — Verify your email address</title>
  <style>
    body {{
      margin: 0;
      padding: 0;
      background-color: #F7F5F2;
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
      color: #1E120C;
      -webkit-font-smoothing: antialiased;
    }}
    .wrapper {{
      width: 100%;
      background-color: #F7F5F2;
      padding: 40px 16px;
    }}
    .card {{
      max-width: 520px;
      margin: 0 auto;
      background-color: #FFFFFF;
      border-radius: 20px;
      border: 1px solid #EBE4DD;
      box-shadow: 0 12px 36px rgba(30, 18, 12, 0.07);
      overflow: hidden;
    }}
    .header {{
      background: linear-gradient(135deg, #24140D 0%, #160E0A 100%);
      padding: 32px 32px 24px 32px;
      text-align: center;
      border-bottom: 2px solid #EA7957;
    }}
    .brand {{
      font-size: 22px;
      font-weight: 800;
      letter-spacing: 1.5px;
      color: #FBF8F5;
      margin: 0;
    }}
    .tagline {{
      font-size: 11px;
      font-family: monospace;
      color: #EA7957;
      text-transform: uppercase;
      letter-spacing: 1px;
      margin-top: 4px;
    }}
    .content {{
      padding: 36px 32px;
    }}
    h1 {{
      font-size: 20px;
      font-weight: 700;
      color: #1A0E08;
      margin-top: 0;
      margin-bottom: 12px;
    }}
    p {{
      font-size: 14px;
      line-height: 1.6;
      color: #4A3A31;
      margin: 0 0 16px 0;
    }}
    .otp-container {{
      margin: 28px 0;
      text-align: center;
    }}
    .otp-box {{
      display: inline-block;
      background-color: #1E120C;
      color: #FBF8F5;
      font-family: 'SF Mono', Consolas, Monaco, monospace;
      font-size: 34px;
      font-weight: 700;
      letter-spacing: 10px;
      padding: 16px 28px;
      border-radius: 14px;
      border: 2px solid #EA7957;
      box-shadow: 0 6px 20px rgba(234, 121, 87, 0.25);
    }}
    .expiry {{
      font-size: 12px;
      font-weight: 600;
      color: #C85A32;
      margin-top: 10px;
      display: flex;
      align-items: center;
      justify-content: center;
      gap: 6px;
    }}
    .divider {{
      height: 1px;
      background-color: #EFE9E4;
      margin: 28px 0 20px 0;
    }}
    .security-notice {{
      background-color: #FDF9F6;
      border-left: 3px solid #EA7957;
      padding: 12px 16px;
      border-radius: 6px;
      margin-bottom: 20px;
    }}
    .security-notice p {{
      font-size: 12px;
      color: #6C5A50;
      margin: 0;
      line-height: 1.5;
    }}
    .footer {{
      padding: 20px 32px 28px 32px;
      background-color: #FAF7F4;
      text-align: center;
      border-top: 1px solid #EFE9E4;
    }}
    .footer p {{
      font-size: 11px;
      color: #8C7B72;
      margin: 0 0 6px 0;
      line-height: 1.4;
    }}
  </style>
</head>
<body>
  <div class="wrapper">
    <div class="card">
      <div class="header">
        <div class="brand">MORPHEUS</div>
        <div class="tagline">Intelligent Campus Knowledge Architecture</div>
      </div>
      <div class="content">
        <h1>Verify your email address</h1>
        <p>Hello <strong>{display_name}</strong>,</p>
        <p>Welcome to Morpheus. Use the single-use verification code below to confirm your academic email address and activate your account:</p>
        
        <div class="otp-container">
          <div class="otp-box">{otp}</div>
          <div class="expiry">Expires in {expiry_minutes} minutes</div>
        </div>

        <div class="security-notice">
          <p><strong>Security Warning:</strong> Never share this 6-digit code with anyone. Morpheus administrators will never ask you for your verification code.</p>
        </div>

        <p style="font-size: 12px; color: #8A7B72;">If you did not initiate this registration, no action is needed — you can safely ignore and delete this message.</p>
      </div>
      <div class="footer">
        <p>&copy; 2026 Morpheus Intelligent Campus Knowledge System.</p>
        <p>This is an automated transactional message. Replies to this address are not monitored.</p>
      </div>
    </div>
  </div>
</body>
</html>
"""
    return plaintext_body, html_body


def send_otp_verification_email(
    user: User,
    raw_otp: str,
    challenge: EmailVerificationChallenge
) -> bool:
    """
    Dispatches the branded 6-digit OTP email to the user's registered address.
    Supports:
    1. Resend HTTPS API (when RESEND_API_KEY is configured or EMAIL_PROVIDER='resend')
    2. Django SMTP / configured backend (console, locmem, SMTP, Gmail)
    Returns: True on successful provider acceptance.
    Raises: EmailDeliveryError on provider failure.
    """
    to_email = challenge.email
    subject = "Morpheus — Verify your email address"
    from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', 'Morpheus Campus Assistant <noreply@morpheus.campus.edu>')
    expiry_minutes = getattr(settings, 'OTP_EXPIRY_SECONDS', 300) // 60

    user_name = user.first_name or user.username
    plaintext_content, html_content = render_otp_email_bodies(user_name, raw_otp, expiry_minutes)

    resend_api_key = getattr(settings, 'RESEND_API_KEY', '').strip()
    provider = getattr(settings, 'EMAIL_PROVIDER', 'smtp').lower()

    # Strategy 1: Resend HTTPS API
    if resend_api_key and (provider == 'resend' or not getattr(settings, 'EMAIL_HOST', '')):
        try:
            logger.info(f"[EMAIL-SERVICE] Dispatching OTP verification via Resend API to {to_email}")
            res = requests.post(
                'https://api.resend.com/emails',
                headers={
                    'Authorization': f'Bearer {resend_api_key}',
                    'Content-Type': 'application/json'
                },
                json={
                    'from': from_email,
                    'to': [to_email],
                    'subject': subject,
                    'html': html_content,
                    'text': plaintext_content
                },
                timeout=getattr(settings, 'EMAIL_TIMEOUT', 10)
            )
            if res.status_code in (200, 201):
                logger.info(f"[EMAIL-SERVICE] Resend API accepted delivery: {res.json().get('id', 'N/A')}")
                return True
            else:
                err_detail = res.text
                logger.error(f"[EMAIL-SERVICE] Resend API rejected message ({res.status_code}): {err_detail}")
                raise EmailDeliveryError(f"Email delivery service rejected dispatch (code {res.status_code}).")
        except requests.RequestException as e:
            logger.error(f"[EMAIL-SERVICE] Network failure calling Resend API: {e}")
            raise EmailDeliveryError("Failed to reach transactional email provider. Please retry.")

    # Strategy 2: Django Email Backend (SMTP, Gmail, Console, LocMem)
    try:
        logger.info(f"[EMAIL-SERVICE] Dispatching OTP verification via Django backend ({settings.EMAIL_BACKEND}) to {to_email}")
        msg = EmailMultiAlternatives(
            subject=subject,
            body=plaintext_content,
            from_email=from_email,
            to=[to_email]
        )
        msg.attach_alternative(html_content, "text/html")
        sent_count = msg.send(fail_silently=False)
        if sent_count > 0:
            logger.info(f"[EMAIL-SERVICE] Email backend dispatched {sent_count} message(s) successfully to {to_email}")
            return True
        else:
            logger.warning(f"[EMAIL-SERVICE] Email backend reported 0 sent messages to {to_email}")
            raise EmailDeliveryError("Outgoing email provider could not deliver message.")
    except Exception as e:
        logger.error(f"[EMAIL-SERVICE] Outbound email transmission failed: {e}", exc_info=False)
        raise EmailDeliveryError(f"Failed to transmit verification email: {str(e)}")
