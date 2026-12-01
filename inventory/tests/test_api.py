import socket
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import override_settings
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase

from inventory.crypto import decrypt_password, encrypt_password
from inventory.models import Cluster, Department, Instance, PasswordRotation


class APITests(APITestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(username="operator", is_staff=True)
        self.client.force_authenticate(self.user)
        self.department = Department.objects.create(name="研发")
        self.cluster = Cluster.objects.create(name="主集群", department=self.department)
        self.payload = {
            "name": "db-01", "cluster": self.cluster.pk, "host": "127.0.0.1", "port": 5432,
            "username": "app", "password": "Original-secret-123!",
        }

    def create_instance(self):
        response = self.client.post("/api/instances/", self.payload, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        return Instance.objects.get(pk=response.data["id"])

    def test_staff_required_and_token_authentication(self):
        self.client.force_authenticate(None)
        self.assertEqual(self.client.get("/api/instances/").status_code, 401)
        regular = get_user_model().objects.create_user(username="regular")
        token = Token.objects.create(user=regular)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
        self.assertEqual(self.client.get("/api/instances/").status_code, 403)
        token = Token.objects.create(user=self.user)
        self.client.credentials(HTTP_AUTHORIZATION=f"Token {token.key}")
        self.assertEqual(self.client.get("/api/instances/").status_code, 200)

    def test_department_and_cluster_crud_and_protected_delete(self):
        department = self.client.post("/api/departments/", {"name": "运维"}).data
        url = f'/api/departments/{department["id"]}/'
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.patch(url, {"name": "基础设施"}).status_code, 200)
        response = self.client.post("/api/clusters/", {"name": "生产", "department": department["id"]})
        self.assertEqual(response.status_code, 201)
        cluster_url = f'/api/clusters/{response.data["id"]}/'
        self.assertEqual(self.client.get(cluster_url).status_code, 200)
        self.assertEqual(self.client.put(cluster_url, {"name": "新生产", "department": department["id"]}).status_code, 200)
        self.assertEqual(self.client.delete(url).status_code, 409)
        self.assertEqual(self.client.delete(cluster_url).status_code, 204)
        self.assertEqual(self.client.delete(url).status_code, 204)

    def test_instance_crud_password_encryption_and_history(self):
        instance = self.create_instance()
        self.assertNotIn(self.payload["password"], instance.password_ciphertext)
        self.assertEqual(decrypt_password(instance.password_ciphertext), self.payload["password"])
        url = f"/api/instances/{instance.pk}/"
        for response in [self.client.get(url), self.client.get("/api/instances/")]:
            self.assertNotContains(response, self.payload["password"])
            self.assertNotContains(response, "password_ciphertext")
        original = instance.password_ciphertext
        self.assertEqual(self.client.patch(url, {"name": "renamed"}).status_code, 200)
        instance.refresh_from_db()
        self.assertEqual(instance.password_ciphertext, original)
        response = self.client.patch(url, {"password": "Changed-secret-456!"})
        self.assertEqual(response.status_code, 200)
        instance.refresh_from_db()
        self.assertEqual(decrypt_password(instance.password_ciphertext), "Changed-secret-456!")
        self.assertEqual(instance.rotations.count(), 2)
        history = self.client.get(f"/api/rotations/?instance={instance.pk}")
        self.assertNotContains(history, "password_ciphertext")
        self.assertEqual(self.client.delete(f"/api/clusters/{self.cluster.pk}/").status_code, 409)
        self.assertEqual(self.client.delete(url).status_code, 204)

    def test_validation_and_filters(self):
        for field, value in [("port", 0), ("port", 65536), ("host", "example.com"),
                             ("host", "8.8.8.8"), ("password", "short"), ("cluster", 99999)]:
            payload = {**self.payload, field: value}
            self.assertEqual(self.client.post("/api/instances/", payload).status_code, 400)
        self.create_instance()
        duplicate = {**self.payload, "name": "another"}
        self.assertEqual(self.client.post("/api/instances/", duplicate).status_code, 400)
        self.assertEqual(self.client.get(f"/api/instances/?department={self.department.pk}").data["count"], 1)
        self.assertEqual(self.client.get("/api/instances/?cluster=99999").data["count"], 0)
        self.assertEqual(self.client.get("/api/instances/?cluster=oops").status_code, 400)
        self.assertEqual(self.client.get("/api/clusters/?department=oops").status_code, 400)

    def test_create_rolls_back_if_audit_write_fails(self):
        with patch("inventory.serializers.PasswordRotation.objects.create", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.client.post("/api/instances/", self.payload)
        self.assertFalse(Instance.objects.exists())

    def test_tcp_probe_real_listener_and_closed_port(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            self.payload["port"] = listener.getsockname()[1]
            instance = self.create_instance()
            response = self.client.post(f"/api/instances/{instance.pk}/probe/")
            self.assertTrue(response.data["reachable"])
            self.assertIsNone(response.data["error"])
        response = self.client.post(f"/api/instances/{instance.pk}/probe/")
        self.assertFalse(response.data["reachable"])
        self.assertIsNotNone(response.data["error"])

    def test_probe_timeout_and_network_revalidation(self):
        instance = self.create_instance()
        with patch("inventory.services.socket.create_connection", side_effect=TimeoutError):
            response = self.client.post(f"/api/instances/{instance.pk}/probe/")
        self.assertFalse(response.data["reachable"])
        self.assertEqual(response.data["error"], "TimeoutError")
        with override_settings(INSTANCE_ALLOWED_NETWORKS=["10.0.0.0/8"]):
            self.assertEqual(self.client.post(f"/api/instances/{instance.pk}/probe/").status_code, 400)

    def test_request_timing_and_log_redaction(self):
        with self.assertLogs("inventory.requests", level="INFO") as logs:
            response = self.client.get("/api/instances/?password=secret-marker")
        self.assertGreaterEqual(float(response["X-Request-Duration-Ms"]), 0)
        self.assertNotIn("secret-marker", " ".join(logs.output))
        response = self.client.get("/no-such-route/")
        self.assertEqual(response.status_code, 404)
        self.assertIn("X-Request-Duration-Ms", response)
