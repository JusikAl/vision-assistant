from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from core.models import audit
from core.permissions import owned
from core.http import partial_request
from services.analysis import RateLimited, run_analysis
from .forms import AnalysisEditForm, ImageEditForm, ImageUploadForm, RunAnalysisForm
from .models import Analysis, UploadedImage


@login_required
def demo(request):
    form = ImageUploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        image = form.save(commit=False)
        image.user = request.user
        try:
            with transaction.atomic():
                image.save()
                audit(request.user, "image.create", image)
        except Exception:
            if image.image.name:
                image.image.delete(save=False)
            raise
        messages.success(request, "Изображение загружено. Выберите модель для анализа.")
        return redirect("image_detail", pk=image.pk)
    return render(request, "demo/index.html", {"form": form,
                  "images": owned(UploadedImage.objects.all(), request.user)[:8]})


@login_required
def image_detail(request, pk):
    image = get_object_or_404(owned(UploadedImage.objects.all(), request.user), pk=pk)
    return render(request, "analyses/image_detail.html", {
        "image": image, "run_form": RunAnalysisForm(owner=image.user),
        "analyses": image.analyses.prefetch_related("detections", "vlm_result")})


@login_required
def image_file(request, pk):
    image = get_object_or_404(owned(UploadedImage.objects.all(), request.user), pk=pk)
    try:
        stream = image.image.open("rb")
    except FileNotFoundError as exc:
        raise Http404("Файл недоступен") from exc
    response = FileResponse(stream, content_type="image/png" if image.image.name.endswith(".png") else "image/jpeg")
    response["Content-Disposition"] = 'inline; filename="image.png"' if image.image.name.endswith(".png") else 'inline; filename="image.jpg"'
    response["Cache-Control"] = "private, no-store"
    return response


@login_required
def image_edit(request, pk):
    image = get_object_or_404(owned(UploadedImage.objects.all(), request.user), pk=pk)
    form = ImageEditForm(request.POST or None, instance=image)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            form.save()
            audit(request.user, "image.update", image)
        return redirect("image_detail", pk=pk)
    return render(request, "core/form.html", {"form": form, "title": "Название изображения"})


@login_required
def image_delete(request, pk):
    image = get_object_or_404(owned(UploadedImage.objects.all(), request.user), pk=pk)
    if request.method == "POST":
        with transaction.atomic():
            audit(request.user, "image.delete", image)
            image.delete()
        messages.success(request, "Изображение и связанные результаты удалены.")
        return redirect("demo")
    return render(request, "core/confirm_delete.html", {"object": image, "consequence": "Будут удалены файл, все анализы и связи с экспериментами."})


@login_required
@require_POST
def analyze(request, pk):
    image = get_object_or_404(owned(UploadedImage.objects.all(), request.user), pk=pk)
    form = RunAnalysisForm(request.POST, owner=image.user)
    if not form.is_valid():
        if request.headers.get("HX-Request") == "true":
            return render(request, "analyses/partials/results.html", {"run_errors": form.errors})
        return render(request, "analyses/image_detail.html", {"image": image, "run_form": form, "analyses": image.analyses.all()})
    try:
        analyses = run_analysis(actor=request.user, image=image, **form.cleaned_data)
    except RateLimited as exc:
        if request.headers.get("HX-Request") == "true":
            response = render(request, "analyses/partials/results.html", {"quota_error": str(exc)})
            response["Retry-After"] = "60"
            return response
        messages.error(request, str(exc))
        return redirect("image_detail", pk=pk)
    if request.headers.get("HX-Request") == "true":
        return render(request, "analyses/partials/results.html", {"analyses": analyses})
    return redirect("image_detail", pk=pk)


@login_required
def history(request):
    from django import forms

    class FilterForm(forms.Form):
        model = forms.ChoiceField(required=False, choices=[("", "Все модели"), ("yolo", "YOLO"), ("vlm", "Qwen3-VL")])
        date = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
        status = forms.ChoiceField(required=False, choices=[("", "Все статусы"), *Analysis.Status.choices])

    form = FilterForm(request.GET)
    queryset = owned(Analysis.objects.select_related("image", "user"), request.user)
    if form.is_valid():
        if form.cleaned_data["model"]:
            queryset = queryset.filter(model_type=form.cleaned_data["model"])
        if form.cleaned_data["date"]:
            queryset = queryset.filter(created_at__date=form.cleaned_data["date"])
        if form.cleaned_data["status"]:
            queryset = queryset.filter(status=form.cleaned_data["status"])
    page = Paginator(queryset, 12).get_page(request.GET.get("page"))
    query = request.GET.copy()
    query.pop("page", None)
    context = {"page_obj": page, "filter_form": form, "query_string": query.urlencode()}
    template = "history/partials/table.html" if partial_request(request) else "history/index.html"
    return render(request, template, context)


@login_required
def analysis_detail(request, pk):
    analysis = get_object_or_404(owned(Analysis.objects.select_related("image", "vlm_result").prefetch_related("detections"), request.user), pk=pk)
    return render(request, "analyses/detail.html", {"analysis": analysis})


@login_required
def analysis_edit(request, pk):
    analysis = get_object_or_404(owned(Analysis.objects.all(), request.user), pk=pk)
    form = AnalysisEditForm(request.POST or None, instance=analysis)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            form.save()
            audit(request.user, "analysis.update", analysis)
        return redirect("analysis_detail", pk=pk)
    return render(request, "core/form.html", {"form": form, "title": "Заметки к результату"})


@login_required
def analysis_delete(request, pk):
    analysis = get_object_or_404(owned(Analysis.objects.select_related("image"), request.user), pk=pk)
    if request.method == "POST":
        with transaction.atomic():
            audit(request.user, "analysis.delete", analysis)
            analysis.delete()
        return redirect("history")
    return render(request, "core/confirm_delete.html", {"object": analysis, "consequence": "Изображение сохранится; результат и его связи будут удалены."})


@login_required
@require_POST
def analysis_repeat(request, pk):
    analysis = get_object_or_404(owned(Analysis.objects.select_related("image"), request.user), pk=pk)
    try:
        results = run_analysis(actor=request.user, image=analysis.image, model_type=analysis.model_type, question=analysis.question)
    except RateLimited as exc:
        messages.error(request, str(exc))
        return redirect("analysis_detail", pk=pk)
    return redirect("analysis_detail", pk=results[0].pk)
