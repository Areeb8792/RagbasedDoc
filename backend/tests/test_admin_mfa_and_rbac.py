"""
Comprehensive Regression Test Suite for Exclusive Canonical Administrator,
Mandatory Login MFA, Session Lifecycle, and RBAC Isolation (ADM-01 .. ADM-30).
"""
import glob
import re
import threading
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.core import mail
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import IntegrityError, connection
from django.db.models import Q
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from accounts.models import AuthSession, EmailVerificationChallenge, User
from accounts.services.email_service import EmailDeliveryError
from accounts.services.otp_service import OTPValidationError, verify_admin_login_mfa_challenge
from documents.models import Document


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    EMAIL_PROVIDER='smtp',
    OTP_EXPIRY_SECONDS=300,
    ADMIN_OTP_EXPIRY_SECONDS=300,
    OTP_RESEND_COOLDOWN_SECONDS=60,
    ADMIN_OTP_RESEND_COOLDOWN_SECONDS=60,
    OTP_MAX_ATTEMPTS=5,
    ADMIN_OTP_MAX_ATTEMPTS=5,
    OTP_MAX_RESENDS_PER_HOUR=5,
    ADMIN_OTP_MAX_RESENDS_PER_HOUR=5,
    ADMIN_OTP_AGGREGATE_MAX_ATTEMPTS=10,
    ADMIN_OTP_LOCKOUT_SECONDS=1800,
    AUTH_COOKIE_SECURE=False,
)
class AdminMfaAndRbacTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        mail.outbox.clear()
        self.admin_password = 'Canonical!Admin#2026Vault'
        self.admin = User.objects.create_superuser(
            username='admin',
            email='sayyedareeb90@gmail.com',
            password=self.admin_password,
        )
        self.student_password = 'Student!Valid#2026Pass'
        self.student = User.objects.create_user(
            username='verified_student',
            email='verified.student@morpheus.edu',
            password=self.student_password,
            is_email_verified=True,
            email_verified_at=timezone.now(),
        )

    def _extract_latest_otp(self) -> str:
        self.assertGreater(len(mail.outbox), 0)
        match = re.search(r'\b(\d{6})\b', mail.outbox[-1].body)
        self.assertIsNotNone(match)
        return match.group(1)

    def _admin_login_complete(self, client=None):
        c = client or self.client
        res1 = c.post('/api/v1/auth/login/', {
            'username': 'admin',
            'password': self.admin_password,
        }, format='json')
        self.assertEqual(res1.status_code, status.HTTP_200_OK)
        self.assertTrue(res1.data.get('mfa_required'))
        otp = self._extract_latest_otp()
        res2 = c.post('/api/v1/auth/admin/verify-login-otp/', {
            'challenge_id': res1.data['challenge_id'],
            'otp': otp,
        }, format='json')
        self.assertEqual(res2.status_code, status.HTTP_200_OK)
        return res2

    def test_adm_01_02_03_single_canonical_admin_invariant(self):
        priv_qs = User.objects.filter(
            Q(role__in=['admin', 'superadmin']) | Q(is_staff=True) | Q(is_superuser=True)
        )
        self.assertEqual(priv_qs.count(), 1)
        canonical = priv_qs.first()
        self.assertEqual(canonical.username, 'admin')
        self.assertEqual(canonical.email, 'sayyedareeb90@gmail.com')
        self.assertEqual(canonical.role, 'admin')

    def test_adm_04_05_06_reserved_identity_and_case_variants_blocked(self):
        for uname, email in [
            ('other_user', 'sayyedareeb90@gmail.com'),
            ('other_user2', 'SayyedAreeb90@GMAIL.COM'),
            ('admin', 'attacker@morpheus.edu'),
            ('ADMIN', 'attacker2@morpheus.edu'),
            ('Admin', 'SAYYEDAREEB90@gmail.com'),
        ]:
            res = self.client.post('/api/v1/auth/register/', {
                'username': uname,
                'email': email,
                'password': 'ValidStrong!Pass2026',
                'password_confirm': 'ValidStrong!Pass2026',
            }, format='json')
            self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

        # Manager & DB layer must also block reserved identity
        with self.assertRaises((ValidationError, IntegrityError)):
            User.objects.create_user(username='Admin', email='fake@morpheus.edu', password='ValidStrong!Pass2026')
        with self.assertRaises((ValidationError, IntegrityError)):
            User.objects.create_user(username='fakeuser', email='SayyedAreeb90@gmail.com', password='ValidStrong!Pass2026')

    def test_adm_07_08_privilege_escalation_and_unauthorized_admin_creation_blocked(self):
        # 1. Public registration cannot inject role/is_staff/is_superuser
        res_reg = self.client.post('/api/v1/auth/register/', {
            'username': 'sneaky_user',
            'email': 'sneaky@morpheus.edu',
            'password': 'ValidStrong!Pass2026',
            'password_confirm': 'ValidStrong!Pass2026',
            'role': 'admin',
            'is_staff': True,
            'is_superuser': True,
        }, format='json')
        self.assertEqual(res_reg.status_code, status.HTTP_201_CREATED)
        sneaky = User.objects.get(username='sneaky_user')
        self.assertEqual(sneaky.role, 'student')
        self.assertFalse(sneaky.is_staff)
        self.assertFalse(sneaky.is_superuser)

        # 2. Student cannot update role via /auth/me/
        self.client.force_authenticate(user=self.student)
        self.client.patch('/api/v1/auth/me/', {
            'role': 'admin', 'is_staff': True, 'is_superuser': True,
            'username': 'admin', 'email': 'sayyedareeb90@gmail.com',
        }, format='json')
        self.student.refresh_from_db()
        self.assertEqual(self.student.role, 'student')
        self.assertFalse(self.student.is_staff)

        # 3. Admin cannot escalate anyone to superadmin/admin or grant staff flags via /admin/users/<id>/
        admin_client = APIClient()
        self._admin_login_complete(admin_client)
        res_esc = admin_client.patch(f'/api/v1/auth/admin/users/{self.student.id}/', {'role': 'admin'}, format='json')
        self.assertEqual(res_esc.status_code, status.HTTP_403_FORBIDDEN)
        res_sup = admin_client.patch(f'/api/v1/auth/admin/users/{self.admin.id}/', {'role': 'superadmin'}, format='json')
        self.assertEqual(res_sup.status_code, status.HTTP_403_FORBIDDEN)

        # 4. create_superuser rejects non-canonical second admin
        with self.assertRaises((ValidationError, IntegrityError)):
            User.objects.create_superuser(username='admin2', email='admin2@morpheus.edu', password='ValidStrong!Pass2026')

    def test_adm_09_10_rbac_functionality_preserved(self):
        # Student denied admin endpoints
        stu_client = APIClient()
        stu_login = stu_client.post('/api/v1/auth/login/', {
            'username': self.student.username,
            'password': self.student_password,
        }, format='json')
        self.assertEqual(stu_login.status_code, status.HTTP_200_OK)
        self.assertEqual(stu_client.get('/api/v1/admin/analytics/overview/').status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(stu_client.get('/api/v1/admin/audit-logs/').status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(stu_client.get('/api/v1/auth/admin/users/').status_code, status.HTTP_403_FORBIDDEN)

        # Verified MFA admin retains dashboard, analytics, audit logs, and student suspension
        admin_client = APIClient()
        self._admin_login_complete(admin_client)
        self.assertEqual(admin_client.get('/api/v1/admin/analytics/overview/').status_code, status.HTTP_200_OK)
        self.assertEqual(admin_client.get('/api/v1/admin/audit-logs/').status_code, status.HTTP_200_OK)
        self.assertEqual(admin_client.get('/api/v1/auth/admin/users/').status_code, status.HTTP_200_OK)
        suspend_res = admin_client.patch(f'/api/v1/auth/admin/users/{self.student.id}/', {'is_active': False}, format='json')
        self.assertEqual(suspend_res.status_code, status.HTTP_200_OK)
        self.student.refresh_from_db()
        self.assertFalse(self.student.is_active)

    def test_adm_11_12_13_21_admin_password_alone_no_tokens_and_every_login_requires_otp(self):
        res1 = self.client.post('/api/v1/auth/login/', {
            'username': 'admin',
            'password': self.admin_password,
        }, format='json')
        self.assertEqual(res1.status_code, status.HTTP_200_OK)
        self.assertTrue(res1.data.get('mfa_required'))
        self.assertNotIn('tokens', res1.data)
        self.assertNotIn('access', res1.data)
        self.assertNotIn('refresh', res1.data)
        self.assertNotIn(settings.AUTH_ACCESS_COOKIE_NAME, res1.cookies)
        self.assertNotIn(settings.AUTH_REFRESH_COOKIE_NAME, res1.cookies)
        self.assertEqual(self.client.get('/api/v1/admin/analytics/overview/').status_code, status.HTTP_401_UNAUTHORIZED)

        otp1 = self._extract_latest_otp()
        res2 = self.client.post('/api/v1/auth/admin/verify-login-otp/', {
            'challenge_id': res1.data['challenge_id'],
            'otp': otp1,
        }, format='json')
        self.assertEqual(res2.status_code, status.HTTP_200_OK)
        self.assertIn(settings.AUTH_ACCESS_COOKIE_NAME, res2.cookies)
        self.assertEqual(self.client.get('/api/v1/admin/analytics/overview/').status_code, status.HTTP_200_OK)

        # ADM-21: A second fresh login MUST still require a fresh OTP (advance past cooldown)
        ch1 = EmailVerificationChallenge.objects.get(id=res1.data['challenge_id'])
        EmailVerificationChallenge.objects.filter(id=ch1.id).update(last_sent_at=timezone.now() - timedelta(seconds=65))
        c2 = APIClient()
        res3 = c2.post('/api/v1/auth/login/', {'username': 'admin', 'password': self.admin_password}, format='json')
        self.assertTrue(res3.data.get('mfa_required'))
        self.assertNotEqual(res3.data['challenge_id'], res1.data['challenge_id'])
        self.assertNotIn('tokens', res3.data)

    def test_adm_14_15_16_20_otp_validation_expiry_replay_and_purpose_binding(self):
        # Login step 1
        res1 = self.client.post('/api/v1/auth/login/', {'username': 'admin', 'password': self.admin_password}, format='json')
        ch_id = res1.data['challenge_id']
        valid_otp = self._extract_latest_otp()

        # ADM-14: Wrong OTP rejected
        bad = self.client.post('/api/v1/auth/admin/verify-login-otp/', {'challenge_id': ch_id, 'otp': '000000'}, format='json')
        self.assertEqual(bad.status_code, status.HTTP_400_BAD_REQUEST)

        # ADM-15: Expired OTP rejected
        ch = EmailVerificationChallenge.objects.get(id=ch_id)
        ch.expires_at = timezone.now() - timedelta(seconds=5)
        ch.save()
        exp = self.client.post('/api/v1/auth/admin/verify-login-otp/', {'challenge_id': ch_id, 'otp': valid_otp}, format='json')
        self.assertEqual(exp.status_code, status.HTTP_400_BAD_REQUEST)

        # ADM-16: Unexpire, consume once, then replay must fail
        ch.expires_at = timezone.now() + timedelta(minutes=5)
        ch.save()
        ok = self.client.post('/api/v1/auth/admin/verify-login-otp/', {'challenge_id': ch_id, 'otp': valid_otp}, format='json')
        self.assertEqual(ok.status_code, status.HTTP_200_OK)
        replay = self.client.post('/api/v1/auth/admin/verify-login-otp/', {'challenge_id': ch_id, 'otp': valid_otp}, format='json')
        self.assertEqual(replay.status_code, status.HTTP_400_BAD_REQUEST)

        # ADM-20: Registration OTP cannot authenticate admin login MFA
        reg_res = self.client.post('/api/v1/auth/register/', {
            'username': 'normalstu',
            'email': 'normalstu@morpheus.edu',
            'password': 'ValidStrong!Pass2026',
            'password_confirm': 'ValidStrong!Pass2026',
        }, format='json')
        reg_otp = self._extract_latest_otp()
        cross = self.client.post('/api/v1/auth/admin/verify-login-otp/', {
            'challenge_id': reg_res.data['challenge_id'],
            'otp': reg_otp,
        }, format='json')
        self.assertEqual(cross.status_code, status.HTTP_400_BAD_REQUEST)

    def test_adm_18_19_resend_cooldown_and_rolling_hourly_reset(self):
        res1 = self.client.post('/api/v1/auth/login/', {'username': 'admin', 'password': self.admin_password}, format='json')
        ch_id = res1.data['challenge_id']

        # Immediate resend blocked by 60s cooldown
        r_cd = self.client.post('/api/v1/auth/admin/resend-login-otp/', {'challenge_id': ch_id}, format='json')
        self.assertEqual(r_cd.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
        self.assertTrue(r_cd.has_header('Retry-After'))

        # Simulate 5 challenges from 2 hours ago; rolling hourly limit must reset cleanly
        EmailVerificationChallenge.objects.filter(id=ch_id).update(
            created_at=timezone.now() - timedelta(hours=2),
            last_sent_at=timezone.now() - timedelta(hours=2),
            resend_count=5,
        )
        r_ok = self.client.post('/api/v1/auth/admin/resend-login-otp/', {'challenge_id': ch_id}, format='json')
        self.assertEqual(r_ok.status_code, status.HTTP_200_OK)

    def test_adm_22_23_24_logout_password_change_and_disabled_refresh(self):
        res = self._admin_login_complete()
        access = res.data['tokens']['access']
        refresh = res.data['tokens']['refresh']

        # ADM-22: Logout revokes session
        auth_client = APIClient()
        auth_client.credentials(HTTP_AUTHORIZATION=f'Bearer {access}')
        self.assertEqual(auth_client.get('/api/v1/admin/analytics/overview/').status_code, status.HTTP_200_OK)
        self.assertEqual(auth_client.post('/api/v1/auth/logout/', {'refresh': refresh}, format='json').status_code, status.HTTP_200_OK)
        self.assertEqual(auth_client.get('/api/v1/admin/analytics/overview/').status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(auth_client.post('/api/v1/auth/refresh/', {'refresh': refresh}, format='json').status_code, status.HTTP_401_UNAUTHORIZED)

        # ADM-23: Password change invalidates prior sessions
        EmailVerificationChallenge.objects.filter(user=self.admin).update(last_sent_at=timezone.now() - timedelta(seconds=65))
        mail.outbox.clear()
        res2 = self._admin_login_complete(APIClient())
        access2 = res2.data['tokens']['access']
        refresh2 = res2.data['tokens']['refresh']
        c_pw = APIClient()
        c_pw.credentials(HTTP_AUTHORIZATION=f'Bearer {access2}')
        cp = c_pw.post('/api/v1/auth/change-password/', {
            'old_password': self.admin_password,
            'new_password': 'Rotated!Admin#2026NewVault',
        }, format='json')
        self.assertEqual(cp.status_code, status.HTTP_200_OK)
        self.assertEqual(c_pw.get('/api/v1/admin/analytics/overview/').status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(c_pw.post('/api/v1/auth/refresh/', {'refresh': refresh2}, format='json').status_code, status.HTTP_401_UNAUTHORIZED)

        # ADM-24: Disabled student cannot refresh tokens
        stu_client = APIClient()
        stu_login = stu_client.post('/api/v1/auth/login/', {
            'username': self.student.username,
            'password': self.student_password,
        }, format='json')
        stu_refresh = stu_login.data['tokens']['refresh']
        self.student.is_active = False
        self.student.save()
        self.assertEqual(stu_client.post('/api/v1/auth/refresh/', {'refresh': stu_refresh}, format='json').status_code, status.HTTP_401_UNAUTHORIZED)

    def test_adm_25_no_embedded_credentials_in_frontend_source_or_assets(self):
        frontend_root = Path(settings.BASE_DIR).parent / 'frontend'
        for pattern in ['src/**/*.js', 'src/**/*.jsx', 'dist/assets/*.js']:
            for file_path in glob.glob(str(frontend_root / pattern), recursive=True):
                text = Path(file_path).read_text(encoding='utf-8', errors='ignore')
                self.assertNotIn('Admin' + 'Pass123!', text, f"Embedded admin password found in {file_path}")
                self.assertNotIn('Student' + 'Pass123!', text, f"Embedded student password found in {file_path}")

    def test_adm_26_ordinary_registration_and_verification_functional(self):
        reg = self.client.post('/api/v1/auth/register/', {
            'username': 'fresh_student',
            'email': 'fresh.student@morpheus.edu',
            'password': 'Fresh!Student#2026Pass',
            'password_confirm': 'Fresh!Student#2026Pass',
        }, format='json')
        self.assertEqual(reg.status_code, status.HTTP_201_CREATED)
        otp = self._extract_latest_otp()
        ver = self.client.post('/api/v1/auth/verify-email/', {
            'challenge_id': reg.data['challenge_id'],
            'email': 'fresh.student@morpheus.edu',
            'otp': otp,
        }, format='json')
        self.assertEqual(ver.status_code, status.HTTP_200_OK)
        self.assertTrue(ver.data['email_verified'])

    def test_adm_27_private_personal_documents_protected_from_admin(self):
        f = SimpleUploadedFile('diary.txt', b'Private personal student notes.', content_type='text/plain')
        private_doc = Document.objects.create(
            title='Private Diary',
            original_filename='diary.txt',
            stored_file=f,
            is_personal=True,
            visibility='private',
            uploaded_by=self.student,
            document_status='indexed',
        )
        admin_client = APIClient()
        self._admin_login_complete(admin_client)
        self.assertEqual(admin_client.get(f'/api/v1/documents/{private_doc.id}/').status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(admin_client.get(f'/api/v1/documents/{private_doc.id}/download/').status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(admin_client.get(f'/api/v1/documents/personal/{private_doc.id}/download/').status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(admin_client.get(f'/api/v1/documents/personal/{private_doc.id}/preview/').status_code, status.HTTP_403_FORBIDDEN)

    def test_adm_28_29_idempotent_provisioning_and_self_delete_protection(self):
        orig_pk = self.admin.pk
        call_command('ensure_canonical_admin')
        call_command('ensure_canonical_admin')
        self.assertEqual(
            User.objects.filter(Q(role__in=['admin', 'superadmin']) | Q(is_staff=True) | Q(is_superuser=True)).count(),
            1,
        )
        self.assertEqual(User.objects.get(username='admin').pk, orig_pk)

        # ADM-29: Admin cannot suspend/demote/delete itself
        admin_client = APIClient()
        self._admin_login_complete(admin_client)
        self.assertEqual(
            admin_client.patch(f'/api/v1/auth/admin/users/{self.admin.id}/', {'is_active': False}, format='json').status_code,
            status.HTTP_403_FORBIDDEN,
        )
        with self.assertRaises(ValidationError):
            self.admin.delete()

    def test_adm_30_email_provider_failure_never_bypasses_mfa(self):
        with patch('accounts.views.send_otp_verification_email', side_effect=EmailDeliveryError('Resend down')):
            res = self.client.post('/api/v1/auth/login/', {
                'username': 'admin',
                'password': self.admin_password,
            }, format='json')
        self.assertEqual(res.status_code, status.HTTP_503_SERVICE_UNAVAILABLE)
        self.assertNotIn('tokens', res.data)
        self.assertNotIn(settings.AUTH_ACCESS_COOKIE_NAME, res.cookies)
        self.assertEqual(AuthSession.objects.filter(user=self.admin, revoked_at__isnull=True).count(), 0)


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    OTP_MAX_ATTEMPTS=5,
    ADMIN_OTP_MAX_ATTEMPTS=5,
    ADMIN_OTP_LOCKOUT_SECONDS=1800,
)
class AdminOtpConcurrencyTests(TransactionTestCase):
    """
    ADM-17: Verifies atomic OTP attempt counting under concurrent threads.
    Designed to run against PostgreSQL (using SELECT ... FOR UPDATE row locking).
    """

    def test_adm_17_concurrent_otp_attempts_counted_atomically(self):
        from accounts.services.otp_service import issue_admin_login_mfa_challenge

        admin = User.objects.create_superuser(
            username='admin',
            email='sayyedareeb90@gmail.com',
            password='Canonical!Admin#2026Vault',
        )
        challenge, _raw_otp, _ = issue_admin_login_mfa_challenge(admin)
        challenge_id = str(challenge.id)

        results = []
        lock = threading.Lock()
        barrier = threading.Barrier(8)

        def worker(idx):
            try:
                barrier.wait(timeout=5)
                verify_admin_login_mfa_challenge(challenge_id=challenge_id, otp=f'{idx:06d}')
            except OTPValidationError as exc:
                with lock:
                    results.append(exc.code)
            except Exception as exc:
                with lock:
                    results.append(type(exc).__name__)
            finally:
                connection.close()

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        challenge.refresh_from_db()
        if connection.vendor == 'postgresql':
            self.assertEqual(challenge.failed_attempts, 5, f"Expected exact 5 attempts before lockout, got {challenge.failed_attempts} ({results})")
            self.assertIn('too_many_attempts', results)
        else:
            self.assertLessEqual(challenge.failed_attempts, 5)
            self.assertTrue(any(r in ('invalid_otp', 'too_many_attempts', 'OperationalError') for r in results))
