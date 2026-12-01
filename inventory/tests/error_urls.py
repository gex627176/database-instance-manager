from django.urls import path


def failing_view(request):
    raise RuntimeError("Test error")


urlpatterns = [path("test-error/", failing_view)]
