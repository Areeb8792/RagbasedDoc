import html
import logging
import requests
from typing import Tuple
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from ..models import User, EmailVerificationChallenge

logger = logging.getLogger(__name__)


class EmailDeliveryError(Exception):
    """Raised when outgoing email transmission fails through configured providers."""
    pass


def render_otp_email_bodies(
    user_name: str,
    otp: str,
    expiry_minutes: int = 5,
    purpose: str = 'registration_verification'
) -> Tuple[str, str]:
    """
    Renders the responsive, branded HTML email and matching plaintext fallback
    with strict HTML escaping of user-controlled display names.
    """
    raw_name = user_name.strip() if user_name and user_name.strip() else "Scholar"
    safe_html_name = html.escape(raw_name, quote=True)
    safe_otp = html.escape(str(otp), quote=True)

    if purpose == 'admin_login_mfa':
        heading = "Administrator Sign-In Verification"
        tagline = "Privileged Access Security Challenge"
        intro = (
            "A sign-in attempt to the Morpheus Administrator Console was initiated with valid "
            "credentials. Enter the single-use verification code below to complete multi-factor authentication:"
        )
        warning = (
            "If you did not initiate this administrator sign-in, change your password immediately "
            "and inspect recent audit logs."
        )
    elif purpose == 'password_reset':
        heading = "Password Reset Verification"
        tagline = "Account Recovery Security Challenge"
        intro = (
            "We received a request to reset the password for your Morpheus account. "
            "Enter the single-use 6-digit verification code below to proceed with setting a new password:"
        )
        warning = (
            "If you did not request a password reset, no changes have been made to your account — "
            "you can safely ignore and delete this message."
        )
    else:
        heading = "Verify your email address"
        tagline = "Intelligent Campus Knowledge Architecture"
        intro = (
            "Welcome to Morpheus. Use the single-use verification code below to confirm your "
            "academic email address and activate your account:"
        )
        warning = (
            "If you did not initiate this registration, no action is needed — you can safely "
            "ignore and delete this message."
        )

    plaintext_body = f"""Morpheus — Intelligent Campus Assistant
{heading}

Hello {raw_name},

{intro}

Your single-use 6-digit verification code is:
=========================
        {otp}
=========================

This code will expire in {expiry_minutes} minutes.

Security Notice:
• Never share this code with anyone. Morpheus administrators will never ask for your code.
• {warning}

—
The Morpheus Security & Engineering Team
https://morpheus.weareeb.tech
"""

    html_body = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Morpheus — {html.escape(heading)}</title>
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
        <div class="tagline">{html.escape(tagline)}</div>
      </div>
      <div class="content">
        <h1>{html.escape(heading)}</h1>
        <p>Hello <strong>{safe_html_name}</strong>,</p>
        <p>{html.escape(intro)}</p>
        <div class="otp-container">
          <div class="otp-box">{safe_otp}</div>
          <div class="expiry">Expires in {expiry_minutes} minutes</div>
        </div>
        <div class="security-notice">
          <p><strong>Security Warning:</strong> Never share this 6-digit code with anyone. Morpheus administrators will never ask you for your verification code.</p>
        </div>
        <p style="font-size: 12px; color: #8A7B72;">{html.escape(warning)}</p>
      </div>
      <div class="footer">
        <p>&copy; 2026 Morpheus Intelligent Campus Knowledge System.</p>
        <p>This is an automated security message. Replies to this address are not monitored.</p>
      </div>
    </div>
  </div>
</body>
</html>
"""
    return plaintext_body, html_body


def _dispatch_email(
    *,
    subject: str,
    plaintext_content: str,
    html_content: str,
    to_email: str,
    log_label: str,
    user_id: str,
) -> bool:
    """
    Sends an email via the configured Resend HTTPS API or Django email backend.
    Never logs OTPs, passwords, reset credentials, or API secrets.
    """
    from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', 'Morpheus Campus Assistant <noreply@morpheus.campus.edu>')
    resend_api_key = getattr(settings, 'RESEND_API_KEY', '').strip()
    provider = getattr(settings, 'EMAIL_PROVIDER', 'smtp').lower()

    if resend_api_key and (provider == 'resend' or not getattr(settings, 'EMAIL_HOST', '')):
        try:
            logger.info(f"[EMAIL-SERVICE] Dispatching [{log_label}] via Resend API to user_id={user_id}")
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
                timeout=getattr(settings, 'EMAIL_TIMEOUT', 10) or 10  # nosec B113 - explicit configurable timeout
            )
            if res.status_code in (200, 201):
                logger.info(f"[EMAIL-SERVICE] Resend API accepted delivery: {res.json().get('id', 'N/A')}")
                return True
            logger.error(f"[EMAIL-SERVICE] Resend API rejected message ({res.status_code})")
            raise EmailDeliveryError(f"Email delivery service rejected dispatch (code {res.status_code}).")
        except requests.RequestException as e:
            logger.error(f"[EMAIL-SERVICE] Network failure calling Resend API: {e}")
            raise EmailDeliveryError("Failed to reach transactional email provider. Please retry.")

    try:
        logger.info(f"[EMAIL-SERVICE] Dispatching [{log_label}] via Django backend ({settings.EMAIL_BACKEND}) to user_id={user_id}")
        msg = EmailMultiAlternatives(
            subject=subject,
            body=plaintext_content,
            from_email=from_email,
            to=[to_email]
        )
        msg.attach_alternative(html_content, "text/html")
        sent_count = msg.send(fail_silently=False)
        if sent_count > 0:
            logger.info(f"[EMAIL-SERVICE] Email backend dispatched {sent_count} message(s) successfully")
            return True
        raise EmailDeliveryError("Outgoing email provider could not deliver message.")
    except EmailDeliveryError:
        raise
    except Exception as e:
        logger.error(f"[EMAIL-SERVICE] Outbound email transmission failed: {e}", exc_info=False)
        raise EmailDeliveryError("Failed to transmit email.")


def send_otp_verification_email(
    user: User,
    raw_otp: str,
    challenge: EmailVerificationChallenge
) -> bool:
    """
    Dispatches the branded 6-digit OTP email to the challenge's email address
    via Resend HTTPS API or Django's configured email backend.
    Never logs or exposes raw OTP values.
    """
    to_email = challenge.email
    if challenge.purpose == 'admin_login_mfa':
        subject = "Morpheus — Administrator Login Verification Code"
        expiry_seconds = getattr(settings, 'ADMIN_OTP_EXPIRY_SECONDS', 300)
    elif challenge.purpose == 'password_reset':
        subject = "Morpheus — Password Reset Verification Code"
        expiry_seconds = getattr(settings, 'PASSWORD_RESET_OTP_EXPIRY_SECONDS', 300)
    else:
        subject = "Morpheus — Verify your email address"
        expiry_seconds = getattr(settings, 'OTP_EXPIRY_SECONDS', 300)

    expiry_minutes = max(1, expiry_seconds // 60)
    user_name = user.first_name or user.username
    plaintext_content, html_content = render_otp_email_bodies(
        user_name,
        raw_otp,
        expiry_minutes,
        purpose=challenge.purpose,
    )

    return _dispatch_email(
        subject=subject,
        plaintext_content=plaintext_content,
        html_content=html_content,
        to_email=to_email,
        log_label=challenge.purpose,
        user_id=str(user.id),
    )


def render_password_reset_confirmation_email_bodies(
    user_name: str,
    changed_at_display: str,
) -> Tuple[str, str]:
    """
    Renders a branded security notification confirming a completed password reset.
    Never includes passwords, OTP codes, or reset tokens.
    """
    raw_name = user_name.strip() if user_name and user_name.strip() else "Scholar"
    safe_html_name = html.escape(raw_name, quote=True)
    safe_timestamp = html.escape(changed_at_display, quote=True)

    plaintext_body = f"""Morpheus — Intelligent Campus Assistant
Password Changed Successfully

Hello {raw_name},

This is a security confirmation that the password for your Morpheus account was successfully reset on {changed_at_display}.

What changed:
• Your previous password is no longer accepted.
• All previously active sessions and authentication tokens have been signed out automatically.

If you made this change, no further action is needed. You can sign in using your new password at https://morpheus.weareeb.tech/login.

If you did NOT authorize this password reset, contact your Morpheus campus administrator immediately.

—
The Morpheus Security & Engineering Team
https://morpheus.weareeb.tech
"""

    html_body = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Morpheus — Password Changed</title>
  <style>
    body {{
      margin: 0;
      padding: 0;
      background-color: #F7F5F2;
      font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
      color: #1E120C;
    }}
    .wrapper {{ width: 100%; background-color: #F7F5F2; padding: 40px 16px; }}
    .card {{
      max-width: 520px; margin: 0 auto; background-color: #FFFFFF;
      border-radius: 20px; border: 1px solid #EBE4DD;
      box-shadow: 0 12px 36px rgba(30, 18, 12, 0.07); overflow: hidden;
    }}
    .header {{
      background: linear-gradient(135deg, #24140D 0%, #160E0A 100%);
      padding: 32px 32px 24px 32px; text-align: center; border-bottom: 2px solid #EA7957;
    }}
    .brand {{ font-size: 22px; font-weight: 800; letter-spacing: 1.5px; color: #FBF8F5; margin: 0; }}
    .tagline {{ font-size: 11px; font-family: monospace; color: #EA7957; text-transform: uppercase; letter-spacing: 1px; margin-top: 4px; }}
    .content {{ padding: 36px 32px; }}
    h1 {{ font-size: 20px; font-weight: 700; color: #1A0E08; margin: 0 0 12px 0; }}
    p {{ font-size: 14px; line-height: 1.6; color: #4A3A31; margin: 0 0 16px 0; }}
    .security-notice {{
      background-color: #FDF9F6; border-left: 3px solid #EA7957;
      padding: 14px 16px; border-radius: 6px; margin: 20px 0;
    }}
    .security-notice p {{ font-size: 13px; color: #4A3A31; margin: 0 0 6px 0; }}
    .security-notice p:last-child {{ margin-bottom: 0; }}
    .footer {{ padding: 20px 32px 28px 32px; background-color: #FAF7F4; text-align: center; border-top: 1px solid #EFE9E4; }}
    .footer p {{ font-size: 11px; color: #8C7B72; margin: 0 0 6px 0; line-height: 1.4; }}
  </style>
</head>
<body>
  <div class="wrapper">
    <div class="card">
      <div class="header">
        <div class="brand">MORPHEUS</div>
        <div class="tagline">Account Security Notification</div>
      </div>
      <div class="content">
        <h1>Password Reset Confirmation</h1>
        <p>Hello <strong>{safe_html_name}</strong>,</p>
        <p>Your Morpheus account password was successfully updated on <strong>{safe_timestamp}</strong>.</p>
        <div class="security-notice">
          <p><strong>Active Sessions Revoked:</strong> All previous login sessions and access tokens have been signed out automatically.</p>
          <p>Sign in with your new password to resume using Morpheus.</p>
        </div>
        <p style="font-size: 12px; color: #8A7B72;">If you did not authorize this password change, contact your Morpheus administrator immediately.</p>
      </div>
      <div class="footer">
        <p>&copy; 2026 Morpheus Intelligent Campus Knowledge System.</p>
        <p>This is an automated security message. Replies to this address are not monitored.</p>
      </div>
    </div>
  </div>
</body>
</html>
"""
    return plaintext_body, html_body


def send_password_reset_confirmation_email(user: User, changed_at_display: str) -> bool:
    """Sends a password-change confirmation notification without disclosing secrets."""
    user_name = user.first_name or user.username
    plaintext_content, html_content = render_password_reset_confirmation_email_bodies(
        user_name=user_name,
        changed_at_display=changed_at_display,
    )
    return _dispatch_email(
        subject="Morpheus — Your Password Was Changed",
        plaintext_content=plaintext_content,
        html_content=html_content,
        to_email=user.email,
        log_label='password_reset_confirmation',
        user_id=str(user.id),
    )
