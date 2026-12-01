from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from .validators import validate_instance_host


class Department(models.Model):
    name = models.CharField(max_length=100, unique=True)
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return self.name


class Cluster(models.Model):
    name = models.CharField(max_length=100)
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="clusters")
    description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        constraints = [models.UniqueConstraint(fields=["department", "name"], name="unique_cluster_name")]

    def __str__(self):
        return self.name


class Instance(models.Model):
    name = models.CharField(max_length=100, unique=True)
    cluster = models.ForeignKey(Cluster, on_delete=models.PROTECT, related_name="instances")
    host = models.GenericIPAddressField(validators=[validate_instance_host])
    port = models.PositiveIntegerField(validators=[MinValueValidator(1), MaxValueValidator(65535)])
    engine = models.CharField(max_length=20, choices=[
        ("postgresql", "PostgreSQL"), ("mysql", "MySQL"), ("redis", "Redis"), ("other", "其他"),
    ], default="postgresql")
    database = models.CharField(max_length=100, default="postgres")
    username = models.CharField(max_length=100)
    password_ciphertext = models.TextField(editable=False)
    password_changed_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["id"]
        constraints = [
            models.UniqueConstraint(fields=["host", "port"], name="unique_instance_endpoint"),
            models.CheckConstraint(condition=models.Q(port__gte=1, port__lte=65535), name="valid_tcp_port"),
        ]


class PasswordRotation(models.Model):
    instance = models.ForeignKey(Instance, on_delete=models.CASCADE, related_name="rotations")
    password_ciphertext = models.TextField(editable=False)
    reason = models.CharField(max_length=12, choices=[
        ("created", "创建"), ("updated", "手动更新"), ("scheduled", "定时轮换"),
    ])
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-id"]


class StatisticsRun(models.Model):
    date = models.DateField(unique=True)
    captured_at = models.DateTimeField(auto_now_add=True)


class DailyInstanceCount(models.Model):
    date = models.DateField()
    dimension = models.CharField(max_length=10, choices=[("department", "部门"), ("cluster", "集群")])
    object_id = models.PositiveBigIntegerField()
    object_name = models.CharField(max_length=100)
    department_id_snapshot = models.PositiveBigIntegerField()
    instance_count = models.PositiveIntegerField()
    captured_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-date", "dimension", "object_id"]
        constraints = [models.UniqueConstraint(
            fields=["date", "dimension", "object_id"], name="unique_daily_dimension_count",
        )]
