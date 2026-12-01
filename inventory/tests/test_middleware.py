from django.test import Client, SimpleTestCase, override_settings


class MiddlewareTests(SimpleTestCase):
    @override_settings(ROOT_URLCONF="inventory.tests.error_urls", DEBUG=False)
    def test_unhandled_view_exception_has_timing_header(self):
        # Django converts the view exception to a response inside the middleware chain.
        client = Client(raise_request_exception=False)
        with self.assertLogs("inventory.requests", level="INFO") as logs:
            response = client.get("/test-error/")
        self.assertEqual(response.status_code, 500)
        self.assertGreaterEqual(float(response["X-Request-Duration-Ms"]), 0)
        self.assertIn("status=500", " ".join(logs.output))
