from django import forms
from .models import Comment, ContentReport, Post


class PostForm(forms.ModelForm):
    class Meta:
        model = Post
        fields = ["category", "title", "body"]

    def __init__(self, *args, user, **kwargs):
        super().__init__(*args, **kwargs)
        self.can_announce = user.has_perm("community.publish_announcement")
        if not self.can_announce:
            self.fields["category"].choices = [(v, label) for v, label in Post.Category.choices if v != Post.Category.ANNOUNCEMENTS]

    def clean_category(self):
        value = self.cleaned_data["category"]
        if value == Post.Category.ANNOUNCEMENTS and not self.can_announce:
            raise forms.ValidationError("Нет разрешения публиковать официальные объявления.")
        return value


class CommentForm(forms.ModelForm):
    parent = forms.IntegerField(label="Номер комментария для ответа", required=False, min_value=1, help_text="Оставьте пустым для нового комментария. Номер указан после символа #.")

    class Meta:
        model = Comment
        fields = ["body", "parent"]

    def __init__(self, *args, post, **kwargs):
        super().__init__(*args, **kwargs)
        self.post = post

    def clean_parent(self):
        pk = self.cleaned_data["parent"]
        if pk is None:
            return None
        parent = Comment.objects.filter(pk=pk, post=self.post, is_hidden=False).first()
        if parent is None:
            raise forms.ValidationError("Комментарий для ответа не найден в этой публикации.")
        return parent


class ContentReportForm(forms.ModelForm):
    class Meta:
        model = ContentReport
        fields = ["reason"]


class ModerationForm(forms.ModelForm):
    class Meta:
        model = Post
        fields = ["is_pinned", "is_hidden"]
