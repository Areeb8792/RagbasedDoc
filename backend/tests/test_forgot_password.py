"""
Comprehensive Automated Test Suite for Morpheus Forgot Password & Email OTP Password Reset.

Covers:
- Reset OTP request for registered vs unregistered/disabled/unverified/admin emails
- Zero account enumeration across HTTP status, payload, error messages, resend, and verification lockouts
- Cryptographic OTP generation, HMAC digest storage, purpose binding, expiry, cooldown, cumulative lockout, rate limits
- Cross-purpose OTP isolation (registration, password_reset, admin_login_mfa)
- Short-lived single-use PasswordResetToken verification, binding, expiry, replay prevention, cross-account protection
- Django password validators & confirmation mismatch handling
- Password hash update, global session/JWT invalidation (access, cookie, refresh, token_version), no auto-login
- Password-change notification email & provider failure handling
- Concurrent OTP verification and reset token consumption safety
- Canonical administrator MFA & recovery policy preservation + audit log redaction
"""
import logging
import re
import threading
from datetime import timedelta
from unittest.mock import patch

from django.conf import settings
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import AuthSession, EmailVerificationChallenge, PasswordResetToken, User
from accounts.services.email_service import EmailDeliveryError
from accounts.services.otp_service import (
    OTPValidationError,
    complete_password_reset,
    verify_password_reset_otp,
)
from accounts.throttles import clear_emergency_throttle_cache
from audit.models import AuditLog


def _clear_test_caches():
    cache.clear()
    clear_emergency_throttle_cache()


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    EMAIL_PROVIDER='smtp',
    OTP_EXPIRY_SECONDS=300,
    OTP_RESEND_COOLDOWN_SECONDS=60,
    OTP_MAX_ATTEMPTS=5,
    OTP_AGGREGATE_MAX_ATTEMPTS=10,
    OTP_LOCKOUT_SECONDS=1800,
    PASSWORD_RESET_OTP_EXPIRY_SECONDS=300,
    PASSWORD_RESET_OTP_RESEND_COOLDOWN_SECONDS=60,
    PASSWORD_RESET_OTP_MAX_ATTEMPTS=5,
    PASSWORD_RESET_OTP_AGGREGATE_MAX_ATTEMPTS=10,
    PASSWORD_RESET_OTP_LOCKOUT_SECONDS=1800,
    PASSWORD_RESET_OTP_MAX_RESENDS_PER_HOUR=5,
    PASSWORD_RESET_TOKEN_EXPIRY_SECONDS=600,
    AUTH_COOKIE_SECURE=False,
)
class ForgotPasswordAndResetTests(TestCase):
    def setUp(self):
        _clear_test_caches()
        mail.outbox.clear()
        self.client = APIClient()

        self.student_password = 'Old!Student#Password2026'
        self.student = User.objects.create_user(
            username='reset_student',
            email='reset.student@morpheus.edu',
            password=self.student_password,
            first_name='Aarav',
            last_name='Mehta',
            is_email_verified=True,
            email_verified_at=timezone.now(),
        )
        self.other_password = 'Other!Student#Password2026'
        self.other_student = User.objects.create_user(
            username='other_student',
            email='other.student@morpheus.edu',
            password=self.other_password,
            is_email_verified=True,
            email_verified_at=timezone.now(),
        )
        self.inactive_student = User.objects.create_user(
            username='disabled_student',
            email='disabled.student@morpheus.edu',
            password='Disabled!Pass#2026',
            is_active=False,
            is_email_verified=True,
            email_verified_at=timezone.now(),
        )
        self.unverified_student = User.objects.create_user(
            username='unverified_student',
            email='unverified.student@morpheus.edu',
            password='Unverified!Pass#2026',
            is_active=True,
            is_email_verified=False,
        )
        self.admin_password = 'Canonical!Admin#Vault2026'
        self.admin = User.objects.create_superuser(
            username='admin',
            email='sayyedareeb90@gmail.com',
            password=self.admin_password,
        )

    @staticmethod
    def _extract_otp(email_msg) -> str:
        match = re.search(r'\b(\d{6})\b', email_msg.body)
        assert match is not None, "Expected 6-digit OTP in email body"
        return match.group(1)

    def _login_student(self, username=None, password=None):
        c = APIClient()
        res = c.post('/api/v1/auth/login/', {
            'username': username or self.student.username,
            'password': password or self.student_password,
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        return c, res

    def test_forgot_password_request_registered_sends_branded_otp_and_hashes_digest(self):
        res = self.client.post('/api/v1/auth/forgot-password/', {
            'email': '  Reset.Student@Morpheus.Edu  ',
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertTrue(res.data.get('success'))
        self.assertEqual(
            res.data.get('message'),
            'If an account exists with this email address, a verification code has been sent.',
        )
        self.assertNotIn('challenge_id', res.data)
        self.assertNotIn('masked_email', res.data)

        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        self.assertEqual(sent.to, ['reset.student@morpheus.edu'])
        self.assertEqual(sent.subject, 'Morpheus — Password Reset Verification Code')
        otp = self._extract_otp(sent)
        self.assertIn('5 minutes', sent.body)
        self.assertIn('Never share this code', sent.body)
        self.assertIn('did not request a password reset', sent.body)

        challenge = EmailVerificationChallenge.objects.get(user=self.student, purpose='password_reset')
        self.assertIsNone(challenge.consumed_at)
        self.assertEqual(len(challenge.otp_digest), 64)
        self.assertNotEqual(challenge.otp_digest, otp)
        self.assertNotIn(otp, challenge.otp_digest)

    def test_account_enumeration_resistance_across_request_resend_and_verify(self):
        unregistered = 'nobody.here@morpheus.edu'
        probe_emails = [
            self.student.email,
            unregistered,
            self.inactive_student.email,
            self.unverified_student.email,
            self.admin.email,
        ]
        responses = []
        for idx, addr in enumerate(probe_emails):
            c = APIClient()
            r = c.post('/api/v1/auth/forgot-password/', {'email': addr}, format='json', REMOTE_ADDR=f'10.0.1.{idx + 1}')
            self.assertEqual(r.status_code, status.HTTP_200_OK)
            responses.append(r.data)

        # Byte-for-byte identical payload structure and text for every email category
        for payload in responses[1:]:
            self.assertEqual(payload, responses[0])

        # Only verified active student received an email; inactive/unverified/admin/unregistered got none
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, [self.student.email])

        # Resend cooldown applies symmetrically to registered AND unregistered email
        r_res_real = self.client.post('/api/v1/auth/reset-password/resend-otp/', {'email': self.student.email}, format='json')
        _clear_test_caches()
        # Trigger initial request clock for unregistered again on clean throttle cache
        self.client.post('/api/v1/auth/forgot-password/', {'email': unregistered}, format='json')
        r_res_fake = self.client.post('/api/v1/auth/reset-password/resend-otp/', {'email': unregistered}, format='json')
        self.assertEqual(r_res_real.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(r_res_fake.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

        # Wrong OTP verification fails identically for real vs unregistered email up to 5-attempt lockout
        _clear_test_caches()
        self.client.post('/api/v1/auth/forgot-password/', {'email': self.student.email}, format='json')
        for attempt in range(4):
            v_real = self.client.post('/api/v1/auth/reset-password/verify-otp/', {
                'email': self.student.email,
                'otp': '999999',
            }, format='json')
            v_fake = self.client.post('/api/v1/auth/reset-password/verify-otp/', {
                'email': unregistered,
                'otp': '999999',
            }, format='json')
            self.assertEqual(v_real.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertEqual(v_fake.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertEqual(v_real.data['error']['message'], v_fake.data['error']['message'])
            self.assertNotIn('attempts_remaining', v_real.data)

        v5_real = self.client.post('/api/v1/auth/reset-password/verify-otp/', {'email': self.student.email, 'otp': '999999'}, format='json')
        v5_fake = self.client.post('/api/v1/auth/reset-password/verify-otp/', {'email': unregistered, 'otp': '999999'}, format='json')
        self.assertEqual(v5_real.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(v5_fake.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_full_reset_flow_invalidates_prior_sessions_and_sends_confirmation(self):
        # Student has two active login sessions (access + refresh tokens & cookies)
        old_client_1, login_1 = self._login_student()
        old_client_2, login_2 = self._login_student()
        old_access_1 = login_1.data['tokens']['access']
        old_refresh_1 = login_1.data['tokens']['refresh']
        old_access_2 = login_2.data['tokens']['access']
        old_refresh_2 = login_2.data['tokens']['refresh']

        old_client_1.credentials(HTTP_AUTHORIZATION=f'Bearer {old_access_1}')
        self.assertEqual(old_client_1.get('/api/v1/auth/me/').status_code, status.HTTP_200_OK)

        # 1. Request password reset OTP
        req_res = self.client.post('/api/v1/auth/forgot-password/', {'email': self.student.email}, format='json')
        self.assertEqual(req_res.status_code, status.HTTP_200_OK)
        otp = self._extract_otp(mail.outbox[-1])

        # 2. Verify OTP -> receives short-lived single-use reset_token, NO auto-login tokens
        ver_res = self.client.post('/api/v1/auth/reset-password/verify-otp/', {
            'email': self.student.email,
            'otp': otp,
        }, format='json')
        self.assertEqual(ver_res.status_code, status.HTTP_200_OK)
        self.assertIn('reset_token', ver_res.data)
        self.assertNotIn('tokens', ver_res.data)
        self.assertNotIn(settings.AUTH_ACCESS_COOKIE_NAME, ver_res.cookies)
        reset_token = ver_res.data['reset_token']

        # Replay of the same OTP fails
        replay_otp = self.client.post('/api/v1/auth/reset-password/verify-otp/', {
            'email': self.student.email,
            'otp': otp,
        }, format='json')
        self.assertEqual(replay_otp.status_code, status.HTTP_400_BAD_REQUEST)

        # ResetToken stored hashed in DB
        token_id = reset_token.split('.', 1)[0]
        token_record = PasswordResetToken.objects.get(id=token_id)
        self.assertNotEqual(token_record.token_digest, reset_token)
        self.assertNotIn(reset_token.split('.', 1)[1], token_record.token_digest)
        self.assertIsNone(token_record.consumed_at)

        # 3. Complete reset -> no tokens/cookies issued, user NOT auto-logged in
        new_password = 'BrandNew!Vault#Password2026'
        reset_res = self.client.post('/api/v1/auth/reset-password/', {
            'email': self.student.email,
            'reset_token': reset_token,
            'new_password': new_password,
            'new_password_confirm': new_password,
        }, format='json')
        self.assertEqual(reset_res.status_code, status.HTTP_200_OK)
        self.assertTrue(reset_res.data.get('reauthentication_required'))
        self.assertNotIn('tokens', reset_res.data)
        self.assertNotIn('access', reset_res.data)

        # Confirmation email sent without including new_password or reset_token
        conf_mail = mail.outbox[-1]
        self.assertEqual(conf_mail.to, [self.student.email])
        self.assertEqual(conf_mail.subject, 'Morpheus — Your Password Was Changed')
        self.assertNotIn(new_password, conf_mail.body)
        self.assertNotIn(reset_token, conf_mail.body)
        self.assertNotIn(otp, conf_mail.body)

        # Old password rejected, new password accepted
        self.assertEqual(
            self.client.post('/api/v1/auth/login/', {'username': self.student.username, 'password': self.student_password}, format='json').status_code,
            status.HTTP_400_BAD_REQUEST,
        )
        new_login = self.client.post('/api/v1/auth/login/', {'username': self.student.username, 'password': new_password}, format='json')
        self.assertEqual(new_login.status_code, status.HTTP_200_OK)

        # All previously issued access & refresh tokens + sessions must be rejected immediately
        self.student.refresh_from_db()
        self.assertGreater(self.student.token_version, 1)
        self.assertIsNotNone(self.student.last_password_change_at)
        self.assertEqual(AuthSession.objects.filter(user=self.student, revoked_at__isnull=False).count(), 2)

        self.assertEqual(old_client_1.get('/api/v1/auth/me/').status_code, status.HTTP_401_UNAUTHORIZED)
        old_client_2.credentials(HTTP_AUTHORIZATION=f'Bearer {old_access_2}')
        self.assertEqual(old_client_2.get('/api/v1/auth/me/').status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.client.post('/api/v1/auth/refresh/', {'refresh': old_refresh_1}, format='json').status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(self.client.post('/api/v1/auth/refresh/', {'refresh': old_refresh_2}, format='json').status_code, status.HTTP_401_UNAUTHORIZED)

        # Reset token replay must fail
        reuse_res = self.client.post('/api/v1/auth/reset-password/', {
            'reset_token': reset_token,
            'new_password': 'Another!Strong#Password99',
            'new_password_confirm': 'Another!Strong#Password99',
        }, format='json')
        self.assertEqual(reuse_res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_expired_otp_and_expired_reset_token_rejected(self):
        self.client.post('/api/v1/auth/forgot-password/', {'email': self.student.email}, format='json')
        otp = self._extract_otp(mail.outbox[-1])
        ch = EmailVerificationChallenge.objects.get(user=self.student, purpose='password_reset')
        ch.expires_at = timezone.now() - timedelta(seconds=5)
        ch.save(update_fields=['expires_at'])

        res_exp_otp = self.client.post('/api/v1/auth/reset-password/verify-otp/', {
            'email': self.student.email,
            'otp': otp,
        }, format='json')
        self.assertEqual(res_exp_otp.status_code, status.HTTP_400_BAD_REQUEST)

        # Issue fresh challenge after advancing clock past expiry
        ch.expires_at = timezone.now() + timedelta(minutes=5)
        ch.save(update_fields=['expires_at'])
        res_ok = self.client.post('/api/v1/auth/reset-password/verify-otp/', {
            'email': self.student.email,
            'otp': otp,
        }, format='json')
        self.assertEqual(res_ok.status_code, status.HTTP_200_OK)
        token = res_ok.data['reset_token']

        # Expire reset token
        token_id = token.split('.', 1)[0]
        PasswordResetToken.objects.filter(id=token_id).update(expires_at=timezone.now() - timedelta(seconds=1))
        res_exp_tok = self.client.post('/api/v1/auth/reset-password/', {
            'reset_token': token,
            'new_password': 'Valid!NewPassword2026',
            'new_password_confirm': 'Valid!NewPassword2026',
        }, format='json')
        self.assertEqual(res_exp_tok.status_code, status.HTTP_400_BAD_REQUEST)

    def test_previous_otp_invalidated_on_replacement_and_cumulative_lockout_enforced(self):
        self.client.post('/api/v1/auth/forgot-password/', {'email': self.student.email}, format='json')
        otp1 = self._extract_otp(mail.outbox[-1])

        # Fail 3 times on challenge 1
        for _ in range(3):
            r = self.client.post('/api/v1/auth/reset-password/verify-otp/', {'email': self.student.email, 'otp': '000001'}, format='json')
            self.assertEqual(r.status_code, status.HTTP_400_BAD_REQUEST)

        # Advance last_sent_at past 60s and resend -> invalidates OTP1 and carries failed_attempts=3
        ch1 = EmailVerificationChallenge.objects.get(user=self.student, purpose='password_reset')
        EmailVerificationChallenge.objects.filter(pk=ch1.pk).update(last_sent_at=timezone.now() - timedelta(seconds=65))
        res_resend = self.client.post('/api/v1/auth/reset-password/resend-otp/', {'email': self.student.email}, format='json')
        self.assertEqual(res_resend.status_code, status.HTTP_200_OK)
        otp2 = self._extract_otp(mail.outbox[-1])
        self.assertNotEqual(otp1, otp2)

        # Old OTP1 must be rejected cleanly
        r_old = self.client.post('/api/v1/auth/reset-password/verify-otp/', {'email': self.student.email, 'otp': otp1}, format='json')
        self.assertEqual(r_old.status_code, status.HTTP_400_BAD_REQUEST)

        # Note: attempting otp1 counted as attempt #4 on ch2; 1 more wrong attempt (#5) triggers cumulative lockout (429)
        r_lock = self.client.post('/api/v1/auth/reset-password/verify-otp/', {'email': self.student.email, 'otp': '000002'}, format='json')
        self.assertEqual(r_lock.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

        # Even valid OTP2 cannot succeed once locked out
        r_after_lock = self.client.post('/api/v1/auth/reset-password/verify-otp/', {'email': self.student.email, 'otp': otp2}, format='json')
        self.assertEqual(r_after_lock.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_cross_purpose_otp_isolation_strictly_enforced(self):
        # 1. Registration OTP cannot be used against password reset
        reg_res = self.client.post('/api/v1/auth/register/', {
            'username': 'crosspurpose',
            'email': 'cross.purpose@morpheus.edu',
            'password': 'Strong!RegPass#2026',
            'password_confirm': 'Strong!RegPass#2026',
        }, format='json')
        self.assertEqual(reg_res.status_code, status.HTTP_201_CREATED)
        reg_otp = self._extract_otp(mail.outbox[-1])

        res_pw_from_reg = self.client.post('/api/v1/auth/reset-password/verify-otp/', {
            'email': 'cross.purpose@morpheus.edu',
            'otp': reg_otp,
        }, format='json')
        self.assertEqual(res_pw_from_reg.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertNotIn('reset_token', res_pw_from_reg.data)

        # 2. Password reset OTP cannot be used to verify registration or bypass admin MFA
        self.client.post('/api/v1/auth/forgot-password/', {'email': self.student.email}, format='json')
        pw_otp = self._extract_otp(mail.outbox[-1])
        pw_ch = EmailVerificationChallenge.objects.get(user=self.student, purpose='password_reset')

        res_reg_from_pw = self.client.post('/api/v1/auth/verify-email/', {
            'challenge_id': str(pw_ch.id),
            'email': self.student.email,
            'otp': pw_otp,
        }, format='json')
        self.assertEqual(res_reg_from_pw.status_code, status.HTTP_400_BAD_REQUEST)

        res_mfa_from_pw = self.client.post('/api/v1/auth/admin/verify-login-otp/', {
            'challenge_id': str(pw_ch.id),
            'otp': pw_otp,
        }, format='json')
        self.assertEqual(res_mfa_from_pw.status_code, status.HTTP_400_BAD_REQUEST)

    def test_reset_credential_cross_account_and_without_otp_blocked(self):
        # Without OTP verification
        res_no_otp = self.client.post('/api/v1/auth/reset-password/', {
            'email': self.student.email,
            'reset_token': '00000000-0000-0000-0000-000000000000.fabricatedsecret',
            'new_password': 'Strong!NewPass#2026',
            'new_password_confirm': 'Strong!NewPass#2026',
        }, format='json')
        self.assertEqual(res_no_otp.status_code, status.HTTP_400_BAD_REQUEST)

        # Cross-account token attempt (Alice's reset_token submitted with Bob's email)
        self.client.post('/api/v1/auth/forgot-password/', {'email': self.student.email}, format='json')
        otp = self._extract_otp(mail.outbox[-1])
        ver = self.client.post('/api/v1/auth/reset-password/verify-otp/', {'email': self.student.email, 'otp': otp}, format='json')
        alice_token = ver.data['reset_token']

        cross = self.client.post('/api/v1/auth/reset-password/', {
            'email': self.other_student.email,
            'reset_token': alice_token,
            'new_password': 'Attacker!NewPass#2026',
            'new_password_confirm': 'Attacker!NewPass#2026',
        }, format='json')
        self.assertEqual(cross.status_code, status.HTTP_400_BAD_REQUEST)
        self.other_student.refresh_from_db()
        self.assertTrue(self.other_student.check_password(self.other_password))

    def test_password_validation_and_mismatch_do_not_consume_valid_reset_token(self):
        self.client.post('/api/v1/auth/forgot-password/', {'email': self.student.email}, format='json')
        otp = self._extract_otp(mail.outbox[-1])
        ver = self.client.post('/api/v1/auth/reset-password/verify-otp/', {'email': self.student.email, 'otp': otp}, format='json')
        token = ver.data['reset_token']

        # Mismatch
        r_mis = self.client.post('/api/v1/auth/reset-password/', {
            'reset_token': token,
            'new_password': 'Valid!StrongPass2026',
            'new_password_confirm': 'Different!StrongPass2026',
        }, format='json')
        self.assertEqual(r_mis.status_code, status.HTTP_400_BAD_REQUEST)

        # Common / weak password rejected by Django AUTH_PASSWORD_VALIDATORS
        r_weak = self.client.post('/api/v1/auth/reset-password/', {
            'reset_token': token,
            'new_password': 'Password123',
            'new_password_confirm': 'Password123',
        }, format='json')
        self.assertEqual(r_weak.status_code, status.HTTP_400_BAD_REQUEST)

        # Legitimate retry with strong password still succeeds because token wasn't burned by validation typo
        r_ok = self.client.post('/api/v1/auth/reset-password/', {
            'reset_token': token,
            'new_password': 'Strong!RetryVault#2026',
            'new_password_confirm': 'Strong!RetryVault#2026',
        }, format='json')
        self.assertEqual(r_ok.status_code, status.HTTP_200_OK)

    def test_disabled_unverified_and_admin_protection_and_mfa_preserved(self):
        # 1. Suspended user disabled mid-flow cannot complete reset and stays inactive
        self.client.post('/api/v1/auth/forgot-password/', {'email': self.student.email}, format='json')
        otp = self._extract_otp(mail.outbox[-1])
        ver = self.client.post('/api/v1/auth/reset-password/verify-otp/', {'email': self.student.email, 'otp': otp}, format='json')
        token = ver.data['reset_token']

        self.student.is_active = False
        self.student.save(update_fields=['is_active'])
        r_susp = self.client.post('/api/v1/auth/reset-password/', {
            'reset_token': token,
            'new_password': 'Strong!NewPass#2026',
            'new_password_confirm': 'Strong!NewPass#2026',
        }, format='json')
        self.assertEqual(r_susp.status_code, status.HTTP_400_BAD_REQUEST)
        self.student.refresh_from_db()
        self.assertFalse(self.student.is_active)
        self.assertTrue(self.student.check_password(self.student_password))

        # 2. Unverified account remains unverified
        self.client.post('/api/v1/auth/forgot-password/', {'email': self.unverified_student.email}, format='json')
        self.unverified_student.refresh_from_db()
        self.assertFalse(self.unverified_student.is_email_verified)

        # 3. Canonical admin cannot self-reset via web forgot-password (preserves MFA & recover_admin_access CLI)
        mail.outbox.clear()
        res_adm = self.client.post('/api/v1/auth/forgot-password/', {'email': self.admin.email}, format='json')
        self.assertEqual(res_adm.status_code, status.HTTP_200_OK)
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(EmailVerificationChallenge.objects.filter(user=self.admin, purpose='password_reset').count(), 0)

        # Admin still logs in normally with password + admin_login_mfa OTP
        adm_login = self.client.post('/api/v1/auth/login/', {'username': 'admin', 'password': self.admin_password}, format='json')
        self.assertEqual(adm_login.status_code, status.HTTP_200_OK)
        self.assertTrue(adm_login.data.get('mfa_required'))
        adm_otp = self._extract_otp(mail.outbox[-1])
        adm_mfa = self.client.post('/api/v1/auth/admin/verify-login-otp/', {
            'challenge_id': adm_login.data['challenge_id'],
            'otp': adm_otp,
        }, format='json')
        self.assertEqual(adm_mfa.status_code, status.HTTP_200_OK)
        call_command('ensure_canonical_admin')
        self.admin.refresh_from_db()
        self.assertEqual(self.admin.role, 'admin')

    def test_rate_limiting_per_ip_and_hourly_request_cap(self):
        # Per-IP challenge cap
        abusive_ip = '203.0.113.77'
        for i in range(40):
            EmailVerificationChallenge.objects.create(
                user=self.student,
                email=self.student.email,
                otp_digest=f'cap_{i}' * 4,
                expires_at=timezone.now() + timedelta(minutes=5),
                ip_address=abusive_ip,
                purpose='password_reset',
            )
        from accounts.services.otp_service import OTPRateLimitError, check_ip_rate_limit
        with self.assertRaises(OTPRateLimitError):
            check_ip_rate_limit(abusive_ip, limit=40, window_minutes=15)

        # Hourly per-email request cap via API returns 429 cleanly
        _clear_test_caches()
        for idx in range(6):
            r = self.client.post('/api/v1/auth/forgot-password/', {'email': f'nobody{idx}@morpheus.edu'}, format='json')
            self.assertEqual(r.status_code, status.HTTP_200_OK)

        # Same email requested 7 times within an hour hits per-email cap -> 429
        _clear_test_caches()
        target = 'cap.check@morpheus.edu'
        for _ in range(6):
            r = self.client.post('/api/v1/auth/forgot-password/', {'email': target}, format='json', REMOTE_ADDR='10.2.0.1')
            self.assertEqual(r.status_code, status.HTTP_200_OK)
        r_over = self.client.post('/api/v1/auth/forgot-password/', {'email': target}, format='json', REMOTE_ADDR='10.2.0.2')
        self.assertEqual(r_over.status_code, status.HTTP_429_TOO_MANY_REQUESTS)

    def test_email_provider_failure_handling_and_audit_secret_hygiene(self):
        # OTP delivery failure consumes challenge cleanly and returns 503
        with patch('accounts.views.send_otp_verification_email', side_effect=EmailDeliveryError('Resend down')):
            res = self.client.post('/api/v1/auth/forgot-password/', {'email': self.student.email}, format='json')
        self.assertEqual(res.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertEqual(
            EmailVerificationChallenge.objects.filter(user=self.student, purpose='password_reset', consumed_at__isnull=True).count(),
            0,
        )

        # Successful request + verify + confirm where confirmation notification fails transiently
        _clear_test_caches()
        mail.outbox.clear()
        with self.assertLogs('accounts', level=logging.INFO) as captured_logs:
            self.client.post('/api/v1/auth/forgot-password/', {'email': self.student.email}, format='json')
            otp = self._extract_otp(mail.outbox[-1])
            ver = self.client.post('/api/v1/auth/reset-password/verify-otp/', {'email': self.student.email, 'otp': otp}, format='json')
            reset_token = ver.data['reset_token']
            new_pw = 'Log!Hygiene#Pass2026'
            with patch('accounts.views.send_password_reset_confirmation_email', side_effect=EmailDeliveryError('Transient fail')):
                conf = self.client.post('/api/v1/auth/reset-password/', {
                    'reset_token': reset_token,
                    'new_password': new_pw,
                    'new_password_confirm': new_pw,
                }, format='json')
        self.assertEqual(conf.status_code, status.HTTP_200_OK)
        joined_logs = '\n'.join(captured_logs.output)
        self.assertNotIn(otp, joined_logs)
        self.assertNotIn(new_pw, joined_logs)
        self.assertNotIn(reset_token.split('.', 1)[1], joined_logs)

        for entry in AuditLog.objects.filter(action__startswith='password_reset'):
            serialized = str(entry.metadata)
            self.assertNotIn(otp, serialized)
            self.assertNotIn(new_pw, serialized)
            self.assertNotIn(reset_token, serialized)


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    EMAIL_PROVIDER='smtp',
)
class ForgotPasswordConcurrencyTests(TransactionTestCase):
    def test_concurrent_otp_verification_and_reset_token_single_use(self):
        _clear_test_caches()
        user = User.objects.create_user(
            username='concurrent_student',
            email='concurrent@morpheus.edu',
            password='Old!Concurrent#2026',
            is_email_verified=True,
            email_verified_at=timezone.now(),
        )
        c = APIClient()
        mail.outbox.clear()
        c.post('/api/v1/auth/forgot-password/', {'email': user.email}, format='json')
        otp = re.search(r'\b(\d{6})\b', mail.outbox[-1].body).group(1)

        tokens = []
        errors = []
        lock = threading.Lock()
        barrier = threading.Barrier(6)

        def verify_worker():
            try:
                barrier.wait(timeout=5)
                _u, _ch, tok, _ttl = verify_password_reset_otp(email=user.email, otp=otp)
                with lock:
                    tokens.append(tok)
            except Exception as exc:
                with lock:
                    errors.append(type(exc).__name__)
            finally:
                connection.close()

        threads = [threading.Thread(target=verify_worker) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        if connection.vendor == 'postgresql':
            self.assertEqual(len(tokens), 1, f"Expected exactly 1 token under concurrent OTP verify, got {len(tokens)}")
        else:
            self.assertLessEqual(len(tokens), 1)
            if not tokens:
                _, _, tok, _ = verify_password_reset_otp(email=user.email, otp=otp)
                tokens.append(tok)

        valid_token = tokens[0]

        # Concurrent password resets using that single valid token
        reset_ok = []
        reset_err = []
        barrier2 = threading.Barrier(6)

        def reset_worker():
            try:
                barrier2.wait(timeout=5)
                complete_password_reset(
                    reset_token=valid_token,
                    new_password='Concurrent!Final#2026',
                    new_password_confirm='Concurrent!Final#2026',
                )
                with lock:
                    reset_ok.append(True)
            except Exception as exc:
                with lock:
                    reset_err.append(type(exc).__name__)
            finally:
                connection.close()

        threads2 = [threading.Thread(target=reset_worker) for _ in range(6)]
        for t in threads2:
            t.start()
        for t in threads2:
            t.join()

        self.assertEqual(len(reset_ok), 1, f"Reset token must succeed at most once concurrently; errors={reset_err}")
        user.refresh_from_db()
        self.assertTrue(user.check_password('Concurrent!Final#2026'))
