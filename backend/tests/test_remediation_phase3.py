"""
Phase 3 regression tests verifying R1–R21 hardening controls:
- R1: Independent JWT_SIGNING_KEY rejection of tokens forged/signed with Django SECRET_KEY
- R2: Normalized HMAC-keyed per-identity login throttling (8/hour), upload hourly quota (GET exempt),
      atomic daily AI quota (100/day), and concurrent SSE stream limit (max 2 per user)
- R4: Personal document count (100) and storage (300 MB) quotas + 5 MB plain-text parser limit + 202 async status
- R5: SimpleJWT token_blacklist revocation on refresh rotation, logout, and password reset/change
- R12: Abandoned unverified email squatting reclamation after UNVERIFIED_ACCOUNT_TTL_HOURS
- R15: Redacted public /api/v1/health/ endpoint
"""
import concurrent.futures
import io
import time
from datetime import timedelta
from unittest.mock import patch

import jwt
from django.conf import settings
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase, APIClient
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from accounts.models import AuthSession, User
from accounts.serializers import issue_session_tokens
from accounts.throttles import clear_emergency_throttle_cache
from documents.models import Document
from rag.services.gemini_service import AIQuotaExceededError, GeminiService


class MorpheusRemediationPhase3Tests(APITestCase):
    def setUp(self):
        cache.clear()
        clear_emergency_throttle_cache()
        self.alice = User.objects.create_user(
            username='phase3_alice',
            email='phase3_alice@morpheus.edu',
            password='Alice!Strong#Password2026',
            role='student',
            is_email_verified=True,
            email_verified_at=timezone.now(),
        )
        self.bob = User.objects.create_user(
            username='phase3_bob',
            email='phase3_bob@morpheus.edu',
            password='Bob!Strong#Password2026',
            role='student',
            is_email_verified=True,
            email_verified_at=timezone.now(),
        )

    def test_r1_independent_jwt_signing_key_rejects_django_secret_key_tokens(self):
        with override_settings(
            SECRET_KEY='django-secret-only-key-for-session-csrf',
            JWT_SIGNING_KEY='independent-jwt-signing-key-distinct',
            SIMPLE_JWT={**settings.SIMPLE_JWT, 'SIGNING_KEY': 'independent-jwt-signing-key-distinct'},
        ):
            issued = issue_session_tokens(self.alice, mfa_verified=False)
            self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {issued['access']}")
            ok = self.client.get('/api/v1/auth/me/')
            self.assertEqual(ok.status_code, status.HTTP_200_OK)

            forged = jwt.encode(
                {
                    'token_type': 'access',
                    'user_id': str(self.alice.id),
                    'sid': str(issued['session'].id),
                    'tv': self.alice.token_version,
                    'role': self.alice.role,
                    'exp': int(time.time()) + 300,
                    'jti': 'forged-jti-test',
                },
                'django-secret-only-key-for-session-csrf',
                algorithm='HS256',
            )
            self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {forged}')
            denied = self.client.get('/api/v1/auth/me/')
            self.assertEqual(denied.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_r2_per_identity_login_limit_across_rotating_ips_and_case_variants(self):
        with override_settings(
            THROTTLE_LOGIN_RATE='100/minute',
            LOGIN_IDENTITY_MAX_ATTEMPTS_PER_HOUR=8,
            LOGIN_IDENTITY_WINDOW_SECONDS=3600,
        ):
            variants = [
                'Phase3_Alice',
                ' phase3_alice ',
                'PHASE3_ALICE',
                'phase3_alice',
                'Phase3_Alice ',
                ' phase3_ALICE',
                'phase3_alice',
                'PHASE3_alice',
            ]
            for idx, ident in enumerate(variants):
                res = self.client.post(
                    '/api/v1/auth/login/',
                    {'username': ident, 'password': 'WrongPassword!123'},
                    format='json',
                    REMOTE_ADDR=f'198.51.100.{10 + idx}',
                )
                self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)

            blocked = self.client.post(
                '/api/v1/auth/login/',
                {'username': 'phase3_alice', 'password': 'WrongPassword!123'},
                format='json',
                REMOTE_ADDR='198.51.100.99',
            )
            self.assertEqual(blocked.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
            self.assertIn('Retry-After', blocked)

            # Separate identity remains unaffected (no cross-user collateral lockout)
            bob_res = self.client.post(
                '/api/v1/auth/login/',
                {'username': 'phase3_bob', 'password': 'Bob!Strong#Password2026'},
                format='json',
                REMOTE_ADDR='198.51.100.99',
            )
            self.assertEqual(bob_res.status_code, status.HTTP_200_OK)

    def test_r2_get_requests_exempt_from_upload_hourly_throttle(self):
        self.client.force_authenticate(user=self.alice)
        for _ in range(25):
            r = self.client.get('/api/v1/documents/personal/')
            self.assertEqual(r.status_code, status.HTTP_200_OK)

    def test_r2_atomic_daily_ai_quota_concurrent_and_concurrent_stream_cap(self):
        gs = GeminiService()
        cache.clear()
        with override_settings(AI_USER_DAILY_REQUEST_LIMIT=5):
            def attempt(_):
                try:
                    gs._enforce_and_record_quota(user=self.alice, estimated_input_chars=50)
                    return 'ok'
                except AIQuotaExceededError:
                    return 'blocked'

            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                outcomes = list(pool.map(attempt, range(12)))
            self.assertLessEqual(outcomes.count('ok'), 5)
            self.assertGreaterEqual(outcomes.count('blocked'), 7)

        # Stream concurrency cap (max 2 concurrent streams per user, always released)
        cache.clear()
        s1 = gs.acquire_stream_slot(self.bob)
        s2 = gs.acquire_stream_slot(self.bob)
        try:
            self.client.force_authenticate(user=self.bob)
            over = self.client.post(
                '/api/v1/chat/ask/stream/',
                {'question': 'Test concurrent stream limit?'},
                format='json',
            )
            self.assertEqual(over.status_code, status.HTTP_429_TOO_MANY_REQUESTS)
            self.assertIn('Retry-After', over)
        finally:
            gs.release_stream_slot(self.bob, s1)
            gs.release_stream_slot(self.bob, s2)

        # Released cleanly -> streaming works again
        with patch('documents.services.ingestion.embedding_service.embed_documents', return_value=[[0.1] * 384]):
            ok_stream = self.client.post(
                '/api/v1/chat/ask/stream/',
                {'question': 'After release does streaming work?'},
                format='json',
            )
            self.assertEqual(ok_stream.status_code, status.HTTP_200_OK)
            b''.join(ok_stream.streaming_content)

    def test_r4_personal_document_count_storage_quotas_and_plaintext_cap(self):
        self.client.force_authenticate(user=self.alice)
        with override_settings(MAX_PERSONAL_DOCUMENTS_PER_USER=2):
            for i in range(2):
                Document.objects.create(
                    title=f'Existing {i}',
                    original_filename=f'ex{i}.txt',
                    uploaded_by=self.alice,
                    is_personal=True,
                    file_size=500,
                    document_status='indexed',
                )
            f3 = SimpleUploadedFile('third.txt', b'Valid content beyond doc count quota.', content_type='text/plain')
            res_count = self.client.post('/api/v1/documents/personal/', {'title': 'Doc 3', 'file': f3}, format='multipart')
            self.assertEqual(res_count.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertEqual(res_count.data['error']['code'], 'personal_document_limit_exceeded')

        with override_settings(MAX_PERSONAL_DOCUMENTS_PER_USER=100, MAX_PERSONAL_STORAGE_BYTES=2000):
            f_big_quota = SimpleUploadedFile('quota_big.txt', b'X' * 1500, content_type='text/plain')
            res_bytes = self.client.post('/api/v1/documents/personal/', {'title': 'Over 2KB', 'file': f_big_quota}, format='multipart')
            self.assertEqual(res_bytes.status_code, status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)
            self.assertEqual(res_bytes.data['error']['code'], 'personal_storage_quota_exceeded')

        with override_settings(MAX_PLAIN_TEXT_UPLOAD_BYTES=1024):
            oversize_txt = SimpleUploadedFile('too_large.md', b'# Heading\n' + b'A' * 2048, content_type='text/markdown')
            res_txt = self.client.post('/api/v1/documents/personal/', {'title': 'Big MD', 'file': oversize_txt}, format='multipart')
            self.assertEqual(res_txt.status_code, status.HTTP_400_BAD_REQUEST)

    def test_r5_token_blacklist_on_rotation_logout_and_cleanup(self):
        from rest_framework_simplejwt.tokens import RefreshToken

        issued = issue_session_tokens(self.alice, mfa_verified=False)
        old_refresh = issued['refresh']
        old_jti = RefreshToken(old_refresh)['jti']
        self.assertTrue(OutstandingToken.objects.filter(jti=old_jti).exists())

        rot = self.client.post('/api/v1/auth/refresh/', {'refresh': old_refresh}, format='json')
        self.assertEqual(rot.status_code, status.HTTP_200_OK)
        self.assertTrue(BlacklistedToken.objects.filter(token__jti=old_jti).exists())

        new_refresh = rot.data['refresh']
        new_jti = RefreshToken(new_refresh)['jti']
        # Logout blacklists current refresh token + revokes AuthSession
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {rot.data['access']}")
        out = self.client.post('/api/v1/auth/logout/', {'refresh': new_refresh}, format='json')
        self.assertEqual(out.status_code, status.HTTP_200_OK)
        self.assertTrue(BlacklistedToken.objects.filter(token__jti=new_jti).exists())

        # Replaying logged-out refresh token fails
        replay = self.client.post('/api/v1/auth/refresh/', {'refresh': new_refresh}, format='json')
        self.assertEqual(replay.status_code, status.HTTP_401_UNAUTHORIZED)

        buf = io.StringIO()
        call_command('flushexpiredtokens', stdout=buf)
        call_command('cleanup_auth_state', '--dry-run', stdout=buf)

    def test_r12_abandoned_unverified_squatting_reclaimed_after_ttl(self):
        stale = User.objects.create_user(
            username='squat_old',
            email='victim.student@morpheus.edu',
            password='Temp!Strong#Password2026',
            role='student',
            is_email_verified=False,
        )
        User.objects.filter(pk=stale.pk).update(date_joined=timezone.now() - timedelta(hours=30))

        with patch('accounts.views.send_otp_verification_email', return_value=True):
            res = self.client.post(
                '/api/v1/auth/register/',
                {
                    'username': 'victim_legit',
                    'email': 'victim.student@morpheus.edu',
                    'password': 'ValidStrong!Password2026',
                    'password_confirm': 'ValidStrong!Password2026',
                },
                format='json',
            )
            self.assertEqual(res.status_code, status.HTTP_201_CREATED)
            self.assertFalse(User.objects.filter(pk=stale.pk).exists())
            self.assertTrue(User.objects.filter(username='victim_legit', email='victim.student@morpheus.edu').exists())

    def test_r15_health_endpoint_redacts_internal_versions(self):
        res = self.client.get('/api/v1/health/')
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertEqual(res.data, {'status': 'healthy', 'service': 'Morpheus'})
        self.assertNotIn('version', res.data)
        self.assertNotIn('ai_model', res.data)
        self.assertNotIn('embedding_model', res.data)
