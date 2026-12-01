from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch

from celery.exceptions import Retry
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import close_old_connections
from django.test import TransactionTestCase, override_settings, skipUnlessDBFeature
from django.utils import timezone

from inventory.crypto import decrypt_password, encrypt_password, generate_password
from inventory.models import Cluster, DailyInstanceCount, Department, Instance, PasswordRotation, StatisticsRun
from inventory.tasks import collect_daily_statistics, rotate_all_passwords, rotate_instance_password


def make_instance(cluster, name="db", port=5432):
    return Instance.objects.create(
        name=name, cluster=cluster, host="127.0.0.1", port=port, username="user",
        password_ciphertext=encrypt_password("Original-secret-123!"),
        password_changed_at=timezone.now() - timedelta(hours=25),
    )


class TaskTests(TransactionTestCase):
    def setUp(self):
        self.department = Department.objects.create(name="研发")
        self.cluster = Cluster.objects.create(name="主集群", department=self.department)
        self.instance = make_instance(self.cluster)

    def test_password_generator_and_encryption(self):
        values = {generate_password() for _ in range(30)}
        self.assertEqual(len(values), 30)
        for password in values:
            self.assertEqual(len(password), 32)
            self.assertTrue(any(c.islower() for c in password))
            self.assertTrue(any(c.isupper() for c in password))
            self.assertTrue(any(c.isdigit() for c in password))
            self.assertTrue(any(not c.isalnum() for c in password))
            self.assertEqual(decrypt_password(encrypt_password(password)), password)
        ciphertext = self.instance.password_ciphertext
        with override_settings(FERNET_KEY=Fernet.generate_key().decode()):
            with self.assertRaises(InvalidToken):
                decrypt_password(ciphertext)

    def test_rotation_is_atomic_encrypted_and_idempotent(self):
        old_ciphertext = self.instance.password_ciphertext
        self.assertEqual(rotate_instance_password(self.instance.pk), "rotated")
        self.instance.refresh_from_db()
        self.assertNotEqual(self.instance.password_ciphertext, old_ciphertext)
        history = PasswordRotation.objects.get(instance=self.instance)
        self.assertEqual(history.password_ciphertext, self.instance.password_ciphertext)
        self.assertEqual(history.reason, "scheduled")
        self.assertEqual(len(decrypt_password(history.password_ciphertext)), 32)
        self.assertEqual(rotate_instance_password(self.instance.pk), "not_due")
        self.assertEqual(self.instance.rotations.count(), 1)
        self.assertEqual(rotate_instance_password(99999), "deleted")

    def test_rotation_rolls_back_on_history_failure(self):
        original = self.instance.password_ciphertext
        with patch("inventory.tasks.PasswordRotation.objects.create", side_effect=RuntimeError("secret-marker")) as write:
            with self.assertRaises((Retry, RuntimeError)) as error:
                rotate_instance_password(self.instance.pk)
        write.assert_called_once()
        self.assertNotIn("secret-marker", str(error.exception))
        self.instance.refresh_from_db()
        self.assertEqual(self.instance.password_ciphertext, original)
        self.assertEqual(self.instance.rotations.count(), 0)

    def test_dispatch_only_sends_ids_and_each_instance_is_independent(self):
        recent = make_instance(self.cluster, "recent", 5433)
        recent.password_changed_at = timezone.now()
        recent.save()
        with patch("inventory.tasks.rotate_instance_password.delay") as dispatch:
            self.assertEqual(rotate_all_passwords(), 1)
        dispatch.assert_called_once_with(self.instance.pk)

    def test_both_daily_rotation_windows(self):
        base = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
        with patch("django.utils.timezone.now", return_value=base):
            self.assertEqual(rotate_instance_password(self.instance.pk), "rotated")
        with patch("django.utils.timezone.now", return_value=base + timedelta(hours=11, minutes=59)):
            self.assertEqual(rotate_instance_password(self.instance.pk), "not_due")
        with patch("django.utils.timezone.now", return_value=base + timedelta(hours=12)):
            self.assertEqual(rotate_instance_password(self.instance.pk), "rotated")

    def test_rotation_uses_one_timestamp_for_window_and_password(self):
        noon = timezone.localtime().replace(hour=12, minute=0, second=0, microsecond=0)
        before_noon = noon - timedelta(microseconds=1)
        self.instance.password_changed_at = noon - timedelta(hours=1)
        self.instance.save()
        with patch("django.utils.timezone.now", side_effect=[before_noon, noon]):
            self.assertEqual(rotate_instance_password(self.instance.pk), "not_due")
        self.assertEqual(self.instance.rotations.count(), 0)

    def test_statistics_counts_empty_groups_and_preserves_first_snapshot(self):
        empty_department = Department.objects.create(name="空部门")
        empty_cluster = Cluster.objects.create(name="空集群", department=self.department)
        collect_daily_statistics()
        counts = {(r.dimension, r.object_id): r.instance_count for r in DailyInstanceCount.objects.all()}
        self.assertEqual(counts, {
            ("department", self.department.pk): 1, ("department", empty_department.pk): 0,
            ("cluster", self.cluster.pk): 1, ("cluster", empty_cluster.pk): 0,
        })
        make_instance(self.cluster, "new", 5433)
        Department.objects.create(name="later")
        self.assertEqual(collect_daily_statistics(), 0)
        self.assertEqual(DailyInstanceCount.objects.count(), 4)
        self.assertEqual(StatisticsRun.objects.count(), 1)
        self.instance.delete()
        self.assertEqual(DailyInstanceCount.objects.get(dimension="cluster", object_id=self.cluster.pk).instance_count, 1)

    def test_statistics_rolls_back_run_marker_on_failure(self):
        with patch("inventory.tasks.DailyInstanceCount.objects.bulk_create", side_effect=RuntimeError) as write:
            with self.assertRaises((Retry, RuntimeError)):
                collect_daily_statistics()
        write.assert_called_once()
        self.assertFalse(StatisticsRun.objects.exists())
        self.assertFalse(DailyInstanceCount.objects.exists())

    def test_schedule_timezone(self):
        schedules = settings.CELERY_BEAT_SCHEDULE
        self.assertEqual(settings.CELERY_TIMEZONE, "Asia/Shanghai")
        self.assertEqual(schedules["rotate-passwords-every-12-hours"]["schedule"].hour, {0, 12})
        self.assertEqual(schedules["daily-instance-counts"]["schedule"].hour, {0})
        self.assertEqual(schedules["daily-instance-counts"]["schedule"].minute, {0})


class ConcurrencyTests(TransactionTestCase):
    @skipUnlessDBFeature("has_select_for_update")
    def test_concurrent_rotation_changes_password_once(self):
        department = Department.objects.create(name="研发")
        cluster = Cluster.objects.create(name="主集群", department=department)
        instance = make_instance(cluster)

        def run():
            close_old_connections()
            try:
                return rotate_instance_password(instance.pk)
            finally:
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(lambda _: run(), range(2)))
        self.assertCountEqual(results, ["rotated", "not_due"])
        self.assertEqual(instance.rotations.count(), 1)
