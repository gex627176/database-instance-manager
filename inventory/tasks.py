import logging
from celery import shared_task
from django.db import connection, transaction
from django.db.models import Count
from django.utils import timezone

from .crypto import encrypt_password, generate_password
from .models import Cluster, DailyInstanceCount, Department, Instance, PasswordRotation, StatisticsRun

logger = logging.getLogger("inventory.tasks")


def rotation_window_start(now):
    now = timezone.localtime(now)
    return now.replace(hour=0 if now.hour < 12 else 12, minute=0, second=0, microsecond=0)


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def rotate_instance_password(self, instance_id):
    try:
        with transaction.atomic():
            instance = Instance.objects.select_for_update().filter(pk=instance_id).first()
            if instance is None:
                return "deleted"
            now = timezone.now()
            if instance.password_changed_at >= rotation_window_start(now):
                return "not_due"
            ciphertext = encrypt_password(generate_password())
            instance.password_ciphertext = ciphertext
            instance.password_changed_at = now
            instance.save(update_fields=["password_ciphertext", "password_changed_at", "updated_at"])
            PasswordRotation.objects.create(
                instance=instance, password_ciphertext=ciphertext, reason="scheduled",
            )
            return "rotated"
    except Exception as exc:
        # Do not pass exceptions to Celery: driver errors may contain SQL or secrets.
        logger.error("rotation_failed instance_id=%s error_type=%s", instance_id, type(exc).__name__)
        raise self.retry(exc=RuntimeError("Password rotation failed")) from None


@shared_task
def rotate_all_passwords():
    ids = Instance.objects.filter(password_changed_at__lt=rotation_window_start(timezone.now())).values_list("id", flat=True)
    count = 0
    for instance_id in ids.iterator(chunk_size=500):
        rotate_instance_password.delay(instance_id)
        count += 1
    return count


@shared_task(bind=True, max_retries=3, default_retry_delay=60)
def collect_daily_statistics(self):
    today = timezone.localdate()
    try:
        with transaction.atomic():
            if connection.vendor == "postgresql":
                with connection.cursor() as cursor:
                    cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            _, created = StatisticsRun.objects.get_or_create(date=today)
            if not created:
                return 0
            # Two aggregate queries include empty departments/clusters. Names and IDs
            # are snapshots so deleting a source object does not delete its history.
            departments = Department.objects.annotate(total=Count("clusters__instances"))
            clusters = Cluster.objects.annotate(total=Count("instances"))
            rows = [DailyInstanceCount(
                date=today, dimension="department", object_id=item.pk, object_name=item.name,
                department_id_snapshot=item.pk, instance_count=item.total,
            ) for item in departments]
            rows += [DailyInstanceCount(
                date=today, dimension="cluster", object_id=item.pk, object_name=item.name,
                department_id_snapshot=item.department_id, instance_count=item.total,
            ) for item in clusters]
            DailyInstanceCount.objects.bulk_create(rows)
        return len(rows)
    except Exception as exc:
        logger.error("statistics_failed error_type=%s", type(exc).__name__)
        raise self.retry(exc=RuntimeError("Statistics collection failed")) from None
