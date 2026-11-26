from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST
from django.views.decorators.vary import vary_on_headers
from core.models import audit
from core.http import partial_request
from core.social import lock_and_limit
from .forms import BugCommentForm, BugForm, BugManagementForm, FeatureCommentForm, FeatureForm, FeatureManagementForm
from .models import BugReport, BugStatusHistory, FeatureRequest, FeatureVote


def visible_bugs(user):
    qs = BugReport.objects.select_related("author", "assigned_to")
    if user.has_perm("feedback.manage_bugreport"):
        return qs
    condition = Q(is_private=False)
    if user.is_authenticated:
        condition |= Q(author=user)
    return qs.filter(condition)


@vary_on_headers("HX-Request", "HX-History-Restore-Request")
def index(request, kind="bugs"):
    bugs = kind == "bugs"
    qs = visible_bugs(request.user) if bugs else FeatureRequest.objects.select_related("author").annotate(vote_count=Count("votes", distinct=True), comment_count=Count("comments", distinct=True))
    query = request.GET.get("q", "")[:120]
    if query:
        qs = qs.filter(Q(title__icontains=query) | Q(description__icontains=query))
    choices = BugReport.Status.choices if bugs else FeatureRequest.Status.choices
    status = request.GET.get("status", "")
    if status in dict(choices):
        qs = qs.filter(status=status)
    if request.GET.get("mine") == "1":
        qs = qs.filter(author=request.user) if request.user.is_authenticated else qs.none()
    order = {"oldest": ["created_at", "pk"]}.get(request.GET.get("sort"), ["-created_at", "-pk"])
    if not bugs and request.GET.get("sort") == "popular":
        order = ["-vote_count", "-created_at", "pk"]
    params = request.GET.copy()
    params.pop("page", None)
    context = {"kind": kind, "title": "Сообщения об ошибках" if bugs else "Предложения функций", "q": query,
               "status": status, "statuses": choices, "page_obj": Paginator(qs.order_by(*order), 20).get_page(request.GET.get("page")), "query_string": params.urlencode()}
    return render(request, "feedback/partials/page.html" if partial_request(request) else "feedback/index.html", context)


@login_required
def create(request, kind="bugs"):
    bugs = kind == "bugs"
    if not request.user.has_perm("feedback.add_bugreport" if bugs else "feedback.add_featurerequest"):
        raise PermissionDenied
    form = BugForm(request.POST or None, user=request.user) if bugs else FeatureForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                lock_and_limit(request.user)
                item = form.save(commit=False)
                item.author = request.user
                item.save()
                if bugs:
                    BugStatusHistory.objects.create(bug=item, actor=request.user, new_status=item.status)
                audit(request.user, "social.bug.create" if bugs else "social.feature.create", item)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, f"Обращение №{item.pk} отправлено. Текущий статус: {item.get_status_display()}.")
            return redirect("feedback:bug_detail" if bugs else "feedback:feature_detail", pk=item.pk)
    return render(request, "feedback/bug_form.html" if bugs else "platform/form.html", {"form": form, "title": "Сообщить об ошибке" if bugs else "Предложить функцию",
                  "submit_label": "Отправить обращение" if bugs else "Предложить функцию", "cancel_url": reverse("feedback:bugs" if bugs else "feedback:features")})


def detail_context(request, item, bugs, comment_form=None):
    comments = item.comments.select_related("author").all()
    context = {"item": item, "kind": "bugs" if bugs else "features", "page_obj": Paginator(comments, 20).get_page(request.GET.get("page")),
               "comment_form": comment_form or (BugCommentForm() if bugs else FeatureCommentForm()),
               "management_form": BugManagementForm(instance=item) if bugs else FeatureManagementForm(instance=item)}
    if bugs:
        context["history"] = item.history.select_related("actor").order_by("-created_at", "-pk")[:100]
        context["can_see_session"] = request.user.is_authenticated and (item.author_id == request.user.pk or request.user.has_perm("reports.view_all_reports"))
        context["can_comment"] = request.user.is_authenticated and (item.author_id == request.user.pk or request.user.has_perm("feedback.manage_bugreport"))
    else:
        context["vote_count"] = item.votes.count()
        context["voted"] = request.user.is_authenticated and item.votes.filter(user=request.user).exists()
    return context


def detail(request, pk, kind="bugs"):
    bugs = kind == "bugs"
    item = get_object_or_404(visible_bugs(request.user) if bugs else FeatureRequest.objects.select_related("author"), pk=pk)
    return render(request, "feedback/detail.html", detail_context(request, item, bugs))


@login_required
@require_POST
def comment(request, pk, kind="bugs"):
    bugs = kind == "bugs"
    item = get_object_or_404(visible_bugs(request.user) if bugs else FeatureRequest.objects.all(), pk=pk)
    if bugs:
        if item.author_id != request.user.pk and not request.user.has_perm("feedback.manage_bugreport"):
            raise PermissionDenied
    elif not request.user.has_perm("feedback.add_featurecomment"):
        raise PermissionDenied
    form = BugCommentForm(request.POST) if bugs else FeatureCommentForm(request.POST)
    if form.is_valid():
        try:
            with transaction.atomic():
                lock_and_limit(request.user)
                row = form.save(commit=False)
                row.author = request.user
                if bugs:
                    row.bug = item
                else:
                    row.feature = item
                row.save()
                audit(request.user, "social.feedback.comment", row)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            if request.headers.get("HX-Request") != "true":
                return redirect("feedback:bug_detail" if bugs else "feedback:feature_detail", pk=pk)
            form = BugCommentForm() if bugs else FeatureCommentForm()
    template = "feedback/partials/detail.html" if request.headers.get("HX-Request") == "true" else "feedback/detail.html"
    return render(request, template, detail_context(request, item, bugs, form))


@login_required
@require_POST
def manage(request, pk, kind="bugs"):
    bugs = kind == "bugs"
    if not request.user.has_perm("feedback.manage_bugreport" if bugs else "feedback.manage_featurerequest"):
        raise PermissionDenied
    with transaction.atomic():
        item = get_object_or_404((BugReport if bugs else FeatureRequest).objects.select_for_update(), pk=pk)
        previous = item.status
        form = BugManagementForm(request.POST, instance=item) if bugs else FeatureManagementForm(request.POST, instance=item)
        if form.is_valid():
            form.save()
            if bugs and previous != item.status:
                BugStatusHistory.objects.create(bug=item, actor=request.user, old_status=previous, new_status=item.status)
            audit(request.user, "feedback.manage", item)
        else:
            context = detail_context(request, item, bugs)
            context["management_form"] = form
            return render(request, "feedback/detail.html", context)
    return redirect("feedback:bug_detail" if bugs else "feedback:feature_detail", pk=pk)


@login_required
@permission_required("feedback.add_featurevote", raise_exception=True)
@require_POST
def vote(request, pk):
    item = get_object_or_404(FeatureRequest, pk=pk)
    try:
        with transaction.atomic():
            lock_and_limit(request.user)
            if request.POST.get("action") == "remove":
                FeatureVote.objects.filter(feature=item, user=request.user).delete()
            else:
                FeatureVote.objects.get_or_create(feature=item, user=request.user)
            audit(request.user, "social.feature.vote", item)
    except ValidationError as error:
        messages.error(request, error.messages[0])
    if request.headers.get("HX-Request") == "true":
        return render(request, "feedback/partials/vote.html", detail_context(request, item, False))
    return redirect("feedback:feature_detail", pk=pk)
