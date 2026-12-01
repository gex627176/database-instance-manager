from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models.deletion import ProtectedError
from django.utils.dateparse import parse_date
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle

from .models import Cluster, DailyInstanceCount, Department, Instance, PasswordRotation
from .serializers import (
    ClusterSerializer, DepartmentSerializer, InstanceSerializer, RotationSerializer, StatisticsSerializer,
)
from .services import probe_tcp


def integer_filter(params, name):
    value = params.get(name)
    if value is None:
        return None
    if len(value) > 19 or not value.isascii() or not value.isdecimal() or not 0 < int(value) < 2**63:
        raise ValidationError({name: "请输入有效的正整数。"})
    return int(value)


class ManagedViewSet(viewsets.ModelViewSet):
    def get_queryset(self):
        queryset = super().get_queryset()
        if self.action in ("update", "partial_update", "destroy"):
            # Related tables are not locked; rotation locks the same Instance row.
            queryset = queryset.select_for_update(of=("self",))
        return queryset

    def create(self, request, *args, **kwargs):
        try:
            with transaction.atomic():
                return super().create(request, *args, **kwargs)
        except IntegrityError:
            raise ValidationError("记录冲突，请检查唯一字段和关联对象。")

    def update(self, request, *args, **kwargs):
        try:
            with transaction.atomic():
                return super().update(request, *args, **kwargs)
        except IntegrityError:
            raise ValidationError("记录冲突，请检查唯一字段和关联对象。")

    @transaction.atomic
    def destroy(self, request, *args, **kwargs):
        try:
            return super().destroy(request, *args, **kwargs)
        except ProtectedError:
            return Response({"detail": "该对象仍有关联记录，请先删除或迁移关联记录。"},
                            status=status.HTTP_409_CONFLICT)


class DepartmentViewSet(ManagedViewSet):
    queryset = Department.objects.all()
    serializer_class = DepartmentSerializer


class ClusterViewSet(ManagedViewSet):
    queryset = Cluster.objects.select_related("department").all()
    serializer_class = ClusterSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        department = integer_filter(self.request.query_params, "department")
        return queryset.filter(department_id=department) if department else queryset


class InstanceViewSet(ManagedViewSet):
    queryset = Instance.objects.select_related("cluster").all()
    serializer_class = InstanceSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        for parameter, field in [("cluster", "cluster_id"), ("department", "cluster__department_id")]:
            value = integer_filter(self.request.query_params, parameter)
            if value:
                queryset = queryset.filter(**{field: value})
        return queryset

    @action(detail=True, methods=["post"], throttle_classes=[ScopedRateThrottle], throttle_scope="probe")
    def probe(self, request, pk=None):
        try:
            return Response(probe_tcp(self.get_object()))
        except DjangoValidationError as exc:
            raise ValidationError({"host": exc.messages})

    throttle_scope = None


class RotationViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = PasswordRotation.objects.all()
    serializer_class = RotationSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        instance = integer_filter(self.request.query_params, "instance")
        return queryset.filter(instance_id=instance) if instance else queryset


class StatisticsViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = DailyInstanceCount.objects.all()
    serializer_class = StatisticsSerializer

    def get_queryset(self):
        queryset = super().get_queryset()
        params = self.request.query_params
        if "date" in params:
            try:
                date = parse_date(params["date"])
            except ValueError:
                date = None
            if date is None:
                raise ValidationError({"date": "日期格式应为 YYYY-MM-DD。"})
            queryset = queryset.filter(date=date)
        if "dimension" in params:
            if params["dimension"] not in ("department", "cluster"):
                raise ValidationError({"dimension": "仅支持 department 或 cluster。"})
            queryset = queryset.filter(dimension=params["dimension"])
        for parameter in ("object_id", "department_id_snapshot"):
            value = integer_filter(params, parameter)
            if value:
                queryset = queryset.filter(**{parameter: value})
        return queryset
