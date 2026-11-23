import io
import warnings
from pathlib import Path

from django import forms
from django.core.files.base import ContentFile
from PIL import Image, ImageOps, UnidentifiedImageError
from .models import Analysis, ModelType, UploadedImage

MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 20_000_000


class ImageUploadForm(forms.ModelForm):
    # FileField preserves the submitted MIME type. ImageField would overwrite it
    # with Pillow's detected type before clean_image can compare the two.
    image = forms.FileField(label="Изображение (JPEG или PNG, до 10 МБ)",
                            widget=forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png"}))

    class Meta:
        model = UploadedImage
        fields = ["title", "image"]
        labels = {"image": "Изображение (JPEG или PNG, до 10 МБ)"}

    def clean_image(self):
        upload = self.cleaned_data["image"]
        if upload.size > MAX_BYTES:
            raise forms.ValidationError("Размер файла превышает 10 МБ.")
        expected = {"image/jpeg": "JPEG", "image/png": "PNG"}.get(upload.content_type)
        suffix = Path(upload.name).suffix.lower()
        if not expected or suffix not in ({".jpg", ".jpeg"} if expected == "JPEG" else {".png"}):
            raise forms.ValidationError("Разрешены только JPEG и PNG с корректным MIME type и расширением.")
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("error", Image.DecompressionBombWarning)
                upload.seek(0)
                with Image.open(upload) as image:
                    if image.format != expected or not 1 <= image.width * image.height <= MAX_PIXELS or max(image.size) > 8192:
                        raise ValueError("Invalid dimensions or format")
                    image.verify()
                upload.seek(0)
                with Image.open(upload) as image:
                    image.load()
                    image = ImageOps.exif_transpose(image)
                    image = image.convert("RGB" if expected == "JPEG" else "RGBA")
                    output = io.BytesIO()
                    # Re-encode, discard metadata and appended content; normalize EXIF orientation.
                    image.save(output, expected, **({"quality": 92} if expected == "JPEG" else {}))
                    self.dimensions = image.size
            if output.tell() > MAX_BYTES:
                raise ValueError("Normalized image too large")
        except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
            raise forms.ValidationError("Изображение повреждено или превышает ограничения: 20 Мп, сторона до 8192 px.") from exc
        self.original_filename = Path(upload.name.replace("\\", "/")).name[:255]
        return ContentFile(output.getvalue(), name="image.jpg" if expected == "JPEG" else "image.png")

    def save(self, commit=True):
        obj = super().save(commit=False)
        obj.filename = self.original_filename
        obj.width, obj.height = self.dimensions
        obj.file_size = obj.image.size
        if commit:
            obj.save()
        return obj


class ImageEditForm(forms.ModelForm):
    class Meta:
        model = UploadedImage
        fields = ["title"]


class AnalysisEditForm(forms.ModelForm):
    class Meta:
        model = Analysis
        fields = ["notes"]


class RunAnalysisForm(forms.Form):
    model_type = forms.ChoiceField(label="Модель", choices=[*ModelType.choices, ("both", "YOLO и Qwen3-VL")])
    question = forms.CharField(label="Вопрос для VLM", max_length=500,
                              initial="Опиши, что видно на снимке, на русском языке.", required=False)
    experiment = forms.ModelChoiceField(label="Эксперимент", queryset=None, required=False)

    def __init__(self, *args, owner, **kwargs):
        super().__init__(*args, **kwargs)
        from experiments.models import Experiment
        self.fields["experiment"].queryset = Experiment.objects.filter(owner=owner)

    def clean(self):
        data = super().clean()
        experiment = data.get("experiment")
        if experiment and data.get("model_type") not in {experiment.model_type, "both"}:
            self.add_error("experiment", "Модель должна соответствовать эксперименту.")
        return data
