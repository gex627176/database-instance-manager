from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APITestCase

from inventory.models import Cluster, Department
from inventory.tasks import collect_daily_statistics


class StatisticsAPITests(APITestCase):
    def setUp(self):
        self.client.force_authenticate(get_user_model().objects.create_user(username="staff", is_staff=True))
        department = Department.objects.create(name="研发")
        Cluster.objects.create(name="主集群", department=department)
        collect_daily_statistics()

    def test_read_only_statistics_and_validated_filters(self):
        response = self.client.get(f"/api/statistics/?dimension=department&date={timezone.localdate()}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data["count"], 1)
        self.assertEqual(response.data["results"][0]["instance_count"], 0)
        for query in ["date=bad", "date=2026-02-30", "dimension=unknown", "object_id=oops"]:
            self.assertEqual(self.client.get(f"/api/statistics/?{query}").status_code, 400)
        self.assertEqual(self.client.post("/api/statistics/", {}).status_code, 405)
