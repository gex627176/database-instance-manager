from django.urls import include, path
from rest_framework.routers import DefaultRouter

from inventory.views import (
    ClusterViewSet, DepartmentViewSet, InstanceViewSet, RotationViewSet, StatisticsViewSet,
)

router = DefaultRouter()
router.register("departments", DepartmentViewSet)
router.register("clusters", ClusterViewSet)
router.register("instances", InstanceViewSet)
router.register("rotations", RotationViewSet)
router.register("statistics", StatisticsViewSet)
urlpatterns = [path("api/", include(router.urls)), path("api-auth/", include("rest_framework.urls"))]
