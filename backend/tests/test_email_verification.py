"""
Comprehensive Email OTP Verification Test Suite for Morpheus
Tests all security requirements, endpoints, rate limits, and verification flows.
"""

import time
import re
from datetime import timedelta
from django.utils import timezone
from django.test import TestCase, override_settings
from django.core import mail
from django.core.cache import cache
from django.conf import settings
from rest_framework.test import APIClient
from rest_framework import status

from accounts.models import User, EmailVerificationChallenge
from accounts.services.otp_service import (
    generate_secure_otp,
    compute_otp_digest,
    create_verification_challenge,
    resend_verification_otp,
    verify_otp_challenge,
    mask_email,
)


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    EMAIL_PROVIDER='smtp',
    OTP_EXPIRY_SECONDS=300,
    OTP_RESEND_COOLDOWN_SECONDS=60,
    OTP_MAX_ATTEMPTS=5,
    OTP_MAX_RESENDS_PER_HOUR=5,
)
class EmailVerificationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        mail.outbox.clear()

        # Create an existing grandfathered user
        self.verified_user = User.objects.create_user(
            username='verified_student',
            email='verified@morpheus.edu',
            password='StudentPassword123!',
            role='student',
            is_email_verified=True,
            email_verified_at=timezone.now(),
        )

    def test_student_registration_creates_pending_verification_user(self):
        """Registration must set is_email_verified=False, create a challenge, send OTP email, and not issue JWTs."""
        payload = {
            'username': 'newstudent',
            'email': 'newstudent@morpheus.edu',
            'password': 'SecurePassword123!',
            'password_confirm': 'SecurePassword123!',
            'first_name': 'New',
            'last_name': 'Student',
        }
        res = self.client.post('/api/v1/auth/register/', payload, format='json')
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)
        self.assertEqual(res.data.get('status'), 'pending_verification')
        self.assertIn('challenge_id', res.data)
        self.assertNotIn('tokens', res.data)
        self.assertNotIn('access', res.data)

        # Check DB User state
        user = User.objects.get(username='newstudent')
        self.assertFalse(user.is_email_verified)
        self.assertIsNone(user.email_verified_at)
        self.assertEqual(user.role, 'student')

        # Check Challenge state
        challenge = EmailVerificationChallenge.objects.get(id=res.data['challenge_id'])
        self.assertEqual(challenge.user, user)
        self.assertEqual(challenge.email, 'newstudent@morpheus.edu')
        self.assertIsNone(challenge.consumed_at)
        self.assertEqual(challenge.failed_attempts, 0)
        # Verify raw OTP is never stored in DB
        self.assertEqual(len(challenge.otp_digest), 64)  # SHA-256 hex digest length

        # Check Outbox
        self.assertEqual(len(mail.outbox), 1)
        sent_email = mail.outbox[0]
        self.assertEqual(sent_email.to, ['newstudent@morpheus.edu'])
        self.assertIn('Verify your email address', sent_email.subject)
        # Extract 6-digit OTP from email body
        otp_match = re.search(r'\b\d{6}\b', sent_email.body)
        self.assertIsNotNone(otp_match, "Email body should contain a 6-digit OTP")

    def test_registration_role_elevation_protection(self):
        """Public registration attempting to inject 'admin' or 'superadmin' must be forced to 'student'."""
        payload = {
            'username': 'attacker',
            'email': 'attacker@morpheus.edu',
            'password': 'AttackerPassword123!',
            'password_confirm': 'AttackerPassword123!',
            'role': 'admin',  # Attempting privilege escalation
        }
        res = self.client.post('/api/v1/auth/register/', payload, format='json')
        self.assertEqual(res.status_code, status.HTTP_201_CREATED)

        user = User.objects.get(username='attacker')
        self.assertEqual(user.role, 'student', "Role must be strictly forced to student")
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)

    def test_verify_with_correct_otp_succeeds(self):
        """Valid OTP verifies user, marks challenge consumed, and returns JWT tokens."""
        # 1. Register
        reg_payload = {
            'username': 'otptest',
            'email': 'otptest@morpheus.edu',
            'password': 'SecurePassword123!',
            'password_confirm': 'SecurePassword123!',
        }
        reg_res = self.client.post('/api/v1/auth/register/', reg_payload, format='json')
        challenge_id = reg_res.data['challenge_id']

        # Extract OTP from email
        sent_email = mail.outbox[0]
        otp = re.search(r'\b\d{6}\b', sent_email.body).group(0)

        # 2. Verify
        verify_payload = {
            'challenge_id': challenge_id,
            'email': 'otptest@morpheus.edu',
            'otp': otp,
        }
        verify_res = self.client.post('/api/v1/auth/verify-email/', verify_payload, format='json')
        self.assertEqual(verify_res.status_code, status.HTTP_200_OK)
        self.assertIn('tokens', verify_res.data)
        self.assertIn('access', verify_res.data['tokens'])
        self.assertIn('refresh', verify_res.data['tokens'])
        self.assertEqual(verify_res.data['user']['username'], 'otptest')
        self.assertTrue(verify_res.data['user']['is_email_verified'])

        # 3. Check DB
        user = User.objects.get(username='otptest')
        self.assertTrue(user.is_email_verified)
        self.assertIsNotNone(user.email_verified_at)

        challenge = EmailVerificationChallenge.objects.get(id=challenge_id)
        self.assertIsNotNone(challenge.consumed_at)

    def test_verify_with_incorrect_otp_fails_and_decrements_attempts(self):
        """Incorrect OTP returns 400 with remaining attempts count."""
        reg_payload = {
            'username': 'failtest',
            'email': 'failtest@morpheus.edu',
            'password': 'SecurePassword123!',
            'password_confirm': 'SecurePassword123!',
        }
        reg_res = self.client.post('/api/v1/auth/register/', reg_payload, format='json')
        challenge_id = reg_res.data['challenge_id']

        verify_payload = {
            'challenge_id': challenge_id,
            'email': 'failtest@morpheus.edu',
            'otp': '000000',  # Wrong OTP
        }
        res = self.client.post('/api/v1/auth/verify-email/', verify_payload, format='json')
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

        # Verify failed_attempts incremented
        challenge = EmailVerificationChallenge.objects.get(id=challenge_id)
        self.assertEqual(challenge.failed_attempts, 1)

    def test_lockout_after_max_failed_attempts(self):
        """5 failed OTP attempts locks out the challenge."""
        reg_payload = {
            'username': 'lockout',
            'email': 'lockout@morpheus.edu',
            'password': 'SecurePassword123!',
            'password_confirm': 'SecurePassword123!',
        }
        reg_res = self.client.post('/api/v1/auth/register/', reg_payload, format='json')
        challenge_id = reg_res.data['challenge_id']

        for i in range(4):
            res = self.client.post('/api/v1/auth/verify-email/', {
                'challenge_id': challenge_id,
                'email': 'lockout@morpheus.edu',
                'otp': f'{i}{i}{i}{i}{i}{i}',
            }, format='json')
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

        # 5th attempt exhausts attempts and triggers lockout (HTTP 429)
        res5 = self.client.post('/api/v1/auth/verify-email/', {
            'challenge_id': challenge_id,
            'email': 'lockout@morpheus.edu',
            'otp': '444444',
        }, format='json')
        self.assertEqual(res5.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        details5 = res5.data.get('error', {}).get('details', {})
        self.assertEqual(details5.get('code'), 'too_many_attempts')

        # 6th attempt remains locked out
        res6 = self.client.post('/api/v1/auth/verify-email/', {
            'challenge_id': challenge_id,
            'email': 'lockout@morpheus.edu',
            'otp': '999999',
        }, format='json')
        self.assertEqual(res6.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        details6 = res6.data.get('error', {}).get('details', {})
        self.assertEqual(details6.get('code'), 'too_many_attempts')

    def test_expired_otp_rejected(self):
        """Expired OTP challenges cannot be verified."""
        reg_payload = {
            'username': 'expiretest',
            'email': 'expiretest@morpheus.edu',
            'password': 'SecurePassword123!',
            'password_confirm': 'SecurePassword123!',
        }
        reg_res = self.client.post('/api/v1/auth/register/', reg_payload, format='json')
        challenge_id = reg_res.data['challenge_id']
        otp = re.search(r'\b\d{6}\b', mail.outbox[0].body).group(0)

        # Force challenge to expire in the past
        challenge = EmailVerificationChallenge.objects.get(id=challenge_id)
        challenge.expires_at = timezone.now() - timedelta(seconds=10)
        challenge.save()

        res = self.client.post('/api/v1/auth/verify-email/', {
            'challenge_id': challenge_id,
            'email': 'expiretest@morpheus.edu',
            'otp': otp,
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        error_details = res.data.get('error', {}).get('details', {})
        self.assertEqual(error_details.get('code'), 'challenge_expired')

    def test_consumed_otp_reuse_prevented(self):
        """A consumed OTP challenge cannot be reused."""
        reg_payload = {
            'username': 'reusetest',
            'email': 'reusetest@morpheus.edu',
            'password': 'SecurePassword123!',
            'password_confirm': 'SecurePassword123!',
        }
        reg_res = self.client.post('/api/v1/auth/register/', reg_payload, format='json')
        challenge_id = reg_res.data['challenge_id']
        otp = re.search(r'\b\d{6}\b', mail.outbox[0].body).group(0)

        # First verification succeeds
        res1 = self.client.post('/api/v1/auth/verify-email/', {
            'challenge_id': challenge_id,
            'email': 'reusetest@morpheus.edu',
            'otp': otp,
        }, format='json')
        self.assertEqual(res1.status_code, status.HTTP_200_OK)

        # Second verification fails
        res2 = self.client.post('/api/v1/auth/verify-email/', {
            'challenge_id': challenge_id,
            'email': 'reusetest@morpheus.edu',
            'otp': otp,
        }, format='json')
        self.assertEqual(res2.status_code, status.HTTP_400_BAD_REQUEST)
        error_details = res2.data.get('error', {}).get('details', {})
        self.assertEqual(error_details.get('code'), 'already_consumed')

    def test_challenge_cross_user_isolation(self):
        """User B cannot verify with User A's challenge."""
        reg_a = self.client.post('/api/v1/auth/register/', {
            'username': 'usera',
            'email': 'usera@morpheus.edu',
            'password': 'PasswordA123!',
            'password_confirm': 'PasswordA123!',
        }, format='json')

        reg_b = self.client.post('/api/v1/auth/register/', {
            'username': 'userb',
            'email': 'userb@morpheus.edu',
            'password': 'PasswordB123!',
            'password_confirm': 'PasswordB123!',
        }, format='json')

        otp_a = re.search(r'\b\d{6}\b', mail.outbox[0].body).group(0)

        # User B attempts to verify with User A's challenge and OTP
        res = self.client.post('/api/v1/auth/verify-email/', {
            'challenge_id': reg_a.data['challenge_id'],
            'email': 'userb@morpheus.edu',
            'otp': otp_a,
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

    def test_unverified_user_cannot_login(self):
        """Unverified user attempting to log in gets EMAIL_NOT_VERIFIED and challenge ID."""
        self.client.post('/api/v1/auth/register/', {
            'username': 'unverified_guy',
            'email': 'unverified@morpheus.edu',
            'password': 'Password123!',
            'password_confirm': 'Password123!',
        }, format='json')

        login_res = self.client.post('/api/v1/auth/login/', {
            'username': 'unverified_guy',
            'password': 'Password123!',
        }, format='json')

        self.assertEqual(login_res.status_code, status.HTTP_400_BAD_REQUEST)
        details = login_res.data.get('error', {}).get('details', {})
        code = details.get('code')
        if isinstance(code, list) and code:
            code = str(code[0])
        self.assertEqual(code, 'EMAIL_NOT_VERIFIED')
        self.assertIn('challenge_id', details)
        email = details.get('email')
        if isinstance(email, list) and email:
            email = str(email[0])
        self.assertEqual(email, 'unverified@morpheus.edu')

    def test_verified_user_can_login(self):
        """Grandfathered or verified user can log in normally."""
        login_res = self.client.post('/api/v1/auth/login/', {
            'username': 'verified_student',
            'password': 'StudentPassword123!',
        }, format='json')
        self.assertEqual(login_res.status_code, status.HTTP_200_OK)
        self.assertIn('tokens', login_res.data)
        self.assertTrue(login_res.data['user']['is_email_verified'])

    def test_resend_otp_enforces_cooldown(self):
        """Resending OTP before cooldown returns 429."""
        reg_res = self.client.post('/api/v1/auth/register/', {
            'username': 'cooldowntest',
            'email': 'cooldown@morpheus.edu',
            'password': 'Password123!',
            'password_confirm': 'Password123!',
        }, format='json')
        challenge_id = reg_res.data['challenge_id']

        # Immediate resend should be blocked by 60s cooldown
        res = self.client.post('/api/v1/auth/resend-otp/', {
            'challenge_id': challenge_id,
            'email': 'cooldown@morpheus.edu',
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        details = res.data.get('error', {}).get('details', {})
        self.assertEqual(details.get('code'), 'cooldown_active')
        self.assertTrue(res.has_header('Retry-After'))

    def test_resend_otp_after_cooldown_generates_new_challenge(self):
        """Resending OTP after cooldown invalidates previous challenge and creates new one."""
        reg_res = self.client.post('/api/v1/auth/register/', {
            'username': 'resendok',
            'email': 'resendok@morpheus.edu',
            'password': 'Password123!',
            'password_confirm': 'Password123!',
        }, format='json')
        challenge_id_1 = reg_res.data['challenge_id']

        # Fast forward challenge last_sent_at by 65 seconds
        c1 = EmailVerificationChallenge.objects.get(id=challenge_id_1)
        c1.last_sent_at = timezone.now() - timedelta(seconds=65)
        c1.save()

        initial_email_count = len(mail.outbox)

        # Now resend
        res = self.client.post('/api/v1/auth/resend-otp/', {
            'challenge_id': challenge_id_1,
            'email': 'resendok@morpheus.edu',
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertIn('challenge_id', res.data)
        challenge_id_2 = res.data['challenge_id']
        self.assertNotEqual(challenge_id_1, challenge_id_2)

        # New email should be sent
        self.assertEqual(len(mail.outbox), initial_email_count + 1)

        # Old challenge should be consumed/invalidated
        c1.refresh_from_db()
        self.assertIsNotNone(c1.consumed_at)

    def test_hourly_resend_limit_enforced(self):
        """Cannot resend more than 5 times within an hour."""
        user = User.objects.create_user(
            username='spammer',
            email='spammer@morpheus.edu',
            password='Password123!',
            role='student',
            is_email_verified=False,
        )

        # Create challenge with resend_count = 5
        challenge = EmailVerificationChallenge.objects.create(
            user=user,
            email=user.email,
            otp_digest='a' * 64,
            expires_at=timezone.now() + timedelta(minutes=5),
            last_sent_at=timezone.now() - timedelta(seconds=70),
            resend_count=5,
        )

        res = self.client.post('/api/v1/auth/resend-otp/', {
            'challenge_id': str(challenge.id),
            'email': user.email,
        }, format='json')
        self.assertEqual(res.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        details = res.data.get('error', {}).get('details', {})
        self.assertEqual(details.get('code'), 'rate_limited')

    def test_mask_email_utility(self):
        """mask_email correctly obfuscates email local parts."""
        self.assertEqual(mask_email('areeb@gmail.com'), 'a***b@gmail.com')
        self.assertEqual(mask_email('ab@gmail.com'), 'a***b@gmail.com')
        self.assertEqual(mask_email('a@gmail.com'), 'a***@gmail.com')
        self.assertEqual(mask_email(''), '')

    def test_cumulative_attempt_limits_persist_across_resends(self):
        """Failed attempts on an earlier challenge must carry over to resent challenges."""
        reg_res = self.client.post('/api/v1/auth/register/', {
            'username': 'cumulativetest',
            'email': 'cumulative@morpheus.edu',
            'password': 'Password123!',
            'password_confirm': 'Password123!',
        }, format='json')
        challenge_id_1 = reg_res.data['challenge_id']

        # Fail 2 attempts on initial challenge
        for _ in range(2):
            self.client.post('/api/v1/auth/verify-email/', {
                'challenge_id': challenge_id_1,
                'email': 'cumulative@morpheus.edu',
                'otp': '000000',
            }, format='json')

        # Fast forward last_sent_at by 65s for resend
        c1 = EmailVerificationChallenge.objects.get(id=challenge_id_1)
        c1.last_sent_at = timezone.now() - timedelta(seconds=65)
        c1.save()

        # Resend OTP
        resend_res = self.client.post('/api/v1/auth/resend-otp/', {
            'challenge_id': challenge_id_1,
            'email': 'cumulative@morpheus.edu',
        }, format='json')
        self.assertEqual(resend_res.status_code, status.HTTP_200_OK)
        challenge_id_2 = resend_res.data['challenge_id']

        # Verify new challenge inherited failed_attempts = 2
        c2 = EmailVerificationChallenge.objects.get(id=challenge_id_2)
        self.assertEqual(c2.failed_attempts, 2)

        # Fail 2 more attempts (total 4)
        for _ in range(2):
            res = self.client.post('/api/v1/auth/verify-email/', {
                'challenge_id': challenge_id_2,
                'email': 'cumulative@morpheus.edu',
                'otp': '111111',
            }, format='json')
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

        # 5th cumulative attempt triggers lockout on the resent challenge
        res_lockout = self.client.post('/api/v1/auth/verify-email/', {
            'challenge_id': challenge_id_2,
            'email': 'cumulative@morpheus.edu',
            'otp': '222222',
        }, format='json')
        self.assertEqual(res_lockout.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertEqual(res_lockout.data.get('error', {}).get('details', {}).get('code'), 'too_many_attempts')

    def test_suspended_account_blocked_from_verification_tokens(self):
        """A suspended user (is_active=False) cannot receive JWT tokens upon email verification."""
        user = User.objects.create_user(
            username='suspended_user',
            email='suspended@morpheus.edu',
            password='Password123!',
            role='student',
            is_active=False,  # Administratively deactivated
            is_email_verified=False
        )
        challenge, raw_otp = create_verification_challenge(user=user, purpose='registration_verification')

        res = self.client.post('/api/v1/auth/verify-email/', {
            'challenge_id': str(challenge.id),
            'email': user.email,
            'otp': raw_otp,
        }, format='json')

        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.assertNotIn('tokens', res.data)
        user.refresh_from_db()
        self.assertFalse(user.is_active, "User must remain suspended")

    def test_suspended_account_blocked_from_token_refresh(self):
        """A suspended user cannot use a refresh token to obtain new access tokens."""
        from rest_framework_simplejwt.tokens import RefreshToken
        user = User.objects.create_user(
            username='refresh_suspended',
            email='refresh_suspended@morpheus.edu',
            password='Password123!',
            role='student',
            is_active=True,
            is_email_verified=True
        )
        refresh = RefreshToken.for_user(user)

        # Administrator suspends the user
        user.is_active = False
        user.save()

        res = self.client.post('/api/v1/auth/refresh/', {
            'refresh': str(refresh)
        }, format='json')

        self.assertEqual(res.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_ip_rate_limiting_enforcement(self):
        """Client IP exceeding request limits triggers rate limit error."""
        from accounts.services.otp_service import check_ip_rate_limit, OTPRateLimitError
        abusive_ip = '198.51.100.42'

        # Seed 30 challenges under this IP
        user = User.objects.create_user(
            username='ip_test_user',
            email='iptest@morpheus.edu',
            password='Password123!',
            role='student'
        )
        for i in range(30):
            EmailVerificationChallenge.objects.create(
                user=user,
                email=user.email,
                otp_digest=f'digest_{i}' * 4,
                expires_at=timezone.now() + timedelta(minutes=5),
                ip_address=abusive_ip
            )

        with self.assertRaises(OTPRateLimitError):
            check_ip_rate_limit(abusive_ip, limit=30, window_minutes=15)

