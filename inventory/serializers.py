from django.utils import timezone
from rest_framework import serializers

from .crypto import encrypt_password
from .models import Cluster, DailyInstanceCount, Department, Instance, PasswordRotation


class DepartmentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Department
        fields = ["id", "name", "description", "created_at"]
        read_only_fields = ["created_at"]


class ClusterSerializer(serializers.ModelSerializer):
    class Meta:
        model = Cluster
        fields = ["id", "name", "department", "description", "created_at"]
        read_only_fields = ["created_at"]


class InstanceSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=12, max_length=256, trim_whitespace=False)
    department = serializers.IntegerField(source="cluster.department_id", read_only=True)

    class Meta:
        model = Instance
        fields = [
            "id", "name", "cluster", "department", "host", "port", "engine", "database",
            "username", "password", "password_changed_at", "created_at", "updated_at",
        ]
        read_only_fields = ["password_changed_at", "created_at", "updated_at"]

    def create(self, validated_data):
        password = validated_data.pop("password")
        instance = Instance.objects.create(
            **validated_data, password_ciphertext=encrypt_password(password),
            password_changed_at=timezone.now(),
        )
        PasswordRotation.objects.create(
            instance=instance, password_ciphertext=instance.password_ciphertext, reason="created",
        )
        return instance

    def update(self, instance, validated_data):
        password = validated_data.pop("password", None)
        if password is not None:
            validated_data["password_ciphertext"] = encrypt_password(password)
            validated_data["password_changed_at"] = timezone.now()
        instance = super().update(instance, validated_data)
        if password is not None:
            PasswordRotation.objects.create(
                instance=instance, password_ciphertext=instance.password_ciphertext, reason="updated",
            )
        return instance


class RotationSerializer(serializers.ModelSerializer):
    class Meta:
        model = PasswordRotation
        fields = ["id", "instance", "reason", "created_at"]


class StatisticsSerializer(serializers.ModelSerializer):
    class Meta:
        model = DailyInstanceCount
        fields = [
            "id", "date", "dimension", "object_id", "object_name", "department_id_snapshot",
            "instance_count", "captured_at",
        ]
