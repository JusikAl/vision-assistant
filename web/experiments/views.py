from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from core.models import audit
from core.permissions import owned
from .forms import ExperimentForm
from .models import Experiment


@login_required
def index(request):
    queryset = owned(Experiment.objects.annotate(result_count=Count("analyses")).order_by("-updated_at", "pk"), request.user, "owner")
    return render(request, "experiments/index.html", {"page_obj": Paginator(queryset, 12).get_page(request.GET.get("page"))})


@login_required
def detail(request, pk):
    obj = get_object_or_404(owned(Experiment.objects.all(), request.user, "owner"), pk=pk)
    return render(request, "experiments/detail.html", {"experiment": obj,
                  "analyses": obj.analyses.select_related("image").prefetch_related("detections", "vlm_result")})


@login_required
def edit(request, pk=None):
    obj = get_object_or_404(owned(Experiment.objects.all(), request.user, "owner"), pk=pk) if pk else Experiment(owner=request.user)
    form = ExperimentForm(request.POST or None, instance=obj, owner=obj.owner)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            obj = form.save()
            audit(request.user, "experiment.update" if pk else "experiment.create", obj)
        messages.success(request, "Эксперимент сохранён.")
        return redirect("experiment_detail", pk=obj.pk)
    return render(request, "core/form.html", {"form": form, "title": "Редактирование эксперимента" if pk else "Новый эксперимент"})


@login_required
def delete(request, pk):
    obj = get_object_or_404(owned(Experiment.objects.all(), request.user, "owner"), pk=pk)
    if request.method == "POST":
        with transaction.atomic():
            audit(request.user, "experiment.delete", obj)
            obj.delete()
        return redirect("experiments")
    return render(request, "core/confirm_delete.html", {"object": obj, "consequence": "Результаты анализов и изображения сохранятся."})
