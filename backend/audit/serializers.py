from rest_framework import serializers
from .models import AuditLog
from .services import redact_metadata


class AuditLogSerializer(serializers.ModelSerializer):
    actor_username = serializers.CharField(source='actor.username', read_only=True)
    metadata = serializers.SerializerMethodField()

    class Meta:
        model = AuditLog
        fields = (
            'id', 'actor', 'actor_username', 'actor_email',
            'action', 'target_type', 'target_id', 'metadata',
            'ip_address', 'timestamp'
        )
        read_only_fields = fields

    def get_metadata(self, obj):
        return redact_metadata(obj.metadata or {})
