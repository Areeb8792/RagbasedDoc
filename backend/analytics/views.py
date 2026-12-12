from rest_framework import generics, permissions
from rest_framework.response import Response
from rest_framework.views import APIView
from django.db.models import Avg, Count
from django.utils import timezone
from datetime import timedelta

from accounts.models import User
from documents.models import Document
from documents.services.ingestion import NON_TERMINAL_STATUSES
from chat.models import Message
from feedback.models import Feedback
from .models import KnowledgeGap
from .serializers import KnowledgeGapSerializer
from accounts.permissions import IsAdminRole
from audit.services import log_audit_event
from config.rls import rls_context

class AdminAnalyticsOverviewView(APIView):
    permission_classes = [IsAdminRole]
    throttle_scope = 'admin_heavy'

    def get(self, request):
        with rls_context(actor_id=str(request.user.id), actor_role=request.user.role, scope='admin_analytics'):
            total_users = User.objects.count()
            active_students = User.objects.filter(role='student', is_active=True).count()

            total_docs = Document.objects.count()
            indexed_docs = Document.objects.filter(document_status='indexed').count()
            processing_docs = Document.objects.filter(document_status__in=NON_TERMINAL_STATUSES).count()
            failed_docs = Document.objects.filter(document_status='failed').count()

            assistant_messages = Message.objects.filter(role='assistant')
            total_questions = assistant_messages.count()
            insufficient_evidence_count = assistant_messages.filter(insufficient_evidence=True).count()
            supported_answers_count = total_questions - insufficient_evidence_count

            avg_latency = assistant_messages.aggregate(avg_time=Avg('response_time_ms'))['avg_time'] or 0

            # Feedback scores
            feedback_qs = Feedback.objects.all()
            total_feedbacks = feedback_qs.count()
            positive_feedbacks = feedback_qs.filter(rating='helpful').count()
            feedback_rate = round((positive_feedbacks / total_feedbacks * 100), 1) if total_feedbacks > 0 else 100.0

            # Knowledge gaps count
            unresolved_gaps = KnowledgeGap.objects.filter(status='new').count()

        return Response({
            'users': {
                'total': total_users,
                'active_students': active_students
            },
            'documents': {
                'total': total_docs,
                'indexed': indexed_docs,
                'processing': processing_docs,
                'failed': failed_docs
            },
            'questions': {
                'total': total_questions,
                'supported': supported_answers_count,
                'insufficient_evidence': insufficient_evidence_count,
                'support_rate': round((supported_answers_count / total_questions * 100), 1) if total_questions > 0 else 100.0,
                'avg_latency_ms': int(avg_latency)
            },
            'feedback': {
                'total': total_feedbacks,
                'satisfaction_percentage': feedback_rate
            },
            'unresolved_knowledge_gaps': unresolved_gaps
        })

class AdminAnalyticsQuestionsView(APIView):
    permission_classes = [IsAdminRole]
    throttle_scope = 'admin_heavy'

    def get(self, request):
        with rls_context(actor_id=str(request.user.id), actor_role=request.user.role, scope='admin_analytics'):
            # Category breakdown
            category_counts = []
            for cat_key, _ in Document.CATEGORY_CHOICES:
                cnt = Document.objects.filter(category=cat_key).aggregate(
                    c_count=Count('cited_in_messages')
                )['c_count'] or 0
                category_counts.append({'category': cat_key, 'queries': cnt})

            # Last 7 days query volume
            now = timezone.now()
            days_data = []
            for i in range(6, -1, -1):
                day_start = now - timedelta(days=i)
                day_label = day_start.strftime('%a %d')
                day_count = Message.objects.filter(
                    role='assistant',
                    created_at__date=day_start.date()
                ).count()
                days_data.append({'day': day_label, 'count': day_count})

        return Response({
            'by_category': category_counts,
            'daily_trend': days_data
        })

class AdminKnowledgeGapListView(generics.ListAPIView):
    queryset = KnowledgeGap.objects.all().order_by('-frequency', '-updated_at')
    serializer_class = KnowledgeGapSerializer
    permission_classes = [IsAdminRole]
    throttle_scope = 'admin_heavy'

class AdminKnowledgeGapDetailView(generics.RetrieveUpdateAPIView):
    queryset = KnowledgeGap.objects.all()
    serializer_class = KnowledgeGapSerializer
    permission_classes = [IsAdminRole]
    lookup_field = 'id'

    def update(self, request, *args, **kwargs):
        response = super().update(request, *args, **kwargs)
        log_audit_event(
            actor=request.user,
            action='knowledge_gap_updated',
            target_type='KnowledgeGap',
            target_id=str(kwargs.get('id')),
            metadata=request.data
        )
        return response


class AdminOperationalMetricsView(APIView):
    """
    Admin-only operational & security telemetry endpoint reporting database/cache
    health, ingestion queue depth, recent security counters, and daily AI usage/cost.
    """
    permission_classes = [IsAdminRole]
    throttle_scope = 'admin_heavy'

    def get(self, request):
        from django.core.cache import cache
        from django.db import connection
        from audit.models import AuditLog
        from rag.services.gemini_service import gemini_service

        db_ok = False
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT 1')
                db_ok = True
        except Exception:
            db_ok = False

        cache_ok = False
        try:
            cache.set('morpheus:metrics_probe', 'ok', timeout=10)
            cache_ok = cache.get('morpheus:metrics_probe') == 'ok'
        except Exception:
            cache_ok = False

        since_24h = timezone.now() - timedelta(hours=24)
        recent_security = {
            'login_failed_24h': AuditLog.objects.filter(timestamp__gte=since_24h, action='login_failed').count(),
            'rate_limit_exceeded_24h': AuditLog.objects.filter(timestamp__gte=since_24h, action='rate_limit_exceeded').count(),
            'authorization_denied_24h': AuditLog.objects.filter(timestamp__gte=since_24h, action='authorization_denied').count(),
            'admin_mfa_rate_limited_24h': AuditLog.objects.filter(timestamp__gte=since_24h, action='admin_mfa_rate_limited').count(),
            'admin_mfa_succeeded_24h': AuditLog.objects.filter(timestamp__gte=since_24h, action='admin_mfa_login_succeeded').count(),
        }

        with rls_context(actor_id=str(request.user.id), actor_role=request.user.role, scope='admin_analytics'):
            queue_metrics = {
                'pending_or_active': Document.objects.filter(document_status__in=NON_TERMINAL_STATUSES).count(),
                'indexed': Document.objects.filter(document_status='indexed').count(),
                'failed': Document.objects.filter(document_status='failed').count(),
                'ocr_required': Document.objects.filter(document_status='ocr_required').count(),
            }

        return Response({
            'status': 'healthy' if (db_ok and cache_ok) else 'degraded',
            'database_connected': db_ok,
            'cache_operational': cache_ok,
            'ingestion_queue': queue_metrics,
            'security_24h': recent_security,
            'ai_usage_today': gemini_service.get_today_telemetry(),
        })
