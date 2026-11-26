from django.contrib import messages
from django.contrib.auth.decorators import login_required, permission_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.db.models.functions import Substr
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST
from django.views.decorators.vary import vary_on_headers
from accounts.models import User, UserProfile
from core.models import audit
from core.http import partial_request
from core.social import lock_and_limit
from .forms import CommentForm, ContentReportForm, ModerationForm, PostForm
from .models import Comment, ContentReport, Post, Reaction


def visible_posts(user):
    qs = Post.objects.select_related("author", "author__profile")
    if user.has_perm("community.moderate_post"):
        return qs
    condition = Q(is_hidden=False)
    if user.is_authenticated:
        condition |= Q(author=user)
    return qs.filter(condition)


def post_context(request, post, comment_form=None, last_page=False):
    comments = post.comments.filter(is_hidden=False).select_related("author", "author__profile", "parent")
    initial = {}
    reply = request.GET.get("reply", "")
    if reply.isdigit() and post.comments.filter(pk=reply, is_hidden=False).exists():
        initial["parent"] = int(reply)
    pages = Paginator(comments, 20)
    return {"post": post, "comment_form": comment_form or CommentForm(post=post),
            "page_obj": pages.get_page(pages.num_pages if last_page else request.GET.get("page")),
            "reaction_count": post.reactions.count(),
            "reacted": request.user.is_authenticated and post.reactions.filter(user=request.user).exists(),
            "moderation_form": ModerationForm(instance=post), "reply_initial": initial.get("parent")}


@vary_on_headers("HX-Request", "HX-History-Restore-Request")
def index(request):
    qs = Post.objects.filter(is_hidden=False).select_related("author", "author__profile").defer("body").annotate(preview=Substr("body", 1, 320), comment_count=Count("comments", filter=Q(comments__is_hidden=False), distinct=True), reaction_count=Count("reactions", distinct=True))
    query = request.GET.get("q", "")[:120]
    category = request.GET.get("category", "")
    if query:
        qs = qs.filter(Q(title__icontains=query) | Q(body__icontains=query))
    if category in Post.Category.values:
        qs = qs.filter(category=category)
    if request.GET.get("mine") == "1":
        qs = qs.filter(author=request.user) if request.user.is_authenticated else qs.none()
    order = {"oldest": ["-is_pinned", "created_at", "pk"], "popular": ["-is_pinned", "-reaction_count", "-created_at", "pk"]}.get(request.GET.get("sort"), ["-is_pinned", "-created_at", "pk"])
    params = request.GET.copy()
    params.pop("page", None)
    context = {"page_obj": Paginator(qs.order_by(*order), 15).get_page(request.GET.get("page")), "categories": Post.Category.choices,
               "q": query, "category": category, "query_string": params.urlencode()}
    return render(request, "community/partials/page.html" if partial_request(request) else "community/index.html", context)


def detail(request, pk):
    return render(request, "community/detail.html", post_context(request, get_object_or_404(visible_posts(request.user), pk=pk)))


@login_required
@permission_required("community.add_post", raise_exception=True)
def edit(request, pk=None):
    post = get_object_or_404(Post, pk=pk, author=request.user) if pk else None
    form = PostForm(request.POST or None, instance=post, user=request.user)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                lock_and_limit(request.user)
                post = form.save(commit=False)
                post.author = request.user
                post.save()
                audit(request.user, "social.post.update" if pk else "social.post.create", post)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            return redirect("community:detail", pk=post.pk)
    return render(request, "platform/form.html", {"form": form, "title": "Редактировать публикацию" if pk else "Новая публикация",
                  "submit_label": "Сохранить изменения" if pk else "Опубликовать", "cancel_url": reverse("community:detail", args=[pk]) if pk else reverse("community:index")})


@login_required
def delete(request, pk):
    post = get_object_or_404(Post, pk=pk, author=request.user)
    if request.method == "POST":
        with transaction.atomic():
            audit(request.user, "social.post.delete", post)
            post.delete()
        return redirect("community:index")
    return render(request, "platform/confirm_delete.html", {"title": "Удалить публикацию", "object": post})


@login_required
@permission_required("community.add_comment", raise_exception=True)
@require_POST
def comment(request, pk):
    post = get_object_or_404(visible_posts(request.user), pk=pk, is_hidden=False)
    form = CommentForm(request.POST, post=post)
    added = False
    if form.is_valid():
        try:
            with transaction.atomic():
                lock_and_limit(request.user)
                item = form.save(commit=False)
                item.post, item.author = post, request.user
                item.save()
                audit(request.user, "social.comment.create", item)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            if request.headers.get("HX-Request") != "true":
                return redirect("community:detail", pk=pk)
            form = CommentForm(post=post)
            added = True
    template = "community/partials/post.html" if request.headers.get("HX-Request") == "true" else "community/detail.html"
    return render(request, template, post_context(request, post, form, last_page=added))


@login_required
@require_POST
def delete_comment(request, pk):
    item = get_object_or_404(Comment, pk=pk)
    if item.author_id != request.user.pk and not request.user.has_perm("community.moderate_post"):
        raise PermissionDenied
    with transaction.atomic():
        audit(request.user, "social.comment.delete", item)
        post_id = item.post_id
        item.delete()
    return redirect("community:detail", pk=post_id)


@login_required
@permission_required("community.add_reaction", raise_exception=True)
@require_POST
def react(request, pk):
    post = get_object_or_404(visible_posts(request.user), pk=pk, is_hidden=False)
    try:
        with transaction.atomic():
            lock_and_limit(request.user)
            if request.POST.get("action") == "remove":
                Reaction.objects.filter(post=post, user=request.user).delete()
            else:
                Reaction.objects.get_or_create(post=post, user=request.user)
            audit(request.user, "social.reaction", post)
    except ValidationError as error:
        messages.error(request, error.messages[0])
    if request.headers.get("HX-Request") == "true":
        return render(request, "community/partials/reaction.html", post_context(request, post))
    return redirect("community:detail", pk=pk)


@login_required
@permission_required("community.add_contentreport", raise_exception=True)
def report(request, pk):
    post = get_object_or_404(visible_posts(request.user), pk=pk)
    form = ContentReportForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            with transaction.atomic():
                lock_and_limit(request.user)
                item, _ = ContentReport.objects.get_or_create(post=post, reporter=request.user, defaults=form.cleaned_data)
                audit(request.user, "social.content_report", item)
        except ValidationError as error:
            form.add_error(None, error)
        else:
            messages.success(request, "Жалоба передана модератору.")
            return redirect("community:detail", pk=pk)
    return render(request, "platform/form.html", {"form": form, "title": "Пожаловаться на публикацию"})


@login_required
@permission_required("community.moderate_post", raise_exception=True)
@require_POST
def moderate(request, pk):
    post = get_object_or_404(Post, pk=pk)
    form = ModerationForm(request.POST, instance=post)
    if form.is_valid():
        with transaction.atomic():
            form.save()
            audit(request.user, "community.moderate", post)
    return redirect("community:detail", pk=pk)


def member(request, username):
    user = get_object_or_404(User, username=username, is_active=True)
    profile = UserProfile.objects.filter(user=user).first()
    posts = Post.objects.filter(author=user, is_hidden=False) if profile and profile.show_activity else Post.objects.none()
    return render(request, "community/member.html", {"member": user, "member_profile": profile,
                  "page_obj": Paginator(posts, 15).get_page(request.GET.get("page"))})
